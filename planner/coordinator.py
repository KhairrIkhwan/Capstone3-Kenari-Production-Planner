import hashlib
import json
import logging
import os
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from .ai import suggest
from .data import FactoryError, load_profile
from .messages import parse, summary
from .optimizer import build_plan
from .validation import InvalidPlan, preflight, validate

LOG = logging.getLogger(__name__)


def order_changes(briefing, prior, first_snapshot=False):
    current = {o["id"]: o for o in briefing["orders"]}
    previous = {o["id"]: o for o in (prior or {}).get("orders", [])}
    events = []
    for oid, order in current.items():
        old = previous.get(oid)
        if not old and (prior or order["received_day"] == briefing["day"]):
            events.append(dict(kind="Rush order" if order["rush"] else "New order",
                               text=f'{oid} · {order["qty"]:,} × {order["product"]}, due Day {order["due"]}.'))
        elif old:
            fields = [f'{k} {old[k]} → {order[k]}' for k in ("qty", "due") if order[k] != old[k]]
            if fields:
                events.append(dict(kind="Order changed", text=f'{oid} · {", ".join(fields)}.'))
    for oid in sorted(previous.keys() - current.keys()):
        if first_snapshot or not prior or prior["day"] != briefing["day"]:
            continue
        events.append(dict(kind="Order removed", text=f"{oid} left the open queue."))
    return events


def plan_delta(previous, current):
    if not previous or not current:
        return None
    old, new = previous["view"], current["view"]
    if old["day"] != new["day"]:
        return None
    def run_volumes(view):
        volumes = Counter()
        for run in view.get("runs", []):
            volumes[run["station"]] += run["qty"]
        return volumes
    def buy_volumes(view):
        volumes = Counter()
        for m in view["materials"]:
            for b in m["buys"]:
                volumes[b["material"]] += b["qty"]
        return volumes
    old_r, new_r = run_volumes(old), run_volumes(new)
    old_b, new_b = buy_volumes(old), buy_volumes(new)
    previous_jobs = {x["id"]: x for x in old["orders"]}
    jobs = []
    for o in new["orders"]:
        prior = previous_jobs.get(o["id"])
        if prior and (o["risk"] != prior["risk"] or o["eta"] != prior["eta"]):
            jobs.append(dict(id=o["id"], before=prior["eta"], after=o["eta"], risk=o["risk"]))
    edits = []
    before = {(r["station"], r["order"]): r["qty"] for r in old.get("runs", [])}
    after = {(r["station"], r["order"]): r["qty"] for r in new.get("runs", [])}
    for key in sorted(before.keys() | after.keys()):
        if before.get(key, 0) != after.get(key, 0):
            edits.append(dict(station=key[0], order=key[1], before=before.get(key, 0), after=after.get(key, 0)))
    return dict(before=previous["id"], after=current["id"], jobs=jobs, runs=edits,
                stations=[dict(id=k, before=old_r[k], after=new_r[k]) for k in sorted(old_r.keys() | new_r.keys()) if old_r[k] != new_r[k]],
                materials=[dict(id=k, before=old_b[k], after=new_b[k]) for k in sorted(old_b.keys() | new_b.keys()) if old_b[k] != new_b[k]])


