import io
import os
from contextlib import redirect_stderr
from pathlib import Path
import tempfile
import unittest

from wheelguard import parse_args


class CliCases(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(directory.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(directory.name)
        Path('main.whl').touch()
        self.archive = Path('vendor space/dep-1-py3-none-any.whl')
        self.archive.parent.mkdir()
        self.archive.touch()

    def parse(self, *options):
        return parse_args(['main.whl', '--import', 'main', *options])

    def test_reports_cannot_replace_case_archive(self):
        uri = self.archive.absolute().as_uri()
        alias = Path('report')
        alias.hardlink_to(self.archive)
        for option in ('--json', '--junit-xml'):
            for req in (f'./{self.archive}', f'./{self.archive}[fast]', f'{self.archive} ; os_name == "posix"',
                        uri, f'dep @ {uri}#sha256=abc ; python_version >= "3.10"'):
                with self.subTest(option=option, req=req):
                    errors = io.StringIO()
                    with redirect_stderr(errors), self.assertRaises(SystemExit) as error:
                        self.parse('--case', 'base=', '--case', 'dep=' + req, option, str(alias))
                    self.assertEqual(error.exception.code, 2)
                    self.assertIn(option + ' must be different from local case inputs', errors.getvalue())

    def test_anchor_only_local_part_of_marked_requirement(self):
        marker = ' ; python_version >= "3.10"'
        remote = 'dep @ https://example.invalid/path;a.whl' + marker
        args = self.parse('--case', f'dep={self.archive}{marker}', '--case', 'remote=' + remote)
        self.assertEqual(args.cases, {'dep': str(self.archive.absolute()) + marker, 'remote': remote})

    @unittest.skipUnless(os.name == 'posix', 'POSIX path semantics')
    def test_distinct_interpreters_keep_spaces_and_order(self):
        args = self.parse('--python', './bin/python ', '--python', './bin/python',
                          '--python', './bin/python ')
        name = str(Path('bin/python').absolute())
        self.assertEqual(args.python, [name + ' ', name])

    def test_bare_archive_with_extras_and_marker(self):
        archive = Path(self.archive.name)
        archive.touch()
        suffix = '[fast] ; python_version >= "3.10"'
        args = self.parse('--case', f'dep={archive}{suffix}')
        self.assertEqual(args.cases['dep'], str(archive.absolute()) + suffix)
