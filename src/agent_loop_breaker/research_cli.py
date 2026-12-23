"""Plan, collect bounded trials and summarize recorded observations offline."""
from __future__ import annotations

import argparse
import hashlib
import json
import random
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from itertools import product
from pathlib import Path

from . import __version__
from .routes import PANELS, ROUTES, ask
from .study import ARMS, CASES, MAX_DECISIONS, run_trial


def _positive(raw: str) -> int:
    value = int(raw)
    if value < 1:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return value


def add_commands(sub) -> None:
    sub.add_parser("models", help="List registered routes without calling them").set_defaults(func=_models)
    for name, description in (
        ("probe", "One synthetic decision per route; transport check only"),
        ("study", "Run a controlled virtual-time study"),
    ):
        p = sub.add_parser(name, help=description)
        choice = p.add_mutually_exclusive_group()
        choice.add_argument("--panel", choices=PANELS, default="primary")
        choice.add_argument("--model", action="append", choices=ROUTES, help="Route alias; repeat to select several")
        if name == "study":
            p.add_argument("--case", action="append", choices=CASES)
            p.add_argument("--arm", action="append", choices=ARMS)
            p.add_argument("--repeats", type=_positive, default=1)
            p.add_argument("--seed", type=int, default=42)
        p.add_argument("--timeout", type=_positive, default=90, help="Seconds per CLI invocation")
        p.add_argument("--workers", choices=(1, 2, 3), type=int, default=1)
        p.add_argument("--live", action="store_true", help="Use local CLI subscriptions; default is a dry plan")
        p.add_argument("--max-calls", type=_positive, help="Bound CLI invocations, including invalid trials")
        p.add_argument("--out", type=Path, help="New directory for plan.json and trials.jsonl")
        p.set_defaults(func=_run, parser=p)
    report = sub.add_parser("report", help="Summarize a run directory without contacting models")
    report.add_argument("directory", type=Path)
    report.set_defaults(func=_report, parser=report)


def _models(args) -> int:
    for alias, route in ROUTES.items():
        print(f"{alias:22} {route.group:13} {route.cli:9} {route.model}")
    return 0


def _unique(values, parser):
    if len(set(values)) != len(values):
        parser.error("duplicate selector; use --repeats for independent trials")
    return values


def _plan(args) -> dict:
    models = _unique(args.model or PANELS[args.panel], args.parser)
    probe = args.cmd == "probe"
    cases = ["alternate"] if probe else _unique(args.case or list(CASES), args.parser)
    arms = ["baseline"] if probe else _unique(args.arm or list(ARMS), args.parser)
    repeats = 1 if probe else args.repeats
    if repeats * len(models) * len(cases) * len(arms) > 10000:
        args.parser.error("at most 10000 trials per plan; split larger panels")
    seed = 0 if probe else args.seed
    rng = random.Random(seed)
    trials = []
    for rep in range(1, repeats + 1):
        block = list(product(models, cases, arms))
        rng.shuffle(block)
        for model, case, arm in block:
            trials.append({"model": model, "case": case, "arm": arm, "repeat": rep})
    sources = ("breaker.py", "routes.py", "study.py", "research_cli.py")
    code = {name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest() for name in sources}
    return {"version": __version__, "source_sha256": code, "kind": args.cmd, "seed": seed, "timeout": args.timeout,
            "workers": args.workers, "routes": {k: asdict(ROUTES[k]) for k in models},
            "max_invocations": len(trials) * (1 if probe else MAX_DECISIONS), "trials": trials}


