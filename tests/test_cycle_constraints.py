import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class ConstraintsOutputTests(unittest.TestCase):
    def test_buffered_export_to_closed_pipe(self):
        cli = Path(__file__).resolve().parents[1] / 'tools' / 'wg_constraints.py'
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / 'report.json'
            row = {'case': 'demo', 'python': '3.10', 'installed': {'demo': '1'}}
            report.write_text(json.dumps({'results': [row]}), encoding='utf-8')
            reader, writer = os.pipe()
            os.close(reader)
            with os.fdopen(writer, 'wb') as output:
                result = subprocess.run(
                    [sys.executable, '-I', cli, 'export', report, '--case', 'demo'],
                    stdout=output, stderr=subprocess.PIPE, text=True, timeout=10)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn('error:', result.stderr)
        self.assertNotIn('Exception ignored', result.stderr)
        self.assertNotIn('Traceback', result.stderr)


if __name__ == '__main__':
    unittest.main()
