"""Group failed WheelGuard cases by observed signal, without running the wheel."""

import argparse
import json
from pathlib import Path
import re
import sys


FALLBACK = {
    'venv': 'Check venv and ensurepip availability and temporary directory access.',
    'install': 'Inspect the pip log and compare available artifacts with the requirements.',
    'inventory': 'Inspect metadata collection output for missing or invalid inventory JSON.',
    'check': 'Inspect pip check output and compare it with the installed versions.',
    'import': 'Read the full traceback and compare the inventory with a passing case.',
    'cleanup': 'Check temporary directory permissions and open files before retrying.',
}

# Match whole diagnostic lines. Install and check can print several lines after the error.
RULES = {
    'venv': [
        ('interpreter-unavailable', r'interpreter not found or not executable: .+',
         'Verify the requested executable path and execute permissions.'),
    ],
    'install': [
        ('unsupported-wheel', r'ERROR: .+\.whl is not a supported wheel on this platform\.',
         'Compare the wheel tags with the interpreter, ABI and platform tags.'),
        ('python-requirement', r'ERROR: Package .+ requires a different Python: .+',
         'Compare Requires-Python with the selected interpreter version.'),
        ('resolver-conflict', r'ERROR: (?:ResolutionImpossible(?:: .+)?|Cannot install .+ because these package versions have conflicting dependencies\.)',
         'Compare the conflicting requirements in the resolver log with the case pin.'),
        ('no-matching-distribution', r'ERROR: (?:No matching distribution found for|Could not find a version that satisfies the requirement) .+',
         'Check the configured package sources, version constraints and compatible wheel tags.'),
    ],
    'check': [
        ('missing-requirement', r'\S+ \S+ requires .+, which is not installed\.',
         'Compare the missing requirement with the inventory and dependency markers.'),
        ('version-conflict', r'\S+ \S+ has requirement .+, but you have .+\.',
         'Compare the installed version with the declared requirement and case pin.'),
    ],
    'import': [
        ('numpy-size-mismatch', r'ValueError: numpy\.(?:dtype|ndarray|ufunc) size changed, may indicate binary incompatibility\. Expected \d+ from C header, got \d+ from PyObject',
         'Check the extension build headers against runtime NumPy. Compare with a passing build.'),
        ('numpy-multiarray', r'ImportError: numpy\._?core\.multiarray failed to import',
         'Inspect earlier loader messages and test NumPy separately in the same environment.'),
        ('numpy-array-api', r'AttributeError: _ARRAY_API not found',
         'Check the extension NumPy API requirements against the installed version.'),
        ('module-not-found', r"ModuleNotFoundError: No module named '[^']+'(?:; '[^']+' is not a package)?",
         'Check the missing module name, package contents and optional dependencies.'),
        ('name-not-importable', r"ImportError: cannot import name '[^']+' from .+",
         'Check exports in the installed version and look for circular imports.'),
        ('native-loader', r'(?:ImportError|OSError): (?:DLL load failed while importing .+|dlopen\(.+|.+: (?:undefined symbol: .+|cannot open shared object file: .+))',
         'Check native library availability, architecture and exported symbols.'),
    ],
}


def classify(stage, details, imports=None):
    """Return category, evidence line and next step for one failed case."""
    lines = [line.strip() for line in details.splitlines() if line.strip()]
    first = lines[0] if lines else ''
    if stage == 'import':
        prefix, sep, reason = first.partition(': ')
        # Legacy reports may omit imports. Avoid treating exception names as modules.
        if isinstance(imports, list):
            requested = prefix in imports
        else:
            requested = (all(part.isidentifier() for part in prefix.split('.'))
                         and not prefix.endswith(('Error', 'Exception', 'Warning', 'SystemExit', 'KeyboardInterrupt')))
        if sep and requested:
            first = reason
    if stage != 'cleanup' and re.fullmatch(r'timed out after \d+(?:\.\d+)?(?:e[+-]?\d+)?s', first):
        return 'timeout', lines[0], 'Check partial output and stage duration before raising the timeout.'
    # The runner emits a literal backslash-n before partial smoke-test output.
    if stage == 'import' and first.partition(r'\n')[0] == 'process exited before import completed':
        return 'early-exit', lines[0], 'Check for import-time exits before the smoke test marker.'
    if stage != 'cleanup' and re.fullmatch(
            r'exit -[1-9]\d*|terminated by (?:SIG[A-Z0-9]+|unknown signal) \(signal [1-9]\d*\)', first):
        return 'negative-exit', lines[0], 'Check OS process logs and signal information on POSIX.'
    candidates = lines
    if stage == 'import':
        # Only step back over contiguous dyld continuation lines, never a traceback.
        end = len(lines)
        while end and lines[end - 1].startswith(('Referenced from:', 'Reason:')):
            end -= 1
        if end and lines[end - 1].startswith(('ImportError: dlopen(', 'OSError: dlopen(')):
            candidates = lines[end - 1:end]
        else:
            candidates = lines[-1:]
    for category, pattern, action in RULES.get(stage, ()):
        for line in reversed(candidates):
            if re.fullmatch(pattern, line):
                return category, line, action
    return 'unclassified', lines[-1] if lines else None, FALLBACK[stage]