class Coordinator:
    def __init__(self, factory, store):
        self.factory = factory
        self.store = store
        self.profile = load_profile()
        self.wake = threading.Event()
        self.lock = threading.RLock()
        self.pending_ai = set()
        self.ai_lock = threading.Lock()
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="inbox-ai")
        self.snapshot = None
        self.master = None
        self.master_run_id = None
        self.error = None
        threading.Thread(target=self.loop, daemon=True, name="rolling-plan").start()

    def loop(self):
        while True:
            try:
                with self.lock:
                    self.refresh()
                self.error = None
            except (FactoryError, InvalidPlan) as exc:
                self.error = str(exc)
            except Exception:
                LOG.exception("Planning refresh failed")
                self.error = "The planning service is temporarily unavailable."
            self.wake.wait(1.0)
            self.wake.clear()

    def refresh(self):
        started = time.perf_counter()
        b = self.factory.request("/briefing")
        run_id = b["run_id"]
        saved = self.store.latest(run_id, 6)
        current = saved[0] if saved else None
        reviews = self.store.reviews(run_id)
        decisions = [r for r in reviews.values() if r["decision"]]
        generation = sum(r["decision"] == "accepted" for r in decisions)
        if self.master_run_id != run_id:
            self.master = self.factory.request("/master")
            self.master_run_id = run_id
        master = self.master
        if not current or current["revision"] != b["revision"] or current["generation"] != generation:
            facts = []
            for m in b["message_history"]:
                r = reviews.get(m["id"])
                if r and r["decision"] == "accepted":
                    facts.append(dict(r["candidate"], review=False, note="Confirmed by a planner."))
                else:
                    facts.append(parse(m, master, b["last_day"], [o["id"] for o in b["orders"]]))
            view = build_plan(master, b, facts, self.profile)
            view["events"] = order_changes(b, current["view"] if current else None, not current)
            view["facts"] = [dict(f, summary=summary(f)) for f in facts[-75:]][::-1]
            view["validation"] = []
            if view["plan"]:
                plan, dry, notes = preflight(master, b, view["plan"], lambda p: self.factory.submit(p, b["revision"], dry=True))
                view["plan"] = plan
                view["validation"] = notes
                if notes:
                    view["reasons"].append("The simulator check reduced runs affected by current stock, WIP or available machine minutes.")
                actual = {(r["station"], r["order"]): r for r in dry["runs"]}
                view["runs"] = [dict(r, qty=actual[key]["requested"], good=actual[key]["done"])
                                for r in view["runs"] if (key := (r["station"], r["order"])) in actual]
                products = dict(b["last_product_on_station"])
                for r in view["runs"]:
                    s = r["station"]
                    r["setup"] = master["stations"][s]["setup_min"] if products[s] != r["product"] else 0
                    r["minutes"] = round(r["qty"] * master["products"][r["product"]]["routing_min_per_unit"][s] + r["setup"], 2)
                    products[s] = r["product"]
                for station in view["stations"]:
                    sid = station["id"]
                    cap = dry["capacity_used"][sid]
                    station["minutes"] = cap["used"]
                    station["overtime"] = plan["overtime"].get(sid, 0)
                    station["capacity"] = cap["capacity"] - station["overtime"]
                    station["future"][0].update(capacity=station["capacity"], scheduled=station["minutes"])
                view["approvals"] = [a for a in view["approvals"] if not a.startswith("Approve ") or "minutes of overtime" not in a]
                if plan["overtime"]:
                    minutes = sum(plan["overtime"].values())
                    view["approvals"].append(f'Approve {minutes} minutes of overtime at RM {minutes * master["overtime"]["cost_per_min"]:,.2f}.')
            view["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 1)
            view["calendar"] = master["calendar"]
            self.store.save_plan(run_id, b["revision"], b["day"], generation, view)
            saved = self.store.latest(run_id, 6)
            current = saved[0]
        view = current["view"]
        prior = next((item for item in saved[1:] if item["day"] == current["day"]
                      and item["view"].get("plan") is not None), None)
        for fact in view["facts"]:
            mid = fact["message"]["id"]
            if (os.getenv("OPENAI_API_KEY") and fact["kind"] == "unresolved" and fact["message"]["day"] == b["day"]
                    and mid not in reviews):
                self.enqueue_ai(run_id, fact["message"], master, b["last_day"])
        finished = b["finished"]
        ai_reviews = [{k: r[k] for k in ("message_id", "candidate", "trace", "decision")} for r in reviews.values()]
        report = self.factory.request("/report")
        token_data = [current["id"], current["approval"], ai_reviews, report]
        token = hashlib.sha256(json.dumps(token_data, sort_keys=True).encode()).hexdigest()[:24]
        self.snapshot = dict(view=view, clock=b["clock"], run_id=run_id, revision=b["revision"], plan_id=current["id"],
                             approval=current["approval"], comparison=plan_delta(prior, current),
                             ai_reviews=ai_reviews, ai_enabled=bool(os.getenv("OPENAI_API_KEY")), published_at=current["created_at"].isoformat(),
                             report=report, finished=finished, token=token)

    def enqueue_ai(self, run_id, message, master, last_day):
        key = run_id, message["id"]
        with self.ai_lock:
            if key in self.pending_ai or len(self.pending_ai) >= 4:
                return
            self.pending_ai.add(key)

        def task():
            try:
                candidate, trace = suggest(message, master, last_day)
                self.store.save_review(run_id, message["id"], candidate, trace)
            except Exception:
                LOG.exception("Could not persist an AI suggestion")
            finally:
                with self.ai_lock:
                    self.pending_ai.discard(key)
                self.wake.set()
        self.pool.submit(task)

    def approve(self, plan_id, actor):
        with self.lock:
            b = self.factory.request("/briefing")
            current = next(iter(self.store.latest(b["run_id"], 1)), None)
            recorded = self.store.approval_plan(plan_id)
            if recorded and recorded["run_id"] == b["run_id"]:
                if recorded["approval"] == "accepted":
                    if (recorded["day"] == b["day"] and recorded["result"].get("runs_when")
                            and (recorded["revision"] != b["revision"] or (current and recorded["id"] != current["id"])
                                 or not b["clock"]["plan_submitted_today"])):
                        raise FactoryError("The queued plan is no longer current. Approve the updated version.", 409)
                    return recorded["result"]
                if recorded["approval"] == "sending":
                    return self.send_approval(recorded, actor)
            if not current or plan_id != current["id"] or current["revision"] != b["revision"] or not current["view"]["plan"]:
                raise FactoryError("The plan has changed. Review the latest version before approving.", 409)
            if current["approval"] == "rejected":
                raise FactoryError("This approval was rejected. Refresh and review the latest plan.", 409)
            plan = current["view"]["plan"]
            confirmed = sum(r["decision"] == "accepted" for r in self.store.reviews(b["run_id"]).values())
            if current["generation"] != confirmed:
                raise FactoryError("Review the new plan after the confirmed inbox change.", 409)
            validate(self.master, b, plan)
            preflight_plan, _, _ = preflight(self.master, b, plan, lambda p: self.factory.submit(p, b["revision"], dry=True))
            if preflight_plan != plan:
                raise FactoryError("The simulator requires a different plan. Review the latest version.", 409)
            self.store.begin_approval(plan_id, actor)
            return self.send_approval(current, actor)

    def send_approval(self, record, actor):
        plan_id = record["id"]
        try:
            result = self.factory.submit(record["view"]["plan"], record["revision"],
                                         idempotency=f'{record["run_id"]}-{plan_id}')
        except FactoryError as err:
            if err.status < 500:
                self.store.end_approval(plan_id, actor, "rejected", {"error": str(err)})
            raise
        self.store.end_approval(plan_id, actor, "accepted", result)
        self.wake.set()
        return result
