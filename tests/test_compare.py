"""Offline regression tests for the standalone comparator."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tools import wg_compare as cli


def row(case='base', python='python3', stage='complete', **kwargs):
    early = stage in ('venv', 'install', 'inventory')
    record = dict(case=case, python=python, stage=stage, requirement='',
                  status='pass' if stage == 'complete' else 'fail',
                  installed={} if early else {'demo': '1'},
                  python_version=None if early else '3.11.1', seconds=1, details='')
    record.update(kwargs)
    return record


def report(*rows, **kwargs):
    result = dict(wheel='/tmp/demo-1-py3-none-any.whl', imports=['demo'], results=list(rows))
    result.update(kwargs)
    return result


def diff(old, new, **flags):
    return cli.compare(cli.index_report(old), cli.index_report(new), **flags)


class Comparison(unittest.TestCase):
    def test_unfinished_matrix(self):
        run = dict(interpreters=['python3', 'python3.12'], cases=['base'])
        partial = report(row(), run=run, summary=dict(interrupted=True, remaining=1))
        for old in (report(row()), partial):
            result = diff(old, partial, fail_on_failure=True)
            self.assertFalse(result['passed'])
            self.assertIn('candidate_incomplete', result['blockers'])
            self.assertEqual(result['counts']['missing'], 1)
            self.assertEqual(result['results'][-1]['python'], 'python3.12')
        full = report(row(), row(python='python3.12'), run=run)
        self.assertIn('baseline_incomplete', diff(partial, full)['blockers'])
        self.assertTrue(diff(full, full)['passed'])

    def test_interrupted_before_first_result(self):
        run = dict(interpreters=['python3'], cases=['base', 'extra'])
        empty = report(run=run, summary=dict(interrupted=True, remaining=2))
        result = diff(report(row()), empty)
        self.assertFalse(result['passed'])
        self.assertIn('candidate_incomplete', result['blockers'])
        self.assertEqual(result['counts']['missing'], 2)
        self.assertIn('baseline_incomplete', diff(empty, report(row()))['blockers'])

    def test_planned_pairs_not_just_totals(self):
        run = dict(interpreters=['python3', 'python3.12'], cases=['base', 'extra'])
        doc = report(row(), row('extra', 'python3.12'), run=run)
        self.assertEqual(diff(doc, doc)['counts']['missing'], 2)
        with self.assertRaises(ValueError):
            cli.index_report(report(row('unplanned'), run=run))

    def test_summary_alone_blocks(self):
        for summary in (dict(interrupted=True), dict(remaining=1)):
            self.assertFalse(diff(report(row()), report(row(), summary=summary))['passed'])

    def test_wheel_absent_from_pass(self):
        for installed in ({}, {'pip': '23'}):
            with self.assertRaisesRegex(ValueError, 'demo'):
                cli.index_report(report(row(installed=installed)))

    def test_platform_and_architecture(self):
        run = dict(platform='linux', machine='x86_64')
        old = report(row(), run=run)
        self.assertTrue(diff(old, old)['passed'])
        for change in (dict(platform='darwin'), dict(machine='arm64')):
            new = report(row(), run=run | change)
            result = diff(old, new, fail_on_failure=True, fail_on_drift=True)
            self.assertFalse(result['passed'])
            self.assertIn('platform_changed', result['blockers'])

    def test_matrix_order(self):
        rows = [row('one', '/bin/python'), row('two', '/bin/python'),
                row('one', '/other/python', 'check')]
        a, b = report(*rows), report(*reversed(rows))
        self.assertEqual(diff(a, b), diff(a, a))
        self.assertEqual(diff(a, b)['counts']['still_passing'], 2)

    def test_pass_to_preinventory_failure(self):
        result = diff(report(row()), report(row(stage='install')))
        self.assertFalse(result['passed'])
        self.assertEqual(result['results'][0]['blockers'], ['regression'])
        self.assertIsNone(result['results'][0]['packages'])
        self.assertIsNone(result['results'][0]['python_changed'])

    def test_recovery(self):
        result = diff(report(row(stage='venv')), report(row()), fail_on_drift=True)
        self.assertTrue(result['passed'])
        self.assertEqual(result['counts']['recovery'], 1)

    def test_existing_failure(self):
        old, new = report(row(stage='check')), report(row(stage='import'))
        change = diff(old, new)
        self.assertTrue(change['passed'])
        self.assertEqual(change['counts']['still_failing'], 1)
        self.assertEqual(change['results'][0]['after']['stage'], 'import')
        self.assertFalse(diff(old, new, fail_on_failure=True)['passed'])

    def test_missing_even_if_failing(self):
        result = diff(report(row(), row('lost', stage='venv')), report(row()))
        self.assertFalse(result['passed'])
        self.assertEqual(result['counts']['missing'], 1)
        self.assertIsNone(result['results'][1]['after'])

    def test_added_cases(self):
        old = report(row())
        self.assertTrue(diff(old, report(row(), row('extra')))['passed'])
        result = diff(old, report(row(), row('extra', stage='import')))
        self.assertFalse(result['passed'])
        self.assertEqual(result['counts']['added_fail'], 1)
        self.assertIsNone(result['results'][1]['before'])

    def test_requirement_replacement(self):
        result = diff(report(row()), report(row(requirement='pkg==1')))
        self.assertFalse(result['passed'])
        self.assertEqual(result['results'][0]['blockers'], ['requirement_changed'])

    def test_import_coverage(self):
        old = report(row(), imports=['demo', 'demo.lib', 'demo'])
        new = report(row(), imports=['demo', 'demo.extra'])
        result = diff(old, new)
        self.assertFalse(result['passed'])
        self.assertEqual(result['imports'], {'added': ['demo.extra'], 'removed': ['demo', 'demo.lib']})
        self.assertTrue(diff(report(row()), new)['passed'])

    def test_wheel_identity(self):
        old = report(row(installed={'demo-pkg': '1'}), wheel='/tmp/Demo_Pkg-1-py3-none-any.whl')
        new = report(row(installed={'Demo_Pkg': '2'}), wheel=r'C:\build\demo.pkg-2-py3-none-any.whl')
        self.assertTrue(diff(old, new)['passed'])
        self.assertEqual(diff(old, report(row()))['blockers'], ['project_changed'])

    def test_python_drift(self):
        old, new = report(row()), report(row(python_version='3.11.2'))
        self.assertTrue(diff(old, new)['passed'])
        self.assertTrue(diff(old, new)['results'][0]['python_changed'])
        self.assertFalse(diff(old, new, fail_on_drift=True)['passed'])

    def test_distribution_aliases(self):
        old = report(row(installed={'demo': '1', 'My._Pkg': '1'}))
        new = report(row(installed={'demo': '1', 'my-pkg': '1'}))
        self.assertTrue(diff(old, new, fail_on_drift=True)['passed'])
        self.assertEqual(diff(old, new)['results'][0]['packages'], [])

    def test_distribution_changes(self):
        old = report(row(installed={'demo': '1', 'a': '1', 'b': '2'}))
        new = report(row(installed={'demo': '1', 'c': '9', 'B': '2.0'}))
        self.assertTrue(diff(old, new)['passed'])
        result = diff(old, new, fail_on_drift=True)
        self.assertFalse(result['passed'])
        self.assertEqual(result['results'][0]['packages'], [
            {'name': 'a', 'before': '1', 'after': None},
            {'name': 'b', 'before': '2', 'after': '2.0'},
            {'name': 'c', 'before': None, 'after': '9'}])

    def test_volatile_fields(self):
        a, b = report(row()), report(row(seconds=9.2, details='log', extra=1))
        self.assertEqual(diff(a, b), diff(a, a))

    def test_duplicate_rows(self):
        with self.assertRaisesRegex(ValueError, 'duplicate python/case'):
            cli.index_report(report(row(), row(stage='venv')))

    def test_duplicate_distributions(self):
        with self.assertRaisesRegex(ValueError, 'ambiguous distribution'):
            cli.index_report(report(row(installed={'a-b': '1', 'A_B': '2'})))

    def test_invalid_stage_and_inventory(self):
        for bad in [row(stage='typo'), row(stage='install', python_version='3.12'),
                    row(stage='check', python_version=None), row(installed={'pkg ': '1'})]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                cli.index_report(report(bad))

    def test_wheel_fields(self):
        for name in ['demo.whl', 'demo--py3-none-any.whl', 'demo-lib-1.2-py3-none-any.whl']:
            with self.subTest(name=name), self.assertRaises(ValueError):
                cli.index_report(report(row(), wheel=name))
        built = report(row(), wheel='demo-2-1abc-py2.py3-none-any.whl')
        self.assertTrue(diff(report(row()), built)['passed'])

    def test_invalid_report(self):
        for bad in [None, {}, report(), report(row(), imports=[]), report(row(case=' ')),
                    report(row(python=None)), report(row(status='skip')), report(row(status='fail')),
                    report(row(requirement=[])), report(row(installed={'pkg': 1})),
                    report(row(python_version=None, installed={})), report('oops')]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                cli.index_report(bad)


class Command(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.old = Path(folder.name) / 'old.json'
        self.new = Path(folder.name) / 'new.json'
        self.old.write_text(json.dumps(report(row())), encoding='utf-8')

    def run_cli(self, expected, *options):
        proc = subprocess.run([sys.executable, '-I', cli.__file__, self.old, self.new, *options],
                              text=True, capture_output=True, timeout=10)
        self.assertEqual(proc.returncode, expected, proc.stdout + proc.stderr)
        return proc

    def test_json_gate(self):
        self.new.write_text(json.dumps(report(row(stage='import'))), encoding='utf-8')
        proc = self.run_cli(1, '--json')
        self.assertFalse(proc.stderr)
        result = json.loads(proc.stdout)
        self.assertFalse(result['passed'])
        self.assertEqual(result['counts']['regression'], 1)

    def test_human_gate(self):
        self.new.write_text(json.dumps(report(row(installed={'demo': '2'}))), encoding='utf-8')
        proc = self.run_cli(0)
        self.assertIn('"demo": "1" -> "2"', proc.stdout)
        self.assertIn('PASS: 1 still_passing', proc.stdout)
        self.assertIn('BLOCK: version_drift', self.run_cli(1, '--fail-on-drift').stdout)

    def test_invalid_input(self):
        for raw in [None, b'\xff', b'{', b'{"a": 1, "a": 2}', b'[NaN]', b'[]']:
            with self.subTest(raw=raw):
                if raw is not None:
                    self.new.write_bytes(raw)
                proc = self.run_cli(2, '--json')
                self.assertFalse(proc.stdout)
                self.assertIn('new.json', proc.stderr)
                self.assertNotIn('Traceback', proc.stderr)

    def test_real_wheelguard_failure(self):
        # A missing executable stops WheelGuard before it creates a venv or runs pip.
        wheel = self.new.with_name('demo-2-py3-none-any.whl')
        wheel.touch()
        producer = Path(cli.__file__).resolve().parents[1] / 'wheelguard.py'
        proc = subprocess.run([sys.executable, '-I', producer, wheel, '--import', 'demo',
                               '--python', self.new.with_name('absent'), '--json', self.new,
                               '--no-index'], capture_output=True, timeout=10)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.old.write_bytes(self.new.read_bytes())
        self.assertIn('still_failing', self.run_cli(0).stdout)
        self.assertIn('BLOCK: still_failing', self.run_cli(1, '--fail-on-failure').stdout)


if __name__ == '__main__':
    unittest.main()
