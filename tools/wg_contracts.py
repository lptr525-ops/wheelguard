#!/usr/bin/env python3
"""Gate a WheelGuard JSON report on integrity, success and required coverage."""

import argparse
from collections import Counter
from datetime import datetime
import json
import math
from pathlib import Path
import re
import sys


EARLY = ('venv', 'install', 'inventory')
FAILURES = EARLY + ('check', 'import', 'cleanup')
MINOR = r'(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)'
VERSION = MINOR + r'\.(?:0|[1-9][0-9]*)(?:(?:a|b|rc)[0-9]+)?'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f'duplicate JSON key {key!a}')
        result[key] = value
    return result


def finite_float(value):
    number = float(value)
    require(math.isfinite(number), 'non-finite JSON number')
    return number


def load_report(source):
    data = sys.stdin.buffer.read() if source == '-' else Path(source).read_bytes()
    return json.loads(data.decode('utf-8'), object_pairs_hook=unique_object,
                      parse_float=finite_float, parse_constant=finite_float)


def text(value):
    return isinstance(value, str) and bool(value) and value == value.strip() and '\0' not in value


def module(name):
    return text(name) and all(part.isidentifier() for part in name.split('.'))


def label(name):
    return text(name) and '=' not in name


def names(values, field, valid=text):
    require(isinstance(values, list) and values and all(map(valid, values)),
            f'{field}: expected a nonempty list of valid names')
    require(len(set(values)) == len(values), f'{field}: duplicate name')
    return set(values)


def duration(value, field):
    require((type(value) is int or type(value) is float and math.isfinite(value))
            and value >= 0, f'{field}: expected finite nonnegative seconds')


def project_key(name):
    return re.sub(r'[-_.]+', '-', name.lower())


def release_key(version):
    # A numeric hyphen suffix denotes a post-release, not another release part.
    match = re.fullmatch(
        r'v?(?:(\d+)!)?(\d+(?:\.\d+)*)'
        r'(?:[._-]?(alpha|beta|preview|pre|rc|a|b|c)[._-]?(\d*))?'
        r'(?:-(\d+)|[._-]?(?:post|rev|r)[._-]?(\d*))?'
        r'(?:[._-]?dev[._-]?(\d*))?(?:\+([a-z0-9]+(?:[._-][a-z0-9]+)*))?',
        version.lower(), re.ASCII)
    if not match:
        return version
    epoch, release, pre, serial, implicit, post, dev, local = match.groups()

    def number(value):
        return None if value is None else value.lstrip('0') or '0'

    parts = [number(n) for n in release.split('.')]
    while len(parts) > 1 and parts[-1] == '0':
        parts.pop()
    pre = {'alpha': 'a', 'beta': 'b', 'preview': 'rc', 'pre': 'rc', 'c': 'rc'}.get(pre, pre)
    build = [number(n) if n.isdigit() else n for n in re.split(r'[._-]', local or '')]
    return number(epoch or '0'), parts, pre, number(serial), number(implicit or post), number(dev), build


def inventory(row, path, wheel):
    packages = row.get('installed')
    version = row.get('python_version')
    require(isinstance(packages, dict) and 'python_version' in row,
            f'{path}: expected installed object and python_version')
    if row['stage'] in EARLY:
        require(version is None and not packages, f'{path}: unexpected inventory before check')
        return
    require(text(version) and re.fullmatch(VERSION, version), f'{path}.python_version: invalid')
    require(packages, f'{path}.installed: empty inventory')
    seen = {}
    for name, release in packages.items():
        require(re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9_.-]*[A-Za-z0-9])?', name)
                and text(release) and release.isprintable() and not re.search(r'\s', release),
                f'{path}.installed: invalid distribution name or version for {name!a}')
        normalized = project_key(name)
        require(normalized not in seen, f'{path}.installed: duplicate distribution {name!a}')
        seen[normalized] = release
    if row['status'] == 'pass':
        fields = re.split(r'[/\\]', wheel)[-1][:-4].split('-')
        require(len(fields) in (5, 6) and all(fields), 'invalid wheel filename')
        project = project_key(fields[0])
        require(project in seen and release_key(seen[project]) == release_key(fields[1]),
                f'{path}.installed: expected {project}=={fields[1]} from wheel')


def plan(run):
    require(isinstance(run, dict), 'expected run object')
    interpreters = names(run.get('interpreters'), 'run.interpreters')
    cases = names(run.get('cases'), 'run.cases', label)
    duration(run.get('timeout'), 'run.timeout')
    require(0 < run['timeout'] <= 2147483 and type(run.get('no_index')) is bool,
            'invalid run.timeout or run.no_index')
    links = run.get('find_links')
    require(isinstance(links, list) and all(
        isinstance(link, str) and link.strip() and '\0' not in link for link in links),
        'invalid run.find_links')
    require(text(run.get('platform')) and isinstance(run.get('machine'), str)
            and text(run.get('host_python')) and re.fullmatch(VERSION, run['host_python']),
            'invalid run platform, machine or host_python')
    stamp = run.get('started_at')
    require(text(stamp) and re.fullmatch(
        r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}'
        r'(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])', stamp),
        'run.started_at: expected timestamp with timezone')
    try:
        datetime.fromisoformat(stamp.replace('Z', '+00:00'))
    except ValueError:
        raise ValueError('run.started_at: invalid date or time') from None
    return interpreters, cases


