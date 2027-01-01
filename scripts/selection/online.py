"""Gated alpha waves, single Refine and matched candidate selection before scoring."""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import refine_predictions as ref
from benchmark_replay import compare_cases
from check_model import classify_response_model
from consensus import plurality, signature
from stream import choose
from tools_v2.artifact_cache import atomic_json, file_digest
from tools_v2.quality_config import DOC_OPTIONS, DATA_QUALITY_DEFAULTS, document_settings
from tools_v2.runtime_config import ECNU_EXECUTION_MODEL, ECNU_REASONING_MODEL, resolve_runtime_env

DEFAULT_PROFILE = DATA_QUALITY_DEFAULTS['KDD_DOC_PROFILE']

# Sampling metadata only. The solver and selectors get no development labels.
PILOT = ['task_127', 'task_140', 'task_196', 'task_259']
GUARDS = ['task_35', 'task_184', 'task_312']
LIMITS = {'pilot': (99, '30m'), 'confirm': (340, '90m'), 'full': (4000, '24h')}
URL = 'https://chat.ecnu.edu.cn/open/api/v1'
VERSION = (ROOT / 'VERSION').read_text(encoding='utf-8').strip()
ARMS = ('raw', 'single', 'plurality', 'joint')
ROLE_ENV = dict(KDD_MODEL_ROUTING='roles', MODEL_REASONING_NAME=ECNU_REASONING_MODEL,
                MODEL_EXECUTION_NAME=ECNU_EXECUTION_MODEL)
# Video preprocessing mixes vision (max) with ASR prompts (plus).
STAGE_MODELS = {'solver': ECNU_REASONING_MODEL, 'video_result': ECNU_REASONING_MODEL,
                'doc_relevance': ECNU_EXECUTION_MODEL, 'doc_prepare': ECNU_EXECUTION_MODEL,
                'table_relevance': ECNU_EXECUTION_MODEL}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


def code_hashes():
    files = [HERE / name for name in ('online.py', 'stream.py', 'consensus.py')]
    files += [ROOT / 'scripts' / f for f in (
        'data_agent.py', 'quality_chain/fidelity.py',
        'refine_predictions.py', 'benchmark_replay.py', 'check_model.py', 'source_checks.py',
        'output_contract.py', 'evaluate_run.py', 'run_tasks.sh', 'prepare_run.py', 'env.sh')]
    files.extend((ROOT/'champion/src').rglob('*.py'))
    files.extend(ROOT/p for p in ['VERSION','DataSpace/evaluation/evaluate.py','data/public_reference_tasks.json',
                                 'champion/uv.lock','champion/uv.toml','champion/pyproject.toml','scripts/resume_current_run.py',
                                 'scripts/check_run_outputs.py','scripts/compare_runs.py'])
    return {str(f.relative_to(ROOT)): file_digest(f) for f in files}


def environment(stage):
    limit, timeout = LIMITS[stage]
    env = dict(os.environ, KDD_ENV_FILE=str(ROOT / '.env'), KDD_SOLVER_PROMPT='p14',
               **ROLE_ENV, KDD_JOIN_DIAGNOSTICS='0', KDD_QUALITY_FEATURES='lite',
               MODEL_NAME=ECNU_EXECUTION_MODEL, MODEL_VIDEO_NAME=ECNU_REASONING_MODEL,
               MODEL_API_PROFILE='openai', KDD_DOC_CACHE_MODE='readwrite',
               KDD_COLUMN_FIDELITY='off', KDD_SOURCE_RECOVERY='off', MAX_PARALLEL='4',
               MODEL_MAX_CONCURRENCY='2', KDD_SOLVER_REQUEST_LIMIT='80', KDD_TASK_WALL_SECONDS='5400',
               KDD_RUN_TIMEOUT=timeout, KDD_MAX_STAGE_REQUESTS=str(limit), PYTHONDONTWRITEBYTECODE='1')
    env.pop('KDD_DOC_CACHE_DIR', None)
    # Freeze the resolved mode for every wave, even if .env changes during a run.
    resolved = resolve_runtime_env(ROOT, env)
    env.update({key: resolved[key] for key in ('KDD_DOC_PROFILE', *DOC_OPTIONS)})
    return env


