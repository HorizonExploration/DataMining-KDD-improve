"""Offline evidence review for completed SQL runs. No SQL replay, model, gold or scoring."""
from __future__ import annotations

import argparse
import ast
from collections import Counter
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import sys

import duckdb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'champion/src/data_agent_baseline'))
from tools_v2.artifact_cache import digest_json, file_digest
from tools_v2.run_state import read_verified_prediction


class Skip(ValueError):
    """The audit cannot safely interpret this input."""


def require(ok, reason='unsupported_sql'):
    if not ok:
        raise Skip(reason)


def literal_result(source):
    """Only accept one direct assignment from run_sql with a string literal."""
    tree = ast.parse(source)
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Name) and n.func.id == 'run_sql']
    require(len(calls) == 1, 'multiple_or_missing_queries')
    call = calls[0]
    require(any(isinstance(n, ast.Assign) and n.value is call and len(n.targets) == 1
                and isinstance(n.targets[0], ast.Name) and n.targets[0].id == 'result'
                for n in tree.body), 'indirect_result')
    require(len(call.args) == 1 and not call.keywords and isinstance(call.args[0], ast.Constant)
            and isinstance(call.args[0].value, str), 'dynamic_sql')
    # Only the scaffold's direct result -> pred_df -> to_csv path. Never try to
    # infer lineage through a later pandas projection, reassignment or mutation.
    pos = next(i for i, stmt in enumerate(tree.body) if getattr(stmt, 'value', None) is call)
    names = []
    for stmt in tree.body[pos + 1:]:
        if (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call)
                and isinstance(stmt.value.func, ast.Name) and stmt.value.func.id == 'print'
                and not stmt.value.keywords and all(isinstance(x, (ast.Name, ast.Constant))
                                                     for x in stmt.value.args)):
            continue
        names.extend(n for n in ast.walk(stmt) if isinstance(n, ast.Name) and n.id in ('result', 'pred_df'))
    bridges = [s for s in tree.body[pos + 1:] if isinstance(s, ast.Assign) and len(s.targets) == 1
               and isinstance(s.targets[0], ast.Name) and s.targets[0].id == 'pred_df'
               and isinstance(s.value, ast.Name) and s.value.id == 'result']
    writes = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
              and n.func.attr == 'to_csv' and isinstance(n.func.value, ast.Name) and n.func.value.id == 'pred_df']
    guards = [n.left for n in ast.walk(tree) if isinstance(n, ast.Compare)
              and isinstance(n.left, ast.Name) and n.left.id == 'pred_df' and len(n.ops) == 1
              and isinstance(n.ops[0], (ast.Is, ast.IsNot)) and isinstance(n.comparators[0], ast.Constant)
              and n.comparators[0].value is None]
    require(len(bridges) == len(writes) == 1 and bridges[0].lineno < writes[0].lineno
            and set(names) == {bridges[0].value, bridges[0].targets[0], writes[0].func.value, *guards},
            'unverified_postprocessing')
    return call.args[0].value


def column(expr):
    names = expr.get('column_names', [])
    require(expr['type'] == 'COLUMN_REF' and len(names) in (1, 2))
    return names[-1].lower()


def constant(expr):
    require(expr['type'] == 'VALUE_CONSTANT' and not expr['value']['is_null'])
    v = expr['value']
    require(isinstance(v.get('value'), (int, float, str)))
    return v['type']['id'], v['value']


def predicates(expr):
    if not expr:
        return frozenset()
    kind = expr['type']
    args = expr.get('children', [])
    if kind == 'CONJUNCTION_AND':
        return frozenset().union(*(predicates(a) for a in args))
    if kind == 'COMPARE_EQUAL':
        name, values = column(expr['left']), [constant(expr['right'])]
    elif kind == 'COMPARE_IN' and len(args) > 1:
        name, values = column(args[0]), [constant(v) for v in args[1:]]
    elif kind == 'OPERATOR_IS_NOT_NULL':
        return frozenset({(column(args[0]), 'nonnull', ())})
    elif kind == 'FUNCTION' and expr.get('function_name') == '~~' and len(args) == 2:
        return frozenset({(column(args[0]), 'like', (constant(args[1]),))})
    else:
        raise Skip('unsupported_predicate')
    return frozenset({(name, 'in', tuple(sorted(set(values))))})


def field(expr):
    if expr['type'] == 'COLUMN_REF':
        return 'col', column(expr), expr.get('alias', expr['column_names'][-1])
    require(expr['type'] == 'FUNCTION' and not expr.get('filter'))
    alias = expr.get('alias')
    args = expr.get('children', [])
    if expr['function_name'] == 'count_star' and not args and not expr.get('distinct'):
        return 'rows', '', alias
    require(expr['function_name'] == 'count' and expr.get('distinct') and len(args) == 1)
    return 'distinct', column(args[0]), alias


