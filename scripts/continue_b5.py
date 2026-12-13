"""Wait for a specific B0, then gate a fresh B5 smoke run and one public60 run."""
import argparse
import fcntl
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

from check_model import DEFAULT_ALLOWED_HOSTS, DEFAULT_CONFIRMED_MODEL_ALIASES, classify_response_model
from evaluate_run import evaluate_run_dir

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'champion/src/data_agent_baseline'))
from tools_v2.artifact_cache import atomic_json, digest_json
from tools_v2.run_state import read_verified_prediction, run_identity

SMOKE = 'task_18,task_123,task_196,task_380,task_35,task_402'.split(',')
FEATURES = 'projection,logic,fields,document,video,repair'
ENDPOINT = 'https://chat.ecnu.edu.cn/open/api/v1'


def read(path):
    return json.loads(path.read_text())


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def check_responses(run):
    path = run / 'temp/logs/model_requests.jsonl'
    if not path.exists():
        return 0
    streak = {}
    count = 0
    with path.open() as lines:
        for line in lines:
            if not line.endswith('\n'):
                require(not (run / 'exit-code.txt').exists(), '响应日志末行不完整')
                break
            row = json.loads(line)
            count += 1
            model, status = row['requested_model'], row['status']
            require(model in DEFAULT_CONFIRMED_MODEL_ALIASES and row['host'] in DEFAULT_ALLOWED_HOSTS, '未授权模型或端点')
            require(status not in (400, 401, 403), f'{model} HTTP {status}')
            streak[model] = streak.get(model, 0) + 1 if 500 <= status < 600 else 0
            require(streak[model] < 5, f'{model} 连续 5xx')
            if status == 200:
                route = classify_response_model(model, row.get('response_model'))
                require(route in ('verified_exact', 'verified_alias'), f'{model} 返回未登记模型')
    return count


def assess(run, tasks, identity, optimized):
    require((run / 'exit-code.txt').read_text().strip() == '0', f'{run.name} 退出失败')
    manifest = read(run / 'run_manifest.json')
    require(manifest['tasks'] == tasks and manifest['identity'] == identity
            and manifest['identity_sha256'] == digest_json(identity), '清单不匹配')
    require(not read(run / 'resume.json')['reused_tasks'], '检测到预测复用')
    require(read(run / 'output-check.json')['valid_predictions'] == len(tasks), '覆盖不完整')
    require(check_responses(run) > 0, '缺少模型响应记录')
    stats = read(run / 'temp/logs/token_summary.json')
    require({row['task_id'] for row in stats['per_task']} == set(tasks)
            and all(row['success'] and not row.get('budget_stop_reason') for row in stats['per_task']),
            '任务失败或预算耗尽')
    for task in tasks:
        folder = run / 'predictions' / task
        read_verified_prediction(folder, manifest['identity_sha256'], require_validation=optimized)
    scores = evaluate_run_dir(run, tasks=tasks)
    result = dict(course=scores['course_score_100'],
                  passed=sum(row['score'] for row in scores['official_results']),
                  zeros=sum(row['score'] == 0 for row in scores['course_results']),
                  requests=stats['total']['total_http_attempts'])
    print(run.name, result, flush=True)
    return result


def promote(base, candidate):
    return (candidate['course'] >= base['course'] and candidate['passed'] >= base['passed']
            and candidate['zeros'] <= base['zeros']
            and any(candidate[key] != base[key] for key in ('course', 'passed', 'zeros')))


def configure(config, cache, full):
    os.environ.update(config)
    os.environ.update(KDD_ENV_FILE=str(ROOT / '.env'), MODEL_API_URL=ENDPOINT,
                      KDD_DOC_CACHE_DIR=str(cache), KDD_QUALITY_FEATURES=FEATURES,
                      KDD_REPAIR_LIMIT='2', PYTHONUNBUFFERED='1')
    if full:
        os.environ.update(KDD_RUN_TIMEOUT='24h', KDD_MAX_STAGE_REQUESTS='0')
    command = ['bash', 'scripts/run_tasks.sh']
    selection = '--all' if full else ','.join(SMOKE)
    preview = json.loads(subprocess.check_output([*command, '--dry-run', selection], cwd=ROOT))
    tasks = read(ROOT / 'data/public_reference_tasks.json')['task_ids'] if full else SMOKE
    require(preview['tasks'] == tasks and len(tasks) == (60 if full else 6)
            and preview['quality_features'] == FEATURES.split(',') and preview['repair_limit'] == 2
            and preview['api_key_configured'] and preview['api_url'] == ENDPOINT
            and preview['cache_dir'] == str(cache) and not preview['resume_from']
            and not preview['fast'], '启动预览不匹配')
    print('预览通过', len(tasks), '题', preview['quality_features'], flush=True)
    return [*command, selection], tasks


