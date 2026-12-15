#!/usr/bin/env python3
"""Install and smoke-test a trusted wheel in disposable Python environments."""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time


__version__ = '0.4.0'


INVENTORY = """
import importlib.metadata as metadata, json, platform
print(json.dumps([platform.python_version(), {
    dist.metadata['Name']: dist.version for dist in metadata.distributions()
}]))
"""
SMOKE = """
import importlib, json, sys
from pathlib import Path

name, receipt, owner = sys.argv[1:]
module = importlib.import_module(name)
origin = getattr(module, '__file__', None)
record = {'module': name}
if owner:
    import importlib.metadata as metadata
    files = metadata.distribution(owner).files
    if not files:
        sys.exit(f'{owner} has no installed file list to verify {name}')
    if origin:
        target = Path(origin).resolve()
        match = next((p for p in files if p.name == target.name
                      and p.locate().resolve() == target), None)
    else:
        roots = [Path(d).resolve() for d in getattr(module, '__path__', ())]
        match = next((p for p in files if any(p.locate().resolve().is_relative_to(d)
                      for d in roots)), None)
    if match is None:
        sys.exit(f'{name} is not provided by {owner}')
    record.update(distribution=owner, installed_file=str(match))
Path(receipt).write_text(json.dumps(record), encoding='utf-8')
"""


def _single_line(parser, option, value):
    # Matrix entries are also printed as one line each in the build log.
    if not value.replace('\t', ' ').isprintable():
        parser.error(f'{option} must be a single line without control characters')
    return value


def _local_path(parser, option, value, *, absolute=True):
    if not value.strip() or '\x00' in value:
        parser.error(f'{option}: expected a non-empty path')
    try:
        path = Path(value).expanduser()
        return path.absolute() if absolute else path
    except (RuntimeError, OSError) as exc:
        parser.error(f'{option}: cannot interpret {value!r}: {exc}')


def _input_path(parser, option, value, *, directory=False):
    import stat

    path = _local_path(parser, option, value)
    try:
        mode = path.stat().st_mode
    except OSError as exc:
        parser.error(f'{option}: cannot access {value!r}: {exc.strerror}')
    if directory:
        if not stat.S_ISDIR(mode):
            parser.error(f'{option}: not a directory: {value!r}')
    elif not stat.S_ISREG(mode):
        parser.error(f'{option}: not a regular file: {value!r}')
    return path


def _case_requirement(parser, label, requirement):
    if requirement.startswith('-'):
        parser.error(f'--case {label!r}: expected a requirement, not a pip option')
    if requirement.startswith(('=', '<', '>', '!', '~=', ';', '@')):
        parser.error(f'--case {label!r}: missing package name before the operator')
    # Keep URL semicolons intact, including in PEP 508 direct references.
    if _case_url(requirement):
        return requirement
    path = requirement.partition(';')[0].rstrip()
    suffix = requirement[len(path):]
    if os.path.isabs(path):
        return requirement
    # pip runs outside the checkout. Anchor paths, not named requirements.
    local = path in ('.', '..') or bool(os.path.dirname(path))
    archive = _without_extras(path)
    if not local and archive.endswith(('.whl', '.zip', '.tar.gz', '.tar.bz2', '.tar.xz', '.tgz')):
        try:
            local = Path(archive).is_file()
        except OSError as exc:
            parser.error(f'--case {label!r}: cannot inspect local archive: {exc.strerror}')
    if local:
        return str(_local_path(parser, '--case', path)) + suffix
    return requirement


def _case_url(requirement):
    if os.path.isabs(requirement):
        return None
    match = re.match(r'(?:[\w.-]+\s*(?:\[[^]]*\]\s*)?@\s*)?([a-zA-Z][\w+.-]*:\S+)', requirement)
    return match.group(1) if match else None


def _without_extras(path):
    return re.sub(r'\[[\w., \t-]*\]$', '', path)


def _case_input(requirement):
    if os.path.isabs(requirement):
        path = requirement.partition(';')[0].rstrip()
        return Path(_without_extras(path))
    url = _case_url(requirement)
    if url and url.lower().startswith('file:'):
        from urllib.parse import urlsplit
        from urllib.request import url2pathname

        parts = urlsplit(url)
        if not parts.netloc or parts.netloc.lower() == 'localhost':
            return Path(url2pathname(parts.path))
    return None


