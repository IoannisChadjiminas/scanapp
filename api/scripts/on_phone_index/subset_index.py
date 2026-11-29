"""Writes a published phone index without some row kinds (`app.phone_index_subset`).

    python scripts/on_phone_index/subset_index.py --full <root>/<version> \
        [--variant <root>/<other model's version>] --exclude language --out <root>

The new index has the full index's rows minus the excluded kinds, in the same order, in all its
files: ids, card details, vectors and printings (a printing of a left-out row is left out). Its
version file carries `subset_of` (the full index's version, the rule and the excluded kinds), which
the manifest route checks against the full index before serving it. `--variant` also writes
another picture model's index of the new rows (`variant_of` the new index), from that model's
index of the full rows: activate it with `ACTIVE.<model>`.

Both folders are written next to the full index under `--out` and named by their content. Nothing is
activated: write a version to `ACTIVE.next` and rename it to `ACTIVE` (or `ACTIVE.<model>`) by hand.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.phone_index_subset import RULE, normalize_excluded, row_kinds  # noqa: E402

VECTORS = 'card_index.f16.bin'
IDS = 'card_index.ids.txt'
META = 'card_index.meta.tsv'
PRINTS = 'card_index.prints.tsv'
VERSION = 'card_index.version.json'


def _info(data: bytes) -> dict:
    return {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}


def _write(out: Path, identity: dict, body: dict[str, bytes]) -> Path:
    """Writes `body` and its version file into a folder named by the content; returns it."""
    identity = dict(identity, files={name: _info(data) for name, data in body.items()})
    version = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    identity['version'] = version
    target = out / version
    if target.exists():
        return target
    temporary = out / f'.{version}.{os.getpid()}.tmp'
    shutil.rmtree(temporary, ignore_errors=True)
    temporary.mkdir(parents=True)
    for name, data in body.items():
        (temporary / name).write_bytes(data)
    (temporary / VERSION).write_text(json.dumps(identity))
    temporary.rename(target)
    return target


def subset_files(full: Path, excluded: tuple[str, ...]) -> tuple[dict[str, bytes], list[bool]]:
    """The full index's files without the excluded rows, and which rows were kept."""
    meta = json.loads((full / VERSION).read_text())
    ids = (full / IDS).read_bytes().decode('utf-8').splitlines()
    keep = [kind not in excluded for kind in row_kinds(ids)]
    left_out = {card_id for card_id, kept in zip(ids, keep) if not kept}
    width = meta['dims'] * 2
    vectors = (full / VECTORS).read_bytes()
    if len(vectors) != len(ids) * width:
        raise ValueError('vectors file does not hold one row per id')
    lines = (full / META).read_bytes().decode('utf-8').splitlines(keepends=True)
    header = [line for line in lines[:1] if line.startswith('#')]
    body = lines[len(header):]
    if len(body) != len(ids):
        raise ValueError('meta file does not hold one row per id')
    files = {
        VECTORS: b''.join(vectors[i * width:(i + 1) * width] for i, k in enumerate(keep) if k),
        IDS: ''.join(f'{card_id}\n' for card_id, k in zip(ids, keep) if k).encode('utf-8'),
        META: ''.join(header + [line for line, k in zip(body, keep) if k]).encode('utf-8'),
    }
    if (full / PRINTS).exists():
        lines = (full / PRINTS).read_bytes().decode('utf-8').splitlines(keepends=True)
        at = lines[0][1:].rstrip('\n').split('\t').index('reprint_of')

        def kept(line: str) -> bool:
            fields = line.rstrip('\n').split('\t')
            return not (at < len(fields) and fields[at] in left_out)

        files[PRINTS] = ''.join(lines[:1] + [line for line in lines[1:] if kept(line)]).encode('utf-8')
    return files, keep


def write_subset(full: Path, excluded, out: Path, variant: Path | None = None) -> tuple[Path, Path | None]:
    excluded = normalize_excluded(excluded)
    if not excluded:
        raise ValueError('nothing to leave out')
    meta = json.loads((full / VERSION).read_text())
    if 'subset_of' in meta or 'variant_of' in meta:
        raise ValueError('the full index must be a published full index')
    files, keep = subset_files(full, excluded)
    identity = {k: v for k, v in meta.items() if k not in ('version', 'files', 'extends')}
    identity.update(rows=sum(keep),
                    subset_of={'version': full.name, 'rule': RULE, 'excluded': list(excluded),
                               'rows': len(keep)})
    subset = _write(out, identity, files)
    if variant is None:
        return subset, None
    other = json.loads((variant / VERSION).read_text())
    if other.get('variant_of') != full.name or other.get('rows') != len(keep):
        raise ValueError('the variant is not the full index\'s rows')
    width = other['dims'] * 2
    vectors = (variant / VECTORS).read_bytes()
    body = dict(files)
    body[VECTORS] = b''.join(vectors[i * width:(i + 1) * width] for i, k in enumerate(keep) if k)
    identity = {k: v for k, v in other.items() if k not in ('version', 'files', 'variant_of')}
    identity.update(rows=sum(keep), variant_of=subset.name)
    return subset, _write(out, identity, body)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--full', type=Path, required=True)
    parser.add_argument('--variant', type=Path)
    parser.add_argument('--exclude', default='language')
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    subset, variant = write_subset(args.full, args.exclude.split(','), args.out, args.variant)
    print(json.dumps({'subset': subset.name, 'variant': variant.name if variant else None,
                      'rows': json.loads((subset / VERSION).read_text())['rows']}))


if __name__ == '__main__':
    main()
