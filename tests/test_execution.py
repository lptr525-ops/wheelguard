"""Offline execution, cleanup and import evidence regressions."""
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import wheelguard as wg
from tests.test_wheelguard import CLI, make_wheel


class ExecutionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.wheel = make_wheel(self.root, 'wgfixture', '1', 'import sys\nsys.stdout = None\n')
        self.args = wg.parse_args([str(self.wheel), '--no-index', '--import', 'wgfixture'])
        self.args.wheel_sha256 = wg.wheel_digest(self.wheel)
        env = {k: v for k, v in os.environ.items() if not k.startswith('PIP_')}
        env.update(PIP_CONFIG_FILE=os.devnull, PIP_NO_INDEX='1')
        self.enter_env = patch.dict(os.environ, env, clear=True)
        self.enter_env.start()
        self.addCleanup(self.enter_env.stop)

    def execute(self):
        return wg.test_case(self.args, sys.executable, 'baseline', '')

    def test_missing_interpreter_then_isolated_silent_import(self):
        missing = str(self.root / 'no-such-python')
        (self.root / 'wgfixture.py').write_text('raise RuntimeError("checkout shadow")\n')
        report = self.root / 'report.json'
        result = subprocess.run(
            [sys.executable, '-I', str(CLI), str(self.wheel), '--no-index', '--require-owned',
             '--python', missing, '--python', sys.executable, '--import', 'wgfixture',
             '--json', str(report)], cwd=self.root, env=dict(os.environ, PYTHONPATH=str(self.root)),
            capture_output=True, text=True, timeout=180)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        bad, good = json.loads(report.read_text(encoding='utf-8'))['results']
        self.assertEqual((bad['status'], bad['stage']), ('fail', 'venv'))
        self.assertIn(missing, bad['details'])
        self.assertEqual((good['status'], good['stage']), ('pass', 'complete'), good)
        self.assertEqual(good['import_checks'][0]['installed_file'], 'wgfixture/__init__.py')

    def test_inventory_failure(self):
        with patch.object(wg, 'INVENTORY', 'raise SystemExit("inventory unavailable")'):
            row = self.execute()
        self.assertEqual((row['status'], row['stage']), ('fail', 'inventory'))
        self.assertIn('inventory unavailable', row['details'])
        self.assertIsNone(row['python_version'])
        self.assertEqual(row['installed'], {})

    def test_pip_check_conflict_retains_inventory(self):
        # Change installed metadata after resolution so real pip check sees a conflict.
        conflict = '''
from importlib.metadata import distribution
path = distribution('wgfixture').locate_file('wgfixture-1.dist-info/METADATA')
path.write_text(path.read_text().rstrip() + '\\nRequires-Dist: wgmissing==2\\n\\n')
'''
        with patch.object(wg, 'INVENTORY', conflict + wg.INVENTORY):
            row = self.execute()
        self.assertEqual((row['status'], row['stage']), ('fail', 'check'), row)
        self.assertIn('wgmissing', row['details'])
        self.assertEqual(row['installed']['wgfixture'], '1')
        self.assertTrue(row['python_version'])
        self.assertNotIn('import_checks', row)

    def cleanup_failure(self, steps):
        cleanup = tempfile.TemporaryDirectory.cleanup

        def fail_after_removal(directory):
            cleanup(directory)
            raise PermissionError('cannot remove workspace')

        with patch.object(tempfile.TemporaryDirectory, 'cleanup', fail_after_removal), \
                patch.object(wg, 'run', side_effect=steps):
            row = self.execute()
        self.assertEqual(row['status'], 'fail')
        self.assertEqual(row['cleanup_error'], 'cannot remove workspace')
        return row

    def test_cleanup_does_not_replace_primary_failure(self):
        row = self.cleanup_failure(['', wg.StepError('cannot install wheel')])
        self.assertEqual((row['stage'], row['details']), ('install', 'cannot install wheel'))

    def test_cleanup_alone_fails(self):
        def successful_step(command, cwd, timeout):
            if wg.INVENTORY in command:
                return '["3.11", {"wgfixture": "1"}]'
            if wg.SMOKE in command:
                Path(command[-2]).write_text(json.dumps({'module': 'wgfixture'}))
            return ''

        row = self.cleanup_failure(successful_step)
        self.assertEqual((row['stage'], row['details']), ('cleanup', 'cannot remove workspace'))
        self.assertEqual(row['import_checks'], [{'module': 'wgfixture'}])

    def verify_owner(self, module, installed):
        info = self.root / 'wgfixture-1.dist-info'
        info.mkdir()
        (info / 'METADATA').write_text('Metadata-Version: 2.1\nName: wgfixture\nVersion: 1\n')
        (info / 'RECORD').write_text(f'{installed},,\n')
        receipt = self.root / 'receipt.json'
        script = 'import sys; sys.path.insert(0, sys.argv.pop(1))\n' + wg.SMOKE
        wg.run([sys.executable, '-I', '-S', '-c', script, str(self.root), module,
                str(receipt), 'wgfixture'], self.root, 30)
        self.assertEqual(json.loads(receipt.read_text())['installed_file'], installed)

    def test_namespace_owned_by_recorded_child(self):
        (self.root / 'wgnamespace').mkdir()
        (self.root / 'wgnamespace' / 'child.py').write_text('')
        self.verify_owner('wgnamespace', 'wgnamespace/child.py')

    def test_extension_owned_by_exact_file(self):
        spec = importlib.util.find_spec('_csv')
        if not spec or not isinstance(spec.loader, importlib.machinery.ExtensionFileLoader):
            self.skipTest('_csv is not a loadable extension on this interpreter')
        extension = Path(spec.origin)
        shutil.copyfile(extension, self.root / extension.name)
        self.verify_owner('_csv', extension.name)


if __name__ == '__main__':
    unittest.main()
