"""Unified alpha entry. Defaults to a no-request preview of the first online gate."""
import argparse
import csv
import hashlib
import os
from pathlib import Path
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "scripts/selection"
sys.path.insert(0, str(ENGINE))
import online as pipeline
from tools_v2.artifact_cache import atomic_json, file_digest
from quality_chain.fidelity import relation

# Only the offline replay consumes historical runs. The order is fixed before scoring.
ARCHIVES = ("p15_full_1215_0016_72895", "p17_full_1228_2014_50417", "p17_repeat_1229_0843_346")
read = pipeline.read
require = pipeline.require


csv_table, prediction, save = pipeline.csv_table, pipeline.prediction, pipeline.save


def archive_wave(run, tasks):
    """Verify historical costs without passing a partial archive as a fresh run."""
    resume = read(run / "resume.json")
    require((run / "exit-code.txt").read_text().strip() == "0" and not resume["reused_tasks"]
            and resume["source_run"] is None, "need complete, unreused archives")
    log = run / "temp/logs/token_summary.json"
    usage = read(log)
    items = {item["task_id"]: item for item in usage["per_task"]}
    require(set(items) == set(tasks) and len(usage["per_task"]) == len(tasks)
            and all(x["success"] for x in items.values()), "incomplete archive")
    costs = {t: items[t]["total_http_attempts"] for t in tasks}
    require(sum(costs.values()) == usage["total"]["total_http_attempts"], "inconsistent request ledger")
    return costs, file_digest(log)


def replay(out, runs):
    """Use the production selector on verified historical tables, never call the online launcher."""
    tasks = read(ROOT / "data/public_reference_tasks.json")["task_ids"]
    require(len(tasks) == len(set(tasks)) == 60, "unexpected task population")
    require(len(runs) == 3 and len({r.resolve() for r in runs}) == len({r.name for r in runs}) == 3,
            "three distinct archives required")
    code = pipeline.code_hashes()
    out.mkdir(parents=True, exist_ok=False)
    atomic_json(out / "plan.json", dict(mode="offline-replay", version=pipeline.VERSION, tasks=tasks, code=code,
                order=[r.name for r in runs], final="joint", online_eligible=False))
    pending = list(tasks)
    decisions, waves, data = {}, [], {t: {} for t in tasks}
    for n, run in enumerate(runs, 1):
        if not pending:
            break
        costs, usage_hash = archive_wave(run, tasks)
        _, paths, steps = pipeline.compare_cases(run)[1]
        dest = out / f"single{n}"
        info = pipeline.ref.generate(paths, dest, steps, 3, tasks_override=pending)
        meta = info["source_runs"][0]
        require(meta["exit_code"] == 0 and info["stage_order"] == steps, "invalid source or stages")
        wave = dict(meta, tasks=list(pending), usage_sha256=usage_hash, requests={t:costs[t] for t in pending})
        waves.append(wave)
        for t in pending:
            record = info["tasks"][t]
            require(record and record["validation_verified"], f"unverified candidate {t}")
            if n == 1:
                raw = prediction(run, t).read_bytes()
                require(hashlib.sha256(raw).hexdigest() == record["input_prediction_sha256"], "source drift")
                save(out / "raw", t, raw)
            pipeline.accept_candidate(out, t, run.name, dest, record, data, decisions)
        pending = [t for t in pending if t not in decisions]
        print("alpha wave", n, "candidates", len(wave["tasks"]), "pending", len(pending), flush=True)
    require(not pending, "unresolved tasks")
    for arm in pipeline.ARMS:
        (out / arm / "exit-code.txt").write_text("0\n")
    hashes = {a:{t:file_digest(prediction(out / a, t)) for t in tasks} for a in pipeline.ARMS}
    atomic_json(out / "freeze.json", dict(mode="offline-replay", tasks=tasks, sources=waves,
                decisions=decisions, hashes=hashes, final="joint", online_eligible=False))
    score_replay(out)