@dataclass(frozen=True)
class Query:
    table: str
    fields: tuple
    filters: frozenset
    order: tuple
    limit: int | None
    group: str | None


def parse(conn, sql):
    # Bind SQL as *data*. No user statement is ever executed, even on parser failure.
    require(isinstance(sql, str) and 0 < len(sql) <= 65536)
    raw = conn.execute("SELECT json_serialize_sql(?,skip_null:=true,skip_empty:=true)", [sql]).fetchone()[0]
    doc = json.loads(raw)
    require(not doc.get('error') and len(doc.get('statements', [])) == 1)
    n = doc['statements'][0]['node']
    table = n.get('from_table', {})
    require(n['type'] == 'SELECT_NODE' and table.get('type') == 'BASE_TABLE'
            and n.get('aggregate_handling') == 'STANDARD_HANDLING'
            and not any(n.get(k) for k in ('cte_map', 'having', 'qualify', 'sample'))
            and not any(table.get(k) for k in ('catalog_name', 'schema_name', 'sample')))
    fields = tuple(field(f) for f in n['select_list'])
    order, limit, group = (), None, None
    for m in n.get('modifiers', []):
        if m['type'] == 'LIMIT_MODIFIER':
            require(not m.get('offset'))
            _, limit = constant(m['limit'])
            require(type(limit) is int and limit > 0)
        elif m['type'] == 'ORDER_MODIFIER':
            # Grouped category summaries may be sorted by ordinal or count.
            if not n.get('group_expressions'):
                order = tuple((column(v['expression']), v['type'], v['null_order']) for v in m['orders'])
        else:
            raise Skip('unsupported_sql')
    groups = n.get('group_expressions', [])
    if groups:
        require(len(groups) == 1 and n.get('group_sets') == [[0]])
        expr = groups[0]
        if expr['type'] == 'VALUE_CONSTANT':
            require(constant(expr)[1] == 1 and fields[0][0] == 'col')
            group = fields[0][1]
        else:
            group = column(expr)
    return Query(table['table_name'].lower(), fields, predicates(n.get('where_clause')), order, limit, group)


def observe(conn, sql):
    try:
        return parse(conn, sql)
    except (Skip, KeyError, TypeError, IndexError, duckdb.Error, RecursionError, json.JSONDecodeError):
        return None


def evidence_rows(output):
    count = re.search(r'rows_returned=(\d+)/(\d+)', output)
    if not count or not output.startswith('# explore_data'):
        return []
    rows = []
    for line in output.splitlines():
        match = re.fullmatch(r'\s*row (\d+): (\{.*\})\s*', line)
        if match:
            try:
                row = json.loads(match[2])
            except ValueError:
                return []
            if int(match[1]) != len(rows) + 1 or not isinstance(row, dict):
                return []
            rows.append(row)
    return rows if int(count[1]) == len(rows) else []


def visible(value):
    return isinstance(value, str) and value.strip() and '…' not in value \
        and '...<truncated, full_len=' not in value and not value.startswith('<binary len=')


def compare(probe, final, rows, prediction):
    """Detect observable alternatives, never infer which choice the question requires."""
    if not rows or probe.table != final.table or final.group or not prediction:
        return None
    if final.fields[0][0] == 'rows' and len(final.fields) == 1 and not final.limit and not final.order:
        if len(prediction) != 1 or len(prediction[0]) != 1:
            return None
        if (not probe.group and probe.filters == final.filters and len(rows) == 1
                and not probe.limit and all(k in ('rows', 'distinct') for k, _, _ in probe.fields)):
            totals = [rows[0].get(a) for k, _, a in probe.fields if k == 'rows']
            counts = [rows[0].get(a) for k, _, a in probe.fields if k == 'distinct']
            if (len(totals) == 1 and type(totals[0]) is int and str(totals[0]) == prediction[0][0]
                    and any(type(x) is int and 0 < x < totals[0] for x in counts)):
                return dict(kind='row_vs_distinct', alternatives=len(set(x for x in counts if type(x) is int)))
        if (probe.group and len(probe.fields) == 2 and probe.fields[0][:2] == ('col', probe.group)
                and probe.fields[1][0] == 'rows' and not probe.limit):
            # Other filters may differ, so this is a grouping observation only.
            names = {r.get(probe.fields[0][2]) for r in rows if visible(r.get(probe.fields[0][2]))}
            for key, op, options in final.filters:
                if (op == 'in' and key == probe.group and len(options) > 1
                        and sum(p[0] == key for p in final.filters) == 1
                        and all(t == 'VARCHAR' and value in names for t, value in options)):
                    return dict(kind='grouped_values_combined', categories=len(options),
                                same_other_filters=sorted(p for p in probe.filters if p[0] != key)
                                == sorted(p for p in final.filters if p[0] != key))
    if not (probe.order and final.order and probe.order[0] == final.order[0]
            and not probe.group and final.limit and probe.limit and probe.limit >= final.limit
            and len(rows) >= final.limit and len(prediction) == final.limit
            and all(k == 'col' for k, _, _ in probe.fields + final.fields)):
        return None
    removed = probe.filters - final.filters
    if not (len(removed) == 1 and next(iter(removed))[1] == 'in' and final.filters < probe.filters
            and all(p[0] != next(iter(removed))[0] for p in final.filters)):
        return None
    if any(alias and alias.lower() != name for _, name, alias in probe.fields + final.fields):
        return None
    mapping = {name: alias for _, name, alias in probe.fields}
    if (len(mapping) != len(probe.fields) or any(name not in mapping for _, name, _ in final.fields)
            or any(len(r) != len(final.fields) for r in prediction)):
        return None
    aliases = [mapping[name] for _, name, _ in final.fields]
    values = [[r.get(a) for a in aliases] for r in rows[:final.limit]]
    if not all(visible(v) for r in values for v in r):
        return None
    changed = sum(a != b for a, b in zip(values, prediction))
    if changed:
        return dict(kind='rank_scope_removed', compared=final.limit, positions_changed=changed,
                    same_full_order=probe.order == final.order)
    return None


