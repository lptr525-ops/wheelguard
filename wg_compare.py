#!/usr/bin/env python3
"""Gate a release by comparing two existing WheelGuard JSON reports offline."""

import argparse
from collections import Counter
import json
from pathlib import Path, PureWindowsPath
import re
import sys


OUTCOMES = ('regression', 'recovery', 'still_failing', 'still_passing',
            'missing', 'added_pass', 'added_fail')
BLOCKING = {'regression', 'missing', 'added_fail'}
EARLY_STAGES = {'venv', 'install', 'inventory'}
STAGES = EARLY_STAGES | {'check', 'import', 'cleanup', 'complete'}
DIST_NAME = re.compile(r'[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?')


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'duplicate JSON key {key!r}')
        result[key] = value
    return result


def reject_constant(value):
    raise ValueError(f'invalid JSON number {value}')


def text(obj, key, where, *, empty=False):
    value = obj.get(key)
    if not isinstance(value, str) or not (value.strip() or (empty and value == '')):
        raise ValueError(f'{where}.{key}: expected a string' if empty else
                         f'{where}.{key}: expected a nonempty string')
    return value


def canonical(name):
    return re.sub(r'[-_.]+', '-', name).lower()


def inventory(row, where):
    version = row.get('python_version')
    packages = row.get('installed')
    if not isinstance(packages, dict) or 'python_version' not in row:
        raise ValueError(f'{where}: expected installed object and python_version')
    if row['stage'] in EARLY_STAGES:
        if packages or version is not None:
            raise ValueError(f'{where}: unexpected inventory at {row["stage"]}')
        return None
    text(row, 'python_version', where)
    normalized = {}
    for name in packages:
        key = canonical(name)
        if not DIST_NAME.fullmatch(name):
            raise ValueError(f'{where}.installed: invalid distribution {name!r}')
        if key in normalized:
            raise ValueError(f'{where}.installed: ambiguous distribution {name!r}')
        normalized[key] = text(packages, name, where + '.installed')
    return normalized


def index_report(report):
    if not isinstance(report, dict):
        raise ValueError('expected a report object')
    wheel = PureWindowsPath(text(report, 'wheel', 'report')).name
    fields = wheel[:-4].split('-')
    if (not wheel.endswith('.whl') or len(fields) not in (5, 6)
            or not all(fields) or not DIST_NAME.fullmatch(fields[0])
            or not re.match(r'[vV]?[0-9]', fields[1])
            or (len(fields) == 6 and not re.match(r'[0-9]', fields[2]))):
        raise ValueError('expected a standard wheel filename ending in .whl')
    imports = report.get('imports')
    if not isinstance(imports, list) or not imports or not all(
            isinstance(name, str) and all(part.isidentifier() for part in name.split('.'))
            for name in imports):
        raise ValueError('expected nonempty imports array of module names')
    results = report.get('results')
    if not isinstance(results, list) or not results:
        raise ValueError('expected nonempty results array')
    rows = {}
    for i, row in enumerate(results):
        where = f'results[{i}]'
        if not isinstance(row, dict):
            raise ValueError(f'{where}: expected an object')
        key = (text(row, 'python', where), text(row, 'case', where))
        if key in rows:
            raise ValueError(f'{where}: duplicate python/case {key!r}')
        text(row, 'requirement', where, empty=True)
        stage = text(row, 'stage', where)
        status = row.get('status')
        if (stage not in STAGES or status not in ('pass', 'fail')
                or (status == 'pass') != (stage == 'complete')):
            raise ValueError(f'{where}: inconsistent status/stage')
        rows[key] = dict(row, installed=inventory(row, where))
    return wheel, Counter(imports), rows


def load(path):
    try:
        data = json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=unique_keys,
                          parse_constant=reject_constant)
        return index_report(data)
    except (OSError, ValueError, RecursionError) as exc:
        raise ValueError(f'{path}: {exc}') from exc


def outcome(before, after):
    if not after:
        return 'missing'
    if not before:
        return 'added_' + after['status']
    if before['status'] != after['status']:
        return 'regression' if after['status'] == 'fail' else 'recovery'
    return 'still_passing' if after['status'] == 'pass' else 'still_failing'


