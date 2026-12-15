"""Regenerate fixtures/report-v1 from a checkout with both commits (POSIX, Python with venv)."""

import json
import os
from pathlib import Path
import shlex
import signal
import subprocess
import sys
import tempfile
import zipfile


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / 'fixtures' / 'report-v1'
REVISIONS = {
    'v0.1.0': 'c300a7371f537d0543c88cba2ff59047e16fb6ae',
    'baseline': '1bf4beaf28b47dee351cd1d934f408b07d6f500d',
}
WHEEL = 'wg_fixture-1.0-py3-none-any.whl'
SCENARIOS = {
    'pass': (0, ['--require-owned']),
    'mixed': (1, ['--case', 'base=', '--case', 'missing=wg-unavailable==9']),
    'missing-interpreter': (1, ['--python', './missing-python']),
    'import-failure': (1, ['--import', 'wg_broken']),
    'interrupted': (130, ['--case', 'first=', '--case', 'second=']),
}


def build_wheel(directory):
    info = 'wg_fixture-1.0.dist-info'
    files = {
        'wg_fixture.py': 'VALUE = 1\n',
        'wg_broken.py': 'raise SystemExit("synthetic import failure")\n',
        f'{info}/METADATA': 'Metadata-Version: 2.1\nName: wg-fixture\nVersion: 1.0\n',
        f'{info}/WHEEL': 'Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n',
    }
    record = f'{info}/RECORD'
    files[record] = ''.join(f'{path},,\n' for path in [*files, record])
    with zipfile.ZipFile(directory / WHEEL, 'w') as archive:
        for path, content in files.items():
            archive.writestr(zipfile.ZipInfo(path), content)


def sanitize(report, directory):
    # Use valid fixed stand-ins where the consumer parses dates or versions.
    run = report['run']
    run.update(started_at='2000-01-01T00:00:00+00:00', platform='<platform>',
               machine='<machine>', host_python='3.10.0')
    report['summary']['seconds'] = 0.0
    for row in report['results']:
        row['seconds'] = 0.0
        if row['python_version'] is not None:
            row['python_version'] = '3.10.0'
        for package in row['installed']:
            if package != 'wg-fixture':
                row['installed'][package] = '<version>'
        if row['stage'] == 'install':
            reason, _, output = row['details'].partition('\n')
            if 'wg-unavailable' not in output:
                raise RuntimeError('unexpected install failure')
            row['details'] = reason + '\n<pip output: wg-unavailable==9 not found>'
    text = json.dumps(report, indent=2, sort_keys=True) + '\n'
    return text.replace(sys.executable, '<python>').replace(str(directory), '<work>')


def capture(directory, name, args, expected):
    command = [sys.executable, '-I', 'wheelguard.py', WHEEL, '--no-index',
               '--import', 'wg_fixture', '--json', 'report.json', *args]
    env = {key: value for key, value in os.environ.items() if not key.startswith('PIP_')}
    env['PIP_CONFIG_FILE'] = os.devnull
    report = directory / 'report.json'
    report.unlink(missing_ok=True)
    with subprocess.Popen(command, cwd=directory, env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True) as child:
        for line in child.stdout:
            if name == 'interrupted' and line.startswith('[2/2] '):
                child.send_signal(signal.SIGINT)
        if child.wait() != expected:
            raise RuntimeError(f'{name}: expected {expected}, got {child.returncode}')
    return sanitize(json.loads(report.read_text(encoding='utf-8')), directory), shlex.join(['python', *command[1:]])


def main():
    if os.name != 'posix':
        raise SystemExit('Regeneration requires POSIX SIGINT delivery')
    sources = [subprocess.check_output(['git', 'show', f'{rev}:wheelguard.py'], cwd=ROOT)
               for rev in REVISIONS.values()]
    if sources[0] != sources[1]:
        raise RuntimeError('released and baseline producers differ')
    manifest = {
        'revisions': REVISIONS,
        'regenerate': 'python scripts/generate_fixtures.py',
        'capture': 'Both revisions run in a temporary directory with a locally built wheel and pip configuration disabled. Identical sanitized reports share one file.',
        'placeholders': 'Paths, platform, machine, tool versions and pip output use angle brackets. Python versions use 3.10.0, timestamps use midnight UTC on 2000-01-01 and durations use 0.0.',
        'examples': {},
    }
    reports = {}
    with tempfile.TemporaryDirectory() as temp:
        directory = Path(temp).resolve()
        build_wheel(directory)
        for source in sources:
            (directory / 'wheelguard.py').write_bytes(source)
            for name, (expected, args) in SCENARIOS.items():
                text, command = capture(directory, name, args, expected)
                filename = f'{name}.json'
                if reports.setdefault(filename, text) != text:
                    raise RuntimeError(f'{filename} differs across revisions')
                entry = {'command': command, 'exit': expected}
                if name == 'interrupted':
                    entry['signal'] = 'Send SIGINT to WheelGuard on the [2/2] progress line.'
                manifest['examples'][filename] = entry
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for filename, text in reports.items():
        (OUTPUT / filename).write_text(text, encoding='utf-8')
    (OUTPUT / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
