"""Regression cases for import completion and file ownership."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tests.test_wheelguard import CLI, make_wheel


class ImportEvidence(unittest.TestCase):
    def check(self, source, modules, *, strict=True, requires=None):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            wheel = make_wheel(root, 'wg_consumer', '1', source, requires)
            if requires:
                make_wheel(root, 'wghelper', '1', 'value = 12\n')
            args = [sys.executable, '-I', str(CLI), str(wheel), '--no-index',
                    '--find-links', str(root), '--json', str(root / 'report.json')]
            if strict:
                args.append('--require-owned')
            for module in modules:
                args.extend(['--import', module])
            proc = subprocess.run(args, cwd=root, capture_output=True, text=True, timeout=120)
            self.assertIn(proc.returncode, (0, 1), proc.stderr)
            row, = json.loads((root / 'report.json').read_text(encoding='utf-8'))['results']
            self.assertEqual(row['stage'], 'import' if proc.returncode else 'complete', proc.stdout)
            return row

    def test_early_exit_after_marker(self):
        row = self.check("print('WHEELGUARD_IMPORT_OK')\nraise SystemExit(0)\n",
                         ['json', 'wg_consumer'], strict=False)
        self.assertIn('before import completed', row['details'])
        self.assertEqual(row['import_checks'], [{'module': 'json'}])

    def test_strict_matches_normalized_distribution(self):
        row = self.check("print('noisy import')\n", ['wg_consumer'])
        self.assertEqual(row['status'], 'pass')
        record, = row['import_checks']
        self.assertEqual(record['installed_file'], 'wg_consumer/__init__.py')
        self.assertEqual(record['distribution'], 'wg_consumer')

    def test_strict_rejects_stdlib_and_builtin(self):
        for name in ('json', 'sys'):
            with self.subTest(name=name):
                row = self.check('', [name])
                self.assertIn(f'{name} is not provided by wg_consumer', row['details'])

    def test_strict_rejects_dependency_after_success(self):
        row = self.check('import wghelper', ['wg_consumer', 'wghelper'], requires='wghelper')
        self.assertIn('wghelper is not provided by wg_consumer', row['details'])
        self.assertEqual([entry['module'] for entry in row['import_checks']], ['wg_consumer'])

    def test_dependency_allowed_by_default(self):
        row = self.check('', ['wghelper'], strict=False, requires='wghelper')
        self.assertEqual(row['status'], 'pass')


if __name__ == '__main__':
    unittest.main()