def check_summary(summary, planned, completed, failures):
    require(isinstance(summary, dict), 'expected summary object')
    failed = sum(failures.values())
    expected = dict(planned=planned, completed=completed, passed=completed - failed,
                    failed=failed, remaining=planned - completed)
    for key, count in expected.items():
        require(type(summary.get(key)) is int and summary[key] == count,
                f'summary.{key}: expected {count}')
    by_stage = summary.get('failures_by_stage')
    require(by_stage == dict(failures) and all(type(n) is int for n in by_stage.values()),
            'summary.failures_by_stage does not match results')
    duration(summary.get('seconds'), 'summary.seconds')
    require(summary.get('interrupted') is False, 'summary.interrupted must be false')


def validate(report, *, imports=(), cases=(), pythons=(), require_plan=False):
    """Raise ValueError for invalid evidence; return unmet gate conditions otherwise."""
    require(isinstance(report, dict), 'expected report object')
    require(text(report.get('wheel')) and report['wheel'].endswith('.whl'), 'invalid wheel path')
    modules = names(report.get('imports'), 'imports', module)
    rows = report.get('results')
    require(isinstance(rows, list) and rows, 'results: expected at least one completed case')
    versioned = bool({'schema_version', 'summary', 'run'} & report.keys())
    if versioned:
        require(type(report.get('schema_version')) is int and report['schema_version'] == 1,
                'missing or unsupported schema_version')
        planned_python, planned_cases = plan(report.get('run'))
    else:
        require(not require_plan, 'legacy report has no declared plan')

    receipts = any(isinstance(row, dict) and 'import_checks' in row for row in rows)
    seen = set()
    requirements = {}
    versions = {}
    interpreters = set()
    failures = Counter()
    issues = []
    for index, row in enumerate(rows):
        path = f'results[{index}]'
        require(isinstance(row, dict), f'{path}: expected object')
        python, case = row.get('python'), row.get('case')
        require(text(python) and label(case), f'{path}: invalid python or case')
        identity = python, case
        require(identity not in seen, f'{path}: duplicate result {identity!a}')
        seen.add(identity)
        interpreters.add(python)
        if versioned:
            require(python in planned_python and case in planned_cases,
                    f'{path}: unplanned result {identity!a}')
        spec = row.get('requirement')
        require(spec == '' or text(spec) and not spec.startswith(
            ('-', '=', '<', '>', '!', '~=', ';', '@')), f'{path}: invalid requirement')
        require(requirements.setdefault(case, spec) == spec, f'{path}: inconsistent requirement')
        duration(row.get('seconds'), path + '.seconds')
        status, stage = row.get('status'), row.get('stage')
        require((status == 'pass' and stage == 'complete') or (status == 'fail' and stage in FAILURES),
                f'{path}: invalid status/stage')
        inventory(row, path, report['wheel'])
        version = row['python_version']
        if version:
            require(versions.setdefault(python, version) == version, f'{path}: python_version changed')
        require(isinstance(row.get('details'), str), f'{path}: expected details string')
        if receipts and stage in ('import', 'cleanup', 'complete'):
            checks = row.get('import_checks')
            require(isinstance(checks, list) and all(isinstance(c, dict) for c in checks),
                    f'{path}: expected import_checks list')
            checked = [c.get('module') for c in checks]
            expected = report['imports']
            if stage == 'import':
                require(len(checked) < len(expected), f'{path}: import failure after all checks')
                expected = expected[:len(checked)]
            require(checked == expected, f'{path}: inconsistent import_checks')
        elif 'import_checks' in row:
            raise ValueError(f'{path}: unexpected import_checks before import')
        if status == 'pass':
            require(row['details'] == 'Imported ' + ', '.join(report['imports']),
                    f'{path}: import details disagree with imports')
        else:
            failures[stage] += 1
            issues.append(f'{identity!a} failed at {stage}')

    # Unique identities plus membership and cardinality prove full coverage
    # without materializing an untrusted Cartesian product.
    if versioned:
        total = len(planned_python) * len(planned_cases)
        check_summary(report.get('summary'), total, len(rows), failures)
    else:
        total = len(interpreters) * len(requirements)
    require(len(rows) == total, f'incomplete matrix: {len(rows)} of {total} results')
    for field, requested, actual, valid in (
        ('import', imports, modules, module), ('case', cases, requirements, label),
        ('python', pythons, set(versions.values()) | {'.'.join(v.split('.')[:2]) for v in versions.values()},
         lambda v: text(v) and re.fullmatch(MINOR + '|' + VERSION, v)),
    ):
        for item in requested:
            require(valid(item), f'invalid required {field}: {item!a}')
            if item not in actual:
                issues.append(f'missing required {field}: {item!a}')
    return issues


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('report', help='JSON file or - for stdin')
    parser.add_argument('--require-plan', action='store_true', help='reject unversioned reports')
    for field, example in [('import', 'pkg.core'), ('case', 'baseline'), ('python', '3.12 or 3.12.1')]:
        parser.add_argument('--require-' + field, action='append', default=[], metavar='VALUE',
                            help=f'require {field} coverage (e.g. {example}; repeatable)')
    args = parser.parse_args(argv)
    try:
        report = load_report(args.report)
        issues = validate(report, imports=args.require_import, cases=args.require_case,
                          pythons=args.require_python, require_plan=args.require_plan)
    except (OSError, ValueError, RecursionError) as exc:
        print(f'Invalid WheelGuard input: {exc}', file=sys.stderr)
        return 2
    if issues:
        for issue in issues:
            print(issue, file=sys.stderr)
        return 1
    scope = 'declared' if 'run' in report else 'inferred legacy'
    print(f"{len(report['results'])} passed ({scope} matrix)")
    return 0


if __name__ == '__main__':
    sys.exit(main())
