"""Experimental offline cross-run audit. No submission or reusable prediction files."""
import argparse
import csv
import json
import sys
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from stream import choose

ROOT = Path.cwd()
sys.path.insert(0, str(ROOT / 'scripts'))
import refine_predictions as ref
from benchmark_replay import compare_cases


def precheck(runs):
    if len(runs) not in (3,5) or len(set(runs)) != len(runs):
        raise ValueError('Require three or five distinct completed raw runs')
    for d in runs:
        if (d/'exit-code.txt').read_text().strip() != '0':
            raise ValueError('Incomplete run')
        if json.loads((d/'resume.json').read_text())['reused_tasks']:
            raise ValueError('Run contains reused tasks')


def prepare(tmp,runs):
    tasks = json.loads((ROOT/'data/public_reference_tasks.json').read_text())['task_ids']
    inputs, sources, audit = {}, [], {}
    for index,d in enumerate(runs):
        name, paths, stages = compare_cases(d)[1]
        assert name == 'single'
        directory = tmp / str(index)
        info = ref.generate(paths,directory,stages,3)
        sources.append(info['source_runs'][0])
        for t in tasks:
            if not info['tasks'][t]:
                raise ValueError('Missing prediction')
            path = directory/'predictions'/t/'prediction.csv'
            inputs[index,t] = path, info['tasks'][t]['sha256']
    for key in ('identity_sha256','predictions_sha256'):
        if len(set(src[key] for src in sources)) != len(sources):
            raise ValueError('Duplicate source identity or predictions')
    if len({src['inputs_sha256'] for src in sources})!=1:
        raise ValueError('Input mismatch')

    def stream(task):
        for i,src in enumerate(sources):
            path,expected = inputs[i,task]
            if sha256(path.read_bytes()).hexdigest()!=expected:
                raise ValueError('Prediction changed')
            with path.open(newline='',encoding='utf8') as f:
                yield src['identity_sha256'],list(csv.reader(f))

    dest = tmp/'diagnostic'
    for t in tasks:
        chosen,_,n=choose(stream(t),len(sources))
        idx=next(i for i,s in enumerate(sources) if s['identity_sha256']==chosen)
        path,expected=inputs[idx,t]
        data=path.read_bytes()
        if sha256(data).hexdigest()!=expected:
            raise ValueError('Prediction changed')
        output=dest/'predictions'/t/'prediction.csv'
        output.parent.mkdir(parents=True)
        output.write_bytes(data)
        audit[t]=dict(index=idx,used=n,sha256=expected)
    (dest/'exit-code.txt').write_text('0\n')
    return sources,audit,dest


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('report',type=Path)
    parser.add_argument('runs',type=Path,nargs='+')
    args=parser.parse_args()
    runs=[p.resolve() for p in args.runs]
    precheck(runs)
    if any(args.report.resolve().is_relative_to(r) for r in runs):
        raise ValueError('Report cannot be inside a source directory')
    args.report.mkdir(exist_ok=False)
    with TemporaryDirectory(prefix='p21-verified-') as d:
        sources,audit,dest=prepare(Path(d),runs)
        code={name:sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
              for name in ['diagnose.py','stream.py','consensus.py']}
        manifest=dict(scope='offline_diagnostic_only',sources=sources,code=code,tasks=audit)
        (args.report/'freeze.json').write_text(json.dumps(manifest,indent=2))
        from evaluate_run import evaluate_run_dir
        result=evaluate_run_dir(dest)
        if result['prediction_hashes']!={t:x['sha256'] for t,x in audit.items()}:
            raise ValueError('Snapshot mismatch')
        course,official=[{r['task_id']:r['score'] for r in result[k]}
                         for k in ('course_results','official_results')]
        summary=dict(course=result['course_score_100'],passed=sum(official.values()),
                     zero=sum(x==0 for x in course.values()),used=sum(r['used'] for r in audit.values()),
                     evaluators=result['evaluators'])
        (args.report/'summary.json').write_text(json.dumps(summary,indent=2))
        with (args.report/'scores.csv').open('w',newline='') as f:
            w=csv.writer(f)
            w.writerow(['task','course','official'])
            w.writerows([t,course[t],official[t]] for t in audit)
        print(summary)


if __name__=='__main__':
    main()
