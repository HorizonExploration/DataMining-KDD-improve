"""Recompute the alpha offline score and cost ledger. Does not need model or dataset access."""
import csv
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
    for stage in STAGES:
        scores = [Decimal(r[stage + '_course']) for r in rows]
        passed = [int(r[stage + '_official']) for r in rows]
        if not all(0 <= x <= 1 for x in scores) or not set(passed) <= {0, 1}:
            raise ValueError('Invalid scores for ' + stage)
        print(f'{stage:10s} {sum(scores)*100/len(rows):8.4f}  {sum(passed):2d}/{len(rows)}')
    print(f'Candidates: {candidates}/{len(rows)*3}, historical HTTP attempts: {adaptive}/{total}')


if __name__ == '__main__':
    verify(ROOT / 'results/alpha/offline60.csv')
