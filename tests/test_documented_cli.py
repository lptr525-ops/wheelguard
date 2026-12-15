"""Keep the README interface and offline quickstart executable."""

import hashlib
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import unittest

from tests.test_wheelguard import CLI, make_wheel


README = CLI.with_name('README.md').read_text(encoding='utf-8')


class DocumentedCLI(unittest.TestCase):
    def test_option_inventory(self):
        help_text = subprocess.check_output(
            [sys.executable, '-I', str(CLI), '--help'], text=True)
        # Only option declarations, not usage wrapping or examples in help text.
        inventory = [re.split(r'  +', line.strip())[0]
                     for line in help_text.splitlines() if line.startswith('  -')]
        section = README.split('## CLI reference\n')[1].split('\n## ')[0]
        documented = [line.split('|')[1].strip().replace('`', '')
                      for line in section.splitlines() if line.startswith('| `-')]
        self.assertIn('--import NAME', inventory)
        self.assertCountEqual(documented, inventory)
        version = subprocess.check_output(
            [sys.executable, '-I', str(CLI), '--version'], text=True).strip()
        self.assertEqual(version, 'wheelguard 0.4.0')
        self.assertIn(f'`{version}`', section)

    def test_quickstart(self):
        command = README.split('## Try it\n')[1].split('```sh\n')[1].split('```')[0]
        argv = shlex.split(command.replace('\\\n', ''))
        self.assertEqual(argv[:2], ['python', CLI.name])
        self.assertIn('--no-index', argv)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'dist').mkdir()
            wheel = make_wheel(root / 'dist', 'example', '1.0', 'value = 42\n')
            run = subprocess.run([sys.executable, '-I', str(CLI), *argv[2:]],
                                 cwd=root, text=True, capture_output=True, timeout=180)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            report = json.loads((root / 'report.json').read_text(encoding='utf-8'))
            self.assertEqual(report['wheel_sha256'], hashlib.sha256(wheel.read_bytes()).hexdigest())
            self.assertEqual(report['wheelguard_version'], '0.4.0')
            row, = report['results']
            self.assertEqual((row['case'], row['status']), ('baseline', 'pass'))
            self.assertEqual(row['import_checks'][0]['distribution'], 'example')


if __name__ == '__main__':
    unittest.main()