def _parse_cases(parser, specs):
    cases = {}
    for spec in specs or ['baseline=']:
        label, sep, requirement = _single_line(parser, '--case', spec).partition('=')
        label = label.strip()
        if not sep:
            parser.error('--case: expected LABEL=REQUIREMENT or LABEL= (missing = separator)')
        if not label:
            parser.error('--case: expected a non-empty label before =')
        if label in cases:
            parser.error(f'duplicate case label: {label}')
        cases[label] = _case_requirement(parser, label, requirement.strip())
    return cases


def _interpreter(parser, value):
    name = _single_line(parser, '--python', value or '')
    if not name.strip():
        parser.error('--python: expected a non-empty executable name or path')
    if name.startswith('-'):
        parser.error('--python: expected an executable name or path, not an option')
    # Keep PATH lookups and missing interpreters as per-row outcomes. Do not
    # resolve symlinks: two virtual environments can share a Python binary.
    if os.path.basename(name) in ('', '.', '..'):
        parser.error('--python: expected an executable, not a directory path')
    if os.path.dirname(name):
        return str(_local_path(parser, '--python', name))
    return name


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, allow_abbrev=False,
        epilog='Use only trusted packages and interpreters. A venv is not a sandbox.',
    )
    parser.add_argument('--version', action='version', version=f'wheelguard {__version__}')
    parser.add_argument('wheel', metavar='PATH.whl')
    parser.add_argument('--import', dest='imports', action='append', required=True,
                        metavar='NAME', help='module to import in a fresh process (repeatable)')
    parser.add_argument('--require-owned', action='store_true',
                        help='require each import to belong to the input wheel, not a dependency')
    parser.add_argument('--python', action='append', metavar='EXECUTABLE',
                        help='interpreter to test (repeatable; default: current Python)')
    parser.add_argument('--case', action='append', metavar='LABEL=REQUIREMENT',
                        help='extra pip requirement, e.g. old=numpy==1.26.4; use LABEL= for no extra requirement')
    parser.add_argument('--redact', action='store_true',
                        help='share only aggregate JSON counts; requires --json and excludes JUnit')
    parser.add_argument('--quiet', '-q', action='store_true',
                        help='show only failures and the summary')
    parser.add_argument('--junit-xml', type=Path, metavar='FILE',
                        help='write a JUnit XML report')
    parser.add_argument('--json', metavar='FILE', help='write JSON to FILE or - for stdout')
    parser.add_argument('--no-index', action='store_true', help='ignore package indexes')
    parser.add_argument('--find-links', action='append', default=[], metavar='DIR',
                        help='local package directory (repeatable)')
    parser.add_argument('--timeout', type=float, default=120, metavar='SECONDS',
                        help='time limit per subprocess (positive, max 2147483; default: 120)')
    args = parser.parse_args(argv)
    if args.redact and (args.json is None or args.junit_xml is not None):
        parser.error('--redact requires --json and cannot be combined with --junit-xml')
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error('--timeout must be a positive finite number')
    # poll() takes a signed 32-bit millisecond count on common platforms.
    if args.timeout > 2147483:
        parser.error('--timeout must not exceed 2147483 seconds')
    imports = []
    for value in args.imports:
        name = _single_line(parser, '--import', value).strip()
        if not all(part.isidentifier() for part in name.split('.')):
            parser.error(f'--import: invalid module name: {name!r} (expected e.g. package.module)')
        imports.append(name)
    args.imports = list(dict.fromkeys(imports))
    interpreters = args.python or [sys.executable]
    args.python = list(dict.fromkeys(_interpreter(parser, item) for item in interpreters))
    args.cases = _parse_cases(parser, args.case)
    if not args.wheel.endswith('.whl') or Path(args.wheel).suffix != '.whl':
        parser.error(f'expected a .whl file, got {args.wheel!r}')
    args.wheel = _input_path(parser, 'wheel', args.wheel)
    args.find_links = list(dict.fromkeys(
        _input_path(parser, '--find-links', value, directory=True) for value in args.find_links))
    if args.json is not None and args.json != '-':
        if os.path.basename(args.json) in ('', '.', '..') and args.json:
            parser.error('--json must name a regular file, not a directory path')
        args.json = _local_path(parser, '--json', args.json, absolute=False)
    for option, report in (('--json', args.json), ('--junit-xml', args.junit_xml)):
        if report is None or report == '-':
            continue
        try:
            if not report.exists():
                continue
            if not report.is_file() or report.samefile(args.wheel):
                parser.error(f'{option} must name a regular file different from the input wheel')
            for requirement in args.cases.values():
                source = _case_input(requirement)
                if source is not None and source.exists() and report.samefile(source):
                    parser.error(f'{option} must be different from local case inputs')
        except (OSError, ValueError) as exc:
            parser.error(f'{option}: cannot inspect {str(report)!r}: {exc}')
    return args


