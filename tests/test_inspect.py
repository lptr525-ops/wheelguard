"""Offline black-box tests for wg_inspect.py."""

import base64
import csv
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import warnings
import zipfile


CLI = Path(__file__).resolve().parents[1] / 'tools' / 'wg_inspect.py'
ROOT = 'demo_pkg-1.0.dist-info'
META, WHEEL, RECORD = (ROOT + '/' + f for f in ('METADATA', 'WHEEL', 'RECORD'))
SOURCE = 'demo_pkg/__init__.py'


def digest(data, algorithm='sha256'):
    raw = hashlib.new(algorithm, data).digest()
    return algorithm + '=' + base64.urlsafe_b64encode(raw).decode().rstrip('=')


class InspectTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / 'demo_pkg-1.0-py3-none-any.whl'
        self.files = {
            SOURCE: b'from pathlib import Path\nPath("ran").touch()\n',
            META: (b'Metadata-Version: 2.4\r\nName: Demo.Pkg\r\nVersion: 1.0.0\r\n'
                   b'Requires-Python: >=3.10\r\nRequires-Dist: abc>=1\r\n'
                   b'Requires-Dist: xyz; extra == "doc"\r\n\r\nName: not a header'),
            WHEEL: b'Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n',
        }

    def build(self, edit=None, extra=(), record=None, version='1.0'):
        root = f'demo_pkg-{version}.dist-info'
        record_path = root + '/RECORD'
        files = {k.replace(ROOT, root): v for k, v in self.files.items()}
        rows = [[k, digest(v), str(len(v))] for k, v in files.items()]
        rows.append([record_path, '', ''])
        if edit:
            edit(rows)
        buf = io.StringIO(newline='')
        csv.writer(buf).writerows(rows)
        with zipfile.ZipFile(self.path, 'w', zipfile.ZIP_DEFLATED) as archive:
            for path, data in [*files.items(), *extra]:
                archive.writestr(path, data)
            archive.writestr(record_path, record if record is not None else buf.getvalue())

    def invoke(self, status, *args):
        p = subprocess.run([sys.executable, '-I', str(CLI), *args], cwd=self.root,
                           capture_output=True, text=True, timeout=15)
        self.assertEqual(p.returncode, status, p.stdout + p.stderr)
        self.assertNotIn('Traceback', p.stderr)
        return p.stdout

    def check(self, *codes):
        result, = json.loads(self.invoke(int(bool(codes)), '--json', self.path))['results']
        self.assertCountEqual([i['code'] for i in result['issues']], codes, result)
        return result

    def test_static_metadata(self):
        self.build()
        row = self.check()
        self.assertEqual(row['verified'], 3)
        self.assertEqual(row['metadata']['requires_dist'], ['abc>=1', 'xyz; extra == "doc"'])
        self.assertEqual(row['metadata']['requires_python'], '>=3.10')
        self.assertEqual(set(self.root.iterdir()), {self.path})

    def test_batch_continues(self):
        self.build()
        bad = self.root / 'bad-1-py3-none-any.whl'
        bad.write_bytes(b'broken')
        rows = json.loads(self.invoke(1, '--json', bad, self.path))['results']
        self.assertEqual([r['status'] for r in rows], ['fail', 'pass'])
        self.assertEqual(rows[0]['issues'][0]['code'], 'archive')

    def test_filename(self):
        self.path = self.root / 'demo_pkg-1.0-invalid-py3-none-any.whl'
        self.build()
        self.check('filename')

    def test_ambiguous_dist_info(self):
        self.build(extra=[('other-1.dist-info/METADATA', b'')])
        self.check('dist_info')

    def test_dist_info_identity(self):
        self.build()
        self.path = self.path.rename(self.root / 'demo_pkg-2-py3-none-any.whl')
        self.check('dist_info_name', 'version')

    def test_required_files(self):
        del self.files[WHEEL]
        self.build()
        self.assertEqual(self.check('missing_file')['issues'][0]['member'], WHEEL)

    def test_duplicate_members(self):
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', UserWarning)
            self.build(extra=[(SOURCE, b'other')])
        self.check('duplicate_member')

    def test_header_cardinality(self):
        self.files[META] = b'Name: demo_pkg\nNAME: demo_pkg\nVersion: 1\n'
        self.build()
        self.check('header_count', 'header_count')

    def test_header_encoding(self):
        self.files[META] += b'\xff'
        self.build()
        self.check('unreadable')

    def test_name_identity(self):
        self.files[META] = self.files[META].replace(b'Demo.Pkg', b'other')
        self.build()
        self.check('name')

    def test_version_identity(self):
        self.files[META] = self.files[META].replace(b'1.0.0', b'1.0+local')
        self.build()
        self.check('version')

    def test_post_release_identity(self):
        original = self.files[META]
        for declared, filename, codes in [
                ('1.0-1', '1.0.1', ('version',)),
                ('1.0-1', '1.0.post1', ()),
                ('1.0rc1-2.dev3+linux-1', '1.0rc1.post2.dev3+linux.1', ()),
                ('1.0+linux-1', '1.0+linux.1', ())]:
            with self.subTest(declared=declared, filename=filename):
                self.files[META] = original.replace(b'1.0.0', declared.encode())
                self.path = self.root / f'demo_pkg-{filename}-py3-none-any.whl'
                self.build(version=filename)
                self.check(*codes)

    def test_core_metadata_major(self):
        original = self.files[META]
        for spec, codes in [(b'2.99', ()), (b'3.0', ('metadata_version',))]:
            with self.subTest(spec=spec):
                self.files[META] = original.replace(b'2.4', spec)
                self.build()
                self.check(*codes)

    def test_wheel_version(self):
        self.files[WHEEL] = self.files[WHEEL].replace(b'1.0', b'2.0')
        self.build()
        self.check('wheel_version')

    def test_purelib(self):
        self.files[WHEEL] = self.files[WHEEL].replace(b'true', b'yes')
        self.build()
        self.check('purelib')

    def test_build_number(self):
        self.path = self.root / 'demo_pkg-1.0-3abc-py3-none-any.whl'
        self.files[WHEEL] += b'Build: 2abc\n'
        self.build()
        self.check('build')

    def test_compressed_tags(self):
        self.path = self.root / 'demo_pkg-1.0-py2.py3-none-any.whl'
        self.build()
        self.check('tag_mismatch')
        self.files[WHEEL] += b'Tag: py2-none-any\n'
        self.build()
        self.check()

    def test_record_csv(self):
        self.files['demo_pkg/é, "data".txt'] = '雪'.encode()
        self.build()
        self.check()
        self.build(record=b'"unterminated')
        self.check('record_csv')
        self.build(lambda rows: rows.append(['not enough', 'fields']))
        self.check('record_row')

    def test_record_duplicates(self):
        self.build(lambda rows: rows.append(rows[0]))
        self.check('record_duplicate')

    def test_record_self(self):
        self.build(lambda rows: rows[-1].__setitem__(2, '0'))
        self.check('record_self')
        self.build(lambda rows: rows.pop())
        self.check('record_missing')

    def test_record_stale(self):
        self.build(lambda rows: rows.append(['missing.py', digest(b''), '0']))
        self.check('record_stale')

    def test_record_coverage(self):
        self.build(extra=[('demo_pkg/', b''), (RECORD + '.jws', b'jws'),
                          (RECORD + '.p7s', b'p7s'), ('demo_pkg/RECORD.jws', b'data')])
        self.assertEqual(self.check('record_missing')['issues'][0]['member'], 'demo_pkg/RECORD.jws')

    def test_listed_signatures(self):
        for suffix in ('.jws', '.p7s'):
            with self.subTest(suffix=suffix):
                member = RECORD + suffix
                self.build(extra=[(member, b'payload')],
                           edit=lambda rows: rows.append([member, 'bad', '999']))
                self.assertEqual(self.check('record_signature')['issues'][0]['member'], member)

    def test_byte_counts(self):
        for size, codes in [('', ()), ('-1', ('record_size',)), ('99', ('size_mismatch',))]:
            with self.subTest(size=size):
                self.build(lambda rows: rows[0].__setitem__(2, size))
                self.check(*codes)

    def test_hash_policy(self):
        for algorithm in ['sha1', 'unknown', 'shake_128']:
            with self.subTest(algorithm=algorithm):
                self.build(lambda rows: rows[0].__setitem__(1, algorithm + '=x'))
                self.check('hash_algorithm')

    def test_hash_encoding(self):
        for value, code in [('', 'record_hash'), (digest(b'') + '=', 'hash_format')]:
            self.build(lambda rows: rows[0].__setitem__(1, value))
            self.check(code)

    def test_streamed_digest(self):
        self.files[SOURCE] = b'x' * (1024 * 1024 + 1)
        self.build(lambda rows: rows[0].__setitem__(1, digest(self.files[SOURCE], 'sha512')))
        self.check()
        self.build(lambda rows: rows[0].__setitem__(1, digest(self.files[SOURCE][:-1], 'sha512')))
        self.check('hash_mismatch')
        output = self.invoke(1, self.path)
        self.assertIn(SOURCE, output)
        self.assertIn('computed sha512=', output)


if __name__ == '__main__':
    unittest.main()