def events(messages):
    calls, returned = {}, {}
    for batch, message in enumerate(messages):
        for item in message['parts']:
            part = item.get('part_kind')
            if part not in ('tool-call', 'tool-return', 'retry-prompt'):
                continue
            cid = item['tool_call_id']
            if part == 'tool-call':
                require(cid and cid not in calls, 'unpaired_trace')
                calls[cid] = (batch, item)
            else:
                require(cid in calls and cid not in returned and calls[cid][0] < batch
                        and calls[cid][1]['tool_name'] == item['tool_name'], 'unpaired_trace')
                returned[cid] = (batch, item)
    require(calls.keys() == returned.keys(), 'unpaired_trace')
    for num, (cid, (batch, item)) in enumerate(calls.items(), 1):
        at, reply = returned[cid]
        args = item.get('args')
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                args = {}
        sql = args.get('sql') if isinstance(args, dict) else None
        yield num, batch, at, item['tool_name'], sql, str(reply.get('content', ''))


def process_summary(calls):
    """Use response batches, not a guessed order within simultaneous calls."""
    runs = [e for e in calls if e[3] == 'run_solver']
    ok = [e for e in runs if re.search(r'(?m)^\[run_solver\] OK\b', e[5])]
    require(ok and runs[-1] == ok[-1], 'no_terminal_success')
    edits = [e for e in calls if e[3] == 'edit_solver' and e[5].startswith('Edited ./work')]
    require(edits and edits[-1][2] < runs[-1][1], 'no_bound_edit')
    after = [e for e in calls if e[1] > ok[0][2]]
    if any(e in edits for e in after):
        action = 'edited_and_reran'
    elif any(e in runs for e in after):
        action = 'reran_without_edit'
    else:
        action = 'review_only' if after else 'stopped'
    failed = [e for e in runs if e not in ok]
    recovered = sum(any(e[2] < edit[1] and edit[2] < ok[-1][1] for edit in edits) for e in failed)
    summary = dict(calls=len(calls), batches=len({e[1] for e in calls}),
                   explores=sum(e[3] == 'explore_data' for e in calls),
                   executions=len(runs), failed_runs=len(failed), recovered_runs=recovered,
                   first_success_then=action)
    return summary, edits[-1], runs[-1]


def review(conn, messages, source, prediction):
    calls = list(events(messages))
    process, edit, run = process_summary(calls)
    last_edit, cutoff = edit[:2]
    last_run, _, at, _, _, output = run
    feedback = []
    if (re.search(r'(?m)^ *\[run_solver\] 提示: 当前仅输出内部列', output)
            and not any(e[1] > at and e[3] in ('edit_solver', 'run_solver') for e in calls)):
        feedback.append(dict(kind='id_warning_no_revision', run=last_run))
    result = dict(process=process, last_edit=last_edit, last_run=last_run, feedback=feedback, comparisons=[],
                  probes_examined=0, comparable_table_probes=0, unsupported_probes=0)
    try:
        sql = literal_result(source)
    except (Skip, SyntaxError) as exc:
        return dict(result, status='skipped', reason=str(exc) if isinstance(exc, Skip) else 'invalid_python')
    final = observe(conn, sql)
    if final is None:
        return dict(result, status='skipped', reason='unsupported_final_sql')
    if not ((final.limit and final.order and all(k == 'col' for k, _, _ in final.fields))
            or (not final.limit and not final.order and not final.group and len(final.fields) == 1
                and final.fields[0][0] == 'rows')):
        return dict(result, status='skipped', reason='unsupported_final_shape')
    for num, _, returned_at, name, sql, text in calls:
        if name != 'explore_data' or returned_at >= cutoff:
            continue
        rows = evidence_rows(text)
        if not rows:
            continue
        result['probes_examined'] += 1
        probe = observe(conn, sql)
        if probe is None:
            result['unsupported_probes'] += 1
        elif probe.table == final.table:
            result['comparable_table_probes'] += 1
            flag = compare(probe, final, rows, prediction)
            if flag:
                result['comparisons'].append(dict(probe=num, **flag))
    return dict(result, status='reviewed')