def preview(stage, tasks, env):
    cmd = ['bash', 'scripts/run_tasks.sh', '--lite', '--dry-run', ','.join(tasks)]
    result = json.loads(subprocess.check_output(cmd, cwd=ROOT, env=env))
    expected = dict(tasks=tasks, api_url=URL, profile='openai', model_routing='roles',
                    reasoning_model=ECNU_REASONING_MODEL, execution_model=ECNU_EXECUTION_MODEL,
                    model=ECNU_EXECUTION_MODEL, video_model=ECNU_REASONING_MODEL,
                    solver_prompt='p14', task_parallel=4, request_concurrency=2,
                    quality_mode='lite', join_diagnostics=False, column_fidelity='off',
                    source_recovery='off', doc_profile=env['KDD_DOC_PROFILE'], solver_request_limit=80, document_cache='readwrite',
                    max_stage_requests=LIMITS[stage][0], run_timeout=LIMITS[stage][1],
                    refine=False, live_score=False, resume_from=None)
    expected.update(document_settings(env))
    for k, v in expected.items():
        require(result[k] == v, 'unexpected launch setting: ' + k)
    return result


def preflight(out, env):
    result = subprocess.run([sys.executable, '-B', 'scripts/check_model.py', '--stdout-only'], cwd=ROOT, env=env,
                            stdout=subprocess.PIPE, timeout=330)
    report = json.loads(result.stdout)
    atomic_json(out/'preflight.json', report)
    print('preflight', report['admission_status'], report['total_requests_attempted'], flush=True)
    require(result.returncode == 0 and report['capability_status'] == report['admission_status'] == 'PASS'
            and report['total_requests_attempted'] == 4 and report['api_url'] == URL
            and report.get('model_routing') == 'roles'
            and report.get('reasoning_model') == report.get('video_model') == ECNU_REASONING_MODEL
            and report.get('execution_model') == report.get('text_model') == ECNU_EXECUTION_MODEL,
            'preflight blocked')


def inspect_requests(path, *, final=False):
    if not path.exists():
        return
    streak = {}
    with path.open() as log:
        for line in log:
            if not line.endswith('\n'):
                require(not final, 'incomplete log record')
                break
            row = json.loads(line)
            model, status = row['requested_model'], row['status']
            require(model in {ECNU_EXECUTION_MODEL, ECNU_REASONING_MODEL} and row['host']=='chat.ecnu.edu.cn',
                    'unexpected endpoint or model')
            stage = row.get('stage')
            if stage in STAGE_MODELS:
                require(model == STAGE_MODELS[stage], f'unexpected role model for {stage}')
            require(status not in (401,403), 'authentication failed')
            streak[model] = streak.get(model, 0)+1 if 500 <= status < 600 else 0
            require(streak[model]<5, 'five consecutive server errors')
            if 200 <= status < 300 and (row['response_model'] or not row.get('stream')):
                require(classify_response_model(model,row['response_model']).startswith('verified_'),
                        'unverified route')


