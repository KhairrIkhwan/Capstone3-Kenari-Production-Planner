"""Reproduce the baseline and planner evaluation with isolated factory instances."""
import argparse
import json
import math
import os
import sys
import time
from pathlib import Path

from baseline_client import build_baseline
from planner.data import load_profile
from planner.messages import parse
from planner.optimizer import build_plan
from planner.validation import preflight

sys.path.insert(0, str(Path(__file__).parent / "app"))
from server import app
from sim import Sim

with app.test_client() as client:
    response = client.get("/master", headers={"X-Simulator-Token": os.getenv("SIM_TOKEN", "")})
    if response.status_code != 200:
        raise RuntimeError("Could not load the simulator master for evaluation")
    MASTER = response.get_json()
PROFILE = load_profile()


def percentile(values, p):
    return round(sorted(values)[math.ceil(p * len(values)) - 1], 2) if values else 0


def evaluate(scenario, baseline=False):
    factory = Sim(scenario)
    master = dict(MASTER, calendar=factory.sc.get("calendar", {}))
    times, overall, parsed = [], [], []
    clipped = 0
    gaps = []
    while factory.day <= factory.days:
        briefing = factory.briefing()
        start = time.perf_counter()
        if baseline:
            plan = build_baseline(master, briefing)
        else:
            facts = [parse(m, master, briefing["last_day"], [o["id"] for o in briefing["orders"]]) for m in briefing["message_history"]]
            parsed.extend(f for f in facts if f["message"]["day"] == briefing["day"])
            view = build_plan(master, briefing, facts, PROFILE)
            times.append((time.perf_counter() - start) * 1000)
            plan, _, changes = preflight(master, briefing, view["plan"], lambda p: factory.submit(p, dry_run=True))
            clipped += len(changes)
            gaps.append(sum(m["remaining_gap"] is not None for m in view["materials"]))
        overall.append((time.perf_counter() - start) * 1000)
        factory.submit(plan)
    result = factory.report()
    result["planning_ms_p50"] = percentile(times, .5)
    result["planning_ms_p95"] = percentile(times, .95)
    result["with_preflight_ms_p95"] = percentile(overall, .95)
    result["preflight_adjustments"] = clipped
    result["projected_material_gap_days_total"] = sum(gaps)
    result["messages"] = {k: sum(f["kind"] == k for f in parsed) for k in sorted({f["kind"] for f in parsed})}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenarios", nargs="*", default=["scenarios/practice1.json", "scenarios/practice2.json"])
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = {Path(name).stem: {"baseline": evaluate(name, True), "planner": evaluate(name)} for name in args.scenarios}
    formatted = json.dumps(result, indent=2) + "\n"
    if args.output:
        args.output.write_text(formatted, encoding="utf-8")
    print(formatted, end="")


if __name__ == "__main__":
    main()