class StepError(Exception):
    """A failed step, with optional machine-readable subprocess diagnostics."""

    def __init__(self, *args, returncode=None, timed_out=False, omitted_bytes=0):
        super().__init__(*args)
        self.returncode = returncode
        self.timed_out = timed_out
        self.omitted_bytes = omitted_bytes


def run(command, cwd, timeout):
    """Drain merged output, retaining its beginning and most recent diagnostics."""
    if not math.isfinite(timeout) or timeout <= 0:
        raise StepError('timeout must be a positive finite number')
    if not command:
        raise StepError('empty command')
    # Ignore inherited pip target/prefix settings and configuration files.
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith(('PIP_', 'PYTHON')) and key != 'VIRTUAL_ENV'}
    env['PIP_CONFIG_FILE'] = os.devnull
    prefix = bytearray()
    tail = bytearray()
    omitted = 0
    chunk_size = 64 * 1024
    prefix_limit = 32 * 1024
    tail_limit = 256 * 1024 - prefix_limit

    def record(data):
        nonlocal omitted
        take = min(len(data), prefix_limit - len(prefix))
        prefix.extend(data[:take])
        tail.extend(data[take:])
        excess = len(tail) - tail_limit
        if excess > 0:
            omitted += excess
            del tail[:excess]

    def output():
        if omitted:
            marker = f'\n[output truncated: {omitted} bytes omitted]\n'.encode()
            return (prefix + marker + tail).decode('utf-8', 'replace').strip()
        return (prefix + tail).decode('utf-8', 'replace').strip()

    def remaining():
        left = deadline - time.monotonic()
        if left <= 0:
            raise subprocess.TimeoutExpired(command, timeout)
        # Avoid overflowing OS wait APIs for large finite timeouts.
        return min(left, 3600.0)

    def drain_posix():
        with selectors.DefaultSelector() as selector:
            selector.register(child.stdout, selectors.EVENT_READ)
            while True:
                if selector.select(remaining()):
                    data = os.read(child.stdout.fileno(), chunk_size)
                    if not data:
                        return
                    record(data)

    def drain_windows():
        # Windows selectors cannot watch anonymous pipes. Only the reader owns
        # the stream; a descendant holding a write handle must not delay abort.
        done = threading.Event()
        errors = []

        def read_pipe():
            try:
                with child.stdout as stream:
                    while data := stream.read(chunk_size):
                        with lock:
                            if stopped.is_set():
                                break
                            record(data)
            except OSError as exc:
                errors.append(exc)
            finally:
                done.set()

        reader = threading.Thread(target=read_pipe, daemon=True)
        reader.start()
        while not done.wait(min(remaining(), 0.1)):
            pass
        if errors:
            raise errors[0]

    def abort():
        # Signal the group even if its leader exited: ensurepip or an import
        # helper can still own the pipe. Fall back to killing the direct child.
        if os.name == 'posix':
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except OSError:
                pass
        else:
            with lock:
                stopped.set()
        try:
            child.kill()
        except OSError:
            pass
        try:
            child.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            pass  # Do not hide the original failure or block indefinitely.

    if os.name != 'posix':
        stopped = threading.Event()
        lock = threading.Lock()
    deadline = time.monotonic() + timeout
    try:
        child = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 bufsize=0, start_new_session=os.name == 'posix')
    except (OSError, ValueError) as exc:
        executable = command[0] if isinstance(command, (list, tuple)) else command
        raise StepError(f'cannot start {executable!r}: {exc}') from exc

    try:
        if os.name == 'posix':
            drain_posix()
        else:
            drain_windows()
        # EOF does not imply exit. Use the same deadline for both phases.
        while True:
            try:
                code = child.wait(timeout=remaining())
                break
            except subprocess.TimeoutExpired:
                remaining()
    except BaseException as exc:
        abort()
        if isinstance(exc, subprocess.TimeoutExpired):
            raise StepError(f'timed out after {timeout:g}s\n{output()}'.strip(),
                            timed_out=True, omitted_bytes=omitted) from None
        if isinstance(exc, OSError):
            raise StepError(f'cannot collect subprocess output: {exc}\n{output()}'.strip(),
                            omitted_bytes=omitted) from exc
        raise
    finally:
        if os.name == 'posix':
            child.stdout.close()

    text = output()
    if code:
        reason = f'exit {code}'
        if code < 0 and os.name == 'posix':
            try:
                name = signal.Signals(-code).name
            except ValueError:
                name = 'unknown signal'
            reason = f'terminated by {name} (signal {-code})'
        raise StepError(f'{reason}\n{text}'.strip(), returncode=code, omitted_bytes=omitted)
    return text