def launch(out, n, tasks, env):
    tag = VERSION + '_' + secrets.token_hex(8) + '_' + str(n)
    cache = out / ('cache_' + str(n))
    cache.mkdir()
    pattern = tag + '_*'
    require(not list((ROOT/'runs').glob(pattern)), 'non-fresh run')
    cmd = ['bash','scripts/run_tasks.sh','--lite','--name',tag,','.join(tasks)]
    atomic_json(out/f'wave{n}.json',dict(tasks=tasks, tag=tag, cache=str(cache)))
    print('start',tag,len(tasks),flush=True)
    log = out/f'wave{n}.log'
    with log.open('xb') as writer, log.open('rb') as monitor:
        process = subprocess.Popen(cmd, cwd=ROOT, env=dict(env,KDD_DOC_CACHE_DIR=str(cache)),
                                   stdout=writer, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            tail = b''
            while True:
                status = process.poll()
                outputs = list((ROOT/'runs').glob(pattern))
                if outputs:
                    run, = outputs
                    inspect_requests(run/'temp/logs/model_requests.jsonl')
                tail = tail[-64:] + monitor.read().lower()
                require(not any(x in tail for x in (b'quota_exceeded', b'insufficient_quota',
                        b'stage_request_budget_exhausted', b'invalid_api_key')), 'model stop condition')
                if status is not None:
                    require(status==0 and len(outputs)==1, 'failed solver wave')
                    return run
                time.sleep(1)
        finally:
            if process.poll() is None:
                # The wrapper and GNU timeout may own separate process groups.
                for sig in (signal.SIGTERM,signal.SIGKILL):
                    for stat in Path('/proc').glob('[0-9]*/stat'):
                        try:
                            fields=stat.read_text().rsplit(')',1)[1].split()
                            if int(fields[3])==process.pid:
                                os.kill(int(stat.parent.name),sig)
                        except (OSError,IndexError,ValueError):
                            continue
                    if sig==signal.SIGTERM:
                        time.sleep(1)
                process.wait(timeout=15)


def validate_wave(run, tasks, limit, *, doc_profile=DEFAULT_PROFILE, doc_options=None):
    manifest, resume = read(run/'run_manifest.json'), read(run/'resume.json')
    require((run/'exit-code.txt').read_text().strip()=='0', 'nonzero exit')
    require(manifest['tasks']==resume['pending_tasks']==tasks and not resume['reused_tasks']
            and resume['source_run'] is None, 'task coverage or reuse')
    config = manifest['identity']['configuration']
    require(all(config.get(k) == v for k, v in ROLE_ENV.items()), 'wave role configuration drift')
    settings = document_settings({}) if doc_options is None else doc_options
    require(all(config.get(key) == settings[field] for key, (field, _) in DOC_OPTIONS.items()),
            'wave document budget or processing drift')
    require(config.get('KDD_DOC_PROFILE') == doc_profile
            and config.get('KDD_COLUMN_FIDELITY') == config.get('KDD_SOURCE_RECOVERY') == 'off',
            'wave document quality configuration drift')
    usage = read(run/'temp/logs/token_summary.json')
    total = usage['total']
    if settings['doc_budget'] == 'solver':
        require(total['stage_budget'].get('solver_floor', 0) > 0, 'solver reservation missing')
    require(not total['stop_reasons'] and not total['stage_budget']['exhausted']
            and total['stage_budget']['max_requests']==limit
            and 0 < total['total_http_attempts'] < limit, 'budget or model stop')
    require(sorted(x['task_id'] for x in usage['per_task'])==sorted(tasks)
            and all(x['success'] for x in usage['per_task']), 'incomplete task')
    events = run/'temp/logs/model_requests.jsonl'
    require(events.is_file() and events.stat().st_size, 'request audit missing')
    inspect_requests(events, final=True)
    return {k:total[k] for k in ('total_http_attempts','http_retries','solver_http_attempts',
            'auxiliary_requests','total_tokens','token_scope')}


class Pending(Exception):
    """A third candidate is needed for this task."""


def select(candidates):
    def stream():
        yield from candidates.items()
        raise Pending
    selected, _, used = choose(stream(),3)
    require(used==len(candidates), 'unused candidate')
    keys = {k:frozenset(signature(t)[0].items()) for k,t in candidates.items()}
    return dict(single=next(iter(candidates)), plurality=plurality(list(candidates),keys), joint=selected)


def csv_table(data):
    return list(csv.reader(io.StringIO(data.decode("utf-8-sig"), newline="")))


def prediction(folder, task):
    return folder / "predictions" / task / "prediction.csv"


def save(folder, task, data):
    path = prediction(folder, task)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as f:
        f.write(data)


def accept_candidate(out, task, source, folder, record, buffers, decisions):
    """Use the same verified byte stream for selection and output in online and offline runs."""
    require(record is not None, 'missing candidate')
    require(task not in decisions and source not in buffers[task], 'duplicate candidate')
    buf = prediction(folder, task).read_bytes()
    require(hashlib.sha256(buf).hexdigest() == record['sha256'], 'candidate changed')
    candidates = buffers[task]
    candidates[source] = buf
    try:
        choices = select({k: csv_table(v) for k, v in candidates.items()})
    except Pending:
        return
    for arm, key in choices.items():
        save(out / arm, task, candidates[key])
    decisions[task] = choices
    del buffers[task]


def solve(out, tasks, get_run, limit, root=ROOT, *, doc_profile=DEFAULT_PROFILE, doc_options=None):
    require(tasks and len(tasks)==len(set(tasks)), 'empty or duplicated tasks')
    pending = list(tasks)
    data = {t:{} for t in tasks}
    sources, decisions = [], {}
    for n in (1,2,3):
        if not pending:
            break
        started = time.monotonic()
        run = get_run(n, list(pending)).resolve()
        require(run.name not in {s['name'] for s in sources}, 'repeated run')
        usage = validate_wave(run, pending, limit, doc_profile=doc_profile, doc_options=doc_options)
        dest = out/f'single{n}'
        _, paths, steps = compare_cases(run)[1]
        info = ref.generate(paths,dest,steps,3,root=root,tasks_override=list(pending))
        meta = info['source_runs'][0]
        rules = {k:v for k,v in info['derived_identity'].items() if k!='source_runs'}
        if sources:
            require(meta['identity_sha256']==sources[0]['identity_sha256']
                    and rules==sources[0]['rules'], 'runtime or Refine drift')
        sources.append(dict(meta, rules=rules, tasks=list(pending), usage=usage,
                            seconds=round(time.monotonic()-started,3)))
        for task in pending:
            accept_candidate(out, task, run.name, dest, info['tasks'][task], data, decisions)
        pending = [t for t in tasks if t not in decisions]
        atomic_json(out/'progress.json',dict(sources=sources,pending=pending))
        print('verified wave',n,'attempts',usage['total_http_attempts'],'pending',len(pending),flush=True)
    require(not pending,'missing decision')
    for arm in ARMS[1:]:
        (out/arm/'exit-code.txt').write_text('0\n')
    hashes={arm:{t:file_digest(out/arm/'predictions'/t/'prediction.csv') for t in tasks}
            for arm in ARMS[1:]}
    first=read(out/'single1/replay.json')['tasks']
    hashes['raw']={t:first[t]['input_prediction_sha256'] for t in tasks}
    frozen=dict(tasks=tasks,sources=sources,decisions=decisions,hashes=hashes,final='joint')
    atomic_json(out/'freeze.json',frozen)
    return frozen


def decision(stage, scores, sources):
    checks={}
    for arm in ('single','plurality'):
        x, y = scores['joint'], scores[arm]
        checks[arm+'_course'] = sum(v[0] for v in x.values()) > sum(v[0] for v in y.values())+1e-9
        checks[arm+'_official'] = sum(v[1] for v in x.values()) > sum(v[1] for v in y.values())
        checks[arm+'_protected'] = all(x[t][1]>=v[1] for t,v in y.items())
    if stage!='pilot':
        checks['guards'] = all(scores['raw'][t]==[1.0,1] and scores['joint'][t]==[1.0,1] for t in GUARDS)
    checks['candidates'] = sum(len(x['tasks']) for x in sources)<=2.5*len(scores['raw'])
    requests=[x['usage']['total_http_attempts'] for x in sources]
    checks['http'] = sum(requests)<=3*requests[0]
    return checks


def score(out, stage):
    from evaluate_run import evaluate_run_dir
    frozen = read(out/'freeze.json')
    tasks, sources = frozen['tasks'], frozen['sources']
    scores, summary, evaluations = {}, {}, {}
    # Failure or partial coverage cannot silently become a shortened denominator.
    require(read(out/'plan.json')['tasks']==tasks, 'frozen task list mismatch')
    for arm in ARMS:
        directory = ROOT/'runs'/sources[0]['name'] if arm=='raw' else out/arm
        result=evaluate_run_dir(directory,tasks=tasks)
        require(result['snapshot_verified'] and result['prediction_hashes']==frozen['hashes'][arm],
                'scoring snapshot changed')
        c,p=[{r['task_id']:r['score'] for r in result[k]} for k in ('course_results','official_results')]
        evaluations[arm]=file_digest(directory/'evaluation.json')
        scores[arm]={t:[float(c[t]),int(p[t])] for t in tasks}
        summary[arm]=dict(course=result['course_score_100'],passed=sum(p.values()),
                          zeros=sum(x==0 for x in c.values()))
    checks=decision(stage,scores,sources)
    report=dict(version=VERSION, final='joint', prediction_dir='joint/predictions',
                stage=stage,evaluations=evaluations,summary=summary,scores=scores,checks=checks,passed=all(checks.values()),
                candidates=sum(len(s['tasks']) for s in sources),
                http=sum(s['usage']['total_http_attempts'] for s in sources),
                freeze_sha256=file_digest(out/'freeze.json'),plan_sha256=file_digest(out/'plan.json'))
    atomic_json(out/'report.json',report)
    print(json.dumps({k:v for k,v in report.items() if k!='scores'},indent=2))


def prior(stage, parent, code, inputs=None, *, doc_profile=DEFAULT_PROFILE, doc_options=None):
    for expected in {'pilot':(), 'confirm':('pilot',), 'full':('confirm','pilot')}[stage]:
        require(parent is not None, 'previous stage required')
        folder = Path(parent).resolve()
        require(folder.parent==ROOT/'runs' and folder.name.startswith(f'{VERSION}-{expected}-'), 'unexpected stage path')
        plan,report,freeze=[read(folder/f) for f in ('plan.json','report.json','freeze.json')]
        require(plan.get('version') == report.get('version') == VERSION
                and plan.get('mode') != 'offline-replay' and freeze.get('online_eligible', True),
                'previous stage is not an online alpha run')
        settings = document_settings({}) if doc_options is None else doc_options
        require(all(plan.get('preview', {}).get(k) == v for k, v in settings.items()),
                'previous stage document budget or processing drift')
        require(plan.get('preview', {}).get('doc_profile') == doc_profile,
                'previous stage document profile drift')
        tasks = PILOT if expected=='pilot' else PILOT+GUARDS
        require(plan['tasks']==freeze['tasks']==tasks and plan['inputs']==inputs, 'task or input drift')
        for arm in ARMS:
            directory=ROOT/'runs'/freeze['sources'][0]['name'] if arm=='raw' else folder/arm
            path=directory/'evaluation.json'
            require(file_digest(path)==report['evaluations'][arm], 'prior evaluation changed')
            result=read(path)
            c,p=[{r['task_id']:r['score'] for r in result[k]} for k in ('course_results','official_results')]
            require(result['prediction_hashes']==freeze['hashes'][arm]
                    and report['scores'][arm]=={t:[c[t],p[t]] for t in tasks}, 'prior score mismatch')
        require(plan['stage']==report['stage']==expected and plan['code']==code
                and report['plan_sha256']==file_digest(folder/'plan.json')
                and report['freeze_sha256']==file_digest(folder/'freeze.json')
                and report['passed'] and all(decision(expected,report['scores'],freeze['sources']).values()),
                'previous stage did not qualify')
        parent=plan['parent']


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage',choices=LIMITS)
    parser.add_argument('--parent',type=Path)
    parser.add_argument('--execute',action='store_true',help='Fresh, billable ECNU requests')
    options=parser.parse_args()
    stage=options.stage
    tasks={'pilot':PILOT, 'confirm':PILOT+GUARDS,
           'full':read(ROOT/'data/public_reference_tasks.json')['task_ids']}[stage]
    code=code_hashes()
    env=environment(stage)
    plan=dict(version=VERSION,stage=stage,code=code,tasks=tasks,preview=preview(stage,tasks,env),
              parent=str(options.parent.resolve()) if options.parent else None)
    if not options.execute:
        print(json.dumps(plan,indent=2))
        return
    plan['inputs']={t:ref.input_fingerprint(ROOT/'data/input60'/t)
                    for t in read(ROOT/'data/public_reference_tasks.json')['task_ids']}
    prior(stage,options.parent,code,plan['inputs'],doc_profile=env['KDD_DOC_PROFILE'],doc_options=document_settings(env))
    require(plan['preview']['api_key_configured'],'credential missing')
    out=ROOT/'runs'/(VERSION+'-'+stage+'-'+secrets.token_hex(6))
    out.mkdir(parents=True)
    print('experiment',out,flush=True)
    atomic_json(out/'plan.json',plan)
    def interrupt(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM,interrupt)
    preflight(out,env)

    def next_run(n, subset):
        require(code==code_hashes(),'code changed after freeze')
        run=launch(out,n,subset,env)
        identity=read(run/'run_manifest.json')['identity']
        require(identity['inputs']==plan['inputs'] and all(code.get(k)==v for k,v in identity['source'].items()),'input or runtime drift')
        return run

    solve(out,tasks,next_run,LIMITS[stage][0],doc_profile=env['KDD_DOC_PROFILE'],doc_options=document_settings(env))
    require(code==code_hashes(),'code changed before scoring')
    score(out,stage)


if __name__=='__main__':
    main()
