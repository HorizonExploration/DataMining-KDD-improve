"""Only called after all prediction snapshots are frozen."""
from collections import Counter
import itertools
from pathlib import Path

from lineage import require, read
from fidelity import relation
import evaluate_run as ev


def paired(stages, rows, label, tmp):
    scores = {}
    for stage, history in stages.items():
        report = ev.evaluate_run_dir(tmp / label / stage)
        if history:
            old = read(history / 'evaluation.json')
            for key in ('prediction_hashes', 'course_score_100', 'official_task_accuracy', 'evaluators'):
                require(report[key] == old[key], f'{label} {stage} {key} mismatch')
        for key, field in [('course_results', 'score'), ('official_results', 'passed')]:
            by_id = {x['task_id']: x[field] for x in report[key]}
            if history:
                require(by_id == {x['task_id']: x[field] for x in old[key]}, 'per-task score drift')
            for row in rows:
                row[stage+'_'+field] = by_id[row['task']]
        scores[stage] = dict(course=round(report['course_score_100'], 4),
                             passed=sum(x['passed'] for x in report['official_results']),
                             full=sum(x['score'] == 1 for x in report['course_results']),
                             zero=sum(x['score'] == 0 for x in report['course_results']))
        if stage != 'raw':
            prev = 'raw' if stage == 'single' else 'single'
            for f in ['passed', 'score']:
                delta = [r[stage+'_'+f] - r[prev+'_'+f] for r in rows]
                scores[stage][f+'_gains'] = sum(x > 0 for x in delta)
                scores[stage][f+'_losses'] = sum(x < 0 for x in delta)
    return scores


def diagnose(tmp, rows):
    """Separate order-only disagreements from tuple mismatches after scoring."""
    official = ev._load_module('kdd_official_evaluator', Path('DataSpace/evaluation/evaluate.py'))
    bench = Path('data/DataSpace-Benchmark')
    for row in rows:
        row['disagreement'] = ''
        if row['guarded_passed'] or row['guarded_score'] != 1:
            continue
        task = row['task']
        cfg = official.load_task_config(bench/'evaluation/configs'/(task+'.json'))
        gold = official.normalize_gold_rows(official.read_strict_csv(
            bench/'output'/task/'gold.csv', participant_output=False), cfg)
        table = official.read_strict_csv(tmp/row['run']/'guarded/predictions'/task/'prediction.csv',
                                         participant_output=True)
        row['disagreement'] = 'tuple_or_type'
        if len(table.headers) == len(cfg.columns) and len(table.rows) == len(gold):
            mat = official.precompute_prediction_columns(table, cfg)
            for perm in itertools.permutations(range(len(cfg.columns))):
                x = official.rows_for_permutation(mat, perm, len(gold))
                if x is not None and official.relations_equal(gold, x, order_sensitive=False):
                    row['disagreement'] = 'order_only' if cfg.order_sensitive else 'unresolved'
                    break


def controls(tmp, records):
    course = ev._load_module('kdd_course_evaluator', Path('champion/src/data_agent_baseline/run_compare_to_gt.py'))
    official = ev._load_module('kdd_official_evaluator', Path('DataSpace/evaluation/evaluate.py'))
    bench = Path('data/DataSpace-Benchmark')
    tests = []
    for r in records:
        if not r['single_passed'] or r['single_score'] != 1:
            continue
        task = r['task']
        path = tmp / r['run'] / 'single/predictions' / task / 'prediction.csv'
        table = official.read_strict_csv(path, participant_output=True)
        source = [list(table.headers)] + [list(row) for row in table.rows]
        swap = next(((j, cols[0]) for j in range(2, len(source))
                     if len(cols := [i for i, v in enumerate(source[j]) if v != source[1][i]]) > 1), None)
        if not swap:
            continue
        j, col = swap
        cfg = official.load_task_config(bench/'evaluation/configs'/(task+'.json'))
        gold = official.normalize_gold_rows(official.read_strict_csv(
            bench/'output'/task/'gold.csv', participant_output=False), cfg)
        for kind in ('cell', 'row'):
            copy = [a.copy() for a in source]
            if kind == 'cell':
                copy[1][col], copy[j][col] = copy[j][col], copy[1][col]
            else:
                copy[1], copy[j] = copy[j], copy[1]
            def sig(x):
                return Counter(course.column_signature(list(c)) for c in zip(*x[1:]))
            require(sig(copy) == sig(source), 'control broke column signatures')
            candidate = official.CsvTable(headers=table.headers, rows=tuple(map(tuple, copy[1:])))
            matrix = official.precompute_prediction_columns(candidate, cfg)
            unordered = ordered = False
            for perm in itertools.permutations(range(len(cfg.columns))):
                x = official.rows_for_permutation(matrix, perm, len(gold))
                if x is not None:
                    unordered |= official.relations_equal(gold, x, order_sensitive=False)
                    ordered |= official.relations_equal(gold, x, order_sensitive=cfg.order_sensitive)
            tests.append(dict(run=r['run'], task=task, variant=kind, row=j, column=col+1 if kind == 'cell' else '',
                              signal=relation(source, copy), unordered=unordered, official=ordered))
    return tests


def process_report(rows):
    """Descriptive within-question contrasts, never used in output selection."""
    tasks = sorted({r['task'] for r in rows})
    detail = []
    for task in tasks:
        same = [r for r in rows if r['task'] == task]
        wins = [r for r in same if r['single_passed']]
        losses = [r for r in same if not r['single_passed']]
        item = dict(task=task, passed=len(wins), failed=len(losses))
        for k in ('calls', 'explores', 'failed_runs', 'erased'):
            def avg(group):
                return sum(x[k] for x in group) / len(group)
            item[k+'_failed_minus_passed'] = round(avg(losses)-avg(wins), 3) if wins and losses else ''
        detail.append(item)
    return detail
