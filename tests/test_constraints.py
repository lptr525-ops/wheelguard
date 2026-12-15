"""Offline CLI checks for the WheelGuard constraints companion."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest

from tools import wg_constraints


def row(case, installed, python='py'):
    return dict(case=case, python=python, installed=installed, status='pass')


class ConstraintsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.report = Path(tmp.name) / 'report.json'
        self.output = self.report.with_name('pins.txt')

    def report_rows(self, *rows):
        self.report.write_text(json.dumps({'results': rows}), encoding='utf-8')

    def cli(self, cmd, *args, error=False):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            argv = [cmd, str(self.report), *map(str, args)]
            if error:
                with self.assertRaises(SystemExit) as caught:
                    wg_constraints.main(argv)
                self.assertEqual(caught.exception.code, 2)
                self.assertEqual(out.getvalue(), '')
                self.assertIn('error:', err.getvalue())
                return err.getvalue()
            self.assertEqual(wg_constraints.main(argv), 0)
            self.assertEqual(err.getvalue(), '')
            return out.getvalue()

    def test_sorted_observed_pins(self):
        selected = row('old', {'Zoo._Test': '1!2.0rc1.post1.dev2+mac.1', 'A': '0.9', 'pip': '24'})
        selected.update(status='fail', stage='import', requirement='A>=0.1')
        self.report_rows(row('new', {'A': '1'}), selected)
        text = self.cli('export', '--case', 'old')
        self.assertEqual(text, 'a==0.9\npip==24\nzoo-test==1!2.0rc1.post1.dev2+mac.1\n')
        self.assertEqual(self.cli('export', '--case', 'old', '-o', self.output), '')
        self.assertEqual(self.output.read_bytes(), text.encode())
        self.assertEqual(json.loads(self.cli('export', '--case', 'old', '--json')),
                         dict(line.split('==') for line in text.splitlines()))

    def test_unique_selection(self):
        a = row('one', {'demo': '1'})
        self.report_rows(a, row('one', {'demo': '2'}, 'py2'))
        for label in ('missing', 'one'):
            self.cli('export', '--case', label, error=True)
        self.assertEqual(self.cli('export', '--case', 'one', '--python', 'py2'), 'demo==2\n')
        self.report_rows(a, a)
        self.cli('export', '--case', 'one', '--python', 'py', error=True)
        self.cli('conflicts', error=True)

    def test_reject_unsafe_or_nonconcrete_versions(self):
        self.output.write_bytes(b'keep')
        for v in (None, 1, True, [], '1\n--index-url x', '1.*', '>=2', 'x1', '1+bad+', '1.',
                  '0!1!2', '1+abc..def', ' 2', '1;foo', '1.2.3.4foo', '1\n', '３', '9' * 513):
            with self.subTest(v=v):
                self.report_rows(row('a', {'ok': '1', 'bad': v}))
                self.cli('export', '--case', 'a', '-o', self.output, error=True)
                self.assertEqual(self.output.read_bytes(), b'keep')

    def test_reject_aliases_and_unsafe_names(self):
        for pins in ({'a.b': '1', 'A_-B': '1'}, {'--foo': '1'}, {'abc\n': '1'}, {'pkg[extra]': '1'}):
            self.report_rows(row('a', pins))
            self.cli('export', '--case', 'a', error=True)
        self.report.write_bytes(b'{"results":[{"case":"a","python":"p","installed":{"a":"1","a":"2"}}]}')
        self.assertIn('duplicate JSON key', self.cli('export', '--case', 'a', error=True))

    def test_missing_inventory_is_not_empty_environment(self):
        self.report_rows(row('a', {'pkg': '1'}), row('b', {}))
        self.cli('diff', '--case', 'a', '--other-case', 'b', error=True)
        self.cli('conflicts', error=True)
        self.assertEqual(self.cli('export', '--case', 'a'), 'pkg==1\n')

    def test_missing_inventory_field(self):
        self.report_rows({'case': 'a', 'python': 'py', 'requirement': 'x==1'})
        self.cli('export', '--case', 'a', error=True)

    def test_non_json_constants(self):
        for token in ('NaN', 'Infinity', '-Infinity'):
            self.report_rows(row('a', {'x': '1'}, 'py'))
            self.report.write_text('{"extra":' + token + ',' + self.report.read_text()[1:])
            self.assertIn('invalid JSON constant', self.cli('export', '--case', 'a', error=True))

    def test_malformed_reports(self):
        for raw in (b'\xff', b'{', b'[]', b'{"results":[]}', b'{"results":[null]}', b'{"results":[{}]}'):
            self.report.write_bytes(raw)
            self.cli('conflicts', error=True)

    def test_directional_diff(self):
        self.report_rows(row('a', {'Left': '2', 'Pkg.A': '1', 'same': '1.0'}),
                         row('b', {'Right': '3', 'pkg_a': '2', 'same': '1'}))
        args = ('diff', '--case', 'a', '--other-case', 'b')
        self.assertEqual(self.cli(*args), '+ right==3\n- left==2\n~ pkg-a: 1 -> 2\n')
        self.assertEqual(json.loads(self.cli(*args, '--json')), {
            'added': {'right': '3'}, 'removed': {'left': '2'},
            'changed': {'pkg-a': {'before': '1', 'after': '2'}}})

    def test_cross_report_and_output_protection(self):
        other = self.report.with_name('other.json')
        other.write_text(json.dumps({'results': [row('a', {'x': '2'}, 'py2')]}), encoding='utf-8')
        self.report_rows(row('a', {'x': '1'}))
        args = ('diff', '--case', 'a', '--python', 'py', '--against', other, '--other-case', 'a')
        self.cli(*args, error=True)
        args += ('--other-python', 'py2')
        for path in (self.report, other):
            self.cli(*args, '-o', path, error=True)
        self.assertEqual(self.cli(*args), '~ x: 1 -> 2\n')

    def test_version_equivalence(self):
        for a, b in [('v01.00-preview_2', '0!1rc2'), ('1-1', '1.0.post1'),
                     ('1.0Alpha.dev+ABC-02', '1a0.dev0+abc.2'), ('2!1rev', '2!1.post0')]:
            self.report_rows(row('a', {'x': a}), row('b', {'x': b}))
            self.assertEqual(self.cli('diff', '--case', 'a', '--other-case', 'b'), 'No inventory changes.\n')
            self.assertEqual(self.cli('conflicts'), 'No conflicting pins.\n')

    def test_conflict_provenance_and_scope(self):
        a = row('old', {'Num_Py': '1', 'only': '1'})
        b = row('new', {'num.py': '2'})
        c = row('old', {'num-py': '1'}, 'py2')
        self.report_rows(a, b, c)
        output = self.cli('conflicts', '--json')
        self.assertEqual(json.loads(output), {'num-py': [
            {'case': 'new', 'python': 'py', 'version': '2'},
            {'case': 'old', 'python': 'py', 'version': '1'},
            {'case': 'old', 'python': 'py2', 'version': '1'}]})
        self.report_rows(c, b, a)
        self.assertEqual(self.cli('conflicts', '--json'), output)
        self.assertIn("num-py==2  case='new' python='py'", self.cli('conflicts'))
        self.assertEqual(self.cli('conflicts', '--python', 'py2'), 'No conflicting pins.\n')
        self.cli('conflicts', '--python', 'missing', error=True)

    def test_local_build_overlap(self):
        a, b = row('a', {'pkg': '1'}), row('b', {'pkg': '1+cpu'})
        self.report_rows(a, b)
        self.assertEqual(self.cli('conflicts'), 'No conflicting pins.\n')
        self.assertIn('1 -> 1+cpu', self.cli('diff', '--case', 'a', '--other-case', 'b'))
        self.report_rows(a, b, row('c', {'pkg': '1+gpu'}))
        self.assertIn('pkg', json.loads(self.cli('conflicts', '--json')))


if __name__ == '__main__':
    unittest.main()
