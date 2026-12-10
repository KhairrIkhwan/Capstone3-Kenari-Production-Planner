"""Approve each day of a scenario on a dedicated practice instance."""
import argparse
import getpass
import http.cookiejar
import json
import os
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener


def run(url, password, scenario):
    local = url.startswith(("http://localhost:", "http://127.0.0.1:"))
    policy = http.cookiejar.DefaultCookiePolicy(secure_protocols=("https", "wss", "http") if local else ("https", "wss"))
    opener = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar(policy)))
    csrf = None

    def request(route, body=None):
        headers = {"Content-Type": "application/json"}
        if csrf:
            headers["X-CSRF-Token"] = csrf
        payload = json.dumps(body).encode() if body is not None else None
        req = Request(url.rstrip("/") + route, payload, headers)
        with opener.open(req, timeout=8) as res:
            return json.load(res)

    def wait(predicate, timeout=12):
        stop = time.monotonic() + timeout
        while time.monotonic() < stop:
            try:
                snapshot = request("/api/dashboard")
                if predicate(snapshot):
                    return snapshot
            except HTTPError as exc:
                if exc.code != 503:
                    raise
            time.sleep(.17)
        raise TimeoutError("The planner did not publish the expected revision")

    csrf = request("/api/session", dict(user="admin", password=password))["csrf"]
    snapshot = wait(lambda x: True)
    request("/api/practice", dict(action="reset", revision=snapshot["revision"], scenario=scenario))
    snapshot = wait(lambda x: x["run_id"] != snapshot["run_id"])
    request("/api/practice", dict(action="clock", revision=snapshot["revision"], mode="manual", seconds=1800, paused=False))
    snapshot = wait(lambda x: x["clock"]["mode"] == "manual" and not x["stale"])
    times, approval_count = [], 0
    while not snapshot["finished"]:
        previous = snapshot["plan_id"]
        start = time.perf_counter()
        request("/api/approve", dict(plan_id=previous))
        approval_count += 1
        snapshot = wait(lambda x: x["plan_id"] != previous and not x["stale"])
        times.append(round((time.perf_counter() - start) * 1000, 1))
    return dict(report=snapshot["report"], approvals=approval_count, approval_to_new_plan_ms=times,
                ai=[r["trace"] for r in snapshot["ai_reviews"]])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:3000")
    parser.add_argument("--scenario", default="holdout.json", choices=("practice1.json", "practice2.json", "holdout.json"))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    secret = os.environ.get("ADMIN_PASSWORD") or getpass.getpass("Practice admin password: ")
    result = run(args.url, secret, args.scenario)
    formatted = json.dumps(result, indent=2) + "\n"
    if args.output:
        args.output.write_text(formatted, encoding="utf-8")
    print(formatted, end="")
