import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import wheelguard as wg
from tests.test_wheelguard import make_wheel


class IdentityTests(unittest.TestCase):
    def test_digest_spans_blocks(self):
        with tempfile.TemporaryDirectory() as root:
            wheel = Path(root) / 'large.whl'
            content = b'abc' * 800_000 + b'last'
            wheel.write_bytes(content)
            self.assertEqual(wg.wheel_digest(wheel), hashlib.sha256(content).hexdigest())

    def test_replacement_between_cases_cannot_pass(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            wheel = make_wheel(directory, 'identity_demo', '1', 'value = 1')
            original = hashlib.sha256(wheel.read_bytes()).hexdigest()
            report = directory / 'report.json'
            run = wg.run
            pip_inputs = []

            def replace_source(command, cwd, timeout):
                if 'install' in command:
                    snapshot = Path(command[-1])
                    pip_inputs.append(snapshot)
                    self.assertNotEqual(snapshot, wheel)
                    self.assertEqual(snapshot.name, wheel.name)
                    # Both versions would import successfully, so a mere import
                    # check would miss the replacement.
                    make_wheel(directory, 'identity_demo', '1', 'value = 2')
                    self.assertEqual(hashlib.sha256(snapshot.read_bytes()).hexdigest(), original)
                return run(command, cwd, timeout)

            argv = ['wheelguard', str(wheel), '--no-index', '--require-owned',
                    '--import', 'identity_demo', '--json', str(report),
                    '--case', 'before=', '--case', 'after=']
            with patch.object(sys, 'argv', argv), patch.object(wg, 'run', replace_source):
                self.assertEqual(wg.main(), 1)
            data = json.loads(report.read_text(encoding='utf-8'))
            self.assertEqual(data['wheel_sha256'], original)
            self.assertEqual(data['wheelguard_version'], wg.__version__)
            self.assertEqual(data['schema_version'], 1)
            self.assertEqual(data['summary']['failures_by_stage'], {'install': 1})
            first, second = data['results']
            self.assertEqual(first['status'], 'pass')
            self.assertIn('wheel changed', second['details'])
            self.assertEqual(len(pip_inputs), 1)
            self.assertFalse(pip_inputs[0].exists())

    def test_initial_read_failure_has_no_success_report(self):
        with tempfile.TemporaryDirectory() as root:
            wheel = make_wheel(Path(root), 'local_demo', '1', '')
            report = Path(root) / 'report.json'
            argv = ['wheelguard', str(wheel), '--import', 'local_demo', '--json', str(report)]
            with patch.object(sys, 'argv', argv), patch.object(wg, 'wheel_digest', side_effect=OSError('read failed')), patch.object(wg, 'test_case') as runner:
                self.assertEqual(wg.main(), 1)
                runner.assert_not_called()
            self.assertFalse(report.exists())

    def test_version_matches_distribution(self):
        metadata = Path(wg.__file__).with_name('pyproject.toml').read_text(encoding='utf-8')
        self.assertIn(f'\nversion = "{wg.__version__}"\n', metadata)