def launch(folder, stage, command, expected, tasks):
    socket.getaddrinfo('chat.ecnu.edu.cn', 443)
    previous = folder / 'next-smoke/run.json'
    allowed = {folder}
    if stage == 'full':
        allowed.add(Path(read(previous)['run']))
    for path in folder.parent.iterdir():
        if path in allowed or not path.name.startswith(('baseline_', 'subset_', 'smoke_')):
            continue
        if path.is_dir() and path.stat().st_ctime >= (folder / 'versions.txt').stat().st_mtime:
            if not (path / 'exit-code.txt').exists() or not (path / 'run_manifest.json').exists():
                raise RuntimeError(f'发现其他未确认运行 {path.name}')
            if (path / 'run_manifest.json').stat().st_mtime > (folder / 'run_manifest.json').stat().st_mtime:
                raise RuntimeError(f'已有更新的实验 {path.name}，停止以免重复启动')
    state = folder / f'next-{stage}'
    state.mkdir()
    Path(os.environ['KDD_DOC_CACHE_DIR']).mkdir(parents=True, exist_ok=False)
    with (state / 'launcher.log').open('x') as stream:
        process = subprocess.Popen(command, cwd=ROOT, stdout=stream, stderr=subprocess.STDOUT,
                                   start_new_session=True)
        run = None
        try:
            while True:
                if run is None:
                    matches = [path for path in folder.parent.glob(f'*_{process.pid}')
                               if path.stat().st_mtime >= state.stat().st_mtime - 1]
                    if matches:
                        require(len(matches) == 1, '实验目录不唯一')
                        run = matches[0]
                        print(stage, run, flush=True)
                        atomic_json(state / 'run.json', {'run': str(run), 'pid': process.pid})
                if run:
                    check_responses(run)
                if process.poll() is not None:
                    break
                time.sleep(2)
            require(process.returncode == 0 and run, f'{stage} 启动或运行失败，详见 {state}')
        finally:
            if process.poll() is None:
                children = Path(f'/proc/{process.pid}/task/{process.pid}/children')
                group = None
                try:
                    for child in children.read_text().split():
                        if Path(f'/proc/{child}/comm').read_text().strip() == 'timeout':
                            group = os.getpgid(int(child))
                            os.kill(int(child), signal.SIGTERM)
                            break
                except FileNotFoundError:
                    pass
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    if group and group != process.pid:
                        try:
                            os.killpg(group, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                    os.killpg(process.pid, signal.SIGTERM)
                    process.wait()
    result = assess(run, tasks, expected, True)
    atomic_json(state / 'scores.json', result)
    return run, result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('b0', type=Path)
    parser.add_argument('--execute', action='store_true')
    args = parser.parse_args()
    base = args.b0.resolve()
    require(base.parent == ROOT / 'runs' and base.name.startswith('subset_'), '请指定 B0 目录')
    manifest = read(base / 'run_manifest.json')
    config = manifest['identity']['configuration']
    required = {'MODEL_NAME': 'ecnu-plus', 'MODEL_VIDEO_NAME': 'ecnu-max',
                'KDD_QUALITY_FEATURES': '', 'KDD_REPAIR_LIMIT': '0',
                'KDD_DOC_CACHE_MODE': 'readwrite', 'KDD_MAX_STAGE_REQUESTS': '500',
                'KDD_RUN_TIMEOUT': '90m', 'KDD_TASK_WALL_SECONDS': '2400',
                'MAX_PARALLEL': '4', 'MODEL_MAX_CONCURRENCY': '2'}
    require(manifest['tasks'] == SMOKE and required.items() <= config.items(), 'B0 参数不匹配')
    preflight = read(ROOT / 'docs/model-check.json')
    require(preflight['admission_status'] == 'PASS' and preflight['api_url'] == ENDPOINT
            and preflight['text_model'] == config['MODEL_NAME']
            and preflight['video_model'] == config['MODEL_VIDEO_NAME'], '未通过预检')
    os.environ.update(config)
    os.environ['MODEL_API_URL'] = ENDPOINT
    identity = run_identity(ROOT)
    require(identity == manifest['identity'], '运行源码、配置或数据已变化')
    cache = ROOT / 'cache' / f'next-{base.name}'
    print('B0 已记录响应', check_responses(base), flush=True)
    if not args.execute:
        configure(config, cache / 'smoke', False)
        configure(config, cache / 'full', True)
        return
    with (base / 'next.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        while not (base / 'exit-code.txt').exists():
            require(time.time() - (base / 'versions.txt').stat().st_mtime < 6000, '等待 B0 超时')
            time.sleep(10)
        original = assess(base, SMOKE, identity, False)
        for stage in ('smoke', 'full'):
            command, tasks = configure(config, cache / stage, stage == 'full')
            expected = run_identity(ROOT)
            require(all(expected[key] == value for key, value in identity.items()
                        if key != 'configuration'), '运行身份已变化')
            run, result = launch(base, stage, command, expected, tasks)
            if stage == 'smoke':
                subprocess.run([sys.executable, 'scripts/compare_runs.py', str(base), str(run),
                                '--out-dir', str(run / 'compare_vs_b0')], cwd=ROOT, check=True)
                require(promote(original, result), 'B5 未满足晋级条件，保留逐题差异供分析')
            else:
                print('达到 80 分' if result['course'] >= 80 else '低于 80 分，需分析改进')


if __name__ == '__main__':
    main()
