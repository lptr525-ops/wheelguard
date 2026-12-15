"""Drive the checkout tools with newly produced, offline CLI reports."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tests.test_wheelguard import CLI, make_wheel


class Interop(unittest.TestCase):
    def test_release_gate_chain(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            def invoke(script, *args, expected=0):
                path = CLI if script == CLI.name else CLI.parent / 'tools' / script
                result = subprocess.run([sys.executable, '-I', str(path), *args],
                                        cwd=root, capture_output=True, text=True, timeout=180)
                self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
                return result.stdout

            good = make_wheel(root, 'wgchain', '1', 'value = 1')
            bad = make_wheel(root, 'wgchain', '2', 'import wgchain.missing')
            for wheel, filename, code in [(good, 'good.json', 0), (bad, 'bad.json', 1)]:
                invoke('wheelguard.py', wheel, '--no-index', '--import', 'wgchain',
                       '--json', filename, expected=code)
                invoke('wg_contracts.py', filename, '--require-plan', '--require-import',
                       'wgchain', expected=code)
            invoke('wg_inspect.py', good, bad)
            invoke('wg_compare.py', 'good.json', 'bad.json', expected=1)
            invoke('wg_compare.py', 'bad.json', 'good.json')
            diagnosis = invoke('wg_diagnostics.py', 'bad.json', '--json')
            self.assertIn('wgchain.missing', diagnosis)
            pins = invoke('wg_constraints.py', 'export', 'good.json', '--case', 'baseline')
            self.assertIn('wgchain==1', pins)
            plan = {'defaults': {'no_index': True}, 'tests': {
                'release': {'wheel': good.name, 'imports': ['wgchain']}}}
            (root / 'plan.json').write_text(json.dumps(plan), encoding='utf-8')
            preview = json.loads(invoke('wg_matrix.py', 'plan.json', '--dry-run'))
            invoke('wg_matrix.py', 'plan.json', '--json', 'matrix.json')
            matrix = json.loads((root / 'matrix.json').read_text(encoding='utf-8'))
            self.assertEqual(preview['planned'], matrix['summary']['passed'])
            self.assertEqual(preview['planned'], 1)
            # A user report isn't a replay manifest. Never run its wheel implicitly.
            replay = json.loads(invoke('wg_replay.py', '--verify-only', '--benchmark',
                                       'good.json', '.', expected=1))
            self.assertFalse(replay['ok'])
