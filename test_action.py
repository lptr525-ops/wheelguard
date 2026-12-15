"""Exercise the action's Bash block with fake reports and real offline installations."""
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest


ROOT = Path(__file__).resolve().parent
METADATA, SCRIPT = (ROOT / 'action.yml').read_text(encoding='utf-8').split('      run: |\n')
SCRIPT = textwrap.dedent(SCRIPT)
BINDINGS = dict(re.findall(r'^(?: +)(WG_\w+): \$\{\{ inputs\.([\w-]+) }}$', METADATA, re.M))
DEFAULTS = dict(re.findall(r'^  ([\w-]+):\n    description: .*\n    default: (.*)$', METADATA, re.M))
OUTPUTS = set(re.findall(r'value: \$\{\{ steps\.check\.outputs\.([\w-]+) }}', METADATA))

# Record argv at the CLI boundary, including its isolated mode.
FAKE = '''
import json, os, sys
from pathlib import Path
assert sys.flags.isolated
Path('args.json').write_text(json.dumps(sys.argv[1:]))
report = Path(next(arg.split('=', 1)[1] for arg in sys.argv if arg.startswith('--json=')))
if 'PAYLOAD' in os.environ:
    report.write_text(os.environ['PAYLOAD'], encoding='utf-8')
print('CLI log')
sys.exit(int(os.environ['CODE']))
'''