def validate_row(row, location):
    if not isinstance(row, dict):
        raise ValueError(f'{location}: expected an object')
    for key in ('case', 'stage', 'status', 'details'):
        if not isinstance(row.get(key), str) or (key != 'details' and not row[key].strip()):
            raise ValueError(f'{location}: invalid {key}')
    for key in ('python', 'python_version'):
        if row.get(key) is not None and not isinstance(row[key], str):
            raise ValueError(f'{location}: invalid {key}')
    valid = ('complete',) if row['status'] == 'pass' else FALLBACK
    if row['status'] not in ('pass', 'fail') or row['stage'] not in valid:
        raise ValueError(f'{location}: invalid status/stage combination')


def summarize(report):
    if not isinstance(report, dict) or ('runs' in report) == ('results' in report):
        raise ValueError('expected one report with results or a benchmark with runs')
    runs = report.get('runs', [report])
    if not isinstance(runs, list) or not runs:
        raise ValueError('expected a nonempty runs array')
    groups = {}
    passed = failed = 0
    for i, run in enumerate(runs):
        if not isinstance(run, dict) or not isinstance(run.get('wheel'), str) or not run['wheel'].strip():
            raise ValueError(f'runs[{i}]: expected a wheel name')
        if not isinstance(run.get('results'), list) or not run['results']:
            raise ValueError(f'runs[{i}]: expected a nonempty results array')
        for j, row in enumerate(run['results']):
            validate_row(row, f'runs[{i}].results[{j}]')
            if row['status'] == 'pass':
                passed += 1
                continue
            failed += 1
            stage = row['stage']
            category, evidence, action = classify(stage, row['details'], run.get('imports'))
            group = groups.setdefault((stage, category), dict(stage=stage, category=category,
                                                              action=action, cases=[]))
            group['cases'].append(dict(run=i, result=j, wheel=run['wheel'], case=row['case'],
                                       python=row.get('python'), python_version=row.get('python_version'),
                                       evidence=evidence))
    ordered = sorted(groups.values(), key=lambda g: (-len(g['cases']), g['stage'], g['category']))
    return dict(passed=passed, failed=failed, groups=ordered)


def render(summary):
    yield f"{summary['passed']} passed, {summary['failed']} failed"
    for group in summary['groups']:
        yield f"\n{group['stage']} / {group['category']} ({len(group['cases'])})"
        yield f"  Next: {group['action']}"
        for case in group['cases']:
            context = [case[k] for k in ('wheel', 'case', 'python', 'python_version') if case[k]]
            yield f"  [{case['run']}:{case['result']}] " + ' '.join(map(ascii, context))
            yield '    ' + (ascii(case['evidence']) if case['evidence'] else '(no details)')


def reject_constant(value):
    # The default decoder accepts NaN and infinities, which JSON forbids.
    raise ValueError(f'invalid JSON constant: {value}')


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('report', type=Path, help='WheelGuard JSON or benchmark.json')
    parser.add_argument('--json', action='store_true', help='print grouped JSON instead of text')
    args = parser.parse_args()
    try:
        data = args.report.read_text(encoding='utf-8')
        summary = summarize(json.loads(data, parse_constant=reject_constant))
    except (OSError, ValueError, RecursionError) as exc:
        parser.error(str(exc))
    print(json.dumps(summary, indent=2) if args.json else '\n'.join(render(summary)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
