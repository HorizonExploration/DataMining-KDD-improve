"""Check selected task outputs without reading gold answers."""
import argparse
import io
import json
import os
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'champion/src/data_agent_baseline'))
from tools_v2.run_state import read_verified_prediction

parser = argparse.ArgumentParser()
parser.add_argument('tasks', nargs='*')
args = parser.parse_args()
root = Path(os.environ['KDD_ROOT'])
run = Path(os.environ['RUN_DIR'])
manifest = json.loads((root / 'data/public_reference_tasks.json').read_text())['task_ids']
tasks = args.tasks or manifest
results = []
for task in tasks:
    result = {'task_id': task, 'valid': False}
    path = run / 'predictions' / task / 'prediction.csv'
    try:
        identity = os.environ.get('KDD_RUN_IDENTITY')
        if identity:
            verified = read_verified_prediction(
                path.parent, identity, require_validation=bool(os.environ.get('KDD_QUALITY_FEATURES')))
            frame = pd.read_csv(io.BytesIO(verified.files['prediction.csv']))
        else:
            frame = pd.read_csv(path)
        result.update(valid=True, rows=len(frame), columns=frame.columns.tolist())
    except Exception as error:
        result['error'] = type(error).__name__
    results.append(result)
report = {'expected': len(tasks), 'valid_predictions': sum(r['valid'] for r in results), 'tasks': results}
(run / 'output-check.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
print(f"预测检查：{report['valid_predictions']}/{report['expected']} 个可读 CSV。")
raise SystemExit(0 if all(r['valid'] for r in results) else 1)