def snapshot(row):
    if row is None:
        return None
    return {k: row[k] for k in ('status', 'stage', 'requirement', 'python_version')}


def compare(baseline, candidate, *, fail_on_drift=False, fail_on_failure=False):
    old_wheel, old_imports, old_rows = baseline
    new_wheel, new_imports, new_rows = candidate
    old_project, new_project = (canonical(w[:-4].partition('-')[0])
                                for w in (old_wheel, new_wheel))
    removed = sorted((old_imports - new_imports).elements())
    added = sorted((new_imports - old_imports).elements())
    blockers = []
    if old_project != new_project:
        blockers.append('project_changed')
    if removed:
        blockers.append('imports_removed')
    results = []
    counts = dict.fromkeys(OUTCOMES, 0)
    for python, case in sorted(old_rows.keys() | new_rows.keys()):
        before = old_rows.get((python, case))
        after = new_rows.get((python, case))
        status = outcome(before, after)
        counts[status] += 1
        reasons = [status] if status in BLOCKING else []
        if fail_on_failure and status == 'still_failing':
            reasons.append('still_failing')
        changes = None
        python_changed = None
        if before and after:
            if before['requirement'] != after['requirement']:
                reasons.append('requirement_changed')
            old, new = before['installed'], after['installed']
            if old is not None and new is not None:
                python_changed = before['python_version'] != after['python_version']
                changes = [{'name': name, 'before': old.get(name), 'after': new.get(name)}
                           for name in sorted(old.keys() | new.keys())
                           if old.get(name) != new.get(name)]
                if fail_on_drift and (python_changed or changes):
                    reasons.append('version_drift')
        results.append(dict(python=python, case=case, outcome=status, before=snapshot(before),
                            after=snapshot(after), python_changed=python_changed,
                            packages=changes, blockers=reasons))
    return dict(passed=not blockers and not any(r['blockers'] for r in results),
                baseline=old_wheel, candidate=new_wheel, blockers=blockers,
                imports=dict(added=added, removed=removed), counts=counts, results=results)


def describe(row):
    if row is None:
        return 'absent'
    version = json.dumps(row['python_version']) if row['python_version'] else 'unknown'
    return (f"{row['status']} at {json.dumps(row['stage'])} "
            f"(Python {version}, requirement={json.dumps(row['requirement'])})")


def human(diff):
    print(f"{json.dumps(diff['baseline'])} -> {json.dumps(diff['candidate'])}")
    for kind, names in diff['imports'].items():
        if names:
            print(f'Imports {kind}: {json.dumps(names)}')
    for reason in diff['blockers']:
        print(f'BLOCK: {reason}')
    for row in diff['results']:
        print(f"[{json.dumps(row['python'])} / {json.dumps(row['case'])}] {row['outcome']}: "
              f"{describe(row['before'])} -> {describe(row['after'])}")
        if row['packages'] is None:
            print('  Inventory not comparable')
        else:
            for change in row['packages']:
                print(f"  {json.dumps(change['name'])}: {json.dumps(change['before'])}"
                      f" -> {json.dumps(change['after'])}")
        if row['blockers']:
            print('  BLOCK: ' + ', '.join(row['blockers']))
    print(('PASS' if diff['passed'] else 'FAIL') + ': ' + ', '.join(
        f'{n} {kind}' for kind, n in diff['counts'].items() if n))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('baseline', type=Path)
    parser.add_argument('candidate', type=Path)
    parser.add_argument('--json', action='store_true', help='write comparison JSON to stdout')
    parser.add_argument('--fail-on-drift', action='store_true',
                        help='also block Python or installed distribution changes')
    parser.add_argument('--fail-on-failure', action='store_true',
                        help='also block failures already present in the baseline')
    args = parser.parse_args(argv)
    try:
        diff = compare(load(args.baseline), load(args.candidate),
                       fail_on_drift=args.fail_on_drift, fail_on_failure=args.fail_on_failure)
    except ValueError as exc:
        print(f'Cannot compare: {exc}', file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(diff, indent=2))
    else:
        human(diff)
    return int(not diff['passed'])


if __name__ == '__main__':
    sys.exit(main())
