"""Offline CLI integration tests using real pip and temporary pure-Python wheels."""

import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile


CLI = Path(__file__).resolve().parents[1] / 'wheelguard.py'


def make_wheel(directory, name, version, source, requires=None):
    stem = f'{name}-{version}'
    wheel = directory / f'{stem}-py3-none-any.whl'
    info = f'{stem}.dist-info'
    metadata = f'Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n'
    if requires:
        metadata += f'Requires-Dist: {requires}\n'
    files = {
        f'{name}/__init__.py': source,
        f'{info}/METADATA': metadata + '\n',
        f'{info}/WHEEL': ('Wheel-Version: 1.0\nGenerator: wheelguard-tests\n'
                          'Root-Is-Purelib: true\nTag: py3-none-any\n\n'),
    }
    with zipfile.ZipFile(wheel, 'w') as archive:
        records = []
        for path, text in files.items():
            data = text.encode('utf-8')
            archive.writestr(path, data)
            digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b'=')
            records.append(f'{path},sha256={digest.decode("ascii")},{len(data)}\n')
        records.append(f'{info}/RECORD,,\n')
        archive.writestr(f'{info}/RECORD', ''.join(records))
    return wheel


class WheelGuardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.report = self.root / 'report.json'
        self.wheel = make_wheel(self.root, 'wgconsumer', '1',
                                'from wgdependency import new_api\n', 'wgdependency>=1')

    def invoke(self, expected_exit, *args):
        env = {k: v for k, v in os.environ.items() if not k.startswith('PIP_')}
        env.update(PIP_CONFIG_FILE=os.devnull, PIP_NO_INDEX='1',
                   PIP_DISABLE_PIP_VERSION_CHECK='1')
        process = subprocess.run(
            [sys.executable, str(CLI), str(self.wheel), '--no-index',
             '--find-links', str(self.root), '--json', str(self.report), *args],
            cwd=self.root, env=env, capture_output=True, text=True, timeout=180,
        )
        self.assertEqual(process.returncode, expected_exit, process.stdout + process.stderr)

    def results(self):
        rows = json.loads(self.report.read_text(encoding='utf-8'))['results']
        for row in rows:
            self.assertTrue(row['python'])
            self.assertIn('stage', row)
        return rows

    def test_import_failure_does_not_stop_next_case(self):
        # Both versions satisfy the wheel metadata, but only v2 exports new_api.
        make_wheel(self.root, 'wgdependency', '1', 'old_api = 1\n')
        make_wheel(self.root, 'wgdependency', '2', 'new_api = 2\n')
        self.invoke(1, '--python', sys.executable, '--import', 'wgdependency',
                    '--import', 'wgconsumer', '--case', 'old=wgdependency==1',
                    '--case', 'new=wgdependency==2')
        rows = self.results()
        self.assertCountEqual([row['case'] for row in rows], ['old', 'new'])
        cases = {row['case']: row for row in rows}
        self.assertEqual(cases['old']['status'], 'fail')
        self.assertEqual(cases['old']['stage'], 'import')
        self.assertEqual(cases['new']['status'], 'pass')

    def test_named_baseline_passes(self):
        make_wheel(self.root, 'wgdependency', '2', 'new_api = 2\n')
        self.invoke(0, '--import', 'wgconsumer', '--case', 'unpinned=')
        row, = self.results()
        self.assertEqual(row['case'], 'unpinned')
        self.assertEqual(row['status'], 'pass')

    def test_missing_dependency_fails_at_install(self):
        self.invoke(1, '--import', 'wgconsumer')
        row, = self.results()
        self.assertEqual(row['case'], 'baseline')
        self.assertEqual(row['status'], 'fail')
        self.assertEqual(row['stage'], 'install')

    def test_invalid_arguments(self):
        for args in [(), ('--import', 'wgconsumer', '--case', 'missing_separator')]:
            with self.subTest(args=args):
                self.invoke(2, *args)


if __name__ == '__main__':
    unittest.main()
