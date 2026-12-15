"""Check the recorded model routes and HTTP stop conditions without sending requests."""
import argparse
import json
from pathlib import Path

from check_model import DEFAULT_ALLOWED_HOSTS, DEFAULT_CONFIRMED_MODEL_ALIASES, classify_response_model


def check_responses(run: Path) -> int:
    path = run / 'temp/logs/model_requests.jsonl'
    if not path.exists():
        return 0
    streak = {}
    count = 0
    with path.open() as lines:
        for line in lines:
            if not line.endswith('\n'):
                if (run / 'exit-code.txt').exists():
                    raise RuntimeError('响应日志末行不完整')
                break
            row = json.loads(line)
            count += 1
            model, status = row['requested_model'], row['status']
            if model not in DEFAULT_CONFIRMED_MODEL_ALIASES or row['host'] not in DEFAULT_ALLOWED_HOSTS:
                raise RuntimeError('未授权模型或端点')
            if status in (400, 401, 403):
                raise RuntimeError(f'{model} HTTP {status}')
            streak[model] = streak.get(model, 0) + 1 if 500 <= status < 600 else 0
            if streak[model] >= 5:
                raise RuntimeError(f'{model} 连续 5xx')
            if status == 200:
                route = classify_response_model(model, row.get('response_model'))
                if route not in ('verified_exact', 'verified_alias'):
                    raise RuntimeError(f'{model} 返回未登记模型')
    return count


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    directory = parser.parse_args().run
    if not (directory / 'temp/logs/model_requests.jsonl').is_file():
        parser.error('缺少模型响应日志')
    responses = check_responses(directory)
    if not responses and (directory / 'exit-code.txt').exists():
        parser.error('运行已退出但没有模型响应记录')
    print(responses)