def wheel_digest(path, destination=None):
    digest = hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            digest.update(block)
            if destination is not None:
                destination.write(block)
    return digest.hexdigest()


def verified_copy(args, work):
    # Install the bytes we hashed, even if the build directory changes later.
    snapshot = Path(work) / args.wheel.name
    with snapshot.open('xb') as destination:
        observed = wheel_digest(args.wheel, destination)
    if observed != args.wheel_sha256:
        raise StepError(f'wheel changed since run started: expected SHA-256 '
                        f'{args.wheel_sha256}, got {observed}')
    return snapshot


def test_case(args, python, label, requirement):
    start = time.monotonic()
    row = dict(case=label, requirement=requirement, python=python, python_version=None,
               installed={}, status='fail', stage='venv', details='')
    try:
        executable = shutil.which(python)
        if not executable:
            raise StepError(f'interpreter not found or not executable: {python}')
        workspace = tempfile.TemporaryDirectory(prefix='wheelguard-')
        try:
            work = workspace.name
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
            install.append(str(verified_copy(args, work)))
            if requirement:
                install.append(requirement)
            isolated(*install)

            row['stage'] = 'inventory'
            inventory = isolated('-c', INVENTORY)
            row['python_version'], row['installed'] = json.loads(inventory.splitlines()[-1] if inventory else '')
            row['stage'] = 'check'
            isolated(*pip, 'check')
            row['stage'] = 'import'
            row['import_checks'] = []
            owner = args.wheel.name.split('-', 1)[0] if args.require_owned else ''
            for index, name in enumerate(args.imports):
                receipt = Path(work) / f'import-{index}.json'
                try:
                    output = isolated('-c', SMOKE, name, str(receipt), owner)
                    if not receipt.is_file():
                        raise StepError(f'process exited before import completed\\n{output}'.strip())
                    row['import_checks'].append(json.loads(receipt.read_text(encoding='utf-8')))
                except StepError as exc:
                    raise StepError(f'{name}: {exc}') from None
            row['stage'] = 'cleanup'
        finally:
            try:
                workspace.cleanup()
            except (OSError, ValueError, OverflowError) as exc:
                row['cleanup_error'] = str(exc)
                if row['stage'] == 'cleanup':
                    raise  # Otherwise let the original exception propagate.
        row.update(status='pass', stage='complete', details='Imported ' + ', '.join(args.imports))
    except (StepError, OSError, ValueError, OverflowError) as exc:
        row['details'] = str(exc)
    row['seconds'] = round(time.monotonic() - start, 3)
    return row


def check_report_paths(args, publishing=None):
    paths = []
    inputs = [args.wheel]
    for requirement in args.cases.values():
        source = _case_input(requirement)
        if source is not None:
            inputs.append(source)
    for option, path in (('--json', args.json), ('--junit-xml', args.junit_xml)):
        if path is None or (option == '--json' and path == '-'):
            continue
        resolved = path.resolve()
        # A newly invalid destination must not block the other format.
        if publishing is None or path == publishing:
            if path.is_symlink() or (path.exists() and not path.is_file()):
                raise ValueError(f'{option} must name a regular file, not a link')
            for source in inputs:
                if (resolved == source.resolve() or
                        (path.exists() and source.exists() and path.samefile(source))):
                    raise ValueError(f'{option} must differ from the wheel and local case inputs')
        for other, destination in paths:
            if (resolved == destination or resolved in destination.parents or
                    destination in resolved.parents or
                    (path.exists() and other.exists() and path.samefile(other))):
                raise ValueError('--json and --junit-xml must use different destinations')
        paths.append((path, resolved))


