#!/usr/bin/env python3
"""Verify a WheelGuard benchmark offline. Use --run only with trusted wheels."""

import argparse
from email.parser import BytesParser
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import platform
import re
import subprocess
import sys
import sysconfig
import tempfile
import zipfile


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f'duplicate key: {key}')
        result[key] = value
    return result


def canonical(name):
    require(isinstance(name, str) and re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._-]*', name),
            f'invalid distribution: {name!r}')
    return re.sub('[-_.]+', '-', name.lower())


def inventory(pairs):
    return unique((canonical(name), version) for name, version in pairs)


def host():
    release = platform.mac_ver()[0] if sys.platform == 'darwin' else platform.release()
    return f'{platform.system()} {release} {platform.machine()}'


def inspect_wheel(path, *, seed=False):
    with zipfile.ZipFile(path) as wheel:
        names = wheel.namelist()
        require(len(names) == len(set(names)), f'{path.name}: duplicate archive member')
        for name in names:
            parts = PurePosixPath(name).parts
            require(parts and not name.startswith('/') and '..' not in parts
                    and '\\' not in name and ':' not in name,
                    f'{path.name}: invalid member {name!r}')
            require(not parts[0].endswith('.data') and (seed or not name.endswith('.pth')),
                    f'{path.name}: unsupported layout {name!r}')
        metadata = [n for n in names if re.fullmatch(r'[^/]+\.dist-info/METADATA', n)]
        require(len(metadata) == 1, f'{path.name}: expected one METADATA')
        headers = BytesParser().parsebytes(wheel.read(metadata[0]), headersonly=True)
        for field in ('Name', 'Version'):
            require(len(headers.get_all(field, [])) == 1, f'{path.name}: invalid {field}')
        key = canonical(headers['Name']), headers['Version']
        fields = path.name[:-4].split('-')
        require(len(fields) in (5, 6) and key == (canonical(fields[0]), fields[1]),
                f'{path.name}: filename and METADATA disagree')
        return key


def collect(hashes, directories, scratch, report):
    require(isinstance(hashes, dict) and hashes, 'missing wheel hashes')
    paths = {}
    for directory in directories:
        require(directory.is_dir(), f'not a directory: {directory}')
        for path in sorted(directory.glob('*.whl')):
            require(path.name in hashes, f'unrecorded wheel: {path.name}')
            require(path.name not in paths, f'duplicate wheel: {path.name}')
            require(not path.is_symlink() and path.is_file(), f'not a regular wheel: {path.name}')
            paths[path.name] = path
    catalog = {}
    for name, expected in hashes.items():
        require(isinstance(expected, str) and re.fullmatch('[0-9a-f]{64}', expected),
                f'invalid SHA-256: {name}')
        require(name in paths, f'missing wheel: {name}')
        # Only use the bytes hashed here, even if the input directory changes.
        copy = scratch / name
        digest = hashlib.sha256()
        with paths[name].open('rb') as src, copy.open('xb') as dst:
            while block := src.read(1024 * 1024):
                digest.update(block)
                dst.write(block)
        report['sha256'][name] = digest.hexdigest()
        require(digest.hexdigest() == expected, f'SHA-256 mismatch: {name}')
        key = inspect_wheel(copy)
        require(key not in catalog, f'ambiguous wheel: {key}')
        catalog[key] = copy
    return catalog


def bundled():
    import ensurepip
    directory = Path(ensurepip.__file__).parent / '_bundled'
    return {inspect_wheel(path, seed=True): path for path in directory.glob('*.whl')
            if path.name.startswith(('pip-', 'setuptools-'))}


def platform_matches(tag):
    if tag == 'any':
        return True
    if sys.platform == 'darwin':
        match = re.fullmatch(r'macosx_([0-9]+)_([0-9]+)_(.+)', tag)
        if not match:
            return False
        minimum = int(match[1]), int(match[2])
        running = tuple(map(int, platform.mac_ver()[0].split('.')[:2]))
        arch = platform.machine()
        return minimum <= running and (match[3] == arch or
                                       (match[3] == 'universal2' and arch in ('arm64', 'x86_64')))
    native = sysconfig.get_platform().replace('-', '_').replace('.', '_')
    if tag == native:
        return True
    if not native.startswith('linux_'):
        return False
    arch = native.removeprefix('linux_')
    legacy = {'manylinux1': 5, 'manylinux2010': 12, 'manylinux2014': 17}
    policy = tag.removesuffix('_' + arch)
    if policy == tag:
        return False
    if policy in legacy and (arch in ('i686', 'x86_64') or policy == 'manylinux2014'):
        policy = f'manylinux_2_{legacy[policy]}'
    match = re.fullmatch(r'manylinux_([0-9]+)_([0-9]+)', policy)
    if not match:
        return False
    libc, version = platform.libc_ver()
    return (libc == 'glibc' and tuple(map(int, version.split('.')[:2])) >=
            (int(match[1]), int(match[2])))


