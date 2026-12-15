"""Offline tests for report output and exit codes; no virtual environments needed."""

from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

import wheelguard as wg


class Reports(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.wheel = self.root / 'sample-1-py3-none-any.whl'
        self.wheel.write_bytes(b'original')
        self.js = self.root / 'run.json'
        self.xml = self.root / 'run.xml'
        self.argv = [wg.__file__, str(self.wheel), '--import', 'sample', '--no-index']

    def invoke(self, *options, outcomes=('pass',), expected=0):
        steps = iter(outcomes)

        def simulate(args, python, label, requirement):
            stage = next(steps)
            if stage == 'interrupt':
                raise KeyboardInterrupt
            passed = stage == 'pass'
            return dict(case=label, requirement=requirement, python=python, python_version='3.10',
                        installed={'sample': '1'}, status='pass' if passed else 'fail',
                        stage='complete' if passed else stage, seconds=0.25,
                        details='Imported sample' if passed else 'error & <bad>\n\x1b[31m\x00é')

        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, 'argv', self.argv + list(map(str, options))), \
                patch.object(wg, 'test_case', side_effect=simulate) as runner, \
                redirect_stdout(out), redirect_stderr(err):
            code = wg.main()
        self.out, self.err = out.getvalue(), err.getvalue()
        self.assertEqual(code, expected, self.out + self.err)
        if code == 2:
            runner.assert_not_called()

    def report(self):
        return json.loads(self.js.read_text(encoding='utf-8'))

    def test_schema(self):
        """Version JSON while retaining wheel, imports and legacy result fields."""
        self.invoke('--json', self.js)
        data = self.report()
        self.assertEqual(data['schema_version'], 1)
        self.assertEqual(data['wheel'], str(self.wheel))
        self.assertEqual(data['imports'], ['sample'])
        self.assertLessEqual(set('case requirement python python_version installed status stage seconds details'.split()),
                             data['results'][0].keys())

    def test_metadata(self):
        """Record UTC start time, host runtime and platform separately from target Python."""
        self.invoke('--json', self.js)
        run = self.report()['run']
        self.assertEqual(datetime.fromisoformat(run['started_at']).utcoffset(), timedelta(0))
        self.assertEqual(run['platform'], sys.platform)
        self.assertTrue(run['host_python'].startswith(f'{sys.version_info.major}.{sys.version_info.minor}.'))

    def test_settings(self):
        """Capture matrix order and resolver settings without dumping the environment."""
        self.invoke('--json', self.js, '--timeout', '5', '--find-links', self.root,
                    '--python', 'py', '--case', 'new=', '--case', 'old=', outcomes=['pass'] * 2)
        run = self.report()['run']
        self.assertEqual(run['interpreters'], ['py'])
        self.assertEqual(run['cases'], ['new', 'old'])
        self.assertEqual(run['find_links'], [str(self.root)])
        self.assertEqual(run['timeout'], 5)
        self.assertTrue(run['no_index'])
        self.assertNotIn('environ', run)

    def test_summary(self):
        """Count mixed matrix outcomes and measure wall time independently of case durations."""
        with patch.object(wg.time, 'monotonic', side_effect=[10, 13.125]):
            self.invoke('--json', self.js, '--python', 'a', '--python', 'b', '--case', 'a=', '--case', 'b=',
                        outcomes=['pass', 'check', 'import', 'check'], expected=1)
        summary = self.report()['summary']
        self.assertEqual([summary[k] for k in ('planned', 'completed', 'passed', 'failed', 'seconds')],
                         [4, 4, 1, 3, 3.125])

    def test_stages(self):
        """Group failures by stage in both JSON and the terminal summary."""
        self.invoke('--json', self.js, '--case', 'x=', '--case', 'y=', '--case', 'z=',
                    outcomes=['import', 'check', 'import'], expected=1)
        self.assertEqual(self.report()['summary']['failures_by_stage'], {'check': 1, 'import': 2})
        self.assertIn('Failures by stage: check=1, import=2', self.out)

    def test_stdout(self):
        """Support piping JSON on stdout with human messages isolated on stderr."""
        p = subprocess.run([sys.executable, *self.argv, '--python', str(self.root / 'missing'), '--json', '-'],
                           capture_output=True, cwd=self.root, timeout=20)
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertEqual(json.loads(p.stdout)['results'][0]['stage'], 'venv')
        self.assertIn(b'1 failed', p.stderr)
        self.assertFalse((self.root / '-').exists())

    def test_dash_is_not_a_file(self):
        previous = Path.cwd()
        self.addCleanup(os.chdir, previous)
        os.chdir(self.root)
        Path('-').mkdir()
        self.invoke('--json', '-')
        self.assertEqual(json.loads(self.out)['summary']['passed'], 1)
        Path('-').rmdir()
        self.invoke('--json', './-')
        self.assertEqual(json.loads(Path('-').read_text())['summary']['passed'], 1)

    def test_missing_parent_alias(self):
        alias = self.root / 'new' / '..' / self.wheel.name
        self.invoke('--json', alias, expected=2)
        self.assertEqual(self.wheel.read_bytes(), b'original')

    def test_destination_is_parent(self):
        self.invoke('--json', self.js, '--junit-xml', self.js / 'suite.xml', expected=2)
        self.assertFalse(self.js.exists())

    def test_case_insensitive_alias(self):
        if not self.wheel.with_name(self.wheel.name.upper()).exists():
            self.skipTest('case-sensitive filesystem')
        self.invoke('--json', self.js, '--junit-xml', self.root / 'RUN.JSON', expected=1)
        self.assertEqual(self.report()['summary']['passed'], 1)

    def test_xml_label_collision(self):
        with self.assertRaises(SystemExit) as failure:
            self.invoke('--junit-xml', self.xml, '--case', 'a\x01b=', '--case', 'a\x02b=')
        self.assertEqual(failure.exception.code, 2)
        self.assertFalse(self.xml.exists())

    def test_quiet(self):
        """Suppress successful case logs and inventories in quiet mode but retain failure context."""
        self.invoke('--quiet', '--case', 'good=', '--case', 'bad=', outcomes=['pass', 'check'], expected=1)
        self.assertNotIn('good', self.out)
        self.assertNotIn('sample==1', self.out)
        self.assertIn('bad', self.out)
        self.assertIn('1 passed, 1 failed', self.out)

    def test_progress(self):
        """Number progress across interpreter boundaries rather than resetting per interpreter."""
        self.invoke('--python', 'a', '--python', 'b', outcomes=['pass', 'pass'])
        self.assertIn('[1/2] [a / baseline]', self.out)
        self.assertIn('[2/2] [b / baseline]', self.out)

    def test_controls(self):
        """Escape terminal controls and indent continuation lines without changing JSON diagnostics."""
        self.invoke('--json', self.js, outcomes=['import'], expected=1)
        self.assertNotIn('\x1b', self.out)
        self.assertIn('\n    \\x1b', self.out)
        self.assertIn('\x1b', self.report()['results'][0]['details'])

    def test_ascii(self):
        """Render Unicode diagnostics on strict ASCII output streams without aborting."""
        output = io.BytesIO()
        with io.TextIOWrapper(output, encoding='ascii') as stream:
            wg.terminal('é', stream)
            self.assertEqual(output.getvalue().strip(), b'\\xe9')

    def test_junit(self):
        """Emit timed JUnit cases with stage-specific failures and suite totals."""
        self.invoke('--junit-xml', self.xml, '--case', 'good=', '--case', 'bad=',
                    outcomes=['pass', 'install'], expected=1)
        suite = ET.parse(self.xml).getroot()
        self.assertEqual((suite.get('tests'), suite.get('failures')), ('2', '1'))
        good, bad = suite.findall('testcase')
        self.assertIsNone(good.find('failure'))
        self.assertEqual(bad.get('time'), '0.25')
        self.assertEqual(bad.find('failure').get('type'), 'install')

    def test_xml_text(self):
        """Preserve markup and Unicode while replacing XML-illegal diagnostic characters."""
        self.invoke('--junit-xml', self.xml, '--case', 'a&b=', outcomes=['import'], expected=1)
        case = ET.parse(self.xml).find('testcase')
        self.assertEqual(case.get('name'), 'a&b')
        self.assertEqual(case.find('failure').text, 'error & <bad>\n�[31m�é')

    def test_repeat(self):
        """Deduplicate identical interpreter requests before JUnit serialization."""
        self.invoke('--junit-xml', self.xml, '--python', 'py', '--python', 'py', outcomes=['pass'] * 2)
        cases = ET.parse(self.xml).findall('testcase')
        self.assertEqual(len(cases), 1)

    def test_partial(self):
        """Return 130 on interruption and save completed rows plus unfinished counts."""
        self.invoke('--json', self.js, '--case', 'one=', '--case', 'two=',
                    outcomes=['pass', 'interrupt'], expected=130)
        data = self.report()
        self.assertTrue(data['summary']['interrupted'])
        self.assertEqual(data['summary']['remaining'], 1)
        self.assertEqual([r['case'] for r in data['results']], ['one'])
        self.assertIn('Interrupted', self.err)

    def test_skipped(self):
        """Mark unfinished JUnit cases skipped even when interrupted before the first result."""
        self.invoke('--junit-xml', self.xml, '--case', 'one=', '--case', 'two=',
                    outcomes=['interrupt'], expected=130)
        suite = ET.parse(self.xml).getroot()
        self.assertEqual(suite.get('skipped'), '2')
        self.assertEqual(len(suite.findall('testcase/skipped')), 2)

    def test_nested(self):
        """Create missing parent directories for report artifacts."""
        self.js = self.root / 'build' / 'reports' / 'summary.json'
        self.invoke('--json', self.js)
        self.assertEqual(self.report()['summary']['passed'], 1)

    def test_atomic(self):
        """Publish a closed sibling file atomically and preserve the prior report on rename failure."""
        self.js.write_bytes(b'previous')
        with patch.object(wg.os, 'replace', side_effect=OSError('busy')) as replace:
            self.invoke('--json', self.js, expected=1)
        temp, dest = replace.call_args.args
        self.assertEqual(temp.parent.resolve(), dest.parent.resolve())
        self.assertFalse(temp.exists())
        self.assertEqual(self.js.read_bytes(), b'previous')
        self.assertIn('busy', self.err)

    def test_sync_error(self):
        """Detect storage flush failures before publishing and clean incomplete files."""
        with patch.object(wg.os, 'fsync', side_effect=OSError('disk full')):
            self.invoke('--junit-xml', self.xml, expected=1)
        self.assertEqual(list(self.root.iterdir()), [self.wheel])
        self.assertIn('disk full', self.err)

    def test_independent(self):
        """Attempt both report formats independently and exit 1 if either write fails."""
        self.invoke('--json', self.wheel / 'bad', '--junit-xml', self.xml, expected=1)
        self.assertEqual(ET.parse(self.xml).getroot().get('tests'), '1')
        self.assertIn('Cannot write JSON', self.err)
        self.invoke('--json', self.js, '--junit-xml', self.wheel / 'bad', expected=1)
        self.assertEqual(self.report()['summary']['passed'], 1)
        self.assertIn('Cannot write JUnit XML', self.err)

    def test_collision(self):
        """Reject colliding report paths before executing any case."""
        self.invoke('--json', self.js, '--junit-xml', self.js, expected=2)
        self.assertFalse(self.js.exists())
        self.js.touch()
        os.link(self.js, self.xml)
        self.invoke('--json', self.js, '--junit-xml', self.xml, expected=2)

    def test_wheel(self):
        """Protect the input wheel and its hard links from JUnit output."""
        os.link(self.wheel, self.xml)
        with self.assertRaises(SystemExit) as rejected:
            self.invoke('--junit-xml', self.xml, expected=2)
        self.assertEqual(rejected.exception.code, 2)
        self.assertEqual(self.wheel.read_bytes(), b'original')

    def test_symlink(self):
        """Reject dangling output symlinks instead of replacing links or writing their targets."""
        try:
            self.js.symlink_to(self.xml)
        except OSError as exc:
            self.skipTest(str(exc))
        self.invoke('--json', self.js, expected=2)
        self.assertTrue(self.js.is_symlink())
        self.assertFalse(self.xml.exists())


if __name__ == '__main__':
    unittest.main()