def atomic_report(path, text, args):
    # Close before replacing on Windows. A sibling temp keeps the rename on one filesystem.
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', newline='\n',
                                         dir=path.parent, delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        check_report_paths(args, publishing=path)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def make_report(args, results, started_at, seconds, interrupted):
    import platform
    from collections import Counter

    failures = Counter(row['stage'] for row in results if row['status'] != 'pass')
    failed = sum(failures.values())
    planned = len(args.python) * len(args.cases)
    summary = dict(planned=planned, completed=len(results), passed=len(results) - failed,
                   failed=failed, remaining=planned - len(results), failures_by_stage=dict(failures),
                   interrupted=interrupted, seconds=round(seconds, 3))
    run = dict(started_at=started_at, platform=sys.platform, machine=platform.machine(),
               host_python=platform.python_version(), interpreters=args.python,
               cases=list(args.cases), case_requirements=dict(args.cases),
               timeout=args.timeout, no_index=args.no_index,
               find_links=[str(directory.absolute()) for directory in args.find_links])
    return dict(schema_version=1, wheel=str(args.wheel), wheel_sha256=args.wheel_sha256,
                wheelguard_version=__version__, imports=args.imports, results=results,
                summary=summary, run=run)


def xml_text(value):
    # ElementTree escapes markup but permits characters forbidden by XML 1.0.
    import re
    return re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff￾￿]', '�', str(value))


def junit_report(report):
    import xml.etree.ElementTree as ET

    summary, run = report['summary'], report['run']
    suite = ET.Element('testsuite', name='wheelguard', tests=str(summary['planned']),
                       failures=str(summary['failed']), errors='0', skipped=str(summary['remaining']),
                       time=str(summary['seconds']), timestamp=run['started_at'])
    properties = ET.SubElement(suite, 'properties')
    for name in ('wheel', 'imports'):
        value = report['wheel'] if name == 'wheel' else ', '.join(report['imports'])
        ET.SubElement(properties, 'property', name=name, value=xml_text(value))
    # XML replacement can collapse distinct labels to one JUnit identity.
    names = [xml_text(label) for label in run['cases']]
    if len(set(names)) != len(names):
        names = [f'{index}: {name}' for index, name in enumerate(names, 1)]
    for label, name in zip(run['cases'], names):
        ET.SubElement(properties, 'property', name=f'requirement.{name}',
                      value=xml_text(run['case_requirements'][label]))
    rows = iter(report['results'])
    for index, python in enumerate(run['interpreters'], 1):
        for name in names:
            row = next(rows, None)
            case = ET.SubElement(suite, 'testcase', classname=xml_text(f'{index}: {python}'),
                                 name=name, time=str(row['seconds']) if row else '0')
            if row is None:
                ET.SubElement(case, 'skipped', message='Run interrupted')
            elif row['status'] != 'pass':
                stage = xml_text(row['stage'])
                failure = ET.SubElement(case, 'failure', type=stage, message=f'{stage} failed')
                failure.text = xml_text(row['details'])
    ET.indent(suite)
    return ET.tostring(suite, encoding='unicode', xml_declaration=True) + '\n'


def terminal(text, stream):
    # Keep each diagnostic line indented; escape controls and unsupported characters.
    text = ''.join(c if c.isprintable() else ascii(c)[1:-1] for c in text)
    encoding = getattr(stream, 'encoding', None) or 'utf-8'
    try:
        print(text.encode(encoding, 'backslashreplace').decode(encoding), file=stream, flush=True)
    except (OSError, ValueError):
        # Progress is optional. Don't retry a failed buffered flush at interpreter exit.
        if stream is sys.__stdout__ or stream is sys.__stderr__:
            try:
                stream.close()
            except (OSError, ValueError):
                pass


