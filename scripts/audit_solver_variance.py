"""Read-only three-run diagnostic. Never generate or publish predictions."""
import argparse
import json
from pathlib import Path

from refine_predictions import ROOT, vote
from tools_v2.artifact_cache import digest_json
from tools_v2.run_state import read_verified_prediction


def load_run(run, public):
    int((run / 'exit-code.txt').read_text().strip())
    manifest = json.loads((run / 'run_manifest.json').read_text())
    evaluation = json.loads((run / 'evaluation.json').read_text())
    identity = digest_json(manifest['identity'])
    hashes = evaluation['prediction_hashes']
    if (identity != manifest['identity_sha256'] or identity != evaluation['manifest_identity_sha256']
            or set(manifest['tasks']) != public or set(hashes) != public
            or digest_json(hashes) != evaluation['predictions_sha256'] or not evaluation['snapshot_verified']):
        raise ValueError(f'Invalid full-run evaluation: {run}')
    tables = {}
    required = bool(manifest['identity']['configuration']['KDD_QUALITY_FEATURES'])
    for task, checksum in hashes.items():
        folder = run / 'predictions' / task
        if checksum is None and not (folder / 'prediction.csv').exists():
            continue
        verified = read_verified_prediction(folder, identity, require_validation=required)
        if verified.sha256 != checksum:
            raise ValueError(f'Stale evaluation: {folder}')
        tables[task] = verified.table
    metrics = []
    for key in ('course_results', 'official_results'):
        rows = evaluation[key]
        scores = {row['task_id']: row['score'] for row in rows}
        if set(scores) != public or len(rows) != len(public):
            raise ValueError(f'Invalid {key}: {run}')
        metrics.append(scores)
    return tables, metrics, evaluation['evaluators']


def diagnose(tables, scores):
    common = sorted(set.intersection(*(set(group) for group in tables)))
    if not common:
        raise ValueError('No common completed tasks')
    values = {task: [marks[0][task] for marks in scores] for task in common}
    rows = []
    for first in range(3):
        order = [first] + [index for index in range(3) if index != first]
        for minimum in (3, 2):
            changes = {}
            for task in common:
                candidates = [(str(index), tables[index][task], []) for index in order]
                picked = order[vote(candidates, minimum)]
                if picked != first:
                    changes[task] = [new[task] - old[task] for old, new in zip(scores[first], scores[picked])]
            rows.append(dict(first=first + 1, minimum=minimum, changes=changes,
                             course_delta=100 * sum(pair[0] for pair in changes.values()) / len(common),
                             official_delta=sum(pair[1] for pair in changes.values())))
    return dict(mode='diagnostic_only', common_count=len(common),
                zero_to_full=[task for task, marks in values.items() if {0, 1} <= set(marks)],
                always_zero=[task for task, marks in values.items() if not any(marks)], votes=rows)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runs', type=Path, nargs=3)
    runs = [path.resolve() for path in parser.parse_args().runs]
    if len(set(runs)) != 3:
        parser.error('Three distinct runs required')
    public = set(json.loads((ROOT / 'data/public_reference_tasks.json').read_text())['task_ids'])
    tables, scores, evaluators = zip(*(load_run(run, public) for run in runs))
    if any(item != evaluators[0] for item in evaluators):
        parser.error('Evaluator fingerprints differ')
    print(json.dumps(dict(runs=[run.name for run in runs], **diagnose(tables, scores)), indent=2))