def compatible(path):
    # Compressed wheel tags describe a product of interpreter, ABI and platform sets.
    python, abi, platforms = path.stem.split('-')[-3:]
    if not any(platform_matches(tag) for tag in platforms.split('.')):
        return False
    major, minor = sys.version_info[:2]
    current = f'cp{major}{minor}'
    flags = getattr(sys, 'abiflags', '')
    # Windows does not expose sys.abiflags on all CPython releases.
    if sys.platform == 'win32' and sysconfig.get_config_var('Py_GIL_DISABLED'):
        if 't' not in flags:
            flags = 't' + flags
    native = {current + flags, current + flags.replace('d', '')}
    interpreters = set(python.split('.'))
    abis = set(abi.split('.'))
    if current in interpreters and native & abis:
        return True
    if 'none' in abis:
        pure = {current, f'py{major}'} | {f'py{major}{n}' for n in range(minor + 1)}
        if pure & interpreters:
            return True
    # A stable ABI wheel can target an older CPython of the same major version.
    stable = 'abi3t' if 't' in flags else 'abi3'
    first = 15 if stable == 'abi3t' else 2
    return stable in abis and any(f'cp{major}{n}' in interpreters for n in range(first, minor + 1))


def plan(data, catalog, seeds):
    require(data['platform'] == host(), f"expected platform {data['platform']}, found {host()}")
    require(sys.implementation.name == 'cpython', 'expected CPython')
    require(isinstance(data['runs'], list) and data['runs'], 'expected benchmark runs')
    used, targets, cases = set(), set(), []
    for run in data['runs']:
        target, modules = run['wheel'], run['imports']
        require(target not in targets, f'duplicate run: {target}')
        targets.add(target)
        require(isinstance(modules, list) and modules and all(
            isinstance(m, str) and all(p.isidentifier() for p in m.split('.')) for m in modules),
            f'{target}: invalid imports')
        rows = run['results']
        require(isinstance(rows, list) and len(rows) == 2 and
                {r['case'] for r in rows} == {'control', 'candidate'}, f'{target}: expected case pair')
        common = None
        for row in rows:
            label = row['case']
            expected = ('pass', 'complete') if label == 'control' else ('fail', 'import')
            require((row['status'], row['stage']) == expected, f'{target}: invalid {label} outcome')
            require(row['python_version'] == platform.python_version(),
                    f"expected Python {row['python_version']}, found {platform.python_version()}")
            detail = row['details']
            require(isinstance(detail, str) and detail.strip() and len(detail.splitlines()) == 1,
                    f'{target}: expected one diagnostic line')
            require(isinstance(row['installed'], dict), 'expected installed mapping')
            versions = inventory(row['installed'].items())
            require('pip' in versions and 'numpy' in versions and
                    row['requirement'] == 'numpy==' + versions['numpy'], f'{target}: invalid NumPy pin')
            others = {k: v for k, v in versions.items() if k != 'numpy'}
            if common is not None:
                require(common == others and pin != versions['numpy'],
                        f'{target}: only NumPy should differ between cases')
            common, pin = others, versions['numpy']
            selected = []
            for key in sorted(versions.items()):
                source = seeds if key[0] in ('pip', 'setuptools') else catalog
                require(key in source, f'missing exact wheel: {key[0]}=={key[1]}')
                require(compatible(source[key]), f'incompatible wheel: {source[key].name}')
                selected.append(source[key])
                if source is catalog:
                    used.add(source[key].name)
            require(target in {p.name for p in selected if p in catalog.values()},
                    f'target absent from inventory: {target}')
            cases.append((target, modules, row, selected))
    unused = {p.name for p in catalog.values()} - used
    require(not unused, f'unused wheels: {sorted(unused)}')
    return cases


# -S keeps global site packages and .pth hooks out of the probe. The temporary
# roots come after the standard library, just as site-packages normally does.
BOOT = '''
import sys, json
sys.path.extend(json.loads(sys.argv.pop(1)))
'''
INVENTORY = '''
import importlib.metadata as md
print(json.dumps([(d.metadata['Name'], d.version) for d in md.distributions()]))
'''
CHECK = '''
import runpy
sys.argv = ['pip', '--isolated', '--disable-pip-version-check', 'check']
runpy.run_module('pip', run_name='__main__')
'''
IMPORT = r'''
import importlib
marker = sys.argv.pop(1)
try:
    importlib.import_module(sys.argv[1])
except Exception as exc:
    print('\n' + marker + json.dumps(['fail', type(exc).__name__ + ': ' + str(exc)]), flush=True)
    sys.exit(1)
print('\n' + marker + json.dumps(['pass', '']), flush=True)
'''


