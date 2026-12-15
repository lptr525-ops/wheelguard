"""Run full structural checks with uv run --no-project --with jsonschema python -m unittest tests.test_schema."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tools import wg_contracts
from scripts.generate_fixtures import WHEEL, build_wheel

try:
    from jsonschema import Draft202012Validator
except ModuleNotFoundError as exc:
    if exc.name != 'jsonschema':
        raise
    Draft202012Validator = None


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'fixtures' / 'report-v1'
SCHEMA = json.loads((ROOT / 'schemas' / 'report-v1.json').read_text(encoding='utf-8'))
EXAMPLES = json.loads((FIXTURES / 'manifest.json').read_text(encoding='utf-8'))['examples']


def example(name):
    return wg_contracts.load_report(FIXTURES / name)


class ContractTests(unittest.TestCase):
    def test_frozen_outcomes(self):
        expected = {
            'pass.json': (0, ['complete']),
            'mixed.json': (1, ['complete', 'install']),
            'missing-interpreter.json': (1, ['venv']),
            'import-failure.json': (1, ['import']),
            'interrupted.json': (130, ['complete']),
        }
        self.assertEqual(set(EXAMPLES), set(expected))
        for name, (code, stages) in expected.items():
            with self.subTest(name=name):
                report = example(name)
                self.assertEqual(EXAMPLES[name]['exit'], code)
                self.assertEqual([row['stage'] for row in report['results']], stages)
                self.assertNotIn('wheel_sha256', report)
                self.assertNotIn('wheelguard_version', report)
                if code == 130:
                    self.assertEqual(report['summary']['remaining'], 1)
                    with self.assertRaisesRegex(ValueError, 'interrupted'):
                        wg_contracts.validate(report, require_plan=True)
                else:
                    issues = wg_contracts.validate(report, require_plan=True)
                    self.assertEqual(len(issues), code)
                    if issues:
                        self.assertIn(stages[-1], issues[0])

    def test_additive_fields_preserve_gate_result(self):
        report = example('pass.json')
        report.update(wheel_sha256='ab' * 32, wheelguard_version='0.2.0', future=True)
        report['results'][0]['future'] = {'extra': 1}
        self.assertEqual(wg_contracts.validate(report, require_plan=True), [])
        report['schema_version'] = 2
        with self.assertRaisesRegex(ValueError, 'schema_version'):
            wg_contracts.validate(report, require_plan=True)

    def test_duplicate_cannot_cover_missing_identity(self):
        report = example('mixed.json')
        report['results'][1].update(case='base', requirement='')
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            wg_contracts.validate(report, require_plan=True)


@unittest.skipUnless(Draft202012Validator, 'optional development dependency: jsonschema')
class SchemaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Draft202012Validator.check_schema(SCHEMA)
        cls.validator = Draft202012Validator(SCHEMA)

    def test_frozen_and_additive_reports(self):
        for name in EXAMPLES:
            with self.subTest(name=name):
                report = example(name)
                self.validator.validate(report)
                report['wheel_sha256'] = 'ab' * 32
                self.validator.validate(report)
                report['wheelguard_version'] = '0.2.0'
                for obj in [report, report['run'], report['summary'], *report['results']]:
                    obj['future'] = {'extra': 1}
                self.validator.validate(report)

    def test_current_producer(self):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            build_wheel(work)
            result = subprocess.run([
                sys.executable, '-I', str(ROOT / 'wheelguard.py'), WHEEL,
                '--no-index', '--python', './missing', '--import', 'wg_fixture', '--json', '-',
            ], cwd=work, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 1, result.stderr)
            report = json.loads(result.stdout)
            self.validator.validate(report)
            self.assertEqual(len(wg_contracts.validate(report, require_plan=True)), 1)

    def test_zero_completed_and_arithmetic(self):
        report = example('interrupted.json')
        report['results'].clear()
        report['summary'].update(completed=0, passed=0, remaining=2)
        self.validator.validate(report)
        report = example('pass.json')
        report['summary']['passed'] = 2
        self.validator.validate(report)
        with self.assertRaisesRegex(ValueError, 'passed'):
            wg_contracts.validate(report, require_plan=True)

    def test_malformed_fields(self):
        for path, bad in [
            (('schema_version',), 2), (('schema_version',), True),
            (('wheel_sha256',), 'z' * 64), (('wheel_sha256',), 'a' * 63),
            (('wheelguard_version',), ''), (('imports',), []),
            (('run', 'interpreters'), ['same', 'same']), (('run', 'timeout'), 0),
            (('run', 'case_requirements'), {'base': None}),
            (('summary', 'interrupted'), 0), (('summary', 'failed'), -1),
            (('summary', 'failures_by_stage'), {'complete': 1}),
            (('results', 0, 'stage'), 'unknown'), (('results', 0, 'status'), 'fail'),
            (('results', 0, 'installed'), {}), (('results', 0, 'python_version'), None),
            (('results', 0, 'import_checks'), [{'module': 'wg_fixture', 'distribution': 'x'}]),
        ]:
            with self.subTest(path=path, bad=bad):
                report = example('pass.json')
                obj = report
                for key in path[:-1]:
                    obj = obj[key]
                obj[path[-1]] = bad
                self.assertFalse(self.validator.is_valid(report))

    def test_missing_fields(self):
        report = example('pass.json')
        for obj in [report, report['run'], report['summary'], report['results'][0]]:
            for key in list(obj):
                with self.subTest(key=key):
                    value = obj.pop(key)
                    self.assertFalse(self.validator.is_valid(report))
                    obj[key] = value
