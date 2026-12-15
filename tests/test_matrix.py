"""Offline black-box tests. The real CLI only sees nonexistent interpreters."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
FAKE = '''
import json, sys
from pathlib import Path
args = sys.argv[1:]
wheel = args[0]
report = Path(args[args.index('--json') + 1])
with open('calls', 'a', encoding='utf-8') as f:
    print(json.dumps(args), file=f)
mode = Path(wheel).stem
if mode == 'crash':
    sys.exit('fixture diagnostic')
if mode == 'absent':
    sys.exit(0)
if mode == 'broken':
    report.write_text('{')
    sys.exit(0)
imports = [args[i+1] for i, a in enumerate(args) if a == '--import']
rows = []
for python in [a.partition('=')[2] for a in args if a.startswith('--python=')]:
    for case in [a.partition('=')[2] for a in args if a.startswith('--case=')]:
        label, _, req = case.partition('=')
        failed = label in ('install', 'import')
        rows.append(dict(python=python, case=label, requirement=req,
                         status='fail' if failed else 'pass', stage=label if failed else 'complete',
                         installed={'example': '1.0'}, details='fixture details'))
if mode == 'duplicate':
    rows.append(rows[0])
if mode == 'partial':
    rows.pop()
if mode == 'wrong':
    wheel += '.wrong'
if mode == 'unfinished':
    rows[0]['stage'] = 'venv'
if mode == 'nonfinite':
    rows[0]['seconds'] = float('nan')
if mode == 'invalid':
    rows[0]['status'] = 'unknown'
report.write_text(json.dumps(dict(wheel=wheel, imports=imports, results=rows)), encoding='utf-8')
sys.exit(int(mode == 'exit' or any(r['status'] == 'fail' for r in rows)))
'''


class Matrix(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='matrix space ')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.base = self.root / 'plans'
        self.base.mkdir()
        (self.root / 'tools').mkdir()
        self.script = self.root / 'tools' / 'wg_matrix.py'
        shutil.copyfile(ROOT / 'tools' / self.script.name, self.script)
        (self.root / 'wheelguard.py').write_text(FAKE, encoding='utf-8')
        self.plan = self.base / 'plan.json'
        self.calls = self.root / 'calls'
        self.output = self.root / 'report.json'
        self.test = self.fixture('example')
        self.data = {'tests': {'one': self.test}}

    def fixture(self, name):
        wheel = self.base / (name + '.whl')
        wheel.touch()
        return {'wheel': wheel.name, 'imports': ['example', 'example.io']}

    def invoke(self, *args, code=0, raw=None):
        self.plan.write_text(raw if raw is not None else json.dumps(self.data), encoding='utf-8')
        child = subprocess.run([sys.executable, '-I', self.script, self.plan, *args],
                               cwd=self.root, text=True, capture_output=True, timeout=20)
        self.assertEqual(child.returncode, code, child.stdout + child.stderr)
        self.assertNotIn('Traceback', child.stderr)
        return child

    def commands(self):
        return [json.loads(line) for line in self.calls.read_text(encoding='utf-8').splitlines()]

    def report(self, code=0):
        self.invoke('--json', self.output.name, code=code)
        return json.loads(self.output.read_text(encoding='utf-8'))

    def test_dry_run(self):
        self.test.update(pythons=['p1', 'p2'], cases={'a': '', 'b': 'x==2'})
        preview = json.loads(self.invoke('--dry-run', '--json', self.output).stdout)
        self.assertEqual(preview, json.loads(self.output.read_text()))
        self.assertEqual(preview['planned'], 4)
        self.assertFalse(self.calls.exists())

    def test_defaults(self):
        report = self.report()
        args, = self.commands()
        self.assertIn('--no-index', args)
        self.assertIn('--case=baseline=', args)
        self.assertIn('--python=' + sys.executable, args)
        self.assertEqual(report['summary']['passed'], 1)

    def test_overrides(self):
        self.data['defaults'] = {'imports': ['shared'], 'cases': {'a': 'x'}, 'no_index': False}
        self.data['tests']['two'] = {'wheel': self.test['wheel']}
        self.test.update(cases={'b': ''}, no_index=True)
        one, two = self.report()['tests']
        self.assertEqual(one['imports'], self.test['imports'])
        self.assertEqual(two['imports'], ['shared'])
        self.assertEqual([r['case'] for r in one['results']], ['b'])
        self.assertEqual(two['results'][0]['requirement'], 'x')
        self.assertNotIn('--no-index', self.commands()[1])

    def test_selection(self):
        self.data['tests'].update(two=self.test, three=self.test)
        child = self.invoke('--only', 'three', '--only', 'one', '--only', 'one')
        self.assertEqual(len(self.commands()), 2)
        self.assertLess(child.stdout.index('[one]'), child.stdout.index('[three]'))
        self.assertNotIn('[two]', child.stdout)
        self.invoke('--only', 'missing', code=2)
        self.assertEqual(len(self.commands()), 2)

    def test_identical_job_definitions_remain_distinct(self):
        self.data['tests']['second'] = dict(self.test)
        preview = json.loads(self.invoke('--dry-run').stdout)
        self.assertEqual(preview['planned'], 2)
        self.assertEqual([job['name'] for job in preview['tests']], ['one', 'second'])
        result = self.report()
        self.assertEqual([test['name'] for test in result['tests']], ['one', 'second'])
        self.assertEqual(result['summary']['passed'], 2)
        self.assertEqual(len(self.commands()), 2)

    def test_portable_paths(self):
        (self.base / 'local deps').mkdir()
        self.test.update(pythons=['./bin/python', 'python3'], find_links=['local deps', '.'])
        self.invoke()
        args, = self.commands()
        self.assertEqual(Path(args[0]), self.base / self.test['wheel'])
        self.assertIn('--python=' + str(self.base / 'bin/python'), args)
        self.assertIn('--python=python3', args)
        self.assertEqual([args[i+1] for i, x in enumerate(args) if x == '--find-links'],
                         [str(self.base / 'local deps'), str(self.base)])

    def test_requirement_argv(self):
        req = 'sample[extra]>=1,<3; python_version >= "3.10"'
        self.test.update(cases={'candidate': req}, timeout=3.5)
        self.invoke()
        args, = self.commands()
        self.assertIn('--case=candidate=' + req, args)
        self.assertEqual(args[args.index('--timeout')+1], '3.5')
        self.assertEqual(args.count('--import'), 2)

    def test_preflight(self):
        for bad in [{'wheel': 'missing.whl'}, {'wheel': 'plan.json'}, {'find_links': ['missing']}]:
            self.data['tests']['two'] = self.test | bad
            self.invoke('--only', 'one', code=2)
        self.assertFalse(self.calls.exists())

    def test_strict_schema(self):
        for raw in ['{', '[]', '{"tests":{}}', '{"tests":{}, "tests":{}}',
                    '{"tests":{"sample":{"wheel":"example.whl","imports":[],"imports":["abc"]}}}']:
            self.invoke(raw=raw, code=2)
        for bad in [{'typo': True}, {'timeout': True}, {'timeout': 0}, {'timeout': float('inf')},
                    {'no_index': 'false'}, {'pythons': []}, {'pythons': ['a', 'a']}]:
            self.data['defaults'] = bad
            self.invoke(code=2)
        self.assertFalse(self.calls.exists())

    def test_imports(self):
        for names in [[], 'example', ['a..b'], ['a-b'], ['a', 'a']]:
            self.test['imports'] = names
            self.invoke(code=2)
        self.assertFalse(self.calls.exists())

    def test_cases(self):
        for cases in [{}, {'': ''}, {'x=y': 'z'}, {'x': ' --bad'}, {'x': '--bad'}, {'x': None}]:
            self.test['cases'] = cases
            self.invoke(code=2)
        self.assertFalse(self.calls.exists())

    def test_real_cli_grid(self):
        self.script = ROOT / 'tools' / 'wg_matrix.py'
        self.test.update(pythons=['./missing1', './missing2'], cases={'base': '', 'pin': 'x==2'})
        result = self.report(code=1)
        rows = result['tests'][0]['results']
        self.assertEqual([(Path(r['python']).name, r['case']) for r in rows],
                         [('missing1', 'base'), ('missing1', 'pin'),
                          ('missing2', 'base'), ('missing2', 'pin')])
        self.assertEqual(result['summary']['failures_by_stage'], {'venv': 4})

    def test_case_input_destination(self):
        dep = self.root / 'dependency.whl'
        dep.write_bytes(b'original')
        alias = self.root / 'alias.json'
        alias.hardlink_to(dep)
        for requirement, target in [(str(dep), dep), ('./dependency.whl', alias), (dep.name, dep)]:
            self.test.update(cases={'local': requirement})
            self.invoke('--dry-run', '--json', target, code=2)
            self.invoke('--json', target, code=2)
            self.assertEqual(target.read_bytes(), b'original')
        self.assertFalse(self.calls.exists())

    def test_real_cli_relative_dependency(self):
        self.script = ROOT / 'tools' / 'wg_matrix.py'
        self.test.update(pythons=['./missing'], cases={'base': '', 'local': './deps/pkg.whl'})
        result = self.report(code=1)
        self.assertEqual(result['summary'], dict(planned=2, passed=0, failed=2, unreported=0,
                                                 errors=0, failures_by_stage={'venv': 2}))
        local = result['tests'][0]['results'][1]
        self.assertEqual(Path(local['requirement']), self.root.resolve() / 'deps/pkg.whl')

    def test_invalid_child_options_before_first_job(self):
        for bad in [{'timeout': 2147484}, {'cases': {'bad': '==2'}}, {'pythons': ['-bad']}]:
            with self.subTest(bad=bad):
                self.data['tests']['two'] = self.test | bad
                self.invoke('--dry-run', code=2)
                self.invoke(code=2)
                self.assertFalse(self.calls.exists())

    def test_aggregate(self):
        self.test.update(cases={'install': '', 'import': 'bad', 'base': ''}, pythons=['a', 'b'])
        self.data['tests']['two'] = self.fixture('second')
        result = self.report(code=1)
        self.assertEqual(result['summary'], dict(planned=7, passed=3, failed=4, unreported=0,
                                                 errors=0, failures_by_stage={'install': 2, 'import': 2}))
        row = result['tests'][0]['results'][0]
        self.assertEqual(row['installed'], {'example': '1.0'})
        self.assertEqual(row['details'], 'fixture details')

    def test_crash_continues(self):
        self.data['tests'] = {'bad': self.fixture('crash'), 'good': self.test}
        result = self.report(code=1)
        bad, good = result['tests']
        self.assertIn('fixture diagnostic', bad['output'])
        self.assertEqual(good['exit_code'], 0)
        self.assertEqual(result['summary']['unreported'], 1)
        self.assertEqual(result['summary']['passed'], 1)

    def test_unreadable_reports(self):
        self.data['tests'] = {name: self.fixture(name) for name in ['broken', 'absent']}
        summary = self.report(code=1)['summary']
        self.assertEqual(summary['errors'], 2)
        self.assertEqual(summary['failed'], 0)

    def test_report_identity(self):
        for mode in ['wrong', 'duplicate', 'partial', 'invalid', 'unfinished', 'nonfinite']:
            self.data['tests']['one'] = self.fixture(mode)
            result = self.report(code=1)
            self.assertEqual(result['summary']['unreported'], 1)
            self.assertEqual(result['tests'][0]['results'], [])

    def test_exit_disagreement(self):
        self.data['tests']['one'] = self.fixture('exit')
        self.assertIn('disagrees', self.report(code=1)['tests'][0]['error'])

    def test_private_reports(self):
        self.data['tests']['two'] = self.test
        self.invoke()
        reports = [Path(args[args.index('--json')+1]) for args in self.commands()]
        self.assertNotEqual(*reports)
        self.assertTrue(all(not path.parent.exists() for path in reports))

    def test_protected_files(self):
        alias = self.root / 'alias.json'
        alias.hardlink_to(self.base / self.test['wheel'])
        for target in [self.plan, alias, self.script, self.base, self.root / 'missing/out.json']:
            self.invoke('--json', target, code=2)
        self.assertFalse(self.calls.exists())
        self.assertEqual(alias.stat().st_size, 0)

    def test_replace_report(self):
        self.output.write_text('previous')
        alias = self.root / 'previous.json'
        alias.hardlink_to(self.output)
        self.assertEqual(self.report()['summary']['passed'], 1)
        self.assertEqual(alias.read_text(), 'previous')


if __name__ == '__main__':
    unittest.main()
