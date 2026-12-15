#!/usr/bin/env python3
"""Install and smoke-test a trusted wheel in disposable Python environments."""

import argparse
import json
import math
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time


INVENTORY = """
import importlib.metadata as metadata, json, platform
print(json.dumps([platform.python_version(), {
    dist.metadata['Name']: dist.version for dist in metadata.distributions()
}]))
"""
SMOKE = """
import importlib, sys
importlib.import_module(sys.argv[1])
print('WHEELGUARD_IMPORT_OK', flush=True)
"""


def parse_args():
    parser = argparse.ArgumentParser(
        description=__doc__, allow_abbrev=False,
        epilog='Use only trusted packages and interpreters. A venv is not a sandbox.',
    )
    parser.add_argument('wheel', type=Path, metavar='PATH.whl')
    parser.add_argument('--import', dest='imports', action='append', required=True,
                        metavar='NAME', help='module to import in a fresh process (repeatable)')
    parser.add_argument('--python', action='append', metavar='EXECUTABLE',
                        help='interpreter to test (repeatable; default: current Python)')
    parser.add_argument('--case', action='append', metavar='LABEL=REQUIREMENT',
                        help='extra pip requirement, e.g. old=numpy==1.26.4; use LABEL= for no extra requirement')
    parser.add_argument('--json', type=Path, metavar='FILE', help='write a JSON report')
    parser.add_argument('--no-index', action='store_true', help='ignore package indexes')
    parser.add_argument('--find-links', type=Path, action='append', default=[], metavar='DIR',
                        help='local package directory (repeatable)')
    parser.add_argument('--timeout', type=float, default=120, metavar='SECONDS',
                        help='time limit per subprocess (default: 120)')
    args = parser.parse_args()
    if not args.wheel.is_file() or args.wheel.suffix != '.whl':
        parser.error('expected an existing .whl file')
    args.wheel = args.wheel.absolute()
    if args.json and args.json.exists() and (not args.json.is_file() or args.json.samefile(args.wheel)):
        parser.error('--json must name a regular file different from the input wheel')
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error('--timeout must be a positive finite number')
    for name in args.imports:
        if not all(part.isidentifier() for part in name.split('.')):
            parser.error(f'invalid module name: {name!r}')
    for directory in args.find_links:
        if not directory.is_dir():
            parser.error(f'not a directory: {directory}')
    args.python = args.python or [sys.executable]
    args.cases = {}
    for spec in args.case or ['baseline=']:
        label, sep, requirement = spec.partition('=')
        label, requirement = label.strip(), requirement.strip()
        if not sep or not label or requirement.startswith('-'):
            parser.error(f'expected LABEL=REQUIREMENT or LABEL=, got {spec!r}')
        if label in args.cases:
            parser.error(f'duplicate case label: {label}')
        args.cases[label] = requirement
    return args


class StepError(Exception):
    pass


def run(command, cwd, timeout):
    # Ignore inherited pip target/prefix settings and configuration files.
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith(('PIP_', 'PYTHON')) and key != 'VIRTUAL_ENV'}
    env['PIP_CONFIG_FILE'] = os.devnull
    with subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          start_new_session=os.name == 'posix') as child:
        try:
            output, _ = child.communicate(timeout=timeout)
        except (subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
            # venv may be waiting for ensurepip; stop that process too on POSIX.
            try:
                if os.name == 'posix':
                    os.killpg(child.pid, signal.SIGKILL)
                else:
                    child.kill()
            except ProcessLookupError:
                pass
            if isinstance(exc, KeyboardInterrupt):
                raise
            partial = (exc.output or b'').decode('utf-8', 'replace').strip()
            raise StepError(f'timed out after {timeout:g}s\n{partial}'.strip()) from None
    text = output.decode('utf-8', 'replace').strip()
    if child.returncode:
        raise StepError(f'exit {child.returncode}\n{text}'.strip())
    return text


def test_case(args, python, label, requirement):
    start = time.monotonic()
    row = dict(case=label, requirement=requirement, python=python, python_version=None,
               installed={}, status='fail', stage='venv', details='')
    try:
        executable = shutil.which(python)
        if not executable:
            raise StepError(f'interpreter not found or not executable: {python}')
        with tempfile.TemporaryDirectory(prefix='wheelguard-') as work:
            root = Path(work) / 'env'
            run([os.path.abspath(executable), '-I', '-m', 'venv', str(root)], work, args.timeout)
            interpreter = root / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')

            def isolated(*arguments):
                return run([str(interpreter), '-I', *arguments], work, args.timeout)

            pip = ['-m', 'pip', '--disable-pip-version-check', '--no-input']
            row['stage'] = 'install'
            install = [*pip, 'install']
            if args.no_index:
                install.append('--no-index')
            for directory in args.find_links:
                install.extend(['--find-links', str(directory.absolute())])
            install.append(str(args.wheel))
            if requirement:
                install.append(requirement)
            isolated(*install)

            row['stage'] = 'inventory'
            inventory = isolated('-c', INVENTORY)
            row['python_version'], row['installed'] = json.loads(inventory.splitlines()[-1] if inventory else '')
            row['stage'] = 'check'
            isolated(*pip, 'check')
            row['stage'] = 'import'
            for name in args.imports:
                try:
                    output = isolated('-c', SMOKE, name)
                    if 'WHEELGUARD_IMPORT_OK' not in output:
                        raise StepError(f'process exited before import completed\n{output}'.strip())
                except StepError as exc:
                    raise StepError(f'{name}: {exc}') from None
            row['stage'] = 'cleanup'
        row.update(status='pass', stage='complete', details='Imported ' + ', '.join(args.imports))
    except (StepError, OSError, ValueError, OverflowError) as exc:
        row['details'] = str(exc)
    row['seconds'] = round(time.monotonic() - start, 3)
    return row


def main():
    args = parse_args()
    results = []
    for python in args.python:
        for label, requirement in args.cases.items():
            print(f'[{python} / {label}] {requirement or "(baseline)"}', flush=True)
            row = test_case(args, python, label, requirement)
            results.append(row)
            if row['python_version']:
                packages = ', '.join(f'{name}=={version}' for name, version in sorted(row['installed'].items()))
                print(f"  Python {row['python_version']}: {packages}")
            print(f"  {row['status'].upper()} ({row['stage']}, {row['seconds']}s) {row['details']}", flush=True)
    failed = sum(row['status'] == 'fail' for row in results)
    print(f'{len(results) - failed} passed, {failed} failed')
    if args.json:
        report = dict(wheel=str(args.wheel), imports=args.imports, results=results)
        try:
            args.json.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        except OSError as exc:
            print(f'Cannot write JSON report: {exc}', file=sys.stderr)
            return 1
    return int(bool(failed))


if __name__ == '__main__':
    sys.exit(main())
