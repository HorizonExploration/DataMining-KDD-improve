"""P19. Run at KDD root with project Python. No network or model required."""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import sys
import tempfile

from lineage import prepare, sha

SOURCES = {
    'P15': ('p15_full_1215_0016_72895', 'p15_refine_p17_03_offline_1229/single'),
    'P17a': ('p17_full_1228_2014_50417', 'p17_03_refine_offline_1229/single'),
    'P17b': ('p17_repeat_1229_0843_346', 'p17_repeat_1229_0843_346/comparison/single')
}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('output', type=Path, help='must not exist')
    p.add_argument('--bench', type=Path, help='path containing air.zip with ../保真验收 alongside')
    p.add_argument('--only-bench', action='store_true')
    p.add_argument('--pair', type=Path, nargs=2, metavar=('RAW', 'SINGLE'), help='alternative completed run pair')
    p.add_argument('--export', action='store_true', help='save changed offline guarded CSVs under output')
    args = p.parse_args()
    if args.only_bench and not args.bench:
        p.error('--only-bench needs --bench')
    out = args.output
    out.mkdir(parents=True, exist_ok=False)

    def write(name, rows):
        with (out/(name+'.csv')).open('x', encoding='utf-8-sig', newline='') as stream:
            writer = csv.DictWriter(stream, list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)

    import duckdb
    import pandas
    summary = dict(python=sys.version.split()[0], duckdb=duckdb.__version__, pandas=pandas.__version__)
    deps = [Path('scripts')/f for f in ('audit_query_transitions.py', 'refine_predictions.py',
            'evaluate_run.py', 'output_contract.py', 'source_checks.py')]
    deps += [Path('champion/src/data_agent_baseline')/f for f in
             ('doc_tools/fanout_struct.py', 'tools_v2/datasource_runtime.py', 'run_compare_to_gt.py')]
    deps.append(Path('DataSpace/evaluation/evaluate.py'))
    deps += [Path('champion/src/data_agent_baseline/data_quality/columns.py'),
             Path(__file__).with_name('p20_sources.json')]
    if not args.only_bench:
        records, docs, edges, runs, lines = [], [], [], {}, []
        with tempfile.TemporaryDirectory(prefix='quality-chain-') as folder:
            tmp = Path(folder)
            pairs = {'custom': args.pair} if args.pair else {
                k: (Path('runs')/a, Path('runs')/b) for k, (a, b) in SOURCES.items()}
            for label, (src, dst) in pairs.items():
                rows, tables, transitions, evidence = prepare(label, src, dst, tmp)
                lines.extend(evidence)
                records.extend(rows)
                docs.extend(tables)
                edges.extend(transitions)
                runs[label] = (dict(raw=src, single=dst, optional=None, coalesce=None, guarded=None, ordered=None), rows)
            if lines:
                write('recovery_evidence', lines)
            if docs:
                write('documents', docs)
            write('transitions', edges)
            write('frozen_traces', records)
            if args.export:
                for row in records:
                    for stage, changed in [('guarded', row['recovery_effect'] != 'exact'),
                                           ('ordered', row['order_probe'] == 'reordered')]:
                        if not changed:
                            continue
                        rel = Path(row['run'])/stage/'predictions'/row['task']/'prediction.csv'
                        target = out/'local_only'/rel
                        target.parent.mkdir(parents=True)
                        target.write_bytes((tmp/rel).read_bytes())
            from evaluate_chain import paired, controls, process_report, diagnose
            summary['scores'] = {k: paired(stages, rows, k, tmp) for k, (stages, rows) in runs.items()}
            diagnose(tmp, records)
            checks = controls(tmp, records)
            if checks:
                write('controls', checks)
            write('scored', records)
            contrast = process_report(records)
            write('within_task', contrast)
            summary['process'] = dict(calls=sum(x['calls'] for x in records),
                tables=sum(x['tables'] for x in records), pairs=sum(x['pairs'] for x in records),
                erased=sum(x['erased'] for x in records), sql=Counter(x['sql_review'] for x in records),
                recovered=sum(x['recovered'] for x in records), recovery=Counter(x['recovery'] for x in records),
                passes_per_task=Counter(x['passed'] for x in contrast),
                projection=Counter(x['projection'] for x in records),
                order=Counter(x['order_probe'] for x in records))
            summary['controls'] = {k: dict(signals=Counter(x['signal'] for x in checks if x['variant'] == k),
                unordered=sum(x['unordered'] for x in checks if x['variant'] == k),
                official=sum(x['official'] for x in checks if x['variant'] == k)) for k in ['cell', 'row']}
    if args.bench:
        import bench
        base = args.bench.resolve()
        prior = base.parent/'保真验收'
        summary['development'] = bench.development(prior, write)
        summary['holdout'] = bench.holdout(base/'air.zip', write, sha)
        deps += [base/'air.zip', base/'protocol.md', prior/'accept.py', prior/'grade.py',
                 prior/'seal.json', prior/'frozen.json', prior/'queries.csv']
    summary['files'] = {f.name: sha(f) for f in sorted(Path(__file__).parent.glob('*.py')) + deps +
                        sorted(out.glob('*.csv'))}
    (out/'summary.json').write_text(json.dumps(summary, indent=2, ensure_ascii=False)+'\n')
    print(json.dumps({k: v for k, v in summary.items() if k != 'files'}, ensure_ascii=False))


if __name__ == '__main__':
    main()
