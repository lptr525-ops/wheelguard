"""Offline tests for the standalone report reader."""

import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest


CLI = Path(__file__).resolve().parents[1] / 'tools' / 'wg_diagnostics.py'
api = runpy.run_path(str(CLI))
classify = api['classify']
summarize = api['summarize']
MULTI = 'ImportError: numpy.core.multiarray failed to import'


def row(stage='import', details=MULTI, **updates):
    result = dict(case='candidate', stage=stage, status='fail', details=details)
    result.update(updates)
    return result


def report(*rows):
    return dict(wheel='sample.whl', results=list(rows))


class DiagnosticsTests(unittest.TestCase):
    def invoke(self, data, *args):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'input.json'
            path.write_bytes(data)
            process = subprocess.run([sys.executable, '-I', str(CLI), str(path), *args],
                                     cwd=directory, text=True, capture_output=True, timeout=10)
            self.assertEqual(path.read_bytes(), data)
            return process

    def test_historical_benchmark(self):
        data = (CLI.parents[1] / 'benchmark.json').read_bytes()
        process = self.invoke(data, '--json')
        self.assertEqual(process.returncode, 0, process.stderr)
        summary = json.loads(process.stdout)
        self.assertEqual((summary['passed'], summary['failed']), (2, 2))
        self.assertEqual([g['category'] for g in summary['groups']],
                         ['numpy-multiarray', 'numpy-size-mismatch'])
        for group, index in zip(summary['groups'], (1, 0)):
            case, = group['cases']
            original = json.loads(data)['runs'][index]
            self.assertEqual(case['evidence'], original['results'][1]['details'])
            self.assertEqual(case['wheel'], original['wheel'])
            self.assertEqual(case['python_version'], '3.11.15')
            self.assertEqual(group['stage'], 'import')
            self.assertTrue(group['action'])

    def test_stage_and_final_exception(self):
        for stage in ('install', 'venv', 'inventory', 'check', 'cleanup'):
            self.assertEqual(classify(stage, MULTI)[0], 'unclassified')
        for message in ('warning: ' + MULTI, MULTI + ' yesterday', MULTI + '\nRuntimeError: other',
                        'ValueError: numpy.dtype size changed', 'ImportError: numpy missing'):
            self.assertEqual(classify('import', message)[0], 'unclassified')
        self.assertEqual(classify('import', 'cv2: exit 1\r\nTraceback...\r\n' + MULTI)[0],
                         'numpy-multiarray')

    def test_import_signals(self):
        for line, expected in [
            ("ImportError: cannot import name 'new_api' from 'wgdependency' (/tmp/x)", 'name-not-importable'),
            ("ModuleNotFoundError: No module named 'missing'", 'module-not-found'),
            ('AttributeError: _ARRAY_API not found', 'numpy-array-api'),
            ('ImportError: DLL load failed while importing ext: file not found', 'native-loader'),
            ('ImportError: dlopen(ext.so, 2): Library not loaded: libx', 'native-loader'),
            ('OSError: ext.so: undefined symbol: PyFoo', 'native-loader'),
        ]:
            with self.subTest(line=line):
                self.assertEqual(classify('import', 'pkg.sub: exit 1\n' + line)[:2], (expected, line))

    def test_setup_and_pip(self):
        for stage, line, expected in [
            ('venv', 'interpreter not found or not executable: python42', 'interpreter-unavailable'),
            ('install', 'ERROR: No matching distribution found for wgdependency>=1', 'no-matching-distribution'),
            ('install', 'ERROR: x.whl is not a supported wheel on this platform.', 'unsupported-wheel'),
            ('install', 'ERROR: ResolutionImpossible: for help visit docs', 'resolver-conflict'),
            ('install', "ERROR: Package 'a' requires a different Python: 3.10 not in '>=3.11'", 'python-requirement'),
            ('check', 'a 1 requires b, which is not installed.', 'missing-requirement'),
            ('check', 'a 1 has requirement b>=2, but you have b 1.', 'version-conflict'),
        ]:
            with self.subTest(line=line):
                self.assertEqual(classify(stage, 'exit 1\n' + line + '\nnotice')[:2], (expected, line))
                self.assertEqual(classify('import', line)[0], 'unclassified')

    def test_pip_modern_resolver_and_requirement_signatures(self):
        cases = [
            ('install', 'ERROR: Cannot install wheelguard and helper because these package versions have conflicting dependencies.', 'resolver-conflict'),
            ('install', 'ERROR: Could not find a version that satisfies the requirement helper>=2 (from versions: none)', 'no-matching-distribution'),
            ('install', "ERROR: Package 'wheelguard' requires a different Python: 3.10.9 not in '>=3.11'", 'python-requirement'),
            ('check', 'wheelguard 1.0 requires helper>=2, which is not installed.', 'missing-requirement'),
            ('check', 'wheelguard 1.0 has requirement helper>=2, but you have helper 1.0.', 'version-conflict'),
        ]
        for stage, line, expected in cases:
            with self.subTest(stage=stage, line=line):
                self.assertEqual(classify(stage, line)[:2], (expected, line))

    def test_process_precedence(self):
        for stage, first, category in [
            ('import', 'pkg.sub: timed out after 0.5s', 'timeout'),
            ('install', 'timed out after 1e-05s', 'timeout'),
            ('import', 'pkg: process exited before import completed', 'early-exit'),
            ('import', 'pkg: exit -11', 'negative-exit'),
        ]:
            self.assertEqual(classify(stage, first + '\n' + MULTI)[:2], (category, first))
        self.assertEqual(classify('install', 'exit 1\ntimed out after 5s')[0], 'unclassified')

    def test_runner_early_exit_literal_separator(self):
        for output in ('', MULTI):
            first = r'PIL: process exited before import completed\n' + output
            self.assertEqual(classify('import', first + '\n' + MULTI, ['PIL'])[:2],
                             ('early-exit', first))
        self.assertEqual(classify('import', 'pkg: process exited before import completed late')[0],
                         'unclassified')

    def test_legacy_mixed_case_import(self):
        self.assertEqual(classify('import', 'PIL.Image: exit -11')[0], 'negative-exit')
        self.assertEqual(classify('import', 'pkg.TimeoutError: exit -11')[0], 'unclassified')

    def test_posix_termination_precedes_partial_output(self):
        signal = 'terminated by SIGSEGV (signal 11)'
        for stage in ('venv', 'install', 'inventory', 'check', 'import'):
            first = 'pkg: ' + signal if stage == 'import' else signal
            with self.subTest(stage=stage):
                self.assertEqual(classify(stage, first + '\n' + MULTI)[:2], ('negative-exit', first))
        unknown = 'terminated by unknown signal (signal 42)'
        self.assertEqual(classify('inventory', unknown)[:2], ('negative-exit', unknown))
        self.assertEqual(classify('cleanup', signal)[0], 'unclassified')

    def test_exception_only_imports(self):
        for detail in ('TimeoutError: timed out after 5s', 'RuntimeError: exit -11'):
            with self.subTest(detail=detail):
                self.assertEqual(classify('import', detail)[:2], ('unclassified', detail))

    def test_prefix_is_scoped_to_requested_imports_per_run(self):
        detail = 'other: timed out after 5s'
        runs = [dict(report(row(details=detail)), imports=[name]) for name in ('pkg', 'other')]
        groups = summarize(dict(runs=runs))['groups']
        self.assertEqual([(g['category'], [c['run'] for c in g['cases']]) for g in groups],
                         [('timeout', [1]), ('unclassified', [0])])

    def test_final_dlopen_exception(self):
        header = 'ImportError: dlopen(/tmp/ext.so, 0x0002): Library not loaded: libfoo.dylib'
        error = header + '\n  Referenced from: /tmp/ext.so\n  Reason: tried: /tmp/libfoo.dylib'
        self.assertEqual(classify('import', 'pkg: exit 1\n' + error)[:2], ('native-loader', header))
        final = 'RuntimeError: another failure'
        self.assertEqual(classify('import', error + '\n' + final)[:2], ('unclassified', final))
        self.assertEqual(classify('import', error + '\n' + MULTI)[0], 'numpy-multiarray')

    def test_grouping_and_provenance(self):
        summary = summarize(report(row('check', ''), row(python='python3.10'),
                                   row('inventory', ''), row(python='python3.11')))
        imports, check, inventory = summary['groups']
        self.assertEqual(summary['failed'], 4)
        self.assertEqual([(c['result'], c['python']) for c in imports['cases']],
                         [(1, 'python3.10'), (3, 'python3.11')])
        self.assertEqual((check['stage'], inventory['stage']), ('check', 'inventory'))
        self.assertNotEqual(check['action'], inventory['action'])
        self.assertIsNone(check['cases'][0]['evidence'])

    def test_text_output(self):
        process = self.invoke(json.dumps(report(row(case='a\x1b[31m'), row())).encode())
        self.assertEqual(process.returncode, 0)
        for text in ('0 passed, 2 failed', 'import / numpy-multiarray (2)', 'Next:', '[0:1]', MULTI):
            self.assertIn(text, process.stdout)
        self.assertNotIn('\x1b', process.stdout)

    def test_pass_only(self):
        self.assertEqual(summarize(report(row('complete', status='pass'))),
                         dict(failed=0, passed=1, groups=[]))

    def test_non_json_numbers(self):
        for value in (float('nan'), float('inf'), float('-inf')):
            process = self.invoke(json.dumps(report(row(seconds=value))).encode(), '--json')
            self.assertEqual(process.returncode, 2)
            self.assertFalse(process.stdout)
            self.assertIn('invalid JSON constant', process.stderr)

    def test_invalid_input(self):
        for data in (b'{', b'\xff', b'{"runs": []}', json.dumps(report(row(), row('complete'))).encode()):
            process = self.invoke(data)
            self.assertEqual(process.returncode, 2)
            self.assertFalse(process.stdout)
            self.assertNotIn('Traceback', process.stderr)
        self.assertIn('results[1]', process.stderr)
        for document in (None, report(), report(None), report(row(details=[])), report(row('unknown')),
                         report(row(status='pass')), dict(report(row()), runs=[])):
            with self.assertRaises(ValueError):
                summarize(document)


if __name__ == '__main__':
    unittest.main()
