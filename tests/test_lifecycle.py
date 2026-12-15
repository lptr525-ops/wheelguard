"""Offline POSIX lifecycle checks through the real CLI, venv and pip."""

import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import xml.etree.ElementTree as ET

from tests.test_wheelguard import CLI, make_wheel


# The descendant announces readiness itself, after inheriting the import
# worker's output pipe. Neither process should live until its own sleep ends.
DESCENDANT = '''
import json, os, sys, time
from pathlib import Path
ready = Path(sys.argv[1])
tmp = ready.with_suffix('.tmp')
tmp.write_text(json.dumps([os.getppid(), os.getpid(), str(Path.cwd())]))
tmp.replace(ready)
time.sleep(180)
'''

MODULE = '''
import os, subprocess, sys, time
from pathlib import Path
root = Path(os.environ['WG_TEST_ROOT'])
index = len(list(root.glob('case-*')))
(root / f'case-{{index}}').write_text(str(Path.cwd()))
if index in {blocked}:
    subprocess.Popen([sys.executable, '-I', '-c', {child!r}, str(root / f'ready-{{index}}')])
    time.sleep(180)
'''


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # Some container init processes don't reap adopted zombies immediately.
    state = subprocess.run(['ps', '-o', 'stat=', '-p', str(pid)], capture_output=True,
                           text=True, timeout=2).stdout.strip()
    return not state.startswith('Z')


@unittest.skipUnless(os.name == 'posix', 'requires POSIX process groups and SIGINT')
class LifecycleTests(unittest.TestCase):
    def exercise(self, interrupt):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            work = root / 'work'
            work.mkdir()
            blocked = (1,) if interrupt else (0, 1)
            wheel = make_wheel(root, 'wg_lifecycle', '1',
                               MODULE.format(blocked=blocked, child=DESCENDANT))
            command = [sys.executable, '-I', str(CLI), str(wheel), '--no-index',
                       '--import', 'wg_lifecycle', '--timeout', '60' if interrupt else '12',
                       '--json', 'report.json', '--junit-xml', 'report.xml',
                       '--case', 'first=', '--case', 'second=', '--case', 'last=']
            env = dict(os.environ, TMPDIR=str(work), WG_TEST_ROOT=str(root))
            proc = subprocess.Popen(command, cwd=root, env=env, start_new_session=True,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            try:
                if interrupt:
                    deadline = time.monotonic() + 60
                    while not (root / 'ready-1').exists():
                        if proc.poll() is not None:
                            self.fail(proc.communicate(timeout=2)[0])
                        self.assertLess(time.monotonic(), deadline, 'no descendant ready')
                        time.sleep(.05)
                    proc.send_signal(signal.SIGINT)
                output, _ = proc.communicate(timeout=15 if interrupt else 120)
                self.assertEqual(proc.returncode, 130 if interrupt else 1, output)
                for index in blocked:
                    marker = root / f'ready-{index}'
                    self.assertTrue(marker.exists(), output)
                    worker, child, cwd = json.loads(marker.read_text())
                    self.assertEqual(Path(cwd).parent, work)
                    self.assertFalse(Path(cwd).exists())
                    for pid in (worker, child):
                        deadline = time.monotonic() + 3
                        while alive(pid):
                            self.assertLess(time.monotonic(), deadline, f'PID {pid} survived')
                            time.sleep(.05)
                self.assertEqual(list(work.iterdir()), [])
                report = json.loads((root / 'report.json').read_text())
                suite = ET.parse(root / 'report.xml').getroot()
                return report, suite
            finally:
                if proc.poll() is None:
                    proc.send_signal(signal.SIGINT)
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=5)
                proc.stdout.close()
                for marker in root.glob('ready-*'):
                    if marker.suffix == '.tmp':
                        continue
                    worker, child, _ = json.loads(marker.read_text())
                    for pid in (child, worker):
                        try:
                            if os.getpgid(pid) == worker:
                                os.kill(pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass

    def test_two_import_timeouts_then_pass(self):
        report, suite = self.exercise(False)
        first, second, last = report['results']
        for row in (first, second):
            self.assertEqual((row['status'], row['stage']), ('fail', 'import'))
            self.assertIn('timed out', row['details'])
        self.assertEqual((last['case'], last['status']), ('last', 'pass'))
        self.assertFalse(report['summary']['interrupted'])
        self.assertEqual(report['summary']['failures_by_stage'], {'import': 2})
        self.assertEqual(suite.get('failures'), '2')
        self.assertEqual(suite.get('skipped'), '0')

    def test_repeated_sigint_preserves_completed_case(self):
        for attempt in range(2):
            with self.subTest(attempt=attempt):
                report, suite = self.exercise(True)
                summary = report['summary']
                self.assertTrue(summary['interrupted'])
                self.assertEqual([summary[k] for k in ('planned', 'completed', 'passed',
                                                       'failed', 'remaining')], [3, 1, 1, 0, 2])
                self.assertEqual([(r['case'], r['status']) for r in report['results']],
                                 [('first', 'pass')])
                self.assertEqual([suite.get(k) for k in ('tests', 'failures', 'errors', 'skipped')],
                                 ['3', '0', '0', '2'])
                self.assertEqual([(c.get('name'), c.find('skipped') is not None)
                                  for c in suite.findall('testcase')],
                                 [('first', False), ('second', True), ('last', True)])
