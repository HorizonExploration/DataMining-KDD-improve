"""Source-order sensitivity only. No inference about the user's requested sort order."""
import csv
import re

from fidelity import relation
from lineage import read, require


def align(table, source, positions):
    """Require a bijective same-named single-column key. All keys must agree."""
    if len(table)-1 != len(source) or len(source) < 2 or len(positions) != len(source):
        return table, 'shape'
    if len(set(positions)) != len(source) or len(set(table[0])) != len(table[0]):
        return table, 'ambiguous'
    options = set()
    for idx, name in enumerate(table[0]):
        if name not in source[0]:
            continue
        values = [r[name] for r in source]
        if any(not x.strip() for x in values) or len(set(values)) != len(source):
            continue
        mapping = dict(zip(values, positions))
        column = [r[idx] for r in table[1:]]
        if set(column) == set(mapping):
            options.add(tuple(mapping[x] for x in column))
    if len(options) != 1:
        return table, 'conflict' if options else 'no_key'
    order = options.pop()
    candidate = [table[0]] + [r for _, r in sorted(zip(order, table[1:]))]
    require(relation(table, candidate) in ('exact', 'reordered'), 'tuple drift')
    return candidate, 'same' if candidate == table else 'reordered'


def challenge(run, task, table):
    logs = run/'temp/logs'/task/'doc_extract'
    files = list(logs.glob('*.tsv'))
    if len(files) != 1:
        return table, 'not_single_document'
    f, = files
    with f.open(encoding='utf-8-sig', newline='') as stream:
        rows = list(csv.DictReader(stream, delimiter='\t'))
    if len(table)-1 != len(rows) or len(rows) < 2:
        return table, 'shape'
    doc = run/'temp'/task/'context/doc'/(f.stem+'.md')
    if not doc.is_file() or not f.with_suffix('.result.json').is_file():
        return table, 'missing_source'
    meta = read(f.with_suffix('.result.json'))
    if meta.get('primary_key') != ['record_id'] or 'record_id' not in rows[0]:
        return table, 'unsupported_key'
    lines = doc.read_text().splitlines()
    positions = []
    for r in rows:
        k = r['record_id']
        refs = (meta.get('provenance') or {}).get(k, {})
        if not k or not refs or not all(str(v).isdecimal() for v in refs.values()):
            return table, 'unanchored'
        n = min(map(int, refs.values()))
        if not (1 <= n <= len(lines)) or not re.search(r'(?<!\d)'+re.escape(k)+r'(?!\d)', lines[n-1]):
            return table, 'unanchored'
        positions.append(n)
    return align(table, rows, positions)
