"""Offline publication checks, including a real pipe with no reader."""

import json
import os
import subprocess
import sys
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from tests import test_reports
import wheelguard as wg


class Publication(unittest.TestCase):
    setUp = test_reports.Reports.setUp
    invoke = test_reports.Reports.invoke
    report = test_reports.Reports.report

    def test_four_case_interruption(self):
        self.invoke('--python', 'a', '--python', 'b', '--case', 'base=', '--case', 'dev=',
                    '--json', self.js, '--junit-xml', self.xml,
                    outcomes=['pass', 'install', 'interrupt'], expected=130)
        data = self.report()
        summary = data['summary']
        self.assertTrue(summary['interrupted'])
        self.assertEqual([summary[k] for k in ('planned', 'completed', 'passed', 'failed', 'remaining')],
                         [4, 2, 1, 1, 2])
        self.assertEqual(summary['failures_by_stage'], {'install': 1})
        self.assertEqual([row['case'] for row in data['results']], ['base', 'dev'])
        suite = ET.parse(self.xml).getroot()
        self.assertEqual([suite.get(k) for k in ('tests', 'failures', 'skipped')], ['4', '1', '2'])
        self.assertEqual([case.find('skipped') is not None for case in suite.findall('testcase')],
                         [False, False, True, True])

    def test_interrupt_during_publication(self):
        for obj, name in [(wg, 'make_report'), (json, 'dumps'), (wg, 'junit_report'), (os, 'replace')]:
            with self.subTest(name=name):
                original = getattr(obj, name)
                with patch.object(obj, name, side_effect=[KeyboardInterrupt, unittest.mock.DEFAULT,
                                                         unittest.mock.DEFAULT], wraps=original):
                    self.invoke('--json', self.js, '--junit-xml', self.xml, expected=130)
                summary = self.report()['summary']
                self.assertTrue(summary['interrupted'])
                self.assertEqual((summary['completed'], summary['remaining']), (1, 0))
                self.assertEqual(ET.parse(self.xml).getroot().get('skipped'), '0')
                self.assertEqual(set(self.root.iterdir()), {self.wheel, self.js, self.xml})

    def test_interrupt_before_stdout(self):
        with patch.object(wg, 'junit_report', wraps=wg.junit_report,
                          side_effect=[KeyboardInterrupt, unittest.mock.DEFAULT]):
            self.invoke('--json', '-', '--junit-xml', self.xml, expected=130)
        self.assertTrue(json.loads(self.out)['summary']['interrupted'])
        self.assertEqual(ET.parse(self.xml).getroot().get('tests'), '1')

    def test_archive_alias_appears_after_sync(self):
        archive = self.root / 'local-1.tar.gz'
        archive.write_bytes(b'archive')
        sync = os.fsync

        def link_after_sync(fd):
            sync(fd)
            if not self.js.exists():
                os.link(archive, self.js)

        with patch.object(os, 'fsync', side_effect=link_after_sync):
            self.invoke('--case', 'local=' + str(archive), '--json', self.js,
                        '--junit-xml', self.xml, expected=1)
        self.assertTrue(self.js.samefile(archive))
        self.assertEqual(archive.read_bytes(), b'archive')
        self.assertIn('local case inputs', self.err)
        self.assertEqual(ET.parse(self.xml).getroot().get('tests'), '1')

    def test_broken_stdout(self):
        reader, writer = os.pipe()
        os.close(reader)
        # A passing case ensures only the pipe failure can cause exit 1.
        script = '''
import sys
sys.path.insert(0, sys.argv.pop(1))
import wheelguard as wg
wg.test_case = lambda *args: dict(status='pass', seconds=0.1)
sys.exit(wg.main())
'''
        with os.fdopen(writer, 'wb') as output:
            proc = subprocess.run([sys.executable, '-IB', '-c', script, os.path.dirname(wg.__file__),
                                   *self.argv[1:], '--quiet', '--json', '-', '--junit-xml', str(self.xml)],
                                  stdout=output, stderr=subprocess.PIPE, cwd=self.root, timeout=20)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn(b'Cannot write JSON', proc.stderr)
        self.assertNotIn(b'Traceback', proc.stderr)
        self.assertNotIn(b'Exception ignored', proc.stderr)
        self.assertEqual(ET.parse(self.xml).getroot().get('tests'), '1')
