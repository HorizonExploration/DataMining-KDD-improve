"""退出后发布或查看融合双评分；无融合策略的旧目录仍按原始预测评测。

D4.2 加固：评分前将全部待评预测文件冻结到独立临时快照目录，双评分器均严格读取
同一快照并按快照计算 prediction_hashes；发布 evaluation.json 前再次核验原始预测
未发生漂移（新增、修改或删除均拒绝发布）。
"""
from __future__ import annotations

import argparse
import csv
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


def load_scorers(root: Path):
    return (
        _load_module('kdd_course_evaluator', root / 'champion/src/data_agent_baseline/run_compare_to_gt.py'),
        _load_module('kdd_official_evaluator', root / 'DataSpace/evaluation/evaluate.py'),
    )


def score_snapshot(task: str, predictions: Path, bench: Path, scorers) -> tuple[dict, dict]:
    course, official = scorers
    course_result = course.score_task(task, bench / 'output', predictions, lambda_extra=0.1)
    official_result = official.evaluate_task(
        config=official.load_task_config(bench / 'evaluation/configs' / f'{task}.json'),
        prediction_path=predictions / task / 'prediction.csv',
        gold_path=bench / 'output' / task / 'gold.csv',
    )
    return course_result, official_result.to_dict()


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
    scorers = load_scorers(root)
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
            c_res, official_result = score_snapshot(task, snap_preds, bench, scorers)
            if isinstance(c_res, dict) and 'pred_csv' in c_res and snapshot_hashes[task] is not None:
                c_res = dict(c_res)
                c_res['pred_csv'] = str(run / 'predictions' / task / 'prediction.csv')
            course_results.append(c_res)
            official_results.append(official_result)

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


def finalize_run(run_dir: Path, *, root: Path = ROOT, bench_dir: Path | None = None,
                 input_root: Path | None = None) -> dict[str, Any]:
    """Publish verified single-source Refine outputs and scores together, after solver exit."""
    from refine_predictions import SINGLE_STAGES, final_policy, generate, verify_final

    run = run_dir.resolve()
    manifest = json.loads((run / 'run_manifest.json').read_text(encoding='utf-8'))
    tasks = manifest['tasks']
    if not tasks or (run / 'final').exists():
        raise ValueError('题单为空或已存在 final/，拒绝覆盖')
    policy = final_policy(root)
    if manifest.get('final_policy', policy) != policy:
        raise ValueError('Refine 规则与启动快照不一致，拒绝发布')
    raw = evaluate_run_dir(run, tasks=tasks, root=root, bench_dir=bench_dir)
    with tempfile.TemporaryDirectory(dir=run, prefix='.publish-') as workdir:
        dest = Path(workdir) / 'final'
        replay = generate([run], dest, list(SINGLE_STAGES), 3, root=root, tasks_override=tasks,
                          input_root=input_root)
        report = evaluate_run_dir(dest, tasks=tasks, root=root, bench_dir=bench_dir)
        verified = {tid: item for tid, item in replay['tasks'].items() if item}
        for tid, item in verified.items():
            if (raw['prediction_hashes'][tid] != item['input_prediction_sha256']
                    or report['prediction_hashes'][tid] != item['sha256']):
                raise RuntimeError(f'融合前后预测指纹不一致: {tid}')
        if final_policy(root) != policy or raw['evaluators'] != report['evaluators']:
            raise RuntimeError('融合期间规则或评分器发生漂移')
        complete = replay['source_runs'][0]['exit_code'] == 0 and len(verified) == len(tasks)
        report.update(
            score_basis='refine_single', complete=complete, verified_count=len(verified),
            manifest_identity_sha256=manifest['identity_sha256'],
            derived_identity_sha256=replay['derived_identity_sha256'],
            raw_predictions_sha256=raw['predictions_sha256'],
            raw_course_score_100=raw['course_score_100'],
            raw_official_task_accuracy=raw['official_task_accuracy'],
        )
        for row in report['course_results']:
            if row.get('pred_csv'):
                row['pred_csv'] = str(run / 'final/predictions' / row['task_id'] / 'prediction.csv')
        verify_final(run, report, manifest, dest=dest)
        if not complete:
            (dest / 'exit-code.txt').write_text('1\n')
        _atomic_write_json(dest / 'evaluation.json', report)
        dest.rename(run / 'final')
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_dir', type=Path)
    parser.add_argument('--finalize', action='store_true', help='按运行题单输出融合预测和最终双评分')
    parser.add_argument('--tasks', nargs='+', help='只评测指定题号；此结果不能作为 60 题基线')
    args = parser.parse_args(argv)
    try:
        run = args.run_dir.resolve()
        if run.name == 'final' and (run / 'replay.json').is_file():
            run = run.parent
        manifest_path = run / 'run_manifest.json'
        manifest = json.loads(manifest_path.read_text()) if manifest_path.is_file() else {}
        if args.finalize or 'final_policy' in manifest or (run / 'final').exists():
            if args.tasks:
                parser.error('融合评分使用运行题单，不可另传 --tasks')
            if args.finalize or not (run / 'final').exists():
                report = finalize_run(run)
            else:
                from refine_predictions import verify_final
                report = json.loads((run / 'final/evaluation.json').read_text())
                verify_final(run, report, manifest)
            label = '最终融合' if report['complete'] else '未完成，仅诊断'
            count = report['task_count']
            passed = round(report['official_task_accuracy'] * count)
            print(f"[{label}] 课程 {report['course_score_100']:.4f} / 100，官方 {passed}/{count}，"
                  f"覆盖 {report['verified_count']}/{count}（原始诊断 {report['raw_course_score_100']:.4f}）")
            print(f"融合预测与双评分 {run / 'final'}")
            return 0 if report['complete'] else 1
        report = evaluate_run_dir(args.run_dir, tasks=args.tasks, root=ROOT)
    except (OSError, ValueError, RuntimeError, KeyError, csv.Error) as err:
        raise SystemExit(str(err))
    print(json.dumps(
        {k: v for k, v in report.items() if not k.endswith('_results') and k != 'prediction_hashes'},
        ensure_ascii=False, indent=2,
    ))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
