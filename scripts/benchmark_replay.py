"""Generate every variant first, then independently evaluate all variants."""
import argparse
import csv
import json
import subprocess
import sys
from pathlib import Path

from refine_predictions import ROOT, STAGES, generate


def evaluate(path):
    subprocess.run([sys.executable, str(ROOT/'scripts/evaluate_run.py'), str(path)],
                   check=True, stdout=subprocess.DEVNULL)
    result = json.loads((path/'evaluation.json').read_text())
    course = {t['task_id']: t['score'] for t in result['course_results']}
    official = {t['task_id']: t['score'] for t in result['official_results']}
    return course, official


def compare_cases(run):
    return [('raw', [run], []), ('single', [run], ['dates', 'evidence', 'projection'])]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--compare-only', action='store_true',
                        help='Compare verified predictions and refinement from exactly one full run')
    parser.add_argument('output', type=Path)
    parser.add_argument('runs', type=Path, nargs='+', help='Reference first, remaining sources in fixed order')
    args = parser.parse_args()
    runs = args.runs
    if args.compare_only and len(runs) != 1:
        parser.error('--compare-only accepts exactly one source run')
    args.output.mkdir(parents=True, exist_ok=False)
    cases = compare_cases(runs[0])
    single = cases[-1][2]
    if not args.compare_only:
        cases[1:1] = [(stage, runs[:1], [stage]) for stage in ('dates', 'projection', 'evidence')]
    if len(runs) > 1:
        cases.extend([('vote', runs, single+['vote']), ('ensemble', runs, list(STAGES)),
                      ('without_reference', runs[1:], list(STAGES))])
    for i, run in enumerate(runs[1:], 1):
        cases.extend([(f'raw_{i}', [run], []), (f'single_{i}', [run], single)])
    for name, sources, stages in cases:
        generate(sources, args.output/name, stages, 3)
    scores = {}
    summary = []
    for name, sources, _ in cases:
        course, official = evaluate(args.output/name)
        scores[name] = course, official
        base = scores['raw'+name[6:] if name.startswith('single_') else 'raw'][0]
        row = dict(case=name, coverage=sum(1 for _ in (args.output/name).glob('predictions/*/prediction.csv')),
                   course=round(100*sum(course.values())/len(course), 4), passed=sum(official.values()),
                   improved=sum(course[k]>base[k] for k in base), regressed=sum(course[k]<base[k] for k in base),
                   sources=[s.name for s in sources])
        print(name, row['coverage'], row['course'], row['passed'], row['improved'], row['regressed'], flush=True)
        summary.append(row)
    if args.compare_only:
        raw, refined = summary
        count = len(scores['raw'][0])
        print(f"有效预测 {raw['coverage']}/{count}，课程分 {raw['course']:.4f} → {refined['course']:.4f}，"
              f"官方通过 {raw['passed']} → {refined['passed']}，"
              f"{refined['improved']} 题提分，{refined['regressed']} 题降分")
    (args.output/'summary.json').write_text(json.dumps(summary, indent=2))
    with (args.output/'scores.csv').open('w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['task'] + [f'{name}_{metric}' for name in scores for metric in ('course','official')])
        for k in scores['raw'][0]:
            writer.writerow([k] + [metric[k] for pair in scores.values() for metric in pair])

    if args.compare_only and raw['coverage'] != count:
        raise SystemExit('预测覆盖不完整，已保存缺失计零的对照结果。')


if __name__ == '__main__':
    main()
