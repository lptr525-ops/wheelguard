"""Offline tests for WheelGuard's subprocess runner."""

import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import tracemalloc
import unittest
from unittest import mock

import wheelguard as wg


POSIX = unittest.skipUnless(os.name == 'posix', 'requires POSIX processes')
LIMIT = 256 * 1024


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def invoke(self, code, timeout=8):
        return wg.run([sys.executable, '-I', '-c', code], self.root, timeout)

    def failure(self, code, timeout=8):
        with self.assertRaises(wg.StepError) as caught:
            self.invoke(code, timeout)
        return caught.exception

    def test_streaming_memory(self):
        """Keep Python capture memory below 4 MiB for a 16 MiB stream."""
        if tracemalloc.is_tracing():
            self.skipTest('external tracing is already active')
        tracemalloc.start()
        try:
            output = self.invoke("import sys; sys.stdout.buffer.write(b'x' * (16 << 20))")
            self.assertLess(tracemalloc.get_traced_memory()[1], 4 << 20)
            self.assertLess(len(output), LIMIT + 100)
        finally:
            tracemalloc.stop()

    def test_diagnostic_ends(self):
        """Preserve initial context and the last stderr line on verbose failures."""
        exc = self.failure("import sys; print('first'+'x'*500000,flush=True); sys.exit('last')")
        self.assertTrue(str(exc).startswith('exit 1\nfirst'))
        self.assertTrue(str(exc).endswith('last'))
        self.assertLess(len(str(exc)), LIMIT + 100)

    def test_omitted_bytes(self):
        """Report the exact omitted byte count even for non-UTF-8 streams."""
        exc = self.failure(f"import sys; sys.stdout.buffer.write(b'\\xff'*{LIMIT+31}); sys.exit(3)")
        self.assertEqual(exc.omitted_bytes, 31)
        self.assertIn('31 bytes omitted', str(exc))
        self.assertIn('�', str(exc))

    def test_lossless_boundary(self):
        """Decode split UTF-8 sequences intact at the exact capture limit."""
        data = self.invoke("import sys; sys.stdout.buffer.write(b'a'*32767 + '€'.encode() + b'b'*229374)")
        self.assertEqual(data, 'a'*32767 + '€' + 'b'*229374)

    def test_import_marker_in_discarded_output(self):
        module = self.root / 'verbose.py'
        module.write_text("import atexit\nprint('a'*50000)\natexit.register(print, 'b'*300000)\n")
        code = 'import sys; sys.path.insert(0, str(__import__("pathlib").Path(sys.argv[2]).parent))\n' + wg.SMOKE
        receipt = self.root / 'receipt.json'
        command = [sys.executable, '-I', '-c', code, 'verbose', str(receipt), '']
        output = wg.run(command, self.root, 8)
        self.assertIn('output truncated', output)
        self.assertIn('verbose', receipt.read_text())
        receipt.unlink()
        module.write_text('raise SystemExit(0)\n')
        wg.run(command, self.root, 8)
        self.assertFalse(receipt.exists())

    def test_inventory_tail(self):
        """Keep a final inventory line parseable after discarding verbose preamble."""
        data = self.invoke("print('x'*500000); print('[1, {}]')")
        self.assertEqual(data.splitlines()[-1], '[1, {}]')

    def test_flood_timeout(self):
        """Enforce the deadline during continuous output and bound partial logs."""
        start = time.monotonic()
        exc = self.failure("import sys\nwhile True: sys.stdout.buffer.write(b'x'*65536)", .6)
        self.assertLess(time.monotonic()-start, 4)
        self.assertTrue(exc.timed_out)
        self.assertGreater(exc.omitted_bytes, 0)
        self.assertLess(len(str(exc)), LIMIT + 100)

    def test_eof_timeout(self):
        """Charge waiting after pipe closure against the original deadline."""
        start = time.monotonic()
        exc = self.failure("import os,time; print('ready',flush=True); time.sleep(.7); os.close(1); os.close(2); time.sleep(6)", 1)
        self.assertIn('ready', str(exc))
        self.assertTrue(exc.timed_out)
        self.assertLess(time.monotonic()-start, 1.6)

    def test_spawn_deadline(self):
        """Count process startup against the step's time budget."""
        launch = subprocess.Popen

        def slow_launch(*args, **kwargs):
            child = launch(*args, **kwargs)
            time.sleep(.2)
            return child

        with mock.patch.object(subprocess, 'Popen', slow_launch):
            self.assertTrue(self.failure('pass', .1).timed_out)

    @POSIX
    def test_unexpected_exception(self):
        """Clean up on unexpected exceptions without changing their type."""
        with mock.patch.object(wg.selectors, 'DefaultSelector', side_effect=RuntimeError('reader')):
            with mock.patch.object(os, 'killpg', wraps=os.killpg) as kill:
                with self.assertRaisesRegex(RuntimeError, 'reader'):
                    self.invoke('import time; time.sleep(6)')
                with self.assertRaises(ChildProcessError):
                    os.waitpid(kill.call_args.args[0], os.WNOHANG)

    def test_large_timeout(self):
        """Accept large finite timeouts without OS wait overflow."""
        self.assertEqual(self.invoke("print('ok')", 1e100), 'ok')

    def test_invalid_timeout(self):
        """Reject nonpositive or nonfinite timeouts before launching a child."""
        with mock.patch.object(subprocess, 'Popen') as launch:
            for value in (0, -1, float('inf'), float('nan')):
                with self.assertRaisesRegex(wg.StepError, 'positive finite'):
                    self.invoke('pass', value)
            launch.assert_not_called()

    def test_empty_command(self):
        """Replace the empty-argv IndexError with an actionable step error."""
        with self.assertRaisesRegex(wg.StepError, 'empty command'):
            wg.run([], self.root, 1)

    def test_launch_error(self):
        """Identify failed launches without echoing command arguments."""
        with self.assertRaises(wg.StepError) as caught:
            wg.run([str(self.root / 'missing-wg'), 'private-argument'], self.root, 1)
        self.assertIn('missing-wg', str(caught.exception))
        self.assertNotIn('private-argument', str(caught.exception))
        self.assertIsInstance(caught.exception.__cause__, OSError)

    def test_exit_status(self):
        """Expose numeric exit status separately from child text and timeouts."""
        exc = self.failure('raise SystemExit(23)')
        self.assertEqual(exc.returncode, 23)
        self.assertFalse(exc.timed_out)
        self.assertEqual(str(exc), 'exit 23')

    @POSIX
    def test_signal(self):
        """Name terminating signals and retain their numeric status."""
        exc = self.failure('import os,signal; os.kill(os.getpid(), signal.SIGTERM)')
        self.assertIn('SIGTERM', str(exc))
        self.assertEqual(exc.returncode, -signal.SIGTERM)

    @POSIX
    def test_unknown_signal(self):
        """Preserve numeric diagnostics when the signal has no enum name."""
        with mock.patch.object(signal, 'Signals', side_effect=ValueError):
            exc = self.failure('import os,signal; os.kill(os.getpid(), signal.SIGTERM)')
        self.assertIn(f'signal {signal.SIGTERM.value}', str(exc))

    @POSIX
    def test_group_fallback(self):
        """Kill the direct child when process-group signaling fails."""
        with mock.patch.object(os, 'killpg', side_effect=PermissionError):
            start = time.monotonic()
            exc = self.failure('import time; time.sleep(6)', .3)
            self.assertTrue(exc.timed_out)
            self.assertLess(time.monotonic()-start, 2)

    @POSIX
    def test_inherited_pipe(self):
        """Stop a pipe-holding grandchild after its group leader exits."""
        source = "import time,pathlib; print('ready',flush=True); time.sleep(1); pathlib.Path('leak').touch()"
        exc = self.failure(f'import subprocess,sys; subprocess.Popen([sys.executable,"-I","-c",{source!r}])', .6)
        self.assertIn('ready', str(exc))
        self.assertTrue(exc.timed_out)
        time.sleep(1.1)
        self.assertFalse((self.root / 'leak').exists())

    @POSIX
    def test_interruption(self):
        """Reap the child and propagate KeyboardInterrupt without waiting for exit."""
        with mock.patch.object(wg.selectors, 'DefaultSelector') as factory:
            factory.return_value.__enter__.return_value.select.side_effect = KeyboardInterrupt
            with mock.patch.object(os, 'killpg', wraps=os.killpg) as kill:
                with self.assertRaises(KeyboardInterrupt):
                    self.invoke('import time; time.sleep(6)')
                pid, sig = kill.call_args.args
                self.assertEqual(sig, signal.SIGKILL)
                with self.assertRaises(ChildProcessError):
                    os.waitpid(pid, os.WNOHANG)

    @POSIX
    def test_reader_failure(self):
        """Reap the group on capture errors and preserve the I/O cause."""
        with mock.patch.object(wg.selectors, 'DefaultSelector', side_effect=OSError('selector failed')):
            with mock.patch.object(os, 'killpg', wraps=os.killpg) as kill:
                exc = self.failure('import time; time.sleep(6)')
                self.assertIn('selector failed', str(exc))
                self.assertIsInstance(exc.__cause__, OSError)
                with self.assertRaises(ChildProcessError):
                    os.waitpid(kill.call_args.args[0], os.WNOHANG)


if __name__ == '__main__':
    unittest.main()
