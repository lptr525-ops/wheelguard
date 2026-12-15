"""Check wheel headers and RECORD against ZIP contents without installing anything."""

import argparse
import base64
import csv
from email.parser import HeaderParser
import hashlib
import io
import json
from pathlib import Path
import re
import sys
import zipfile
import zlib


HEADER_LIMIT = 16 * 1024 * 1024
TAG = re.compile(r'[a-zA-Z0-9_]+(?:\.[a-zA-Z0-9_]+)*')
READ_ERRORS = (OSError, zipfile.BadZipFile, RuntimeError, ValueError, EOFError,
               zlib.error, NotImplementedError, OverflowError)


def project_key(name):
    return re.sub(r'[-_.]+', '-', name).lower()


def version_key(version):
    # Compare common equivalent spellings, not version ordering or requirements.
    # Parse before folding punctuation: -N is a post-release, but +linux-N
    # contains a local version separator and rc-N is a prerelease number.
    match = re.fullmatch(
        r'v?(?:(\d+)!)?(\d+(?:\.\d+)*)'
        r'(?:[-_.]?(alpha|a|beta|b|preview|pre|rc|c)[-_.]?(\d*))?'
        r'(?:-(\d+)|[-_.]?(?:post|rev|r)[-_.]?(\d*))?'
        r'(?:[-_.]?dev[-_.]?(\d*))?'
        r'(?:\+([a-z0-9]+(?:[-_.][a-z0-9]+)*))?', version.lower(), re.ASCII)
    if not match:
        return version.lower()
    epoch, release, pre, pre_num, implicit_post, post, dev, local = match.groups()

    def number(text):
        return None if text is None else (text.lstrip('0') or '0')

    parts = [number(n) for n in release.split('.')]
    while len(parts) > 1 and parts[-1] == '0':
        parts.pop()
    aliases = {'alpha': 'a', 'beta': 'b', 'preview': 'rc', 'pre': 'rc', 'c': 'rc'}
    labels = [number(n) if n.isdigit() else n for n in re.split('[-_.]', local or '')]
    return (number(epoch or '0'), parts, aliases.get(pre, pre), number(pre_num),
            number(implicit_post or post), number(dev), labels)


def tag_parts(text):
    fields = text.lower().split('-')
    if len(fields) != 3 or not all(TAG.fullmatch(f) for f in fields):
        return None
    return tuple(set(f.split('.')) for f in fields)


def filename_fields(path):
    parts = path.stem.split('-')
    if (path.suffix != '.whl' or len(parts) not in (5, 6)
            or not re.fullmatch(r'[a-zA-Z0-9](?:[a-zA-Z0-9_.]*[a-zA-Z0-9])?', parts[0])
            or not re.fullmatch(r'[0-9a-zA-Z_.!+]+', parts[1])
            or (len(parts) == 6 and not re.fullmatch(r'[0-9][a-zA-Z0-9_.]*', parts[2]))
            or not tag_parts('-'.join(parts[-3:]))):
        return None
    return parts[0], parts[1], parts[2] if len(parts) == 6 else '', '-'.join(parts[-3:])


