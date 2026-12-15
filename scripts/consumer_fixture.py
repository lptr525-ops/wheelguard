"""Build the offline consumer wheels in a new directory."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.test_wheelguard import make_wheel


def build(root):
    root.mkdir()
    links = root / 'local wheels'
    links.mkdir()
    make_wheel(links, 'supportlib', '1.0', 'value = 42\n')
    for version, variant in enumerate(('good', 'broken', 'repaired'), 1):
        folder = root / f'candidate [{variant}]'
        folder.mkdir()
        source = 'from supportlib import value\n'
        if variant == 'broken':
            source += 'import consumerdemo.missing\n'
        make_wheel(folder, 'consumerdemo', f'1.{version}', source, 'supportlib==1.0')


if __name__ == '__main__':
    build(Path(sys.argv[1]))
