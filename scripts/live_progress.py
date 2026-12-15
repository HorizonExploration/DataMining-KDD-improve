#!/usr/bin/env python3
"""Read-only live progress bar & optional incremental score dashboard for KDD runs.

Strictly read-only external observer:
- Never modifies predictions/, completion.json, evaluation.json, or temp/.
- Never communicates with or feeds scores back to zz_agent_v2.py.
- With --live-score, incrementally scores ONLY already-completed tasks whose
  completion.json receipt matches prediction.csv SHA256 (for human observation only;
  formal evaluation still runs via scripts/evaluate_run.py after exit-code.txt).
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import sys
import tempfile
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
_ANSI_RE = re.compile(r'\x1b\[[0-9;]*m')


def _use_color(force_plain: bool = False) -> bool:
    if force_plain or os.environ.get('NO_COLOR'):
        return False
    return sys.stdout.isatty()


def _c(text: str, code: str, color: bool) -> str:
    return f'\033[{code}m{text}\033[0m' if color else text


def _fmt_duration(seconds: float | None) -> str:
    if seconds is None or seconds < 0:
        return '--'
    total = int(round(seconds))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f'{h}h{m:02d}m{s:02d}s'
    return f'{m:02d}m{s:02d}s'


def _progress_bar(done: int, total: int, width: int = 30, *, color: bool = False) -> str:
    if total <= 0:
        return '[' + ('░' * width) + ']'
    ratio = max(0.0, min(1.0, done / total))
    filled = int(round(ratio * width))
    bar = _c('█' * filled, '36', color) + _c('░' * (width - filled), '90', color)
    return f'[{bar}]'


def _score_bar(
    full: int,
    partial: int,
    zero: int,
    total: int,
    width: int = 30,
    *,
    color: bool = False,
) -> str:
    if total <= 0:
        return '[' + ('░' * width) + ']'
    n_full = int(round(width * full / total))
    n_part = int(round(width * partial / total))
    n_zero = int(round(width * zero / total))
    while n_full + n_part + n_zero > width:
        if n_zero > 0:
            n_zero -= 1
        elif n_part > 0:
            n_part -= 1
        else:
            n_full -= 1
    n_rem = max(0, width - n_full - n_part - n_zero)
    return (
        '['
        + _c('█' * n_full, '32', color)
        + _c('▓' * n_part, '33', color)
        + _c('▒' * n_zero, '31', color)
        + _c('░' * n_rem, '90', color)
        + ']'
    )


def _load_module(name: str, path: Path) -> Any:
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class LiveScoreCache:
    """In-memory incremental read-only scorer for verified completed predictions."""

    def __init__(self, *, root: Path = ROOT, bench_dir: Path | None = None):
        self.root = Path(root).resolve()
        self.bench = Path(bench_dir).resolve() if bench_dir is not None else (self.root / 'data/DataSpace-Benchmark')
        self._cache: dict[str, tuple[str, float, bool]] = {}
        self._course_mod: Any = None
        self._official_mod: Any = None
        self._available: bool | None = None

    def available(self) -> bool:
        if self._available is None:
            self._available = (
                (self.bench / 'output').is_dir()
                and (self.bench / 'evaluation/configs').is_dir()
                and (self.root / 'champion/src/data_agent_baseline/run_compare_to_gt.py').is_file()
                and (self.root / 'DataSpace/evaluation/evaluate.py').is_file()
            )
        return self._available

    def _ensure_modules(self) -> None:
        if self._course_mod is None:
            self._course_mod = _load_module(
                'kdd_live_course_eval',
                self.root / 'champion/src/data_agent_baseline/run_compare_to_gt.py',
            )
        if self._official_mod is None:
            self._official_mod = _load_module(
                'kdd_live_official_eval',
                self.root / 'DataSpace/evaluation/evaluate.py',
            )

    def score_completed(self, run_dir: Path, task_id: str, sha256: str) -> tuple[float, bool] | None:
        if not self.available():
            return None
        cached = self._cache.get(task_id)
        if cached is not None and cached[0] == sha256:
            return cached[1], cached[2]
        pred_file = run_dir / 'predictions' / task_id / 'prediction.csv'
        gold_file = self.bench / 'output' / task_id / 'gold.csv'
        cfg_file = self.bench / 'evaluation/configs' / f'{task_id}.json'
        if not (pred_file.is_file() and gold_file.is_file() and cfg_file.is_file()):
            return None
        try:
            self._ensure_modules()
            raw_bytes = pred_file.read_bytes()
            with tempfile.TemporaryDirectory(prefix='kdd-live-score-') as tmp_dir:
                snap_preds = Path(tmp_dir) / 'predictions'
                snap_task_dir = snap_preds / task_id
                snap_task_dir.mkdir(parents=True, exist_ok=True)
                snap_pred = snap_task_dir / 'prediction.csv'
                snap_pred.write_bytes(raw_bytes)
                c_res = self._course_mod.score_task(
                    task_id, self.bench / 'output', snap_preds, lambda_extra=0.1,
                )
                c_score = float(c_res.get('score', 0.0)) if isinstance(c_res, dict) else 0.0
                cfg = self._official_mod.load_task_config(cfg_file)
                o_res = self._official_mod.evaluate_task(
                    config=cfg, prediction_path=snap_pred, gold_path=gold_file,
                ).to_dict()
                o_pass = bool(o_res.get('passed') or float(o_res.get('score', 0.0)) >= 1.0)
            self._cache[task_id] = (sha256, c_score, o_pass)
            return c_score, o_pass
        except Exception:  # noqa: BLE001
            return None


def _parse_start_time(run_dir: Path) -> datetime | None:
    vfile = run_dir / 'versions.txt'
    if vfile.is_file():
        try:
            first = vfile.read_text(encoding='utf-8', errors='replace').splitlines()[0].strip()
            return datetime.fromisoformat(first)
        except (OSError, IndexError, ValueError):
            pass
    return None


def collect_snapshot(
    run_dir: Path,
    *,
    root: Path = ROOT,
    live_score: bool = False,
    scorer: LiveScoreCache | None = None,
) -> dict[str, Any]:
    run = Path(run_dir).resolve()
    manifest_p = run / 'run_manifest.json'
    ids: list[str] = []
    if manifest_p.is_file():
        try:
            ids = list(json.loads(manifest_p.read_text(encoding='utf-8')).get('tasks') or [])
        except (OSError, ValueError):
            ids = []
    if not ids:
        pub = root / 'data/public_reference_tasks.json'
        if pub.is_file():
            ids = list(json.loads(pub.read_text(encoding='utf-8')).get('task_ids') or [])

    ended = (run / 'exit-code.txt').is_file()
    exit_code = (run / 'exit-code.txt').read_text(encoding='utf-8').strip() if ended else None

    started_order: list[str] = []
    last_progress = ''
    clog = run / 'console.log'
    if clog.is_file():
        try:
            raw_txt = clog.read_text(encoding='utf-8', errors='replace')
            plain = _ANSI_RE.sub('', raw_txt)
            started_order = re.findall(r'Now process (task_\d+)', plain)
            for line in reversed(plain.splitlines()):
                if any(k in line for k in ('agent round #', '⏱', '[fanout]', 'doc_relevance ok', 'prediction saved', 'completed')):
                    last_progress = line.strip()[-140:]
                    break
        except OSError:
            pass

    verified_done: list[tuple[str, str, float]] = []
    attempted_set: set[str] = set()
    for tid in ids:
        t_log = run / 'temp/logs' / tid / 'timing.json'
        if t_log.is_file():
            attempted_set.add(tid)
        pred_p = run / 'predictions' / tid / 'prediction.csv'
        rec_p = run / 'predictions' / tid / 'completion.json'
        if pred_p.is_file() and rec_p.is_file():
            try:
                rec = json.loads(rec_p.read_text(encoding='utf-8'))
                if rec.get('success') is True:
                    sha = hashlib.sha256(pred_p.read_bytes()).hexdigest()
                    if sha == rec.get('prediction_sha256'):
                        verified_done.append((tid, sha, rec_p.stat().st_mtime))
                        attempted_set.add(tid)
            except (OSError, ValueError):
                pass
        elif ended and pred_p.is_file():
            try:
                sha = hashlib.sha256(pred_p.read_bytes()).hexdigest()
                verified_done.append((tid, sha, pred_p.stat().st_mtime))
                attempted_set.add(tid)
            except OSError:
                pass

    verified_done.sort(key=lambda x: x[2])
    done_ids = [x[0] for x in verified_done]
    done_set = set(done_ids)
    failed_ids = [t for t in ids if t in attempted_set and t not in done_set]
    active_ids = [] if ended else list(dict.fromkeys(t for t in started_order if t not in attempted_set))
    pending_count = max(0, len(ids) - len(done_ids) - len(failed_ids) - len(active_ids))

    req_log = run / 'temp/logs/model_requests.jsonl'
    http_total = 0
    http_retries = 0
    status_counts: Counter[str] = Counter()
    model_counts: Counter[str] = Counter()
    if req_log.is_file():
        try:
            for line in req_log.read_text(encoding='utf-8', errors='replace').splitlines():
                if not line.strip():
                    continue
                row = json.loads(line)
                http_total += 1
                if row.get('is_retry'):
                    http_retries += 1
                status_counts[str(row.get('status'))] += 1
                m = str(row.get('response_model') or row.get('requested_model') or 'unknown')
                model_counts[m] += 1
        except (OSError, ValueError):
            pass

    now = datetime.now(ZoneInfo('Asia/Shanghai'))
    started_at = _parse_start_time(run)
    elapsed_s: float | None = None
    if ended:
        ts_file = run / 'temp/logs/timing_summary.json'
        if ts_file.is_file():
            try:
                elapsed_s = float(json.loads(ts_file.read_text(encoding='utf-8')).get('main_wall_s') or 0.0)
            except (OSError, ValueError, TypeError):
                pass
    if elapsed_s is None and started_at is not None:
        elapsed_s = max(0.0, (now - started_at).total_seconds())
    finished_total = len(done_ids) + len(failed_ids)
    eta_s: float | None = None
    if not ended and elapsed_s is not None and finished_total > 0 and finished_total < len(ids):
        eta_s = elapsed_s * (len(ids) - finished_total) / finished_total

    score_info: dict[str, Any] | None = None
    eval_file = run / 'evaluation.json'
    if ended and eval_file.is_file():
        try:
            ev = json.loads(eval_file.read_text(encoding='utf-8'))
            c_rows = ev.get('course_results') or []
            o_rows = {r['task_id']: bool(r.get('passed') or float(r.get('score', 0.0)) >= 1.0) for r in (ev.get('official_results') or [])}
            scored_map = {r['task_id']: (float(r.get('score', 0.0)), o_rows.get(r['task_id'], False)) for r in c_rows}
            full = [t for t, (s, _) in scored_map.items() if s >= 0.9999]
            partial = [t for t, (s, _) in scored_map.items() if 0.0001 < s < 0.9999]
            zero = [t for t, (s, _) in scored_map.items() if s <= 0.0001]
            off_pass = sum(1 for _, (_, op) in scored_map.items() if op)
            recent = [
                {'task_id': tid, 'course_100': round(scored_map[tid][0] * 100.0, 1), 'official': scored_map[tid][1]}
                for tid in done_ids[-6:] if tid in scored_map
            ]
            score_info = {
                'mode': 'formal_evaluation',
                'scored_count': len(scored_map),
                'total_score_100': round(float(ev.get('course_score_100', 0.0)), 4),
                'completed_avg_100': round(sum(s for s, _ in scored_map.values()) / max(1, len(scored_map)) * 100.0, 2),
                'official_pass': off_pass,
                'full_count': len(full),
                'partial_count': len(partial),
                'zero_count': len(zero),
                'full_tasks': sorted(full),
                'partial_tasks': sorted(partial),
                'zero_tasks': sorted(zero),
                'recent': recent,
            }
        except (OSError, ValueError):
            score_info = None
    elif live_score:
        sc = scorer or LiveScoreCache(root=root)
        if sc.available():
            scored_list: list[tuple[str, float, bool]] = []
            for tid, sha, _ in verified_done:
                res = sc.score_completed(run, tid, sha)
                if res is not None:
                    scored_list.append((tid, res[0], res[1]))
            full = [t for t, s, _ in scored_list if s >= 0.9999]
            partial = [t for t, s, _ in scored_list if 0.0001 < s < 0.9999]
            zero_done = [t for t, s, _ in scored_list if s <= 0.0001]
            zero_all = zero_done + failed_ids
            denom = max(1, len(ids))
            sum_scores = sum(s for _, s, _ in scored_list)
            scored_n = len(scored_list) + len(failed_ids)
            off_pass = sum(1 for _, _, op in scored_list if op)
            recent = [
                {'task_id': t, 'course_100': round(s * 100.0, 1), 'official': op}
                for t, s, op in scored_list[-6:]
            ]
            score_info = {
                'mode': 'live_readonly_observation',
                'scored_count': scored_n,
                'total_score_100': round(sum_scores / denom * 100.0, 4),
                'completed_avg_100': round(sum_scores / max(1, scored_n) * 100.0, 2) if scored_n else 0.0,
                'official_pass': off_pass,
                'full_count': len(full),
                'partial_count': len(partial),
                'zero_count': len(zero_all),
                'full_tasks': sorted(full),
                'partial_tasks': sorted(partial),
                'zero_tasks': sorted(zero_all),
                'recent': recent,
            }

    return {
        'run_id': run.name,
        'run_dir': str(run),
        'updated_at': now.strftime('%m-%d %H:%M:%S'),
        'ended': ended,
        'exit_code': exit_code,
        'expected': len(ids),
        'completed': len(done_ids),
        'failed': len(failed_ids),
        'active': active_ids,
        'pending': pending_count,
        'elapsed_s': elapsed_s,
        'eta_s': eta_s,
        'http': {
            'total': http_total,
            'retries': http_retries,
            'ok_200': status_counts.get('200', 0),
            'rate_429': status_counts.get('429', 0),
            'err_5xx': sum(v for k, v in status_counts.items() if k.startswith('5')),
            'models': dict(model_counts.most_common(3)),
        },
        'last_progress': last_progress,
        'scores': score_info,
    }


def render_dashboard(snap: dict[str, Any], *, color: bool = False) -> str:
    expected = max(1, int(snap['expected']))
    done = int(snap['completed'])
    failed = int(snap['failed'])
    finished = done + failed
    pct = 100.0 * finished / expected
    state_label = (
        _c(f"FINISHED (exit={snap['exit_code']})", '32' if snap['exit_code'] == '0' else '31', color)
        if snap['ended']
        else _c('RUNNING', '36', color)
    )
    bar = _progress_bar(finished, expected, width=28, color=color)
    eta_str = '已完成' if snap['ended'] else f"预计剩余 ~{_fmt_duration(snap['eta_s'])}"
    done_txt = _c(str(done), '32', color)
    active_txt = _c(str(len(snap['active'])), '36', color)
    fail_txt = _c(str(failed), '31' if failed else '32', color)
    lines = [
        '=' * 86,
        f" KDD 实验实时看板 | {snap['run_id']} | 状态: {state_label} | {snap['updated_at']}",
        f" 总进度 {bar} {finished}/{expected} ({pct:5.1f}%) | 已用时 {_fmt_duration(snap['elapsed_s'])} | {eta_str}",
        '-' * 86,
        f" 任务统计: 成功完成={done_txt}  进行中={active_txt}  失败/无产出={fail_txt}  待跑={snap['pending']}",
    ]
    if snap['active']:
        lines.append(f" 当前在跑: {', '.join(snap['active'][:6])}")

    sc = snap.get('scores')
    if sc is not None:
        tag = '正式双评分' if sc['mode'] == 'formal_evaluation' else '只读实时观测·不参与求解'
        sbar = _score_bar(sc['full_count'], sc['partial_count'], sc['zero_count'], expected, width=28, color=color)
        off_pct = (100.0 * sc['official_pass'] / sc['scored_count']) if sc['scored_count'] else 0.0
        total_txt = _c(f"{sc['total_score_100']:.2f}", '1;36', color)
        full_txt = _c(f"满分={sc['full_count']}", '32', color)
        part_txt = _c(f"部分分={sc['partial_count']}", '33', color)
        zero_txt = _c(f"零分={sc['zero_count']}", '31', color)
        lines.append(f" 得分面板 [{tag}]:")
        lines.append(
            f"   当前总分(按{expected}题): {total_txt} / 100  |  "
            f"已完{sc['scored_count']}题均分: {sc['completed_avg_100']:.2f} / 100  |  "
            f"官方整表通过: {sc['official_pass']}/{sc['scored_count']} ({off_pct:.1f}%)"
        )
        lines.append(f"   得分分布 {sbar}  {full_txt}  {part_txt}  {zero_txt}")
        if sc['recent']:
            chips = []
            for item in sc['recent']:
                val = item['course_100']
                if val >= 99.99:
                    chips.append(_c(f"{item['task_id']} ✓100", '32', color))
                elif val > 0.01:
                    chips.append(_c(f"{item['task_id']} ◐{val:.1f}", '33', color))
                else:
                    chips.append(_c(f"{item['task_id']} ✗0", '31', color))
            lines.append('   最近完成: ' + ' | '.join(chips))

    h = snap['http']
    models_str = ', '.join(f'{k}:{v}' for k, v in h['models'].items()) or '--'
    lines.append(
        f" 接口健康: HTTP={h['total']} (200:{h['ok_200']} | 429:{h['rate_429']} | "
        f"5xx:{h['err_5xx']} | 重试:{h['retries']}) | 模型: {models_str}"
    )
    if snap['last_progress']:
        lines.append(f" 最新日志: {snap['last_progress']}")
    lines.append('=' * 86)
    return '\n'.join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_dir', type=Path, help='实验目录路径，如 runs/baseline_b5_1214_0325_12345')
    parser.add_argument('--watch', action='store_true', help='持续刷新直到实验退出')
    parser.add_argument('--live-score', action='store_true', help='开启外部只读实时得分观测（满分/部分分/零分/总分）')
    parser.add_argument('--interval', type=float, default=2.0, help='刷新间隔秒数（默认 2.0）')
    parser.add_argument('--plain', action='store_true', help='禁用 ANSI 颜色与清屏')
    parser.add_argument('--json', action='store_true', help='输出单次 JSON 快照并退出')
    args = parser.parse_args(argv)

    run_dir = args.run_dir.resolve()
    scorer = LiveScoreCache(root=ROOT) if args.live_score else None
    color = _use_color(args.plain)

    if args.json or not args.watch:
        snap = collect_snapshot(run_dir, root=ROOT, live_score=args.live_score, scorer=scorer)
        if args.json:
            print(json.dumps(snap, ensure_ascii=False, indent=2))
        else:
            print(render_dashboard(snap, color=color))
        return 0

    is_tty = sys.stdout.isatty() and not args.plain
    last_sig: tuple[Any, ...] | None = None
    try:
        while True:
            snap = collect_snapshot(run_dir, root=ROOT, live_score=args.live_score, scorer=scorer)
            rendered = render_dashboard(snap, color=color)
            if is_tty:
                sys.stdout.write('\033[2J\033[H' + rendered + '\n')
                sys.stdout.flush()
            else:
                sig = (
                    snap['completed'], snap['failed'], tuple(snap['active']),
                    snap['http']['total'], snap['ended'],
                    (snap['scores'] or {}).get('total_score_100'),
                )
                if sig != last_sig:
                    print(rendered, flush=True)
                    last_sig = sig
            if snap['ended']:
                break
            time.sleep(max(0.5, args.interval))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