def public_summary(report):
    # Never copy raw strings, nested report sections or new fields by default.
    summary = report['summary']
    counts = {key: summary[key] for key in ('planned', 'completed', 'passed', 'failed', 'remaining')}
    if any(type(n) is not int or n < 0 for n in counts.values()):
        raise ValueError('invalid summary counts')
    if type(summary['interrupted']) is not bool:
        raise ValueError('invalid interruption status')
    return dict(format='wheelguard-public-summary-v1', interrupted=summary['interrupted'], **counts)


def write_reports(args, report):
    failed = False
    destinations = [('JSON', args.json), ('JUnit XML', args.junit_xml)]
    if args.json == '-':
        # Finish replaceable files first; stdout cannot be rolled back.
        destinations.reverse()
    for kind, path in destinations:
        if path is None:
            continue
        try:
            if kind == 'JSON':
                data = public_summary(report) if args.redact else report
                text = json.dumps(data, indent=2, allow_nan=False) + '\n'
                if path == '-':
                    try:
                        print(text, end='', flush=True)
                    except KeyboardInterrupt:
                        # Retrying could append a second document to a partial stream.
                        report['summary']['interrupted'] = True
                        return True
                    except OSError:
                        # Avoid another failed flush during interpreter shutdown.
                        if sys.stdout is sys.__stdout__:
                            try:
                                sys.stdout.close()
                            except OSError:
                                pass
                        raise
                    continue
            else:
                text = junit_report(report)
            atomic_report(path, text, args)
        except (OSError, ValueError, TypeError, RuntimeError) as exc:
            terminal('Cannot write public summary' if args.redact else
                     f'Cannot write {kind} report to {path}: {exc}', sys.stderr)
            failed = True
    return failed


def main():
    from datetime import datetime, timezone

    args = parse_args()
    try:
        check_report_paths(args)
    except (OSError, ValueError, RuntimeError) as exc:
        terminal('Invalid report path' if args.redact else f'Invalid report path: {exc}', sys.stderr)
        return 2
    try:
        args.wheel_sha256 = wheel_digest(args.wheel)
    except OSError as exc:
        terminal('Cannot read wheel' if args.redact else f'Cannot read wheel: {exc}', sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    stream = sys.stderr if args.json == '-' else sys.stdout
    started_at = datetime.now(timezone.utc).isoformat(timespec='seconds')
    start = time.monotonic()
    results = []
    interrupted = False
    total = len(args.python) * len(args.cases)
    try:
        for python in args.python:
            for label, requirement in args.cases.items():
                heading = f'[{len(results) + 1}/{total}] [{python} / {label}] {requirement or "(baseline)"}'
                if not args.quiet and not args.redact:
                    terminal(heading, stream)
                row = test_case(args, python, label, requirement)
                results.append(row)
                if args.redact:
                    continue
                if args.quiet:
                    if row['status'] == 'pass':
                        continue
                    terminal(heading, stream)
                elif row['python_version']:
                    packages = ', '.join(f'{name}=={version}' for name, version in sorted(row['installed'].items()))
                    terminal(f"  Python {row['python_version']}: {packages}", stream)
                lines = row['details'].split('\n')
                terminal(f"  {row['status'].upper()} ({row['stage']}, {row['seconds']}s) {lines[0]}", stream)
                for line in lines[1:]:
                    terminal('    ' + line, stream)
    except KeyboardInterrupt:
        interrupted = True
    # Retry publication once from the completed rows, never rerun a case.
    for attempt in range(2):
        try:
            report = make_report(args, results, started_at, time.monotonic() - start, interrupted)
            write_failed = write_reports(args, report)
            break
        except KeyboardInterrupt:
            if attempt:
                return 130
            interrupted = True
    summary = report['summary']
    try:
        if summary['interrupted']:
            terminal(f"Interrupted: {summary['remaining']} unfinished", sys.stderr)
        terminal(f"{summary['passed']} passed, {summary['failed']} failed in {summary['seconds']}s", stream)
        if summary['failed'] and not args.redact:
            counts = ', '.join(f'{key}={value}' for key, value in sorted(summary['failures_by_stage'].items()))
            terminal(f'Failures by stage: {counts}', stream)
    except KeyboardInterrupt:
        return 130
    return 130 if summary['interrupted'] else int(write_failed or bool(summary['failed']))


if __name__ == '__main__':
    sys.exit(main())
