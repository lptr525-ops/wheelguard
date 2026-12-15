"""Offline tests: python -I test_replay.py -v"""

from contextlib import redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import platform
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import wg_replay as replay


class Replay(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.house = self.root / 'wheel house'
        self.house.mkdir()
        self.manifest = self.root / 'benchmark.json'
        self.hashes = {}
        self.seed = self.wheel('pip', '99', {'pip/__main__.py':
            "import sys\nassert sys.argv[-1] == 'check'\n", 'pip/__init__.py': ''}, seed=True)
        self.seeds = {('pip', '99'): self.seed}
        self.first = self.wheel('numpy', '1', {'numpy.py': 'version=1'})
        self.second = self.wheel('numpy', '2', {'numpy.py': 'version=2'})
        self.target = self.wheel('demo_pkg', '1', {'demo.py':
            "import numpy\nif numpy.version == 2: raise ValueError('changed')"})
        self.rows = [dict(case=case, python_version=platform.python_version(),
                          installed={'numpy': version, 'Demo-Pkg': '1', 'pip': '99'},
                          requirement='numpy==' + version, status=status, stage=stage, details=detail)
                     for case, version, status, stage, detail in [
                         ('control', '1', 'pass', 'complete', 'Imported demo'),
                         ('candidate', '2', 'fail', 'import', 'ValueError: changed')]]
        self.run_data = dict(wheel=self.target.name, imports=['demo'], results=self.rows)
        self.data = dict(platform=replay.host(), runs=[self.run_data], sha256=self.hashes)

    def wheel(self, name, version, files, seed=False):
        path = (self.root if seed else self.house) / f'{name}-{version}-py3-none-any.whl'
        with zipfile.ZipFile(path, 'w') as z:
            z.writestr(f'{name}-{version}.dist-info/METADATA',
                       f'Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n')
            for member, content in files.items():
                z.writestr(member, content)
        if not seed:
            self.hashes[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
        return path

    def invoke(self, *args, ok=True):
        self.manifest.write_text(json.dumps(self.data), encoding='utf-8')
        output = io.StringIO()
        with redirect_stdout(output), patch.object(replay, 'bundled', return_value=self.seeds):
            rc = replay.main(['--benchmark', str(self.manifest), str(self.house), *map(str, args)])
        report = json.loads(output.getvalue())
        self.assertEqual(rc, int(not ok), report)
        self.assertEqual(report['ok'], ok)
        return report

    def reject(self, message, *args):
        with patch.object(replay, 'execute', side_effect=AssertionError('premature execution')):
            report = self.invoke('--run', *args, ok=False)
        self.assertIn(message, report['error'])
        self.assertEqual(report['results'], [])

    def test_verify_only(self):
        """Verify by default without extracting or running wheel code."""
        with patch.object(replay, 'probe', side_effect=AssertionError), \
                patch.object(zipfile.ZipFile, 'extractall', side_effect=AssertionError):
            report = self.invoke()
            self.assertEqual(report, self.invoke('--verify-only'))
        self.assertEqual(report['verified_cases'], 2)
        self.assertEqual(report['sha256'], self.hashes)
        self.assertEqual(report['results'], [])

    def test_split_directories(self):
        """Assemble one exact fixture set across separate local wheel directories."""
        self.second.rename(self.root / self.second.name)
        self.seed.rename(self.root / 'seed.zip')
        self.assertEqual(self.invoke(self.root)['verified_cases'], 2)

    def test_hash(self):
        """Stop before any case runs when a recorded file changes."""
        self.second.write_bytes(self.second.read_bytes() + b'changed')
        self.reject('SHA-256 mismatch')

    def test_missing(self):
        """Name a missing wheel rather than falling back to an index."""
        self.first.unlink()
        self.reject('missing wheel: ' + self.first.name)

    def test_extra(self):
        """Refuse extra unrecorded wheels in the input set."""
        (self.house / 'extra.whl').touch()
        self.reject('unrecorded wheel')

    def test_duplicate(self):
        """Reject duplicate wheel filenames across directories."""
        self.reject('duplicate wheel', self.house)

    def test_metadata(self):
        """Check that hashed wheel metadata agrees with the filename."""
        self.second.write_bytes(self.first.read_bytes())
        self.hashes[self.second.name] = self.hashes[self.first.name]
        self.reject('filename and METADATA disagree')

    def test_archive_paths(self):
        """Reject wheel entries outside the extraction root during verification."""
        self.wheel('demo_pkg', '1', {'../other': ''})
        self.reject('invalid member')

    def test_platform(self):
        """Require the recorded OS release and architecture."""
        self.data['platform'] += ' different'
        self.reject('expected platform')

    def test_interpreter(self):
        """Check every row's Python version before running the first control."""
        self.rows[1]['python_version'] = '3.11.999'
        self.reject('expected Python')

    def test_seed_version(self):
        """Require the recorded pip version from the interpreter bundle."""
        self.seeds.clear()
        self.reject('pip==99')

    def test_dependency_version(self):
        """Resolve exact transitive dependency versions from wheel metadata."""
        for row in self.rows:
            row['installed']['tzdata'] = '7'
        self.reject('tzdata==7')

    def test_pin(self):
        """Require the NumPy pin to agree with the recorded inventory."""
        self.rows[1]['requirement'] = 'numpy>=2'
        self.reject('invalid NumPy pin')

    def test_pair(self):
        """Reject a comparison where another dependency changes with NumPy."""
        self.rows[1]['installed']['extra'] = '1'
        self.reject('only NumPy')

    def test_wrong_expectation(self):
        """Disallow manifests treating an install failure as an ABI reproduction."""
        self.rows[1]['stage'] = 'install'
        self.reject('invalid candidate outcome')

    def test_replay(self):
        """Select only each case's wheels and match both success and expected failure."""
        results = self.invoke('--run')['results']
        self.assertEqual([r['installed']['numpy'] for r in results], ['1', '2'])
        self.assertEqual([r['stage'] for r in results], ['complete', 'import'])
        self.assertTrue(all(r['matched'] for r in results))

    def test_check_failure(self):
        """Keep dependency check failure distinct from the expected import failure."""
        self.wheel('pip', '99', {'pip/__init__.py': '', 'pip/__main__.py':
            'import numpy, sys\nsys.exit(numpy.version == 2)'}, seed=True)
        results = self.invoke('--run', ok=False)['results']
        self.assertTrue(results[0]['matched'])
        self.assertEqual(results[1]['stage'], 'check')
        self.assertFalse(results[1]['matched'])

    def test_inventory(self):
        """Stop at inventory if runtime distributions differ from the lock."""
        with patch.object(replay, 'probe', return_value='[]'):
            results = self.invoke('--run', ok=False)['results']
        self.assertEqual([r['stage'] for r in results], ['inventory'] * 2)

    def test_diagnostic(self):
        """Reject a different exception even at the correct failure stage."""
        self.rows[1]['details'] = 'ValueError: unrelated'
        candidate = self.invoke('--run', ok=False)['results'][1]
        self.assertEqual(candidate['details'], 'ValueError: changed')
        self.assertFalse(candidate['matched'])

    def test_unexpected_pass(self):
        """Report a now-passing candidate as a mismatch."""
        self.wheel('demo_pkg', '1', {'demo.py': ''})
        candidate = self.invoke('--run', ok=False)['results'][1]
        self.assertEqual(candidate['status'], 'pass')
        self.assertFalse(candidate['matched'])

    def test_early_exit(self):
        """Distinguish early process exit from a completed import."""
        self.wheel('demo_pkg', '1', {'demo.py': 'raise SystemExit(0)'})
        results = self.invoke('--run', ok=False)['results']
        self.assertEqual([r['status'] for r in results], ['error'] * 2)

    def test_incompatible_wheel_tags(self):
        cp = f'cp{sys.version_info.major}{sys.version_info.minor}'
        foreign = 'linux_x86_64' if sys.platform == 'win32' else 'win32'
        for tags in ('cp399-none-any', f'{cp}-cp39-any', f'py3-none-{foreign}'):
            with self.subTest(tags=tags):
                self.second = self.second.rename(self.second.with_name(f'numpy-2-{tags}.whl'))
                self.hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                               for p in self.house.glob('*.whl')}
                self.data['sha256'] = self.hashes
                self.reject('incompatible wheel')

    def test_recorded_macos_tags(self):
        with patch.object(sys, 'platform', 'darwin'), patch.object(platform, 'machine', return_value='arm64'), \
                patch.object(platform, 'mac_ver', return_value=('26.5.1', (), 'arm64')), \
                patch.object(sys, 'version_info', (3, 11)), patch.object(sys, 'abiflags', '', create=True):
            for tags in ('cp311-cp311-macosx_14_0_arm64', 'cp37-abi3-macosx_11_0_arm64',
                         'py2.py3-none-any', 'py3-none-macosx_11_0_universal2'):
                self.assertTrue(replay.compatible(Path(f'demo-1-{tags}.whl')), tags)
            for tags in ('cp312-abi3-macosx_11_0_arm64', 'py3-none-macosx_27_0_arm64',
                         'cp311-cp311-macosx_14_0_x86_64'):
                self.assertFalse(replay.compatible(Path(f'demo-1-{tags}.whl')), tags)

    def test_windows_free_threaded_tags(self):
        with patch.object(sys, 'platform', 'win32'), patch.object(sys, 'version_info', (3, 13)), \
                patch.object(sys, 'abiflags', '', create=True), \
                patch.object(replay.sysconfig, 'get_config_var', return_value=1), \
                patch.object(replay.sysconfig, 'get_platform', return_value='win-amd64'):
            self.assertTrue(replay.compatible(Path('demo-1-cp313-cp313t-win_amd64.whl')))
            self.assertFalse(replay.compatible(Path('demo-1-cp313-cp313-win_amd64.whl')))
            self.assertFalse(replay.compatible(Path('demo-1-cp311-abi3-win_amd64.whl')))

    def test_manylinux_tags(self):
        with patch.object(sys, 'platform', 'linux'), \
                patch.object(replay.sysconfig, 'get_platform', return_value='linux-x86_64'), \
                patch.object(platform, 'libc_ver', return_value=('glibc', '2.28')):
            for tag in ('manylinux2014_x86_64', 'manylinux_2_28_x86_64'):
                self.assertTrue(replay.compatible(Path(f'demo-1-py3-none-{tag}.whl')))
            for tag in ('manylinux_2_29_x86_64', 'manylinux_2_28_aarch64'):
                self.assertFalse(replay.compatible(Path(f'demo-1-py3-none-{tag}.whl')))

    def test_inventory_order_does_not_change_provider(self):
        self.wheel('numpy', '1', {'numpy.py': 'version=1', 'shared.py': 'provider="numpy"'})
        self.wheel('numpy', '2', {'numpy.py': 'version=2', 'shared.py': 'provider="numpy"'})
        self.wheel('demo_pkg', '1', {'shared.py': 'provider="demo"', 'demo.py':
            "import shared, numpy\nassert shared.provider == 'demo'\n"
            "if numpy.version == 2: raise ValueError('changed')"})
        self.rows[1]['installed'] = dict(reversed(self.rows[1]['installed'].items()))
        self.invoke('--run')

    def test_shutdown_exit_contradicts_import(self):
        self.wheel('demo_pkg', '1', {'demo.py':
            "import atexit, os, numpy\natexit.register(os._exit, int(numpy.version == 1))\n"
            "if numpy.version == 2: raise ValueError('changed')"})
        for result in self.invoke('--run', ok=False)['results']:
            self.assertEqual((result['stage'], result['status']), ('import', 'error'))
            self.assertEqual(result['details'], 'inconsistent import result')

    def test_shutdown_output(self):
        self.wheel('demo_pkg', '1', {'demo.py':
            "import atexit, numpy\natexit.register(print, 'shutdown')\n"
            "if numpy.version == 2: raise ValueError('changed')"})
        self.invoke('--run')

    def test_import_output(self):
        self.wheel('demo_pkg', '1', {'demo.py':
            "import numpy\nprint('loading', end='')\nif numpy.version == 2: raise ValueError('changed')"})
        self.invoke('--run')

    def test_exit_with_output(self):
        self.wheel('demo_pkg', '1', {'demo.py': 'print("null"); raise SystemExit(0)'})
        results = self.invoke('--run', ok=False)['results']
        self.assertEqual([r['status'] for r in results], ['error'] * 2)

    def test_timeout(self):
        """Bound each child process and keep reporting later cases after timeout."""
        results = self.invoke('--run', '--timeout', '0.000001', ok=False)['results']
        self.assertEqual(len(results), 2)
        self.assertTrue(all('timed out' in r['details'] for r in results))

    def test_fresh_processes(self):
        """Run each module in a fresh interpreter without ambient site packages."""
        self.wheel('demo_pkg', '1', {'demo.py': 'import builtins; builtins.used = True',
            'second.py': 'import sys, builtins, numpy\nassert sys.flags.isolated and sys.flags.no_site\n'
                         'assert not hasattr(builtins, "used")\nif numpy.version == 2: raise ValueError("changed")'})
        self.run_data['imports'].append('second')
        self.rows[0]['details'] = 'Imported demo, second'
        self.assertEqual(self.invoke('--run')['results'][1]['module'], 'second')


if __name__ == '__main__':
    unittest.main()
