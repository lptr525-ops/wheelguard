import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import wheelguard as wg
from tests.test_wheelguard import CLI, make_wheel


class PrivacyTests(unittest.TestCase):
    def test_shareable_output(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / 'private-project'
            root.mkdir()
            wheel = make_wheel(root, 'private_module', '1', '')
            for destination, args, expected in [
                ('-', [], 0),
                ('summary.json', ['--python', 'private-missing-python'], 1),
            ]:
                with self.subTest(destination=destination):
                    proc = subprocess.run(
                        [sys.executable, '-I', str(CLI), str(wheel), '--import', 'private_module',
                         '--case', 'private-case=', '--json', destination, '--redact', '--no-index', *args],
                        cwd=root, capture_output=True, text=True, timeout=150)
                    self.assertEqual(proc.returncode, expected, proc.stderr)
                    data = proc.stdout if destination == '-' else (root / destination).read_text()
                    self.assertNotIn('private-', (proc.stdout + proc.stderr + data).replace('/private/', '/'))
                    self.assertNotIn('private_module', proc.stdout + proc.stderr + data)
                    self.assertEqual(json.loads(data), dict(format='wheelguard-public-summary-v1',
                        interrupted=False, planned=1, completed=1, passed=1-expected,
                        failed=expected, remaining=0))

    def test_unknown_fields_never_included(self):
        report = dict(summary=dict(planned=1, completed=0, passed=0, failed=0, remaining=1,
                      interrupted=True, note='person@example.invalid'), results=['private'])
        result = wg.public_summary(report)
        self.assertTrue(result['interrupted'])
        self.assertNotIn('person', json.dumps(result))
        self.assertNotIn('results', result)
        report['summary']['passed'] = 'private'
        with self.assertRaises(ValueError):
            wg.public_summary(report)

    def test_reject_unsafe_combinations(self):
        for options in [[], ['--json', '-', '--junit-xml', 'report.xml']]:
            proc = subprocess.run([sys.executable, '-I', str(CLI), 'missing.whl',
                                   '--import', 'demo', '--redact', *options],
                                  capture_output=True, text=True, timeout=10)
            self.assertEqual(proc.returncode, 2)
            self.assertIn('--redact requires', proc.stderr)
