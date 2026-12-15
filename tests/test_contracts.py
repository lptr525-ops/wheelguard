"""Offline report integrity and command-line tests."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tests.test_wheelguard import CLI, make_wheel
from tools.wg_contracts import validate


GATE = Path(__file__).resolve().parents[1] / 'tools' / 'wg_contracts.py'


def report(legacy=False):
    rows = [dict(python=python, python_version=version, case=label, requirement=spec,
                 installed={'sample': '1.0', 'Foo_Bar': '2.0+local'}, status='pass',
                 stage='complete', details='Imported sample, sample.api', seconds=1.25)
            for python, version in [('pyA', '3.10.3'), ('pyB', '3.12.1')]
            for label, spec in [('base', ''), ('old', 'foo-bar==2')]]
    doc = dict(wheel='/tmp/sample-1.0-py3-none-any.whl', imports=['sample', 'sample.api'], results=rows)
    if not legacy:
        doc.update(schema_version=1,
                   run=dict(started_at='2026-01-01T00:00:00+00:00', platform='linux', machine='',
                            host_python='3.13.1', interpreters=['pyA', 'pyB'], cases=['base', 'old'],
                            timeout=120, no_index=True, find_links=[]),
                   summary=dict(planned=4, completed=4, passed=4, failed=0, remaining=0,
                                failures_by_stage={}, seconds=5.1, interrupted=False))
    return doc


def gate(data, *options):
    return subprocess.run([sys.executable, '-I', str(GATE), '-', *options], input=data,
                          capture_output=True, timeout=15)


class Contracts(unittest.TestCase):
    def test_real_offline_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            wheel = make_wheel(Path(tmp), 'contractdemo', '1', 'value = 1')
            output = Path(tmp) / 'report.json'
            subprocess.run([sys.executable, str(CLI), str(wheel), '--no-index', '--import',
                            'contractdemo', '--json', str(output)], check=True, capture_output=True,
                           timeout=180)
            result = subprocess.run([sys.executable, '-I', str(GATE), str(output), '--require-import',
                                     'contractdemo', '--require-case', 'baseline', '--require-python',
                                     f'{sys.version_info.major}.{sys.version_info.minor}'],
                                    capture_output=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_wheel_inventory(self):
        for packages in ({'pip': '25.1'}, {'sample': '0.2'}):
            doc = report()
            doc['results'][-1]['installed'] = packages
            result = gate(json.dumps(doc).encode(), '--require-plan', '--require-case', 'old',
                          '--require-import', 'sample', '--require-python', '3.12')
            with self.subTest(packages=packages):
                self.assertEqual(result.returncode, 2, result.stderr)
        doc = report(legacy=True)
        doc['wheel'] = r'C:\dist-dir\foo_bar-2.0+local-1-py3-none-any.whl'
        for row in doc['results']:
            row['installed'] = {'FOO.bar': '2.0.0+LOCAL'}
        self.assertEqual(validate(doc), [])

    def test_wheel_post_release(self):
        doc = report()
        for row in doc['results']:
            row['installed']['sample'] = '1-1'
        doc['wheel'] = 'sample-1.1-py3-none-any.whl'
        with self.assertRaisesRegex(ValueError, 'installed'):
            validate(doc)
        doc['wheel'] = 'sample-1.post1-py3-none-any.whl'
        self.assertEqual(validate(doc), [])

    def test_cli_plan_limits(self):
        doc = report()
        doc['run']['timeout'] = 2147483
        self.assertEqual(validate(doc), [])
        doc['run']['timeout'] += 1
        with self.assertRaisesRegex(ValueError, 'timeout'):
            validate(doc)

    def test_nameless_requirement(self):
        doc = report()
        for op in ('==', '<', '>', '!=', '~=', ';', '@'):
            for row in doc['results']:
                if row['case'] == 'old':
                    row['requirement'] = op + '2'
            with self.subTest(op=op), self.assertRaisesRegex(ValueError, 'requirement'):
                validate(doc)

    def test_find_links_preserves_path_spaces(self):
        doc = report()
        doc['run']['find_links'] = ['/tmp/wheels ']
        self.assertEqual(validate(doc), [])
        for path in ('', ' ', 'a\0b', None):
            doc['run']['find_links'] = [path]
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, 'find_links'):
                validate(doc)

    def test_legacy_matrix(self):
        doc = report(legacy=True)
        self.assertEqual(validate(doc), [])
        with self.assertRaisesRegex(ValueError, 'declared plan'):
            validate(doc, require_plan=True)
        doc['results'].pop()
        with self.assertRaisesRegex(ValueError, 'incomplete matrix'):
            validate(doc)

    def test_plan_membership_and_missing_axis(self):
        doc = report()
        doc['results'].reverse()
        self.assertEqual(validate(doc, require_plan=True), [])
        doc['run']['cases'][0] = 'replacement'
        with self.assertRaisesRegex(ValueError, 'unplanned'):
            validate(doc)
        doc = report()
        del doc['results'][2:]
        doc['summary'].update(completed=2, passed=2, remaining=2)
        with self.assertRaisesRegex(ValueError, 'incomplete matrix'):
            validate(doc)

    def test_duplicate_identities(self):
        for key in ('cases', 'interpreters', 'imports', 'results'):
            doc = report()
            axis = (doc if key in doc else doc['run'])[key]
            axis[1] = axis[0]
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'duplicate'):
                validate(doc)

    def test_schema_downgrade(self):
        for field in ('schema_version', 'summary', 'run', 'results', 'wheel', 'imports'):
            doc = report()
            del doc[field]
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate(doc)
        for value in (True, 1.0, 2, None):
            with self.assertRaises(ValueError):
                validate(dict(report(), schema_version=value))
        with self.assertRaises(ValueError):
            validate(dict(report(True), results=[]))

    def test_plan_timestamp(self):
        doc = report()
        for suffix in ('Z', '.123456+05:30', '-08:00'):
            doc['run']['started_at'] = '2026-01-01T00:00:00' + suffix
            self.assertEqual(validate(doc), [])
        for stamp in ('2026-01-01T00:00:00', '2026-01-01T00:00:00+01:00Z',
                      '2026-01-01T00:00:00+00:60', '2026-02-30T00:00:00Z'):
            doc['run']['started_at'] = stamp
            with self.subTest(stamp=stamp), self.assertRaisesRegex(ValueError, 'started_at'):
                validate(doc)

    def test_recount_summary(self):
        for field, value in dict(planned=5, completed=3, passed=3, failed=False, remaining=1,
                                 failures_by_stage={'install': 0}, seconds=-1, interrupted=True).items():
            doc = report()
            doc['summary'][field] = value
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'summary'):
                validate(doc)

    def test_failed_stages_and_histogram(self):
        for stage in ('venv', 'install', 'inventory', 'check', 'import', 'cleanup'):
            doc = report()
            row = doc['results'][0]
            row.update(status='fail', stage=stage, details='failure')
            if stage in ('venv', 'install', 'inventory'):
                row.update(python_version=None, installed={})
            doc['summary'].update(passed=3, failed=1, failures_by_stage={stage: 1})
            self.assertIn('failed at ' + stage, validate(doc)[0])
            doc['summary']['failures_by_stage'] = {stage: True}
            with self.assertRaisesRegex(ValueError, 'failures_by_stage'):
                validate(doc)

    def test_row_contract(self):
        for mutation in [dict(status='fail'), dict(status='skip'), dict(stage='install'),
                         dict(stage='unknown', status='fail'), dict(details='Imported sample'),
                         dict(seconds=True), dict(seconds=-1), dict(case=''), dict(python=[]),
                         dict(requirement='other'), dict(python_version='3.10.4'),
                         dict(python_version='3.10'), dict(status='fail', stage='venv')]:
            doc = report()
            doc['results'][0].update(mutation)
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                validate(doc)

    def test_inventory(self):
        for packages in (None, [], {}, {'pkg': 1}, {'a/b': '1'}, {'sample': ''},
                         {'Foo_Bar': '2', 'foo.bar': '1'}):
            doc = report()
            doc['results'][0]['installed'] = packages
            with self.subTest(packages=packages), self.assertRaises(ValueError):
                validate(doc)

    def test_receipts(self):
        doc = report()
        for row in doc['results']:
            row['import_checks'] = [dict(module=name) for name in doc['imports']]
        self.assertEqual(validate(doc), [])
        doc['results'][0]['import_checks'].pop()
        with self.assertRaisesRegex(ValueError, 'import_checks'):
            validate(doc)
        doc['results'][0].update(status='fail', stage='import', details='failed')
        doc['summary'].update(failed=1, passed=3, failures_by_stage={'import': 1})
        self.assertIn('failed at import', validate(doc)[0])
        doc['results'][0]['import_checks'][0]['module'] = 'sample.api'
        with self.assertRaisesRegex(ValueError, 'import_checks'):
            validate(doc)

    def test_required_coverage(self):
        doc = report()
        self.assertEqual(validate(doc, imports=['sample.api'], cases=['old', 'base'],
                                  pythons=['3.10', '3.12.1']), [])
        issues = validate(doc, imports=['sample.other'], cases=['absent'],
                          pythons=['3.1', '3.13.1', '3.12.2'])
        self.assertEqual(len(issues), 5)
        with self.assertRaises(ValueError):
            validate(doc, pythons=['3.*'])

    def test_strict_json(self):
        for literal in (b'NaN', b'Infinity', b'-Infinity', b'1e999'):
            data = b'{"extra":' + literal + b',' + json.dumps(report()).encode()[1:]
            result = gate(data)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn(b'non-finite JSON number', result.stderr)
        for data in (b'{', b'[]', bytes([255]), b'{"results":[],"results":[]}',
                     b'{"nested":{"a":1,"a":2}}'):
            result = gate(data)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertNotIn(b'Traceback', result.stderr)
            if data.startswith(b'{"'):
                self.assertIn(b'duplicate JSON key', result.stderr)

    def test_cli_gate(self):
        data = json.dumps(report()).encode()
        result = gate(data, '--require-plan', '--require-python', '3.10', '--require-python', '3.12')
        self.assertEqual(result.returncode, 0, result.stderr)
        result = gate(data, '--require-case', 'absent', '--require-import', 'extra')
        self.assertEqual(result.returncode, 1)
        self.assertIn(b'absent', result.stderr)
        self.assertIn(b'extra', result.stderr)
        doc = report(True)
        doc['results'][0].update(status='fail', stage='import', details='not printed')
        result = gate(json.dumps(doc).encode())
        self.assertEqual(result.returncode, 1)
        self.assertNotIn(b'not printed', result.stderr)


if __name__ == '__main__':
    unittest.main()
