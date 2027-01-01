"""Verify published alpha ledgers locally, without a model, API key or dataset."""
import argparse
import csv
import hashlib
import json
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STAGES = ('raw', 'refine', 'single', 'vote', 'video', 'joint',
          'raw_b', 'refine_b', 'single_b', 'raw_c', 'refine_c', 'single_c')


def verify(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        rows = list(csv.DictReader(stream))
    if len(rows) != 60 or len({r['task'] for r in rows}) != 60:
        raise ValueError('Expected 60 distinct task records')
    total = adaptive = candidates = 0
    for r in rows:
        n = int(r['candidates'])
        http = [int(r[f'http_{k}']) for k in 'abc']
        if n not in (2, 3) or min(http) <= 0 or r['fixed_joint_wave'] != r['joint_wave']:
            raise ValueError('Invalid candidate or request record: ' + r['task'])
        for method in ('joint', 'vote', 'video'):
            source = int(r[method + '_wave'])
            if not 1 <= source <= n:
                raise ValueError('Unused source: ' + r['task'])
            selected = ('single', 'single_b', 'single_c')[source - 1]
            for field in ('_course', '_official'):
                if Decimal(r[method + field]) != Decimal(r[selected + field]):
                    raise ValueError('Score differs from selected table: ' + r['task'])
        candidates += n
        total += sum(http)
        adaptive += sum(http[:n])
    summaries = {}
    for stage in STAGES:
        scores = [Decimal(r[stage + '_course']) for r in rows]
        passed = [int(r[stage + '_official']) for r in rows]
        if not all(0 <= x <= 1 for x in scores) or not set(passed) <= {0, 1}:
            raise ValueError('Invalid scores for ' + stage)
        summaries[stage] = (round(sum(scores) * 100 / len(rows), 4), sum(passed), len(rows))
        print(f'{stage:10s} {sum(scores)*100/len(rows):8.4f}  {sum(passed):2d}/{len(rows)}')
    print(f'Candidates: {candidates}/{len(rows)*3}, historical HTTP attempts: {adaptive}/{total}')
    return summaries


def verify_pilot(path, pilot):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        rows = list(csv.DictReader(stream))
    groups = {wave: [r for r in rows if r['wave'] == wave]
              for wave in ('p15', 'wave1', 'wave2', 'wave3')}
    tasks = {r['task'] for r in groups['wave1']}
    keys = {(r['task'], r['wave']) for r in rows}
    if (len(tasks) != 4 or len(keys) != len(rows)
            or any(r['wave'] not in groups or r['task'] not in tasks for r in rows)
            or any(len(groups[g]) != 4 for g in ('p15', 'wave1', 'wave2'))):
        raise ValueError('Invalid pilot tasks or waves')
    current = groups['wave1'] + groups['wave2'] + groups['wave3']

    def total(items, key):
        return sum(int(r[key]) for r in items)

    def score(items, field):
        values = [Decimal(r[field + '_score']) for r in items]
        return dict(course=float(sum(values) * 100 / len(items)),
                    passed=total(items, field + '_pass'), zeros=values.count(0))

    for wave, items in groups.items():
        attempts = total(items, 'attempts')
        if wave != 'p15' and attempts >= pilot['configuration']['max_stage_requests']:
            raise ValueError('Request limit reached in ' + wave)
        print(f"{wave:10s} HTTP {attempts:3d}  Solver {total(items, 'solver_attempts'):2d}  "
              f"usage {total(items, 'usage_rows'):3d}  "
              f"reported tokens {total(items, 'prompt_tokens') + total(items, 'completion_tokens'):,}")
    for key in ('attempts', 'usage_rows'):
        if total(current, key) != pilot[key]:
            raise ValueError('Pilot total mismatch: ' + key)
    tokens = total(current, 'prompt_tokens') + total(current, 'completion_tokens')
    if tokens != pilot['tokens_reported'] or len(current) != pilot['candidates']:
        raise ValueError('Pilot token or candidate count mismatch')
    scores = {field: score(groups['wave1'], field) for field in ('raw', 'single')}
    for method, flag in [('joint', 'joint_selected'), ('plurality', 'vote_selected')]:
        selected = [r for r in current if r[flag] == '1']
        if len(selected) != len(tasks) or {r['task'] for r in selected} != tasks:
            raise ValueError('Missing or duplicate selection: ' + method)
        if pilot['selection_matches_first_single'] and selected != groups['wave1']:
            raise ValueError('Selection differs from first wave: ' + method)
        scores[method] = score(selected, 'single')
    if scores != pilot['scores']:
        raise ValueError('Pilot score mismatch')
    print(f"Pilot: {len(current)} candidates, {pilot['attempts']} HTTP attempts "
          f"+ {pilot['preflight_attempts']} preflight, {tokens:,} reported tokens")
    for name, s in scores.items():
        print(f"{name:10s} {s['course']:8.4f}  {s['passed']}/{len(tasks)}")


def check_digest(path, expected):
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError('SHA-256 mismatch: ' + path.name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--submission-zip', type=Path, help='Original DataAgent-alpha-final.zip')
    args = parser.parse_args()
    base = ROOT / 'results/alpha'
    release = json.loads((base / 'release.json').read_text(encoding='utf-8'))
    for name, digest in release['ledgers_sha256'].items():
        check_digest(base / name, digest)
    old = release['historical_submission']
    if args.submission_zip:
        check_digest(args.submission_zip, old['sha256']['DataAgent-alpha-final.zip'])
        print('Original submission SHA-256 verified')
    history = verify(base / 'offline60.csv')
    if history['video'] != (Decimal(str(old['course_100'])), old['official_pass'], old['tasks']):
        raise ValueError('Historical submission score mismatch')
    verify_pilot(base / 'online4.csv', release['online_pilot'])


if __name__ == '__main__':
    main()