def audit_task(conn, run, identity, task):
    work = run / 'temp' / task / 'workdir'
    folder = run / 'predictions' / task
    verified = read_verified_prediction(folder, identity, require_validation=True)
    validation = json.loads(verified.files['validation.json'])
    info = validation['source_info']
    source = (work / 'solver.py').read_bytes()
    require(validation['task_id'] == task and info['source_kind'] == 'sql_solver'
            and info['run_ok'] is True and info['receipt_eligible'] is True and info['fallback_ran'] is False
            and info['executed_solver_sha256'] == hashlib.sha256(source).hexdigest()
            and info['pre_copy_sha256'] == info['post_copy_sha256'] == verified.sha256
            and file_digest(work / 'prediction.csv') == verified.sha256, 'artifact_mismatch')
    logs = list((run / 'temp/logs' / task).glob('solver_allmsg.ok.attempt*.json'))
    require(len(logs) == 1, 'ambiguous_or_missing_trace')
    trace = logs[0].read_bytes()
    details = review(conn, json.loads(trace), source, verified.table[1:])
    return dict(task=task, solver_sha256=info['executed_solver_sha256'],
                trace_sha256=hashlib.sha256(trace).hexdigest(), **details)


def audit(run):
    require((run / 'exit-code.txt').read_text().strip() == '0', 'not_completed')
    manifest = json.loads((run / 'run_manifest.json').read_text())
    identity = digest_json(manifest['identity'])
    require(identity == manifest['identity_sha256'], 'invalid_manifest')
    tasks = manifest['tasks']
    require(isinstance(tasks, list) and tasks and all(isinstance(t, str) and re.fullmatch(r'task_[0-9]+', t)
            for t in tasks) and len(tasks) == len(set(tasks)), 'invalid_tasks')
    results = []
    with duckdb.connect(':memory:', config={'enable_external_access': False}) as conn:
        for task in tasks:
            try:
                results.append(audit_task(conn, run, identity, task))
            except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, RecursionError) as exc:
                reason = str(exc) if isinstance(exc, Skip) else 'missing_or_invalid_artifact'
                results.append(dict(task=task, status='invalid', reason=reason))
    flags = Counter()
    for row in results:
        flags.update({v['kind'] for v in row.get('feedback', []) + row.get('comparisons', [])})
    counts = Counter()
    actions = Counter()
    for row in results:
        if 'process' in row:
            actions[row['process']['first_success_then']] += 1
            counts.update({k: v for k, v in row['process'].items() if type(v) is int})
    return dict(run=run.name, identity=identity, process=dict(counts), after_success=dict(actions),
                status_counts=dict(Counter(x['status'] for x in results)),
                task_counts=dict(sorted(flags.items())), tasks=results)


def summary(report):
    """Compact review queue. Keep coverage explicit even when nothing was flagged."""
    rows = report['tasks']
    return dict(
        run=report['run'], total=len(rows), process=report['process'],
        after_success=report['after_success'], status_counts=report['status_counts'],
        skip_reasons=dict(Counter(r['reason'] for r in rows if 'reason' in r)),
        with_same_table_probe=sum(r.get('comparable_table_probes', 0) > 0 for r in rows),
        task_counts=report['task_counts'],
        queue=[{k: r[k] for k in ('task', 'last_edit', 'last_run', 'comparisons', 'feedback')}
               for r in rows if r.get('comparisons') or r.get('feedback')],
        invalid=[(r['task'], r['reason']) for r in rows if r['status'] == 'invalid'],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runs', type=Path, nargs='+', help='completed run directories')
    parser.add_argument('--summary', action='store_true', help='coverage and flagged cases only')
    args = parser.parse_args()
    paths = [p.resolve() for p in args.runs]
    if len(paths) != len(set(paths)):
        parser.error('duplicate run')
    try:
        reports = [audit(p) for p in paths]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc) if isinstance(exc, Skip) else 'cannot validate completed run')
    shown = [summary(r) for r in reports] if args.summary else reports
    print(json.dumps(dict(mode='offline_review', reports=shown), indent=2))
    return int(any(r['status_counts'].get('invalid') for r in reports))


if __name__ == '__main__':
    sys.exit(main())
