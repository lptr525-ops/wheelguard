#!/usr/bin/env python3
"""Export and compare installed distributions in WheelGuard JSON reports offline."""

import argparse
from contextlib import suppress
from collections import defaultdict
import json
from pathlib import Path
import re
import os
import sys
import tempfile


NAME = re.compile(r'[a-z0-9](?:[a-z0-9._-]*[a-z0-9])?', re.ASCII | re.I)
# PEP 440 concrete versions only, without surrounding whitespace or specifiers.
VERSION = re.compile(r'''
    v?(?:(?P<epoch>\d+)!)?(?P<release>\d+(?:\.\d+)*)
    (?:[-_.]?(?P<pre>alpha|beta|preview|pre|rc|a|b|c)[-_.]?(?P<pre_n>\d+)?)?
    (?:-(?P<implicit>\d+)|[-_.]?(?P<post>post|rev|r)[-_.]?(?P<post_n>\d+)?)?
    (?:[-_.]?(?P<dev>dev)[-_.]?(?P<dev_n>\d+)?)?
    (?:\+(?P<local>[a-z0-9]+(?:[-_.][a-z0-9]+)*))?
''', re.ASCII | re.I | re.X)


def version_key(version):
    """Comparable identity, not an ordering key. Keep the original text for pip."""
    match = VERSION.fullmatch(version) if isinstance(version, str) and len(version) <= 512 else None
    if not match:
        raise ValueError(f'invalid installed version: {version!a}')
    parts = match.groupdict()
    release = [int(n) for n in parts['release'].split('.')]
    while len(release) > 1 and not release[-1]:
        release.pop()
    public = f"{int(parts['epoch'] or 0)}!" + '.'.join(map(str, release))
    if parts['pre']:
        label = parts['pre'].lower()
        label = {'alpha': 'a', 'beta': 'b', 'c': 'rc', 'pre': 'rc', 'preview': 'rc'}.get(label, label)
        public += label + str(int(parts['pre_n'] or 0))
    if parts['implicit'] or parts['post']:
        public += '.post' + str(int(parts['implicit'] or parts['post_n'] or 0))
    if parts['dev']:
        public += '.dev' + str(int(parts['dev_n'] or 0))
    local = re.split('[-_.]', (parts['local'] or '').lower())
    return public, '.'.join(str(int(p)) if p.isdigit() else p for p in local)


def unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f'duplicate JSON key: {key!a}')
        obj[key] = value
    return obj


def reject_constant(token):
    raise ValueError(f'invalid JSON constant: {token}')


def read_rows(path):
    report = json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=unique_object,
                        parse_constant=reject_constant)
    rows = report.get('results') if isinstance(report, dict) else None
    if not isinstance(rows, list) or not rows:
        raise ValueError('expected a nonempty results array')
    for i, row in enumerate(rows):
        if not isinstance(row, dict) or any(not isinstance(row.get(k), str) or not row[k].strip()
                                           for k in ('case', 'python')):
            raise ValueError(f'results[{i}] needs case and python strings')
    return rows


def inventory(row):
    installed = row.get('installed')
    if not isinstance(installed, dict) or not installed:
        raise ValueError(f"no observed inventory for {row['case']!a} on {row['python']!a}")
    pins = {}
    for raw, version in installed.items():
        if not NAME.fullmatch(raw):
            raise ValueError(f'invalid distribution name: {raw!a}')
        name = re.sub('[-_.]+', '-', raw.lower())
        if name in pins:
            raise ValueError(f'ambiguous distribution: {name}')
        version_key(version)
        pins[name] = version
    return dict(sorted(pins.items()))


def select(rows, case, python):
    matches = [row for row in rows if row['case'] == case and
               (python is None or row['python'] == python)]
    if len(matches) != 1:
        raise ValueError(f'expected exactly one row for {case!a}, got {len(matches)}; check case and interpreter')
    return matches[0]


def diff(before, after):
    return {
        'added': {k: v for k, v in after.items() if k not in before},
        'removed': {k: v for k, v in before.items() if k not in after},
        'changed': {k: {'before': v, 'after': after[k]} for k, v in before.items()
                    if k in after and version_key(v) != version_key(after[k])},
    }


