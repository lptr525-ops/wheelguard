"""Offline argument tests. No interpreter, pip, or wheel code is executed."""

from contextlib import redirect_stderr
from importlib.util import module_from_spec, spec_from_file_location
from io import StringIO
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


spec = spec_from_file_location('wheelguard', Path(__file__).with_name('wheelguard.py'))
wg = module_from_spec(spec)
spec.loader.exec_module(wg)


class InputTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='input tests ')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.wheel = self.root / 'demo-1-py3-none-any.whl'
        self.wheel.touch()

    def parse(self, *options, wheel=None, module='demo'):
        return wg.parse_args(['--import', module, *options, '--', str(wheel or self.wheel)])

    def reject(self, message, *options, **kwargs):
        stream = StringIO()
        with redirect_stderr(stream), self.assertRaises(SystemExit) as raised:
            self.parse(*options, **kwargs)
        self.assertEqual(raised.exception.code, 2)
        self.assertIn(message, stream.getvalue())
        return stream.getvalue()

    def test_defaults(self):
        args = self.parse()
        self.assertEqual(args.cases, {'baseline': ''})
        self.assertEqual(args.python, [sys.executable])
        self.assertEqual(args.timeout, 120)
        self.assertEqual(args.find_links, [])
        self.assertIsNone(args.json)

    def test_nested_import_whitespace(self):
        self.assertEqual(self.parse(module='  demo.δ._core2\t').imports, ['demo.δ._core2'])

    def test_import_order(self):
        args = self.parse('--import', 'demo.sub', '--import', ' demo ', '--import', 'Demo')
        self.assertEqual(args.imports, ['demo', 'demo.sub', 'Demo'])

    def test_invalid_nested_import(self):
        for name in ['', ' ', '.demo', 'demo.', 'demo..sub', 'demo.a-b', 'demo.3', 'a. b']:
            with self.subTest(name=name):
                self.reject('--import: invalid module name', module=name)

    def test_python_path_spaces(self):
        value = os.path.join('My Python', 'python')
        args = self.parse('--python', f'  {value}  ', '--python', 'missing-python')
        self.assertEqual(args.python, [str(Path.cwd() / f'  {value}  '), 'missing-python'])

    def test_python_order(self):
        args = self.parse('--python', 'py3', '--python', 'py2', '--python', 'py3', '--python', ' py3 ')
        self.assertEqual(args.python, ['py3', 'py2', ' py3 '])

    def test_python_home(self):
        with patch.dict(os.environ, HOME=str(self.root), USERPROFILE=str(self.root)):
            args = self.parse('--python', '~/venv/bin/python')
        self.assertEqual(args.python, [str(self.root / 'venv/bin/python')])

    def test_python_symlinks(self):
        paths = [self.root / name for name in ['python1', 'python2']]
        try:
            for path in paths:
                path.symlink_to(sys.executable)
        except OSError as exc:
            self.skipTest(str(exc))
        args = self.parse('--python', str(paths[0]), '--python', str(paths[1]))
        self.assertEqual(args.python, list(map(str, paths)))

    def test_empty_python(self):
        self.reject('non-empty executable', '--python', '  ')
        with patch.object(sys, 'executable', None):
            self.reject('non-empty executable')

    def test_python_not_option(self):
        self.reject('not an option', '--python=-I')

    def test_control_characters(self):
        for option, value in [('--python', 'python\x00'), ('--case', 'a\rb=x'),
                              ('--case', 'a=x\n--verbose'), ('--case', 'a=x\x1b[1m'),
                              ('--case', 'a=x\u2028y'), ('--import', 'demo\n')]:
            with self.subTest(option=option, value=value):
                self.reject('single line', option, value)

    def test_cases_preserve_pip_syntax(self):
        requirement = 'pkg[abc,def]>=1,!=2; python_version == "3.11"'
        url = 'other @ https://example.invalid/test.whl?x=y#sha256=a'
        args = self.parse('--case', ' base case = ', '--case', ' next = ' + requirement,
                          '--case', 'direct=' + url, '--case', 'exact=pkg===dev')
        self.assertEqual(list(args.cases.items()), [('base case', ''), ('next', requirement),
                                                    ('direct', url), ('exact', 'pkg===dev')])

    def test_case_syntax_diagnostics(self):
        self.reject('missing = separator', '--case', 'baseline')
        self.reject('non-empty label', '--case', ' =pkg==1')
        self.reject('duplicate case label: dev', '--case', 'dev=', '--case', ' dev =pkg')

    def test_pip_option_diagnostic(self):
        output = self.reject('not a pip option', '--case', 'test=  --extra-index-url=private')
        self.assertNotIn('private', output)

    def test_missing_requirement_name(self):
        for value in ['==1', '>=2', '<=1', '~=2', '!=2', '@ file:///tmp/w.whl', '; marker']:
            with self.subTest(value=value):
                self.reject('missing package name', '--case', 'dev=' + value)

    def test_local_project_case(self):
        args = self.parse('--case', 'local=./project dir', '--case', 'here=.')
        self.assertEqual(args.cases, {'local': str(Path.cwd() / 'project dir'),
                                      'here': str(Path.cwd())})

    def test_local_wheel_case(self):
        name = 'local wheels/other-1-py3-none-any.whl'
        args = self.parse('--case', 'local=' + name)
        self.assertEqual(args.cases['local'], str(Path.cwd() / name))
        self.assertEqual(self.parse('--case', 'dep=package.whl').cases['dep'], 'package.whl')

    def test_relative_case_paths(self):
        for value in ('deps/project', 'deps/pkg.tar.gz', 'build@2/pkg-1-py3-none-any.whl'):
            with self.subTest(value=value):
                self.assertEqual(self.parse('--case', 'dev=' + value).cases['dev'],
                                 str(Path.cwd() / value))

    def test_case_archive_stat_error(self):
        with patch.object(Path, 'is_file', side_effect=OSError(36, 'too long')):
            self.reject('cannot inspect local archive', '--case', 'dev=foo.whl')

    def test_directory_syntax(self):
        self.reject('directory path', '--python', sys.executable + '/')
        self.reject('directory path', '--json', str(self.root / 'report') + '/')

    def test_case_report_collision(self):
        dep = self.root / 'dep-1-py3-none-any.whl'
        dep.touch()
        alias = self.root / 'report.json'
        alias.hardlink_to(dep)
        self.reject('local case inputs', '--case', 'dev=' + str(dep), '--json', str(alias))

    def test_case_home(self):
        with patch.dict(os.environ, HOME=str(self.root), USERPROFILE=str(self.root)):
            args = self.parse('--case', 'local=~/project dir')
        self.assertEqual(args.cases['local'], str(self.root / 'project dir'))

    def test_timeout(self):
        for value in ['0', '-1', 'nan', 'NaN', 'inf', '-inf', '1e999', '1e-999', 'invalid']:
            with self.subTest(value=value):
                self.reject('--timeout', '--timeout=' + value)
        self.assertEqual(self.parse('--timeout', '.125').timeout, .125)

    def test_poll_overflow(self):
        self.reject('must not exceed', '--timeout', '1e99')
        self.assertEqual(self.parse('--timeout', '2147483').timeout, 2147483)

    def test_wheel_home(self):
        with patch.dict(os.environ, HOME=str(self.root), USERPROFILE=str(self.root)):
            args = self.parse(wheel='~/' + self.wheel.name)
        self.assertEqual(args.wheel, self.wheel)

    def test_wheel_diagnostics(self):
        self.reject('expected a .whl file', wheel=self.root / 'demo.zip')
        self.reject('missing.whl', wheel=self.root / 'missing.whl')
        directory = self.root / 'directory.whl'
        directory.mkdir()
        self.reject('not a regular file', wheel=directory)

    def test_path_stat_errors(self):
        with patch.object(Path, 'stat', side_effect=PermissionError(13, 'denied')):
            self.reject('denied')
        self.reject('cannot access', wheel=self.root / ('x' * 5000 + '.whl'))

    def test_find_links_order(self):
        args = self.parse('--find-links', '.', '--find-links', str(self.root),
                          '--find-links', str(Path.cwd()))
        self.assertEqual(args.find_links, [Path.cwd(), self.root])

    def test_blank_find_links(self):
        for value in ['', '   ', '\x00']:
            self.reject('--find-links: expected a non-empty path', '--find-links', value)

    def test_find_links_home(self):
        with patch.dict(os.environ, HOME=str(self.root), USERPROFILE=str(self.root)):
            args = self.parse('--find-links', '~')
        self.assertEqual(args.find_links, [self.root])
        self.reject('not a directory', '--find-links', str(self.wheel))

    def test_report_home(self):
        with patch.dict(os.environ, HOME=str(self.root), USERPROFILE=str(self.root)):
            args = self.parse('--json', '~/report file.json')
            self.reject('different from the input wheel', '--json', '~/' + self.wheel.name)
        self.assertEqual(args.json, self.root / 'report file.json')

    def test_report_hardlink(self):
        alias = self.root / 'report.json'
        alias.hardlink_to(self.wheel)
        self.reject('different from the input wheel', '--json', str(alias))


if __name__ == '__main__':
    unittest.main()
