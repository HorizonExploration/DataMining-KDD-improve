"""Generate every derived variant first, then independently evaluate all variants."""
from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from refine_predictions import DEFAULT_STAGES, ROOT, generate


def evaluate(path: Path) -> tuple[dict[str, float], dict[str, int], dict[str, Any]]:
    subprocess.run(
        [sys.executable, str(ROOT / 'scripts/evaluate_run.py'), str(path)],
        check=True,
        stdout=subprocess.DEVNULL,
    )
    result = json.loads((path / 'evaluation.json').read_text(encoding='utf-8'))
    course = {t['task_id']: float(t['score']) for t in result['course_results']}
    official = {t['task_id']: int(t['score']) for t in result['official_results']}
    return course, official, result


def compare_cases(run: Path) -> list[tuple[str, list[Path], list[str]]]:
    return [('raw', [run], []), ('single', [run], ['dates', 'evidence', 'projection'])]


def build_cases(
    runs: list[Path], *, compare_only: bool, with_finalize: bool = False,
) -> list[tuple[str, list[Path], list[str]]]:
    cases = compare_cases(runs[0])
    single = cases[-1][2]
    if not compare_only:
        cases[1:1] = [(stage, runs[:1], [stage]) for stage in ('dates', 'projection', 'evidence')]
    if with_finalize:
        cases.append(('finalized', runs[:1], single + ['finalize']))
    if len(runs) > 1:
        cases.extend([
            ('vote', runs, single + ['vote']),
            ('ensemble', runs, list(DEFAULT_STAGES)),
            ('without_reference', runs[1:], list(DEFAULT_STAGES)),
        ])
    for i, run in enumerate(runs[1:], 1):
        cases.extend([(f'raw_{i}', [run], []), (f'single_{i}', [run], single)])
    return cases


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--compare-only',
        action='store_true',
        help='Compare verified predictions and refinement from exactly one full run',
    )
    parser.add_argument('--with-finalize', action='store_true',
                        help='Also evaluate optional output normalization against single on the first run')
    parser.add_argument('output', type=Path)
    parser.add_argument('runs', type=Path, nargs='+', help='Reference first, remaining sources in fixed order')
    args = parser.parse_args(argv)
    runs = args.runs
    if args.compare_only and len(runs) != 1:
        parser.error('--compare-only accepts exactly one source run')
    args.output.mkdir(parents=True, exist_ok=False)

    cases = build_cases(runs, compare_only=args.compare_only, with_finalize=args.with_finalize)
    replay_infos: dict[str, dict[str, Any]] = {}
    fingerprints = {}
    for name, sources, stages in cases:
        replay_infos[name] = generate(sources, args.output / name, stages, 3)
        for source, record in zip(sources, replay_infos[name]['source_runs'], strict=True):
            if fingerprints.setdefault(source, record) != record:
                raise ValueError(f'Source changed between replay cases: {source}')

    scores: dict[str, tuple[dict[str, float], dict[str, int]]] = {}
    summary: list[dict[str, Any]] = []
    for name, sources, _ in cases:
        course, official, eval_report = evaluate(args.output / name)
        scores[name] = (course, official)
        base_key = 'raw' + name[6:] if name.startswith('single_') else 'raw'
        if name == 'finalized':
            base_key = 'single'
        base = scores[base_key][0]
        replay = replay_infos[name]
        tasks_audit = replay.get('tasks') or {}
        expected = {task: info['sha256'] if info else None for task, info in tasks_audit.items()}
        if eval_report['prediction_hashes'] != expected:
            raise ValueError(f'Evaluation differs from generated predictions: {name}')
        changed_ids = [tid for tid, info in tasks_audit.items() if info and info.get('changed')]
        if name == 'finalized':
            previous = replay_infos[base_key]['tasks']
            changed_ids = [tid for tid, info in tasks_audit.items()
                           if info and info['sha256'] != previous[tid]['sha256']]
        improved_ids = [k for k in base if course[k] > base[k] + 1e-9]
        regressed_ids = [k for k in base if course[k] < base[k] - 1e-9]
        same_score_changed = [tid for tid in changed_ids if abs(course[tid] - base[tid]) <= 1e-9]
        src_meta = (replay.get('source_runs') or [{}])[0]
        row = {
            'case': name,
            **({'compared_to': base_key} if args.with_finalize else {}),
            'coverage': sum(1 for _ in (args.output / name).glob('predictions/*/prediction.csv')),
            'course': round(100 * sum(course.values()) / len(course), 4),
            'passed': sum(official.values()),
            'full': sum(1 for v in course.values() if v >= 0.9999),
            'partial': sum(1 for v in course.values() if 0.0001 < v < 0.9999),
            'zero': sum(1 for v in course.values() if v <= 0.0001),
            'changed': len(changed_ids),
            'improved': len(improved_ids),
            'regressed': len(regressed_ids),
            'changed_same_score': len(same_score_changed),
            'stage_order': replay.get('stage_order', []),
            'derived_identity_sha256': replay.get('derived_identity_sha256'),
            'source_run_identity_sha256': src_meta.get('identity_sha256'),
            'source_predictions_sha256': src_meta['predictions_sha256'],
            'source_exit_code': src_meta.get('exit_code'),
            'evaluators': eval_report.get('evaluators'),
            'predictions_sha256': eval_report.get('predictions_sha256'),
            'sources': [s.name for s in sources],
        }
        print(name, row['coverage'], row['course'], row['passed'], row['improved'], row['regressed'], flush=True)
        summary.append(row)

    if args.compare_only:
        raw, refined = summary[:2]
        count = len(scores['raw'][0])
        print(
            f"有效预测 {raw['coverage']}/{count}，课程分 {raw['course']:.4f} → {refined['course']:.4f}，"
            f"官方通过 {raw['passed']} → {refined['passed']}，"
            f"{refined['improved']} 题提分，{refined['regressed']} 题降分"
        )
        if args.with_finalize:
            final = summary[2]
            print(f"追加 finalize 后课程分 {final['course']:.4f}，官方通过 {final['passed']}，"
                  f"相对 single 有 {final['improved']} 题提分，{final['regressed']} 题降分")
    (args.output / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    with (args.output / 'scores.csv').open('w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow(['task'] + [f'{name}_{metric}' for name in scores for metric in ('course', 'official')])
        for k in scores['raw'][0]:
            writer.writerow([k] + [metric[k] for pair in scores.values() for metric in pair])

    if args.compare_only and raw['coverage'] != count:
        raise SystemExit('预测覆盖不完整，已保存缺失计零的对照结果。')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
