"""Trace verified completed runs. No evaluator imports, no archived code execution."""
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path.cwd() / 'scripts'))
import audit_query_transitions as audit
import refine_predictions as ref
from fidelity import relation, resolve


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def require(ok, label):
    if not ok:
        raise ValueError(label)


def docs(run, task, sql):
    """Match only explicit TSV pairs. Token hits are NOT proven input dependencies."""
    tokens = set(re.findall(r'\w+', sql.casefold()))
    for path in sorted((run / 'temp/logs' / task / 'doc_extract').glob('*.tsv')):
        with path.open(encoding='utf-8-sig', newline='') as stream:
            reader = csv.DictReader(stream, delimiter='\t')
            names = reader.fieldnames or []
            rows = list(reader)
        require(len(set(names)) == len(names) and all(None not in r and None not in r.values()
                                                       for r in rows), 'ragged document')
        pairs = [k[:-4] for k in names if k.endswith('_raw') and k[:-4]+'_final' in names]
        digest = sha(path)
        for k in pairs or [None]:
            old = [r[k+'_raw'] for r in rows] if k else []
            new = [r[k+'_final'] for r in rows] if k else []
            gaps = sum(bool(x.strip()) and not y.strip() for x, y in zip(old, new))
            kind = 'text'
            # Only audit hypotheses. No replacing source columns or executing SQL.
            if any(re.search(r'\d+/\d+/\d+|年.+月.+日', s) for s in old):
                kind = 'date'
            elif any(re.fullmatch(r'[+-]?\d+[.,]\d+', s) for s in old):
                kind = 'numeric'
            resolved, log = resolve(old, kind)
            yield dict(table=path.stem, tsv_sha256=digest, rows=len(rows), field=k or '',
                       changed=sum(x != y for x, y in zip(old, new)), erased=gaps,
                       sql_token=int(bool(k and {k.casefold(), k.casefold()+'_final'} & tokens)),
                       hypothesis=kind, decision=log['decision'],
                       different_if_resolved=sum(a != b for a, b in zip(resolved, new))
                       if log['decision'] == 'resolved' else '')


def sequence(log):
    batches = {}
    for _, batch, _, name, _, _ in audit.events(log):
        batches.setdefault(batch, []).append(name)
    return ['+'.join(sorted(names)) for _, names in sorted(batches.items())]


def prepare(label, run, single, tmp):
    """Create independent snapshots and compare production single against archived output."""
    metadata = audit.audit(run)
    tasks = read(Path('data/public_reference_tasks.json'))['task_ids']
    require(set(tasks) == {r['task'] for r in metadata['tasks']}, 'task population mismatch')
    info = read(single / 'replay.json')
    require((single / 'exit-code.txt').read_text().strip() == '0' and info['sources'] == [run.name]
            and info['stage_order'] == ['dates', 'evidence', 'projection']
            and info['source_runs'][0]['identity_sha256'] == metadata['identity'], 'different replay')
    from recovery import replay
    from source_order import challenge
    records, documents, transitions, evidence_lines = [], [], Counter(), []
    for item in metadata['tasks']:
        task = item['task']
        require('process' in item, f'{task} invalid trace')
        src = run / 'predictions' / task / 'prediction.csv'
        dst = single / 'predictions' / task / 'prediction.csv'
        archived = info['tasks'][task]
        require(archived['input_prediction_sha256'] == sha(src) and archived['sha256'] == sha(dst),
                'prediction drift')
        log, = (run / 'temp/logs' / task).glob('solver_allmsg.ok.attempt*.json')
        require(sha(log) == item['trace_sha256'], 'trace drift')
        seq = ['START', *sequence(read(log)), 'END']
        transitions.update(zip(seq, seq[1:]))
        try:
            sql = audit.literal_result((run / 'temp' / task / 'workdir/solver.py').read_bytes())
        except (SyntaxError, audit.Skip):
            sql = ''
        tables = list(docs(run, task, sql))
        documents.extend(dict(run=label, task=task, **z) for z in tables)
        with src.open(encoding='utf-8-sig', newline='') as stream:
            raw = list(csv.reader(stream))
        folder = Path('data/input60') / task
        q = read(folder / 'task.json')['question']
        contract = ref.extract_minimal_contract(q)
        dates = ref.dates_with_audit(q, raw)[0]
        evidence = ref.evidence_with_audit(q, dates, folder/'context', contract=contract)[0]
        result = ref.projection_with_audit(q, evidence, contract=contract)[0]
        with dst.open(encoding='utf-8-sig', newline='') as stream:
            require(result == list(csv.reader(stream)), f'{task} replay mismatch')
        final, reasons, _ = ref.finalize_with_audit(q, result, contract=contract)
        alternatives, events, status = replay(run, task, tables, raw, q, folder, contract, result)
        evidence_lines.extend(dict(run=label, task=task, **e) for e in events)
        ordered, order_status = challenge(run, task, alternatives.get('guarded', result))
        alternatives['ordered'] = ordered
        for stage, path in [('raw', src), ('single', dst), ('optional', None), ('ordered', None),
                            ('coalesce', None), ('guarded', None)]:
            out = tmp / label / stage / 'predictions' / task / 'prediction.csv'
            out.parent.mkdir(parents=True)
            if path:
                out.write_bytes(path.read_bytes())
            else:
                with out.open('x', encoding='utf-8', newline='') as stream:
                    target = final if stage == 'optional' else alternatives.get(stage, result)
                    csv.writer(stream, lineterminator='\n').writerows(target)
        records.append(dict(run=label, task=task, raw_hash=sha(src), single_hash=sha(dst),
                            guarded_hash=sha(tmp/label/'guarded/predictions'/task/'prediction.csv'),
                            solver_hash=item['solver_sha256'], log_hash=item['trace_sha256'],
                            tables=len({z['table'] for z in tables}), pairs=sum(bool(z['field']) for z in tables),
                            erased=sum(z['erased'] for z in tables), literal_sql=int(bool(sql)),
                            sql_review=item['status'], **item['process'], sequence='>'.join(seq),
                            recovery=status, recovered=sum(e['supported'] for e in events) if 'guarded' in alternatives else 0,
                            order_probe=order_status,
                            recovery_effect=relation(result, alternatives.get('guarded', result)),
                            dates=relation(raw, dates), evidence=relation(dates, evidence),
                            projection=relation(evidence, result), optional=relation(result, final),
                            optional_reason='|'.join(reasons)))
    for stage in ['raw', 'single', 'optional', 'guarded', 'coalesce', 'ordered']:
        (tmp / label / stage / 'exit-code.txt').write_text('0\n')
    edges = [dict(run=label, source=a, target=b, count=n) for (a, b), n in sorted(transitions.items())]
    return records, documents, edges, evidence_lines