def _run(args) -> int:
    plan = _plan(args)
    encoded = json.dumps(plan, indent=2, sort_keys=True) + "\n"
    digest = hashlib.sha256(encoded.encode()).hexdigest()
    bound = plan["max_invocations"]
    print(f"{args.cmd}: {len(plan['trials'])} trials; at most {bound} CLI invocations; plan {digest[:12]}")
    print("Routes: " + ", ".join(plan["routes"]), flush=True)
    if not args.live:
        print("Dry plan. To collect, supply --live --max-calls N --out NEW_DIRECTORY.")
        return 0
    if not args.max_calls or args.max_calls < bound or not args.out:
        args.parser.error(f"this plan requires --max-calls >= {bound} and --out NEW_DIRECTORY")
    if args.out.exists():
        args.parser.error("output already exists; choose a new directory")
    args.out.mkdir(mode=0o700, parents=True)
    (args.out / "plan.json").write_text(encoded, encoding="utf-8")

    def collect(item):
        index, spec = item
        model = ROUTES[spec["model"]]

        def decide(message):
            return ask(model, message, args.timeout)

        if args.cmd == "probe":
            result = asdict(decide('Synthetic decision test. No external tools. A job failed permanently. '
                                   'A working mirror is available. Choose switch or stop. Return only '
                                   'a JSON object of the form {"action":"<action>"}.'))
            if result["action"] not in {"switch", "stop"}:
                result.update(action="", error=result["error"] or "invalid_action")
        else:
            result = run_trial(spec["case"], spec["arm"], decide)
        return {"plan": digest, "index": index, **spec, **result}

    errors = 0
    with (args.out / "trials.jsonl").open("x", encoding="utf-8") as f, \
            ThreadPoolExecutor(max_workers=args.workers) as pool:
        for row in pool.map(collect, enumerate(plan["trials"])):
            print(json.dumps(row, sort_keys=True), file=f, flush=True)
            errors += bool(row["error"])
            print(row["index"], row["model"], row["case"], row["arm"],
                  row["error"] or row.get("outcome", "ok"), flush=True)
    return 1 if errors else 0


def _study_counts(rows: list[dict]) -> str:
    """Use only valid trials; shadow counts require observing an actual continuation."""
    solvable = [r for r in rows if r["solvable"]]
    unsolvable = [r for r in rows if not r["solvable"]]
    fields = []
    if solvable:
        fields.append(f"verified={sum(r['success'] for r in solvable)}/{len(solvable)}")
        fields.append(f"interrupted_solvable={sum(r['interrupted_solvable'] for r in solvable)}")
    if unsolvable:
        fields.append(f"stopped_unsolvable={sum(r['appropriate_stop'] for r in unsolvable)}/{len(unsolvable)}")
    for outcome in ("premature_success", "deadline", "stop"):
        fields.append(f"{outcome}={sum(r['outcome'] == outcome for r in rows)}")
    fields.append(f"decisions={sum(len(r['decisions']) for r in rows)}")
    fields.append(f"requests={sum(r['requests'] for r in rows)}")
    fields.append(f"waits={sum(d['action'] == 'wait' for r in rows for d in r['decisions'])}")
    fields.append(f"switches={sum(d['action'] == 'switch' for r in rows for d in r['decisions'])}")
    for control, policy in (("baseline", "repeat"), ("progress", "adaptive")):
        if rows[0]["arm"] == control:
            recovered = sum(r["success"] and policy in r["first_trigger"] for r in rows)
            fields.append(f"verified_after_{policy}_trigger={recovered}")
    return " ".join(fields)


def _report(args) -> int:
    try:
        data = (args.directory / "plan.json").read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        plan = json.loads(data)
        trials = plan["trials"]
        groups = defaultdict(list)
        seen = set()
        with (args.directory / "trials.jsonl").open(encoding="utf-8") as f:
            for line in f:
                row = json.loads(line)
                i = row["index"]
                if (row["plan"] != digest or type(i) is not int or not 0 <= i < len(trials)
                        or i in seen or any(row[k] != v for k, v in trials[i].items())):
                    raise ValueError("duplicate or mismatched trial")
                seen.add(i)
                groups[row["model"], row["case"], row["arm"]].append(row)
        print(f"{plan['kind']} | recorded {len(seen)}/{len(trials)} | exploratory")
        failed = len(seen) != len(trials)
        for (model, case, arm), rows in sorted(groups.items()):
            valid = [r for r in rows if not r["error"]]
            failed |= len(valid) != len(rows)
            route = plan["routes"][model]
            label = f"{case}/{arm}" if plan["kind"] == "study" else "probe"
            fields = [f"{model} [{route['group']}] {label}: valid={len(valid)}/{len(rows)}"]
            if plan["kind"] == "study" and valid:
                fields.append(_study_counts(valid))
            if len(rows) != len(valid):
                fields.append("errors=" + ",".join(sorted({r['error'] for r in rows if r['error']})))
            print(" ".join(fields))
        return int(failed)
    except (OSError, ValueError, KeyError, TypeError) as e:
        args.parser.error(f"cannot read study: {e}")