def score_replay(out):
    """Grade only frozen copies. Do not write evaluations to any source archive."""
    from evaluate_run import evaluate_run_dir
    frozen = read(out / "freeze.json")
    tasks, waves = frozen["tasks"], frozen["sources"]
    scores, summary = {}, {}
    for a in pipeline.ARMS:
        result = evaluate_run_dir(out / a, tasks=tasks)
        require(result["snapshot_verified"] and result["prediction_hashes"] == frozen["hashes"][a],
                "scoring snapshot mismatch")
        c, p = [{r["task_id"]:r["score"] for r in result[k]} for k in ("course_results","official_results")]
        scores[a] = {t:[c[t], p[t]] for t in tasks}
        summary[a] = dict(course=result["course_score_100"], passed=sum(p.values()),
                          zeros=sum(v == 0 for v in c.values()))
    records = []
    for t in tasks:
        sources = [w for w in waves if t in w["requests"]]
        chosen = frozen["decisions"][t]
        row = dict(task=t, candidates=len(sources), historical_http=sum(w["requests"][t] for w in sources),
                   joint_wave=next(i for i,w in enumerate(sources,1) if w["name"] == chosen["joint"]),
                   vote_wave=next(i for i,w in enumerate(sources,1) if w["name"] == chosen["plurality"]),
                   relation_to_first=relation(*(csv_table(prediction(out / a, t).read_bytes())
                                                for a in ("single","joint"))))
        for a in pipeline.ARMS:
            row[a+"_course"], row[a+"_official"] = scores[a][t]
        row["joint_sha256"] = frozen["hashes"]["joint"][t]
        records.append(row)
    with (out / "tasks.csv").open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)
    report = dict(mode="offline-replay", version=pipeline.VERSION, final="joint", online_eligible=False,
                  prediction_dir="joint/predictions", new_http=0,
                  candidates=sum(len(w['tasks']) for w in waves), historical_http=sum(x["historical_http"] for x in records),
                  plan_sha256=file_digest(out / "plan.json"), freeze_sha256=file_digest(out / "freeze.json"),
                  tasks_sha256=file_digest(out / "tasks.csv"), summary=summary)
    atomic_json(out / "report.json", report)
    for name, item in summary.items():
        print(name, item)
    print("alpha offline final", out / "joint/predictions")


def online_args(stage, parent, execute):
    args = [sys.executable, "-B", str(ENGINE / "online.py"), stage]
    if parent:
        args.extend(["--parent", str(parent.resolve())])
    if execute:
        args.append("--execute")
    return args


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version="DataAgent " + pipeline.VERSION)
    parser.add_argument("action", nargs="?", choices=["preview", "demo", "run"], default="preview",
                        help="demo replays archives offline, run starts billable alpha with preflight")
    parser.add_argument("--stage", choices=list(pipeline.LIMITS))
    parser.add_argument("--parent", type=Path, help="qualified preceding online stage only")
    parser.add_argument("--sources", nargs=3, type=Path, help="demo only, three full raw archives in order")
    args = parser.parse_args()
    if args.action == "demo":
        if args.stage or args.parent:
            parser.error("offline replay cannot take an online stage or parent")
        runs = [p.resolve() for p in args.sources] if args.sources else [ROOT / "runs" / x for x in ARCHIVES]
        os.chdir(ROOT)
        replay(ROOT / "runs" / (pipeline.VERSION + "-demo-" + uuid.uuid4().hex[:12]), runs)
        return
    if args.sources:
        parser.error("online alpha never consumes historical predictions")
    stage = args.stage or "pilot"
    if args.parent and stage == "pilot":
        parser.error("pilot cannot take a parent")
    if args.action == "run" and stage != "pilot" and not args.parent:
        parser.error("confirm and full require a qualified preceding online stage")
    cmd = online_args(stage, args.parent, args.action == "run")
    os.chdir(ROOT)
    os.execv(cmd[0], cmd)


if __name__ == "__main__":
    main()