class Inspection:
    def __init__(self, path):
        self.path = Path(path)
        self.issues = []
        self.files = {}
        self.metadata = {}
        self.verified = 0

    def issue(self, code, member, message):
        self.issues.append(dict(code=code, member=member, message=message))

    def run(self):
        self.filename = filename_fields(self.path)
        if not self.filename:
            self.issue('filename', '', 'Expected name-version[-build]-python-abi-platform.whl')
        try:
            with zipfile.ZipFile(self.path) as archive:
                self.archive = archive
                self.check_archive()
        except READ_ERRORS as exc:
            self.issue('archive', '', f'Cannot read wheel: {exc}')
        return dict(path=str(self.path), status='fail' if self.issues else 'pass',
                    files=len(self.files), verified=self.verified,
                    metadata=self.metadata, issues=self.issues)

    def check_archive(self):
        roots = set()
        for entry in self.archive.infolist():
            if entry.is_dir():
                continue
            path = entry.filename
            if path in self.files:
                self.issue('duplicate_member', path, 'Multiple ZIP entries; rebuild with unique paths')
                continue
            self.files[path] = entry
            root, sep, _ = path.partition('/')
            if sep and root.endswith('.dist-info'):
                roots.add(root)
        if len(roots) != 1:
            self.issue('dist_info', '', f'Expected one top-level .dist-info directory, found {sorted(roots)}')
            return
        root, = roots
        stem = root.removesuffix('.dist-info')
        name, sep, version = stem.rpartition('-')
        if not sep or not name or not version:
            self.issue('dist_info_name', root, 'Expected name-version.dist-info')
        elif self.filename:
            if (project_key(name) != project_key(self.filename[0])
                    or version_key(version) != version_key(self.filename[1])):
                self.issue('dist_info_name', root, f'Expected {self.filename[0]}-{self.filename[1]}.dist-info')
        for leaf in ('METADATA', 'WHEEL', 'RECORD'):
            path = f'{root}/{leaf}'
            if path not in self.files:
                self.issue('missing_file', path, 'Required wheel file is absent')
                continue
            try:
                if leaf == 'RECORD':
                    self.check_record(path)
                else:
                    self.check_headers(path, leaf)
            except READ_ERRORS as exc:
                self.issue('unreadable', path, f'Cannot read {leaf}: {exc}')

    def check_headers(self, path, leaf):
        if self.files[path].file_size > HEADER_LIMIT:
            self.issue('metadata_limit', path, 'Cannot inspect metadata larger than 16 MiB')
            return
        text = self.archive.read(path).decode('utf-8')
        headers = HeaderParser().parsestr(text)
        if headers.defects:
            self.issue('headers', path, f'Malformed header block: {type(headers.defects[0]).__name__}')

        def single(key, required=True):
            values = headers.get_all(key, [])
            if not values and not required:
                return None
            if len(values) != 1 or not values[0].strip():
                self.issue('header_count', path, f'Expected one nonempty {key} header, found {len(values)}')
                return None
            return values[0].strip()

        if leaf == 'METADATA':
            spec, name, version = (single(k) for k in ('Metadata-Version', 'Name', 'Version'))
            self.metadata.update(name=name, version=version, metadata_version=spec,
                                 requires_python=single('Requires-Python', False),
                                 requires_dist=headers.get_all('Requires-Dist', []))
            if spec and not re.fullmatch(r'[0-9]+\.[0-9]+', spec):
                self.issue('metadata_version', path, f'Expected numeric major.minor, got {spec!r}')
            elif spec and spec.partition('.')[0].lstrip('0') not in ('', '1', '2'):
                self.issue('metadata_version', path, f'Unsupported core metadata major version: {spec!r}')
            if self.filename:
                if name and project_key(name) != project_key(self.filename[0]):
                    self.issue('name', path, f'Name {name!r} differs from filename {self.filename[0]!r}')
                if version and version_key(version) != version_key(self.filename[1]):
                    self.issue('version', path, f'Version {version!r} differs from filename {self.filename[1]!r}')
            return

        spec, pure = single('Wheel-Version'), single('Root-Is-Purelib')
        build = single('Build', False)
        tags = [value.strip() for value in headers.get_all('Tag', [])]
        self.metadata.update(wheel_version=spec, root_is_purelib=pure, build=build, tags=tags)
        if spec and not re.fullmatch(r'1\.[0-9]+', spec):
            self.issue('wheel_version', path, f'Expected Wheel-Version 1.x, got {spec!r}')
        if pure and pure.lower() not in ('true', 'false'):
            self.issue('purelib', path, 'Root-Is-Purelib must be true or false')
        if build and self.filename and build != self.filename[2]:
            self.issue('build', path, f'Build {build!r} differs from filename build {self.filename[2]!r}')
        if not tags:
            self.issue('tag', path, 'Add at least one Tag header')
            return
        # WHEEL lists individual triples; compare to the filename's Cartesian
        # product by membership and count, without materializing the product.
        triples = set()
        for tag in tags:
            if not tag_parts(tag) or '.' in tag:
                self.issue('tag', path, f'Expected an expanded python-abi-platform tag, got {tag!r}')
                continue
            triples.add(tuple(tag.lower().split('-')))
        if self.filename:
            python, abi, platform = tag_parts(self.filename[3])
            expected = len(python) * len(abi) * len(platform)
            if len(triples) != expected or any(
                    p not in python or a not in abi or s not in platform for p, a, s in triples):
                self.issue('tag_mismatch', path, f'Tag headers must cover {self.filename[3]} ({expected} triples)')

    def check_record(self, path):
        signatures = {path + '.jws', path + '.p7s'}
        seen = set()
        with self.archive.open(path) as raw, io.TextIOWrapper(raw, encoding='utf-8', newline='') as stream:
            rows = csv.reader(stream, strict=True)
            try:
                for row in rows:
                    if len(row) != 3 or not row[0]:
                        self.issue('record_row', path, f'Line {rows.line_num}: expected path,hash,size')
                        continue
                    member, digest, size = row
                    if member in seen:
                        self.issue('record_duplicate', member, f'Duplicate RECORD row at line {rows.line_num}')
                        continue
                    seen.add(member)
                    if member == path:
                        if digest or size:
                            self.issue('record_self', path, 'Leave both RECORD self-fields empty')
                    elif member not in self.files:
                        self.issue('record_stale', member, 'Listed in RECORD but missing from ZIP')
                    elif member in signatures:
                        self.issue('record_signature', member, 'Omit RECORD signature sidecars from RECORD')
                    else:
                        self.verify(member, digest, size)
            except csv.Error as exc:
                self.issue('record_csv', path, f'Line {rows.line_num}: {exc}')
                return
        for member in self.files:
            if member not in seen and member not in signatures:
                self.issue('record_missing', member, 'Add this ZIP member to RECORD')

    def verify(self, member, digest, size):
        entry = self.files[member]
        if size and not re.fullmatch('[0-9]+', size):
            self.issue('record_size', member, f'Invalid byte count {size!r}')
        elif size and (size.lstrip('0') or '0') != str(entry.file_size):
            self.issue('size_mismatch', member, f'RECORD says {size} bytes; ZIP has {entry.file_size}')
        algorithm, _, value = digest.partition('=')
        if not digest:
            self.issue('record_hash', member, 'Missing RECORD hash; regenerate with sha256')
            return
        try:
            hasher = hashlib.new(algorithm)
        except (ValueError, TypeError):
            self.issue('hash_algorithm', member, f'Unknown hash {algorithm!r}; regenerate with sha256')
            return
        if hasher.digest_size < 32:
            self.issue('hash_algorithm', member, f'Use a fixed digest of at least 256 bits instead of {algorithm!r}')
            return
        if (not re.fullmatch('[A-Za-z0-9_-]+', value)
                or len(value) != (hasher.digest_size * 8 + 5) // 6):
            self.issue('hash_format', member, f'Expected unpadded URL-safe base64 for {algorithm}')
            return
        try:
            with self.archive.open(entry) as stream:
                while block := stream.read(1024 * 1024):
                    hasher.update(block)
        except READ_ERRORS as exc:
            self.issue('unreadable', member, f'Cannot verify file: {exc}')
            return
        actual = base64.urlsafe_b64encode(hasher.digest()).rstrip(b'=').decode('ascii')
        if actual != value:
            self.issue('hash_mismatch', member, f'Content differs from RECORD; computed {algorithm}={actual}')
        else:
            self.verified += 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('wheels', nargs='+', type=Path)
    parser.add_argument('--json', action='store_true', help='write a single JSON report to stdout')
    args = parser.parse_args(argv)
    results = [Inspection(path).run() for path in args.wheels]
    if args.json:
        print(json.dumps({'results': results}, indent=2))
    else:
        for result in results:
            print(f"{result['status'].upper()} {result['path']!r}: {result['verified']} hashes verified, "
                  f"{len(result['issues'])} issues")
            for issue in result['issues']:
                target = repr(issue['member']) if issue['member'] else 'wheel'
                print(f"  {issue['code']} {target}: {issue['message']}")
    return int(any(r['issues'] for r in results))


if __name__ == '__main__':
    sys.exit(main())
