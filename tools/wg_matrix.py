#!/usr/bin/env python3
"""Run named WheelGuard tests from a JSON plan. Use trusted plans and wheels only."""

import argparse
from collections import Counter
from itertools import product
import json
import math
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile


CLI = Path(__file__).resolve().parents[1] / 'wheelguard.py'
OPTIONS = {'imports', 'pythons', 'cases', 'no_index', 'find_links', 'timeout'}


def unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f'duplicate JSON key: {key!r}')
        obj[key] = value
    return obj


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=unique_object)


def fields(obj, allowed, where):
    if not isinstance(obj, dict):
        raise ValueError(f'{where}: expected an object')
    unknown = obj.keys() - allowed
    if unknown:
        raise ValueError(f'{where}: unknown fields: {sorted(unknown)}')


def text(value, where, *, empty=False):
    if (not isinstance(value, str) or not (empty or value) or value != value.strip()
            or not value.isprintable()):
        raise ValueError(f'{where}: invalid string {value!r}')
    return value


def strings(values, where, *, empty=False):
    if not isinstance(values, list) or not (values or empty):
        raise ValueError(f'{where}: expected a list of strings')
    for item in values:
        text(item, where)
    if len(set(values)) != len(values):
        raise ValueError(f'{where}: duplicate entry')
    return values


def case_requirement(value):
    # Match wheelguard._case_requirement in the child's inherited working directory.
    # Keep URLs, direct references and markers intact even if they contain slashes.
    if os.path.isabs(value):
        return value
    explicit = value in ('.', '..') or value.startswith(('./', '../', '~/'))
    if os.name == 'nt':
        explicit |= value.startswith(('.\\', '..\\', '~\\'))
    if not explicit:
        if ':' in value or ';' in value or ' @ ' in value:
            return value
        archives = ('.whl', '.zip', '.tar.gz', '.tar.bz2', '.tar.xz', '.tgz')
        if not os.path.dirname(value) and not (value.endswith(archives) and Path(value).is_file()):
            return value
    try:
        return str(Path(value).expanduser().absolute())
    except RuntimeError as exc:
        raise ValueError(f'cannot expand case path: {value!r}') from exc


def options(obj, base, where):
    fields(obj, OPTIONS, where)
    result = dict(obj)
    if 'imports' in obj:
        for module in strings(obj['imports'], f'{where}.imports'):
            if not all(part.isidentifier() for part in module.split('.')):
                raise ValueError(f'{where}: invalid import {module!r}')
    if 'pythons' in obj:
        names = strings(obj['pythons'], f'{where}.pythons')
        for name in names:
            if name.startswith('-') or os.path.basename(name) in ('', '.', '..'):
                raise ValueError(f'{where}: invalid interpreter {name!r}')
        # Keep bare executable names for PATH lookup and preserve venv symlinks.
        result['pythons'] = [str(base / name) if os.path.dirname(name) else name
                             for name in names]
        if len(set(result['pythons'])) != len(names):
            raise ValueError(f'{where}: duplicate interpreter path')
    if 'cases' in obj:
        cases = obj['cases']
        if not isinstance(cases, dict) or not cases:
            raise ValueError(f'{where}.cases: expected a nonempty object')
        result['cases'] = {}
        for label, requirement in cases.items():
            text(label, f'{where}.cases')
            text(requirement, f'{where}.cases.{label}', empty=True)
            if '=' in label or requirement.startswith(('-', '=', '<', '>', '!', '~=', ';', '@')):
                raise ValueError(f'{where}: invalid case {label!r}')
            result['cases'][label] = case_requirement(requirement)
    if 'no_index' in obj and type(obj['no_index']) is not bool:
        raise ValueError(f'{where}.no_index: expected a boolean')
    if 'find_links' in obj:
        paths = strings(obj['find_links'], f'{where}.find_links', empty=True)
        result['find_links'] = []
        for path in paths:
            directory = base / path
            if not directory.is_dir():
                raise ValueError(f'{where}: not a directory: {directory}')
            result['find_links'].append(str(directory))
    if 'timeout' in obj:
        limit = obj['timeout']
        if type(limit) not in (float, int) or not math.isfinite(limit) or limit <= 0:
            raise ValueError(f'{where}.timeout: expected a positive finite number')
        if limit > 2147483:
            raise ValueError(f'{where}.timeout: must not exceed 2147483 seconds')
    return result


def load_plan(path):
    plan = read_json(path)
    fields(plan, {'defaults', 'tests'}, 'plan')
    tests = plan.get('tests')
    if not isinstance(tests, dict) or not tests:
        raise ValueError('tests: expected a nonempty object')
    base = path.absolute().parent
    defaults = dict(pythons=[sys.executable], cases={'baseline': ''}, no_index=True,
                    find_links=[], timeout=120)
    defaults.update(options(plan.get('defaults', {}), base, 'defaults'))
    jobs = []
    for name, test in tests.items():
        text(name, 'test name')
        fields(test, OPTIONS | {'wheel'}, name)
        wheel = base / text(test.get('wheel'), f'{name}.wheel')
        if wheel.suffix != '.whl' or not wheel.is_file():
            raise ValueError(f'{name}: expected an existing .whl file: {wheel}')
        overrides = {k: v for k, v in test.items() if k != 'wheel'}
        settings = defaults | options(overrides, base, name)
        if 'imports' not in settings:
            raise ValueError(f'{name}: missing imports')
        jobs.append(dict(name=name, wheel=str(wheel), **settings))
    return jobs


def size(job):
    return len(job['pythons']) * len(job['cases'])