def probe(work, roots, timeout, code, *args):
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(('PIP_', 'PYTHON')) and k != 'VIRTUAL_ENV'}
    env['PIP_CONFIG_FILE'] = os.devnull
    if code == IMPORT:
        marker = 'WG_RESULT:' + os.urandom(16).hex() + ':'
        args = (marker, *args)
    command = [sys.executable, '-I', '-S', '-B', '-c', BOOT + code, json.dumps(roots), *args]
    try:
        result = subprocess.run(command, cwd=work, env=env, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=timeout, encoding='utf-8', errors='replace')
    except subprocess.TimeoutExpired:
        raise ValueError(f'timed out after {timeout:g}s') from None
    output = result.stdout.strip()
    if code == IMPORT and result.returncode in (0, 1) and output:
        records = [line.removeprefix(marker) for line in output.splitlines() if line.startswith(marker)]
        require(len(records) == 1, 'expected one import result')
        record = json.loads(records[0])
        require(isinstance(record, list) and len(record) == 2 and isinstance(record[1], str),
                'invalid import result')
        status, detail = record
        require(status == ('fail' if result.returncode else 'pass'), 'inconsistent import result')
        return status, detail
    require(result.returncode == 0 and code != IMPORT,
            f'probe exit {result.returncode}: {(result.stderr or output)[-1000:].strip()}')
    return output


def execute(target, modules, row, selected, timeout):
    result = dict(wheel=target, case=row['case'], requirement=row['requirement'],
                  expected={k: row[k] for k in ('status', 'stage', 'details')},
                  stage='unpack', status='error', matched=False)
    try:
        with tempfile.TemporaryDirectory(prefix='replay-case-') as work:
            roots = []
            for i, path in enumerate(selected):
                root = str(Path(work) / str(i))
                with zipfile.ZipFile(path) as wheel:
                    wheel.extractall(root)
                roots.append(root)
            result['stage'] = 'inventory'
            actual = inventory(json.loads(probe(work, roots, timeout, INVENTORY)))
            result['installed'] = actual
            require(actual == inventory(row['installed'].items()), 'installed versions differ')
            result['stage'] = 'check'
            probe(work, roots, timeout, CHECK)
            result['stage'] = 'import'
            for module in modules:
                status, detail = probe(work, roots, timeout, IMPORT, module)
                if status == 'fail':
                    result.update(status=status, details=detail, module=module)
                    break
            else:
                result.update(stage='complete', status='pass', details='Imported ' + ', '.join(modules))
        result['matched'] = all(result[k] == v for k, v in result['expected'].items())
    except (ValueError, OSError, zipfile.BadZipFile, OverflowError) as exc:
        result.update(status='error', details=str(exc))
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('directories', nargs='+', type=Path, metavar='WHEELHOUSE')
    parser.add_argument('--benchmark', type=Path, default=Path(__file__).resolve().parents[1] / 'benchmark.json')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--run', action='store_true', help='execute the trusted benchmark imports')
    mode.add_argument('--verify-only', action='store_true', help='validate without imports (default)')
    parser.add_argument('--timeout', type=float, default=120, help='seconds per subprocess')
    args = parser.parse_intermixed_args(argv)
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error('timeout must be positive and finite')
    report = dict(mode='run' if args.run else 'verify', platform=host(),
                  python_version=platform.python_version(), sha256={}, results=[], ok=False)
    try:
        data = json.loads(args.benchmark.read_text(encoding='utf-8'), object_pairs_hook=unique)
        with tempfile.TemporaryDirectory(prefix='replay-inputs-') as work:
            catalog = collect(data['sha256'], args.directories, Path(work), report)
            cases = plan(data, catalog, bundled())
            report['verified_cases'] = len(cases)
            if args.run:
                report['results'] = [execute(*case, args.timeout) for case in cases]
        report['ok'] = all(r['matched'] for r in report['results'])
    except (ValueError, OSError, TypeError, KeyError, ImportError, zipfile.BadZipFile) as exc:
        report['error'] = str(exc)
    print(json.dumps(report, indent=2))
    return int(not report['ok'])


if __name__ == '__main__':
    sys.exit(main())
