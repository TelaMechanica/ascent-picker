"""Build the Picker declarative ASCENT Widget SDK 0.1 catalog package.

The SDK manifest version is an independent 0.x line (the receiver runtime release
line is separate). The package carries metadata and a text view only; it does not
start the standalone monitor or deploy anything.
"""
import argparse
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile, ZipInfo


def build(output):
    view = json.dumps({
        'type': 'text',
        'text': 'ASCENT Picker is a standalone widget. Open the standalone Picker '
                'monitor to configure cells and apply a selection to a receiver.',
    }, sort_keys=True).encode() + b'\n'
    manifest = {
        'schema': 'ascent.widget.v0',
        'id': 'picker',
        'version': '0.1.0',
        'sdk': '0.1',
        'display_name': 'ASCENT Picker',
        'capabilities': [],
        'files': {'view.json': hashlib.sha256(view).hexdigest()},
        'view': 'view.json',
    }
    with ZipFile(output, 'x') as archive:
        for name, payload in (
            ('widget.json', json.dumps(manifest, sort_keys=True).encode() + b'\n'),
            ('view.json', view),
        ):
            entry = ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, payload)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    build(parser.parse_args().output)
