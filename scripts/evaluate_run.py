"""预测运行结束后独立评测；默认固定 60 题，可显式选单题用于冒烟测试。

D4.2 加固：评分前将全部待评预测文件冻结到独立临时快照目录，双评分器均严格读取
同一快照并按快照计算 prediction_hashes；发布 evaluation.json 前再次核验原始预测
未发生漂移（新增、修改或删除均拒绝发布）。
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


def _load_module(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode='w', encoding='utf-8', dir=path.parent, delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        os.replace(tmp_path, path)
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def evaluate_run_dir(
    run_dir: Path,
    *,
    tasks: list[str] | None = None,
    root: Path = ROOT,
    bench_dir: Path | None = None,
    post_freeze_hook: Any = None,
) -> dict[str, Any]:
    """Evaluate an exited run using frozen temporary prediction snapshots."""
    run = Path(run_dir).resolve()
    if not (run / 'exit-code.txt').is_file():
        raise ValueError('运行尚未结束或缺少退出记录；不在解题期间读取 gold。')

    ids = json.loads((root / 'data/public_reference_tasks.json').read_text(encoding='utf-8'))['task_ids']
    target_tasks = list(tasks) if tasks else list(ids)
    if not target_tasks or len(target_tasks) != len(set(target_tasks)) or not set(target_tasks).issubset(ids):
        raise ValueError('题号必须属于公开题单且不能重复。')

    course_path = root / 'champion/src/data_agent_baseline/run_compare_to_gt.py'
    official_path = root / 'DataSpace/evaluation/evaluate.py'
    course = _load_module('kdd_course_evaluator', course_path)
    official = _load_module('kdd_official_evaluator', official_path)
    bench = Path(bench_dir).resolve() if bench_dir is not None else (root / 'data/DataSpace-Benchmark')

    course_results: list[dict[str, Any]] = []
    official_results: list[dict[str, Any]] = []
    snapshot_hashes: dict[str, str | None] = {}

    with tempfile.TemporaryDirectory(prefix='kdd-eval-snap-') as snap_tmp:
        snap_preds = Path(snap_tmp) / 'predictions'
        snap_preds.mkdir(parents=True, exist_ok=True)

        # 1. Freeze input snapshot BEFORE running either scorer
        for task in target_tasks:
            orig_pred = run / 'predictions' / task / 'prediction.csv'
            if orig_pred.is_file():
                raw_bytes = orig_pred.read_bytes()
                sha = hashlib.sha256(raw_bytes).hexdigest()
                snap_task_dir = snap_preds / task
                snap_task_dir.mkdir(parents=True, exist_ok=True)
                snap_file = snap_task_dir / 'prediction.csv'
                snap_file.write_bytes(raw_bytes)
                if hashlib.sha256(snap_file.read_bytes()).hexdigest() != sha:
                    raise RuntimeError(f'评分快照写入校验失败: {task}')
                snapshot_hashes[task] = sha
            else:
                snapshot_hashes[task] = None

        # 2. Evaluate strictly against frozen snapshot directory
        for task in target_tasks:
            c_res = course.score_task(
                task, bench / 'output', snap_preds, lambda_extra=0.1,
            )
            if isinstance(c_res, dict) and 'pred_csv' in c_res and snapshot_hashes[task] is not None:
                c_res = dict(c_res)
                c_res['pred_csv'] = str(run / 'predictions' / task / 'prediction.csv')
            course_results.append(c_res)
            config = official.load_task_config(bench / 'evaluation/configs' / f'{task}.json')
            official_results.append(official.evaluate_task(
                config=config,
                prediction_path=snap_preds / task / 'prediction.csv',
                gold_path=bench / 'output' / task / 'gold.csv',
            ).to_dict())

        if post_freeze_hook is not None:
            post_freeze_hook(run, snap_preds)

    # 3. Re-verify source predictions did not drift during evaluation before publishing report
    drifted: list[str] = []
    for task in target_tasks:
        orig_pred = run / 'predictions' / task / 'prediction.csv'
        post_sha = hashlib.sha256(orig_pred.read_bytes()).hexdigest() if orig_pred.is_file() else None
        if post_sha != snapshot_hashes[task]:
            drifted.append(task)
    if drifted:
        raise RuntimeError(
            f'预测文件在评分期间发生漂移或被删除 ({", ".join(drifted)})，已拒绝发布 evaluation.json'
        )

    manifest_id_sha = None
    manifest_path = run / 'run_manifest.json'
    if manifest_path.is_file():
        try:
            manifest_id_sha = json.loads(manifest_path.read_text(encoding='utf-8')).get('identity_sha256')
        except (OSError, ValueError):
            manifest_id_sha = None

    predictions_sha256 = hashlib.sha256(
        json.dumps(snapshot_hashes, sort_keys=True, ensure_ascii=False).encode('utf-8')
    ).hexdigest()

    report: dict[str, Any] = {
        'scope': 'public60' if set(target_tasks) == set(ids) else 'selected_tasks_only',
        'task_count': len(target_tasks),
        'lambda': 0.1,
        'evaluators': {
            'course_sha256': hashlib.sha256(course_path.read_bytes()).hexdigest(),
            'official_sha256': hashlib.sha256(official_path.read_bytes()).hexdigest(),
        },
        'manifest_identity_sha256': manifest_id_sha,
        'prediction_hashes': snapshot_hashes,
        'predictions_sha256': predictions_sha256,
        'snapshot_verified': True,
        'course_score_100': sum(r['score'] for r in course_results) / len(target_tasks) * 100,
        'official_task_accuracy': sum(r['score'] for r in official_results) / len(target_tasks),
        'course_results': course_results,
        'official_results': official_results,
    }
    _atomic_write_json(run / 'evaluation.json', report)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_dir', type=Path)
    parser.add_argument('--tasks', nargs='+', help='只评测指定题号；此结果不能作为 60 题基线')
    args = parser.parse_args(argv)
    try:
        report = evaluate_run_dir(args.run_dir, tasks=args.tasks, root=ROOT)
    except (ValueError, RuntimeError) as err:
        raise SystemExit(str(err))
    print(json.dumps(
        {k: v for k, v in report.items() if not k.endswith('_results') and k != 'prediction_hashes'},
        ensure_ascii=False, indent=2,
    ))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