def conflicts(rows):
    observations = defaultdict(list)
    seen = set()
    for row in rows:
        identity = row['case'], row['python']
        if identity in seen:
            raise ValueError(f'duplicate case/interpreter: {identity!a}')
        seen.add(identity)
        for name, version in inventory(row).items():
            observations[name].append(dict(case=row['case'], python=row['python'], version=version))
    result = {}
    for name, pins in sorted(observations.items()):
        keys = {version_key(pin['version']) for pin in pins}
        # A public == pin also admits builds with a local suffix.
        if len({public for public, _ in keys}) > 1 or len({local for _, local in keys if local}) > 1:
            result[name] = sorted(pins, key=lambda p: (p['case'], p['python']))
    return result


def render(command, data):
    if command == 'export':
        return ''.join(f'{name}=={v}\n' for name, v in data.items())
    if command == 'conflicts':
        return ''.join(f"{name}=={pin['version']}  case={pin['case']!a} python={pin['python']!a}\n"
                       for name, pins in data.items() for pin in pins) or 'No conflicting pins.\n'
    lines = [f'{sign} {name}=={v}\n' for sign, group in [('+', 'added'), ('-', 'removed')]
             for name, v in data[group].items()]
    lines.extend(f"~ {name}: {v['before']} -> {v['after']}\n" for name, v in data['changed'].items())
    return ''.join(lines) or 'No inventory changes.\n'


def save(path, text, inputs):
    if path.is_symlink() or (path.exists() and (not path.is_file() or any(path.samefile(p) for p in inputs))):
        raise ValueError('output must be a regular file distinct from input reports')
    with tempfile.TemporaryDirectory(dir=path.absolute().parent) as directory:
        temp = Path(directory) / 'output'
        temp.write_bytes(text.encode('utf-8'))
        temp.replace(path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for cmd, help_text in [('export', 'write pip constraints'), ('diff', 'compare observed inventories'),
                           ('conflicts', 'find incompatible pins across rows')]:
        sub = commands.add_parser(cmd, help=help_text, allow_abbrev=False)
        sub.add_argument('report', type=Path)
        sub.add_argument('--python', help='exact interpreter string (left side for diff)')
        sub.add_argument('--json', action='store_true', help='emit JSON instead of text')
        sub.add_argument('-o', '--output', type=Path, help='replace this output file instead of printing')
        if cmd != 'conflicts':
            sub.add_argument('--case', required=True, help='exact case label (left side for diff)')
        if cmd == 'diff':
            sub.add_argument('--against', type=Path, help='second report (default: same report)')
            sub.add_argument('--other-case', required=True)
            sub.add_argument('--other-python', help='right interpreter (default: --python)')
    args = parser.parse_args(argv)
    try:
        inputs = [args.report]
        rows = read_rows(args.report)
        if args.command == 'conflicts':
            selected = [r for r in rows if args.python is None or r['python'] == args.python]
            if not selected:
                raise ValueError('no rows for requested interpreter')
            data = conflicts(selected)
        else:
            left = inventory(select(rows, args.case, args.python))
            if args.command == 'export':
                data = left
            else:
                if args.against is not None:
                    inputs.append(args.against)
                    rows = read_rows(args.against)
                interpreter = args.python if args.other_python is None else args.other_python
                data = diff(left, inventory(select(rows, args.other_case, interpreter)))
        text = json.dumps(data, indent=2, sort_keys=True) + '\n' if args.json else render(args.command, data)
        if args.output is None:
            try:
                sys.stdout.write(text)
                sys.stdout.flush()
            except OSError:
                # Avoid another failed flush at shutdown overriding argparse's exit code.
                if sys.stdout is sys.__stdout__:
                    with suppress(OSError):
                        # Python 3.14 argparse probes stdout while formatting errors.
                        with open(os.devnull, 'wb') as sink:
                            os.dup2(sink.fileno(), sys.stdout.fileno())
                raise
        else:
            save(args.output, text, inputs)
    except (ValueError, OSError, RecursionError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == '__main__':
    sys.exit(main())