def command(job, report):
    args = [sys.executable, '-I', str(CLI), job['wheel'], '--json', str(report),
            '--timeout', str(job['timeout'])]
    if job['no_index']:
        args.append('--no-index')
    for directory in job['find_links']:
        args.extend(['--find-links', directory])
    for module in job['imports']:
        args.extend(['--import', module])
    for python in job['pythons']:
        args.append(f'--python={python}')
    for label, requirement in job['cases'].items():
        args.append(f'--case={label}={requirement}')
    return args


def checked_rows(job, data, code):
    if (not isinstance(data, dict) or data.get('wheel') != job['wheel']
            or data.get('imports') != job['imports'] or not isinstance(data.get('results'), list)):
        raise ValueError('unexpected WheelGuard report header')
    # Reject non-finite numbers before a bad row can spoil the aggregate JSON.
    json.dumps(data, allow_nan=False)
    expected = set(product(job['pythons'], job['cases']))
    rows = data['results']
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('expected a result object')
        key = (text(row.get('python'), 'python'), text(row.get('case'), 'case'))
        if key not in expected or row.get('requirement') != job['cases'][key[1]]:
            raise ValueError(f'unexpected or duplicate result: {key!r}')
        expected.remove(key)
        if row.get('status') not in ('pass', 'fail'):
            raise ValueError(f'invalid status for {key!r}')
        stage = text(row.get('stage'), 'stage')
        if (stage == 'complete') != (row['status'] == 'pass'):
            raise ValueError(f'inconsistent stage and status for {key!r}')
    if expected:
        raise ValueError(f'missing results: {sorted(expected)}')
    if code != int(any(row['status'] == 'fail' for row in rows)):
        raise ValueError(f'WheelGuard exit {code} disagrees with report')
    return rows


def run_job(job):
    result = dict(name=job['name'], wheel=job['wheel'], imports=job['imports'], results=[])
    try:
        with tempfile.TemporaryDirectory(prefix='wg-matrix-') as tmp:
            report = Path(tmp) / 'report.json'
            child = subprocess.run(command(job, report), stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            result['exit_code'] = child.returncode
            if child.returncode not in (0, 1):
                raise ValueError(f'WheelGuard exited {child.returncode}')
            result['results'] = checked_rows(job, read_json(report), child.returncode)
    except (ValueError, OSError, RecursionError, OverflowError) as exc:
        result['error'] = str(exc)
        if 'exit_code' in result:
            result['output'] = child.stdout[-4096:].decode('utf-8', 'replace').strip()
    return result


def execute(jobs):
    results = []
    failures = Counter()
    passed = 0
    for job in jobs:
        print(f"[{job['name']}] {job['wheel']}", flush=True)
        result = run_job(job)
        results.append(result)
        if 'error' in result:
            print(f"  ERROR {result['error']}\n{result.get('output', '')}", file=sys.stderr)
        for row in result['results']:
            print(f"  {row['python']} / {row['case']}: {row['status']} ({row['stage']})")
            if row['status'] == 'pass':
                passed += 1
            else:
                failures[row['stage']] += 1
                print(f"    {row.get('details', '')}")
    planned = sum(size(job) for job in jobs)
    failed = sum(failures.values())
    summary = dict(planned=planned, passed=passed, failed=failed, unreported=planned - passed - failed,
                   errors=sum('error' in result for result in results), failures_by_stage=dict(failures))
    print(f"{passed} passed, {failed} failed, {summary['unreported']} unreported, "
          f"{summary['errors']} test errors")
    return dict(summary=summary, tests=results)


def check_destination(path, plan, jobs):
    if not path.parent.is_dir() or path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError(f'invalid report destination: {path}')
    inputs = [plan, CLI, Path(__file__), *(Path(job['wheel']) for job in jobs)]
    for job in jobs:
        inputs.extend(Path(req) for req in job['cases'].values() if os.path.isabs(req))
        for python in job['pythons']:
            executable = shutil.which(python)
            if executable:
                inputs.append(Path(executable))
    if path.exists() and any(src.exists() and path.samefile(src) for src in inputs):
        raise ValueError('report would overwrite an input file')


def save(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        name = Path(tmp.name)
    try:
        name.write_text(json.dumps(data, indent=2, allow_nan=False) + '\n', encoding='utf-8')
        name.replace(path)
    finally:
        name.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('plan', type=Path)
    parser.add_argument('--only', action='append', metavar='NAME', help='select a test (repeatable)')
    parser.add_argument('--dry-run', action='store_true', help='print expanded JSON without running tests')
    parser.add_argument('--json', type=Path, metavar='FILE', help='save aggregate report or dry-run preview')
    args = parser.parse_args(argv)
    try:
        jobs = load_plan(args.plan)
        if args.json:
            check_destination(args.json, args.plan, jobs)
        if args.only:
            unknown = set(args.only) - {job['name'] for job in jobs}
            if unknown:
                raise ValueError(f'unknown tests: {sorted(unknown)}')
            jobs = [job for job in jobs if job['name'] in args.only]
    except (OSError, ValueError, OverflowError, RecursionError) as exc:
        parser.error(str(exc))
    if args.dry_run:
        data = dict(planned=sum(size(job) for job in jobs), tests=jobs)
        print(json.dumps(data, indent=2))
        code = 0
    else:
        data = execute(jobs)
        code = int(bool(data['summary']['failed'] or data['summary']['errors']))
    if args.json:
        try:
            save(args.json, data)
        except (OSError, ValueError) as exc:
            print(f'Cannot write JSON report: {exc}', file=sys.stderr)
            return 1
    return code


if __name__ == '__main__':
    sys.exit(main())
