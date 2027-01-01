"""Column evidence and row consistency. Does not load questions, predictions or labels."""
import csv
from collections import Counter
from pathlib import Path
import sys

sys.path.insert(0, str(Path.cwd() / 'champion/src/data_agent_baseline'))
from data_quality.columns import resolve


def relation(before, after):
    """Exact column projection with multiplicities. Does not infer semantic equivalence."""
    for a in (before, after):
        if not a or not a[0] or any(len(r) != len(a[0]) for r in a):
            return 'malformed'
        if len(set(a[0])) != len(a[0]):
            return 'ambiguous_header'
    if not set(after[0]).issubset(before[0]):
        return 'schema_change'
    ids = [before[0].index(h) for h in after[0]]
    x = [tuple(row[i] for i in ids) for row in before[1:]]
    y = list(map(tuple, after[1:]))
    if x == y:
        return 'exact' if before[0] == after[0] else 'projection'
    if Counter(x) == Counter(y):
        return 'reordered'
    if len(x) == len(y) and all(Counter(a) == Counter(b) for a, b in zip(zip(*x), zip(*y))):
        return 'broken_pairs'
    return 'row_count_change' if len(x) != len(y) else 'value_change'


def transform(src, dest, kinds, delimiter=','):
    """Write a fresh file plus per-column audit. The input remains the raw sidecar."""
    with src.open(encoding='utf-8-sig', newline='') as stream:
        header, *rows = csv.reader(stream, delimiter=delimiter, strict=True)
    if not header or len(set(header)) != len(header) or not kinds.keys() <= set(header):
        raise ValueError('ambiguous or missing columns')
    if any(len(r) != len(header) for r in rows):
        raise ValueError('ragged table')
    log = {}
    for col, kind in kinds.items():
        i = header.index(col)
        out, log[col] = resolve([r[i] for r in rows], kind)
        for r, value in zip(rows, out, strict=True):
            r[i] = value
    with dest.open('x', encoding='utf-8', newline='') as stream:
        csv.writer(stream, delimiter=delimiter).writerows([header, *rows])
    return log


if __name__ == '__main__':
    import argparse
    import json
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('target', type=Path)
    parser.add_argument('schema', type=json.loads)
    parser.add_argument('--delimiter', default=',')
    args = parser.parse_args()
    print(json.dumps(transform(args.source, args.target, args.schema, args.delimiter), ensure_ascii=False))