@unittest.skipUnless(shutil.which('bash'), 'composite action requires Bash')
class ActionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.action = self.root / 'action files'
        self.action.mkdir()
        (self.action / 'wheelguard.py').write_text(FAKE, encoding='utf-8')
        # The runner's current interpreter may be named python3, not python.
        (self.action / 'python').symlink_to(sys.executable)
        self.wheel = self.root / 'sample.whl'
        self.wheel.write_bytes(b'trusted fixture')
        self.report = self.root / 'wheelguard.json'
        self.output = self.root / 'outputs'
        self.summary = self.root / 'summary'
        self.record = self.root / 'args.json'

    def fixture(self, cases=('baseline',), pythons=None, *, failed=(), interrupted=False, completed=None):
        # macOS framework builds can report the target rather than the symlink.
        interpreters = pythons or [subprocess.check_output(
            [str(self.action / 'python'), '-I', '-c', 'import sys; print(sys.executable)'],
            text=True, timeout=10).strip()]
        pairs = [(python, case) for python in interpreters for case in cases]
        rows = [dict(python=python, case=case, status='fail' if i in failed else 'pass')
                for i, (python, case) in enumerate(pairs[:completed])]
        summary = dict(interrupted=interrupted, planned=len(pairs), completed=len(rows),
                       remaining=len(pairs) - len(rows), passed=len(rows) - len(failed), failed=len(failed))
        return dict(run=dict(interpreters=interpreters, cases=list(cases)), results=rows, summary=summary)

    def invoke(self, expected=0, *, real=False, payload=...,
               code=0, env=None, **inputs):
        values = {k: v.strip("'") for k, v in DEFAULTS.items()}
        values.update(wheel='*.whl', imports='sample')
        values.update(inputs)
        settings = {key: values[name] for key, name in BINDINGS.items()}
        settings.update(PATH=str(self.action) + os.pathsep + os.environ['PATH'],
                        GITHUB_ACTION_PATH=str(ROOT if real else self.action),
                        GITHUB_OUTPUT=str(self.output), GITHUB_STEP_SUMMARY=str(self.summary),
                        CODE=str(code))
        if payload is ... and not real:
            payload = json.dumps(self.fixture())
        if payload is not None and not real:
            settings['PAYLOAD'] = payload
        settings.update(env or {})
        self.output.write_text('earlier=value\n')
        self.summary.write_text('Earlier summary\n')
        self.record.unlink(missing_ok=True)
        result = subprocess.run(['bash', '--noprofile', '--norc', '-eo', 'pipefail', '-c', SCRIPT],
                                cwd=self.root, env=settings, text=True, capture_output=True, timeout=120 if real else 15)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        self.log = result.stdout + result.stderr
        if settings['GITHUB_OUTPUT'] == str(self.output):
            lines = self.output.read_text(encoding='utf-8').splitlines()
            self.assertEqual(lines.pop(0), 'earlier=value')
            self.outputs = dict(line.split('=', 1) for line in lines)
            self.assertEqual(set(self.outputs), OUTPUTS)
            self.assertEqual(self.outputs['exit-code'], str(expected))
        if self.record.exists():
            self.args = json.loads(self.record.read_text())

    def test_defaults_and_metadata(self):
        self.invoke()
        self.assertIn('id: check', METADATA)
        self.assertNotIn('${{', SCRIPT)
        self.assertIn('--case=baseline=', self.args)
        self.assertIn('--timeout=120', self.args)
        self.assertNotIn('--no-index', self.args)
        self.assertNotIn('--require-owned', self.args)
        self.assertIn('CLI log', self.log)
        self.assertEqual(self.outputs, {'status': 'pass', 'report': str(self.report),
                                        'total': '1', 'passed': '1', 'failed': '0', 'exit-code': '0'})

    def test_no_index(self):
        self.invoke(**{'no-index': ' TRUE '})
        self.assertIn('--no-index', self.args)

    def test_boolean_typo_stops_before_cli(self):
        for key in ('no-index', 'require-owned'):
            for value in ('yes', '1', '', 'flase'):
                self.invoke(2, **{key: value})
                self.assertFalse(self.record.exists())
                self.assertIn(f'{key} must be', self.log)

    def test_real_cli_dependency_ownership(self):
        # Load the checkout's wheel builder even under python -I.
        spec = importlib.util.spec_from_file_location('test_wheelguard', ROOT / 'test_wheelguard.py')
        builder = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(builder)
        wheel = builder.make_wheel(self.root, 'wg_consumer', '1', 'import wghelper', 'wghelper')
        builder.make_wheel(self.root, 'wghelper', '1', 'value = 12')
        inputs = {'wheel': wheel.name, 'imports': 'wg_consumer\nwghelper',
                  'no-index': 'true', 'find-links': '.', 'pythons': sys.executable}
        self.invoke(real=True, **inputs)
        self.assertEqual(self.outputs['status'], 'pass')
        row, = json.loads(self.report.read_text())['results']
        self.assertEqual([r['module'] for r in row['import_checks']], ['wg_consumer', 'wghelper'])
        self.invoke(1, real=True, **inputs, **{'require-owned': ' TRUE '})
        self.assertEqual(self.outputs['status'], 'fail')
        row, = json.loads(Path(self.outputs['report']).read_text())['results']
        self.assertEqual(row['stage'], 'import')
        self.assertIn('wghelper is not provided by wg_consumer', row['details'])

    def test_local_wheelhouses(self):
        (self.root / 'first dir').mkdir()
        (self.root / '-second').mkdir()
        self.invoke(**{'find-links': ' first dir\r\n\n-second\n'})
        self.assertEqual([s for s in self.args if s.startswith('--find-links=')],
                         ['--find-links=first dir', '--find-links=-second'])
        self.assertNotIn('--no-index', self.args)

    def test_real_cli_rejects_missing_directory(self):
        self.invoke(2, real=True, **{'find-links': 'absent', 'no-index': 'true'})
        self.assertIn('not a directory', self.log)

    def test_report_directory_cannot_create_missing_wheelhouse(self):
        self.invoke(2, real=True, report='missing/out.json', pythons='missing-wg',
                    **{'find-links': 'missing', 'no-index': 'true'})
        self.assertIn('not a directory', self.log)
        self.assertFalse((self.root / 'missing').exists())

    def test_interpreter_list(self):
        self.invoke(pythons='py one\n\n /path/to/py2 ',
                    payload=json.dumps(self.fixture(pythons=["py one", "/path/to/py2"])))
        self.assertEqual([s for s in self.args if s.startswith('--python=')],
                         ['--python=py one', '--python=/path/to/py2'])

    def test_duplicate_interpreters_match_cli_matrix(self):
        self.invoke(1, real=True, pythons='missing-wg\n missing-wg ', **{'no-index': 'true'})
        self.assertEqual(self.outputs['status'], 'fail')
        self.assertEqual(self.outputs['total'], '1')
        self.assertEqual(json.loads(self.report.read_text())['summary']['failed'], 1)
        self.invoke(pythons=f'./missing-wg\n{self.root / "missing-wg"}',
                    payload=json.dumps(self.fixture(pythons=[str(self.root / "missing-wg")])))
        self.assertEqual(self.outputs['status'], 'pass')
        self.assertEqual(self.outputs['total'], '1')

    def test_matrix_identity_even_when_counts_match(self):
        inputs = dict(cases='a =\nb=lib==1', pythons='py1\npy2')
        data = self.fixture(('a', 'b'), ['py1', 'py2'])
        data['results'].reverse()
        self.invoke(payload=json.dumps(data), **inputs)
        old = self.report.read_bytes()
        for interrupted in (False, True):
            for change in ('duplicate', 'python', 'case', 'unknown', 'malformed', 'plan'):
                with self.subTest(interrupted=interrupted, change=change):
                    data = self.fixture(('a', 'b'), ['py1', 'py2'], interrupted=interrupted,
                                        completed=3 if interrupted else 4)
                    rows = data['results']
                    if change == 'duplicate':
                        rows[-1] = rows[0]
                    elif change in ('python', 'case'):
                        del rows[0][change]
                    elif change == 'unknown':
                        rows[0]['python'] = 'py3'
                    elif change == 'malformed':
                        rows[0]['case'] = []
                    else:
                        data['run']['cases'] = ['a', 'c']
                    code = 130 if interrupted else 0
                    self.invoke(code or 1, code=code, payload=json.dumps(data), **inputs)
                    self.assertEqual(self.outputs, dict(status='error', report='', total='', passed='',
                                                        failed='', **{'exit-code': str(code or 1)}))
                    self.assertEqual(self.report.read_bytes(), old)

    def test_missing_or_noninteger_counts(self):
        for key in ('planned', 'completed', 'remaining', 'passed', 'failed'):
            data = self.fixture()
            value = data['summary'].pop(key)
            self.invoke(1, payload=json.dumps(data))
            data['summary'][key] = bool(value)
            self.invoke(1, payload=json.dumps(data))
            self.assertFalse(self.report.exists())

    def test_interruption_at_plan_boundaries(self):
        for completed in (0, 1):
            data = self.fixture(interrupted=True, completed=completed)
            self.invoke(130, code=130, payload=json.dumps(data))
            self.assertEqual(self.outputs['total'], str(completed))
            self.assertEqual(self.outputs['status'], 'fail')
            self.assertEqual(self.outputs['report'], str(self.report))

    def test_interrupted_report_counts_only_completed_rows(self):
        payload = json.dumps(self.fixture(('a', 'b'), interrupted=True, completed=1))
        self.invoke(130, code=130, cases='a=\nb=', payload=payload)
        self.assertEqual(self.outputs, {'status': 'fail', 'report': str(self.report),
                                        'total': '1', 'passed': '1', 'failed': '0', 'exit-code': '130'})
        self.assertEqual(self.report.read_text(), payload)
        self.assertIn('1 unfinished', self.summary.read_text())

    def test_inconsistent_interruption_cannot_replace_report(self):
        self.report.write_text('old')
        for code, changes in [(130, {'remaining': 0}), (130, {'interrupted': False}),
                              (130, {'passed': 0}), (0, {}), (0, {'planned': 1, 'remaining': 0})]:
            cases = ('a',) if 'planned' in changes else ('a', 'b')
            data = self.fixture(cases, interrupted=True, completed=1)
            data['summary'].update(changes)
            payload = json.dumps(data)
            self.invoke(code or 1, code=code, cases='a=' if 'planned' in changes else 'a=\nb=',
                        payload=payload)
            self.assertEqual(self.outputs['status'], 'error')
            self.assertEqual(self.report.read_text(), 'old')

    def test_complete_rows_cannot_hide_inconsistent_summary(self):
        self.report.write_text('old')
        for stats in [{'interrupted': 1}, {'interrupted': False, 'remaining': 1}, {'failed': 1}]:
            data = self.fixture()
            data['summary'].update(stats)
            payload = json.dumps(data)
            self.invoke(1, payload=payload)
            self.assertEqual(self.outputs['status'], 'error')
            self.assertEqual(self.outputs['report'], '')
            self.assertEqual(self.report.read_text(), 'old')

    def test_timeout(self):
        self.invoke(timeout=' 0.75 ')
        self.assertIn('--timeout=0.75', self.args)
        for value in ('0', '-1', 'NaN', 'inf', 'abc'):
            self.invoke(2, real=True, timeout=value)
            self.assertIn('--timeout', self.log)

    def test_real_cli_import_and_case_validation(self):
        for inputs in ({'imports': '  '}, {'imports': 'a..b'}, {'cases': 'bad'},
                       {'cases': 'a=\na=x'}, {'cases': 'a=--help'}):
            self.invoke(2, real=True, **inputs)
            self.assertEqual(self.outputs['status'], 'error')
            self.assertEqual(self.outputs['total'], '')

    def test_real_cli_matrix_failure(self):
        (self.root / 'local wheels').mkdir()
        self.invoke(1, real=True, imports=' a.b\r\n\n c ', cases='base=\npin=lib==2',
                    pythons='missing-one-wg\nmissing-two-wg',
                    **{'find-links': 'local wheels', 'no-index': 'true'})
        report = json.loads(self.report.read_text())
        self.assertEqual(report['imports'], ['a.b', 'c'])
        self.assertEqual([r['case'] for r in report['results']], ['base', 'pin'] * 2)
        self.assertEqual(self.outputs['failed'], '4')
        self.assertEqual(self.outputs['status'], 'fail')
        self.assertEqual(self.outputs['report'], str(self.report))

    def test_recursive_glob(self):
        nested = self.root / 'dist' / 'sub'
        nested.mkdir(parents=True)
        self.wheel.rename(nested / self.wheel.name)
        self.invoke(wheel='dist/**/*.whl')
        self.assertEqual(self.args[-2:], ['--', 'dist/sub/sample.whl'])

    def test_literal_brackets_and_dashes(self):
        self.wheel.rename(self.root / '-file[1].whl')
        self.invoke(wheel='-file[1].whl')
        self.assertEqual(self.args[-2:], ['--', '-file[1].whl'])

    def test_wheel_validation(self):
        (self.root / 'directory.whl').mkdir()
        for pattern in ('', 'no-match*', '*.whl', 'directory.whl', 'summary', 'sample.whl\nother'):
            self.invoke(2, wheel=pattern)
            self.assertFalse(self.record.exists())

    def test_directory_syntax_cannot_select_or_replace_files(self):
        self.report.write_text('previous')
        for suffix in ('/', '/.'):
            self.invoke(2, wheel=self.wheel.name + suffix)
            self.invoke(2, report=self.report.name + suffix)
            self.assertEqual(self.report.read_text(), 'previous')

    def test_report_must_not_replace_runner_files(self):
        for name in ('outputs', 'summary'):
            self.invoke(2, report=name)
            self.assertFalse(self.record.exists())
            self.assertEqual(self.outputs['status'], 'error')
            self.assertTrue(self.summary.read_text().startswith('Earlier summary\n'))

    def test_new_report_directory_and_special_chars(self):
        name = '-results path/$(false)=1.json'
        self.invoke(report=name)
        self.assertEqual(self.outputs['report'], str(self.root / name))
        self.assertTrue((self.root / name).is_file())

    def test_report_validation(self):
        (self.root / 'alias').hardlink_to(self.wheel)
        (self.root / 'link').symlink_to(self.root / 'absent')
        for name in ('', ' ', '.', '-', 'alias', 'link', 'sample.whl', 'other.WHL', 'x\nfoo=bar', 'a\rb'):
            self.invoke(2, report=name)
            self.assertFalse(self.record.exists())
            self.assertEqual(self.outputs['report'], '')
            self.assertEqual(self.wheel.read_bytes(), b'trusted fixture')

    def test_mixed_counts_and_report_fidelity(self):
        data = self.fixture(('a', 'b', 'c'), failed=(1,))
        data['results'][1]['details'] = 'private'
        payload = json.dumps(data, indent=3)
        self.invoke(1, code=1, cases='a=\nb=\nc=', payload=payload)
        self.assertEqual(self.report.read_text(), payload)
        self.assertEqual(self.outputs, {'status': 'fail', 'report': str(self.report),
                                        'total': '3', 'passed': '2', 'failed': '1', 'exit-code': '1'})

    def test_summary_appends_only_aggregates(self):
        data = self.fixture(failed=(0,))
        data['results'][0]['details'] = 'private'
        self.invoke(1, code=1, payload=json.dumps(data))
        summary = self.summary.read_text()
        self.assertTrue(summary.startswith('Earlier summary\n'))
        self.assertIn('fail (exit 1)', summary)
        self.assertIn('0 passed, 1 failed out of 1', summary)
        self.assertNotIn('private', summary)

    def test_always_consumer_reads_only_fresh_report_after_failure(self):
        self.invoke(7, code=7)
        self.assertEqual(self.outputs['status'], 'fail')
        fresh = Path(self.outputs['report'])
        self.assertEqual(json.loads(fresh.read_text()), self.fixture())
        old = fresh.read_bytes()
        self.invoke(7, code=7, payload=None)
        self.assertEqual(self.outputs, {'status': 'error', 'report': '', 'total': '',
                                        'passed': '', 'failed': '', 'exit-code': '7'})
        self.assertEqual(fresh.read_bytes(), old)

    def test_invalid_reports_never_replace_existing_file(self):
        self.report.write_text('old')
        for payload in (None, 'broken', '[]', '{"results":[]}', '{"results":[{"status":"unknown"}]}'):
            self.invoke(1, payload=payload)
            self.assertEqual(self.report.read_text(), 'old')
            self.assertEqual(self.outputs['status'], 'error')
            self.assertIn('report error', self.log)

    def test_incomplete_matrix_cannot_be_green(self):
        self.report.write_text('old')
        data = self.fixture(('base', 'other'), ['py1', 'py2'], completed=3)
        self.invoke(1, cases='base=\nother=', pythons='py1\npy2', payload=json.dumps(data))
        self.assertEqual(self.outputs['status'], 'error')
        self.assertEqual(self.report.read_text(), 'old')

    def test_malformed_json_values_preserve_old_report_and_exit(self):
        self.report.write_text('old')
        for value in ('NaN', 'Infinity', '[' * 1200 + 'invalid' + ']' * 1200):
            self.invoke(12, code=12, payload='{"results":[{"status":"pass","data":' + value + '}]}')
            self.assertEqual(self.outputs['status'], 'error')
            self.assertEqual(self.report.read_text(), 'old')

    def test_failed_row_cannot_be_green(self):
        self.invoke(1, payload=json.dumps(self.fixture(failed=(0,))))
        self.assertEqual(self.outputs['failed'], '1')

    def test_bad_report_preserves_nonzero_exit(self):
        self.invoke(12, code=12, payload='broken')
        self.assertEqual(self.outputs['status'], 'error')

    def test_output_write_failure_fails_successful_check(self):
        self.invoke(1, env={'GITHUB_OUTPUT': str(self.root)})
        self.assertIn('Cannot append to GITHUB_OUTPUT', self.log)
        self.assertIn('error (exit 1)', self.summary.read_text())

    def test_runner_file_errors_do_not_mask_cli_failure(self):
        self.invoke(9, code=9, env={'GITHUB_OUTPUT': str(self.root), 'GITHUB_STEP_SUMMARY': str(self.root)})
        self.assertIn('Cannot append to GITHUB_OUTPUT', self.log)
        self.assertIn('Cannot append to GITHUB_STEP_SUMMARY', self.log)
        self.assertTrue(self.report.is_file())


if __name__ == '__main__':
    unittest.main()
