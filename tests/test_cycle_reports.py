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

import wheelguard


class ReportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        wheel = root / 'demo.whl'
        wheel.touch()
        self.json = root / 'out.json'
        self.xml = root / 'out.xml'
        self.argv = ['wheelguard', str(wheel), '--import', 'demo', '--quiet',
                     '--json', str(self.json), '--junit-xml', str(self.xml),
                     '--case', 'old=dep==1', '--case', 'next=dep==2']

    def test_closed_progress_pipe_preserves_reports_and_exit_status(self):
        script = """
import wheelguard
wheelguard.test_case = lambda *args: dict(status='pass', seconds=0.1)
raise SystemExit(wheelguard.main())
"""
        reader, writer = os.pipe()
        os.close(reader)
        with os.fdopen(writer, 'wb') as output:
            result = subprocess.run([sys.executable, '-c', script, *self.argv[1:]],
                                    cwd=Path(__file__).resolve().parents[1], stdout=output, stderr=subprocess.PIPE)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(self.json.read_bytes())['summary']['passed'], 2)
        self.assertEqual(len(ET.parse(self.xml).findall('testcase')), 2)

    def test_interrupted_plan(self):
        with patch.object(sys, 'argv', self.argv), patch.object(sys, 'stdout', io.StringIO()), \
                patch.object(sys, 'stderr', io.StringIO()), \
                patch.object(wheelguard, 'test_case', side_effect=KeyboardInterrupt):
            self.assertEqual(wheelguard.main(), 130)
        report = json.loads(self.json.read_bytes())
        self.assertEqual(report['results'], [])
        self.assertEqual(report['run']['cases'], ['old', 'next'])
        self.assertEqual(report['run']['case_requirements'], {'old': 'dep==1', 'next': 'dep==2'})
        suite = ET.parse(self.xml)
        self.assertEqual(len(suite.findall('testcase/skipped')), 2)
        props = {p.get('name'): p.get('value') for p in suite.findall('properties/property')}
        self.assertEqual(props['requirement.old'], 'dep==1')
        self.assertEqual(props['requirement.next'], 'dep==2')
