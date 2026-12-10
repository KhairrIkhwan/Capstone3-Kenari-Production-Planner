"""Rolling-horizon material requirements and finite-capacity dispatch."""
import math
from collections import defaultdict

from .messages import summary


class PlanningContext:
    def __init__(self, master, briefing, facts, profile):
        self.master = master
        self.day = briefing["day"]
        self.last_day = briefing["last_day"]
        self.orders = {o["id"]: o for o in briefing["orders"]}
        self.status = briefing["station_status"]
        self.profile = profile
        self.changes = defaultdict(list)
        for item in facts:
            if item["fields"] and item.get("active", True):
                self.changes[item["kind"]].append(item)
        self.boms = {}
        self.scraps = {}
        self.stations = sorted(master["stations"])
        self.routes = {p: sorted(v["routing_min_per_unit"]) for p, v in master["products"].items()}
        self.cycles = {p: v["routing_min_per_unit"] for p, v in master["products"].items()}
        self.pos = []
        for po in briefing["purchase_orders"]:
            eta = po["promised_arrival"]
            notices = []
            for item in self.changes["supplier_delay"]:
                f = item["fields"]
                if (po["supplier"] == f["supplier"] and po["ordered_day"] < item["message"]["day"]
                        and f["start"] <= eta <= f["end"]):
                    eta += f["delay"]
                    notices.append(item["message"]["id"])
            if eta < self.day:
                eta = self.day + 1
                notices.append("Past due")
            self.pos.append(dict(po, eta=eta, notices=notices))

    def bom(self, product, station, day):
        key = product, station, day
        if key not in self.boms:
            lines = [(l["material"], l["qty"], l["station"]) for l in self.master["products"][product]["bom"]]
            for item in sorted(self.changes["bom_change"], key=lambda event: event["fields"]["start"]):
                f = item["fields"]
                if f["product"] == product and day >= f["start"]:
                    lines = [line for line in lines if line[0] != f["old"]]
                    lines.append((f["new"], f["qty"], f["station"]))
            combined = defaultdict(float)
            for material, qty, at in lines:
                if at == station:
                    combined[material] += qty
            self.boms[key] = list(combined.items())
        return self.boms[key]

    def scrap(self, product, station, day):
        key = product, station, day
        if key not in self.scraps:
            rate = 0.01 if station == "S5" else 0.005
            for item in self.changes["yield_drop"]:
                f = item["fields"]
                if f["station"] == station and f["product"] in (None, product) and f["start"] <= day <= f["end"]:
                    rate = max(rate, f["scrap"])
            self.scraps[key] = rate
        return self.scraps[key]

    def capacity(self, station, day):
        fraction = 1
        for item in sorted(self.changes["breakdown"] + self.changes["recovery"], key=lambda f: (f["message"]["day"], f["message"]["id"])):
            f = item["fields"]
            if f["station"] != station:
                continue
            if item["kind"] == "recovery" and day >= f["start"]:
                fraction = 1
            if item["kind"] == "breakdown" and f["start"] <= day <= f["end"]:
                fraction = min(fraction, f["fraction"])
        if day == self.day:
            fraction = {"UP": 1, "DOWN": 0, "DEGRADED": fraction if 0 < fraction < 1 else 0.5}[self.status[station]]
        return int(self.master["stations"][station]["capacity_min_per_day"] * fraction)

    def receipts(self, stock, day, buys=()):
        for po in self.pos:
            if po["eta"] == day:
                stock[po["material"]] += po["qty"]
        for buy in buys:
            if buy["eta"] == day:
                stock[buy["material"]] += buy["qty"]
        for item in self.changes["quality_hold"]:
            f = item["fields"]
            if f["start"] == day:
                stock[f["material"]] = max(0, stock[f["material"]] - f["qty"])


def quantities(ctx, order, wip, day):
    route = ctx.routes[order["product"]]
    # Work backwards from finished units. Existing downstream WIP offsets upstream demand.
    need = order["qty"]
    result = {}
    for station in reversed(route):
        missing = max(0, need - wip[station])
        rate = ctx.scrap(order["product"], station, day)
        target = math.ceil(missing / (1 - rate))
        if target and round((target - 1) * (1 - rate)) >= missing:
            target -= 1
        result[station] = target
        need = wip[station] + target
    return result


def dispatch(ctx, day, wip, stock, last, allow_ot, policy="balanced"):
    used, overtime, runs, blocks = {}, {}, [], defaultdict(set)
    targets = {oid: quantities(ctx, order, wip[oid], day) for oid, order in ctx.orders.items()}
    route_room = {}
    for oid, o in ctx.orders.items():
        p = o["product"]
        route_room[oid] = max((targets[oid][s] * ctx.cycles[p][s] / max(1, ctx.master["stations"][s]["capacity_min_per_day"])
                               for s in ctx.routes[p]), default=0)
    for station in ctx.stations:
        limit = ctx.capacity(station, day)
        spent = 0
        setup_mins = ctx.master["stations"][station]["setup_min"]
        options = [oid for oid in targets if targets[oid].get(station)]
        ranked = []
        for oid in options:
            o = ctx.orders[oid]
            p = o["product"]
            route = ctx.routes[p]
            i = route.index(station)
            remaining = o["qty"] - wip[oid][route[-1]]
            slack = o["due"] - day - max(0, route_room[oid] - 1)
            base = min(4, max(-5, slack)) * (1.3 if policy == "due" else 0.85)
            value = math.log1p(o["penalty_per_day"] / max(30, remaining))
            if policy == "flow":
                value *= 1.8
            score = base - value * 1.45 - (1.6 if o["rush"] else 0)
            if station == route[-1]:
                score -= 0.8
            if stock is not None:
                for downstream in route[i + 1:]:
                    gap = max(0, wip[oid][station] - wip[oid][downstream])
                    if gap >= max(50, remaining * 0.65):
                        score += 2.0
                        break
            ranked.append((score, oid, slack))

        while ranked:
            idx = min(range(len(ranked)), key=lambda j: (ranked[j][0] - (1.15 if last[station] == ctx.orders[ranked[j][1]]["product"] else 0), ranked[j][1]))
            _, oid, slack = ranked.pop(idx)
            o = ctx.orders[oid]
            p = o["product"]
            route = ctx.routes[p]
            i = route.index(station)
            want = targets[oid][station]
            avail = (math.ceil(o["qty"] * 1.15) - wip[oid][station] if i == 0
                     else wip[oid][route[i - 1]] - wip[oid][station])
            if avail <= 0:
                blocks[oid].add(f"Waiting for {route[i - 1] if i else station} output")
                continue
            cycle = ctx.cycles[p][station]
            setup = 0 if last[station] == p else setup_mins
            bom = ctx.bom(p, station, day)
            material_limit = min((math.floor(max(0, stock[m]) / q + 1e-8) for m, q in bom), default=10**9) if stock is not None else 10**9
            ot_room = 0
            if allow_ot and limit > 0 and slack <= (2 if o["rush"] else 0.4):
                ot_room = ctx.master["overtime"]["max_min_per_station_per_day"]
            elif spent > limit:
                ot_room = math.ceil(spent - limit)
            cap_qty = math.floor(max(0, limit + ot_room - spent - setup) / cycle + 1e-8)
            qty = min(want, avail, material_limit, cap_qty)
            if qty < min(want, avail):
                if material_limit <= cap_qty:
                    for m, q in bom:
                        if stock[m] + 1e-8 < min(want, avail) * q:
                            blocks[oid].add(f"{m} shortage at {station}")
                else:
                    blocks[oid].add(f"{station} capacity")
            if qty <= 0:
                continue
            if stock is not None:
                for m, q in bom:
                    stock[m] -= q * qty
            good = round(qty * (1 - ctx.scrap(p, station, day)))
            wip[oid][station] += good
            spent += setup + qty * cycle
            last[station] = p
            runs.append(dict(order=oid, product=p, station=station, qty=qty, good=good, setup=setup, minutes=round(setup + qty * cycle, 2)))
        used[station] = round(spent, 2)
        if spent > limit + 1e-7:
            overtime[station] = math.ceil(spent - limit - 1e-7)
    return runs, overtime, used, blocks


def demand_schedule(ctx, briefing, stop):
    """Finite-capacity unconstrained-material run plus a short history-based reserve."""
    wip = {oid: dict(o["wip"]) for oid, o in ctx.orders.items()}
    last = dict(briefing["last_product_on_station"])
    demand = defaultdict(lambda: defaultdict(lambda: defaultdict(float)))
    for day in range(ctx.day, stop + 1):
        runs, _, _, _ = dispatch(ctx, day, wip, None, last, True)
        for run in runs:
            o = ctx.orders[run["order"]]
            # The production projection may pull available jobs forward. Set the buying
            # date near the order's last practical start to avoid premature airfreight.
            buying_day = max(day, min(stop, o["due"] - 2))
            for m, q in ctx.bom(run["product"], run["station"], buying_day):
                demand[m][buying_day][o["id"]] += q * run["qty"]
    # A small buffer for expected future orders. It is used for regular buying only.
    for p, daily in ctx.profile["demand"].items():
        if p not in ctx.routes:
            continue
        for day in range(ctx.day + 3, stop + 1):
            for station in ctx.routes[p]:
                for m, qty in ctx.bom(p, station, day):
                    demand[m][day]["Historical forecast"] += daily * 0.43 * qty
    return demand


def replenish(ctx, briefing, demand, stop):
    buys, views = [], []
    moq_and_multiples = lambda qty, opt: math.ceil(max(qty - 1e-8, opt["moq"]) / opt["order_multiple"]) * opt["order_multiple"]
    for m, item in ctx.master["materials"].items():
        receipts = defaultdict(float)
        open_pos = [po for po in ctx.pos if po["material"] == m]
        for po in open_pos:
            receipts[po["eta"]] += po["qty"]
        for change in ctx.changes["quality_hold"]:
            hold = change["fields"]
            if hold["material"] == m:
                receipts[hold["start"]] -= hold["qty"]
        pos = briefing["stock"].get(m, 0)
        rows, deficits = [], {}
        committed = {}
        for day in range(ctx.day, stop + 1):
            uses = demand[m][day]
            firm = sum(q for order, q in uses.items() if order != "Historical forecast")
            committed[day] = firm
            pos = max(0, pos + receipts[day]) - firm if pos >= 0 else pos + receipts[day] - firm
            deficits[day] = max(0, -pos)
            rows.append(dict(day=day, firm=round(firm, 1), forecast=round(uses.get("Historical forecast", 0), 1),
                             receipts=round(receipts[day], 1), balance=round(pos, 1),
                             jobs=sorted(oid for oid in uses if oid != "Historical forecast")))
        if item["supplier_options"]:
            regular = min(item["supplier_options"], key=lambda opt: (opt["lead_days"] + ctx.profile["lead_buffer"].get(opt["supplier"], 0),
                                                                      opt["moq"], opt["price_factor"]))
            expedited = min(item["supplier_options"], key=lambda opt: (opt["moq"] * opt["price_factor"], opt["price_factor"]))
            regular_eta = ctx.day + regular["lead_days"]
            expedite_eta = ctx.day + ctx.master["expedite"]["lead_days"]
            planned = 0
            # Short-lead regular orders have a narrow review window to avoid tying up excess stock.
            buffer = min(2, ctx.profile["lead_buffer"].get(regular["supplier"], 0))
            review_day = min(stop, regular_eta + buffer + (1 if regular["lead_days"] <= 3 else 3))
            if regular_eta > stop and stop == ctx.last_day:
                review_day = stop
            expedite_stop = min(stop, regular_eta - 1)
            early_gap = max((deficits[d] for d in range(expedite_eta, expedite_stop + 1)), default=0)
            if early_gap > 0 and expedite_eta <= stop:
                # Premium only for firm jobs. A near receipt can cover a one-day slip
                # more cheaply than an expensive minimum airfreight lot.
                cover_day = next((d for d in range(expedite_eta, stop + 1) if deficits[d] < early_gap * 0.2), stop + 1)
                impacted = {oid for d in range(ctx.day, min(expedite_stop, cover_day - 1) + 1) for oid in demand[m][d]
                            if oid in ctx.orders and ctx.orders[oid]["due"] <= min(expedite_stop + 2, cover_day)}
                qty = moq_and_multiples(early_gap, expedited)
                premium = qty * item["unit_cost"] * expedited["price_factor"] * (ctx.master["expedite"]["price_factor"] - 1)
                exposure = sum(ctx.orders[oid]["penalty_per_day"] * max(1, min(cover_day, regular_eta) - max(expedite_eta, ctx.orders[oid]["due"])) for oid in impacted)
                if impacted and premium <= exposure * (0.85 if regular_eta <= stop else 1.35):
                    buys.append(dict(material=m, supplier=expedited["supplier"], qty=qty, expedite=True, eta=expedite_eta,
                                     reason=f"Firm demand precedes the standard delivery window. Estimated premium RM {premium:,.2f}."))
                    planned += qty
            if regular_eta <= stop:
                # Historical reserve only during the lead-time protection tail, after
                # subtracting the buffer consumed by today's firm order book.
                forecast = sum(demand[m][d].get("Historical forecast", 0) for d in range(ctx.day + 3, review_day + 1))
                realized = sum(committed[d] for d in range(ctx.day, review_day + 1))
                reserve = min(forecast, max(0, forecast * 1.25 - realized * 0.25))
                shortage = max(deficits[d] for d in range(regular_eta, review_day + 1))
                end_balance = next(row["balance"] for row in rows if row["day"] == review_day)
                short = max(shortage, reserve - end_balance) - planned
                if short > 0.01:
                    qty = moq_and_multiples(short, regular)
                    buys.append(dict(material=m, supplier=regular["supplier"], qty=qty, expedite=False, eta=regular_eta,
                                     reason=f"Cover the projected gap and demand reserve through Day {review_day}. Supplier on-time history {ctx.profile['supplier_on_time'].get(regular['supplier'], 0):.0%}."))
        first_gap = next((r["day"] for r in rows if r["balance"] < -0.01), None)
        incoming = 0
        selected = [b for b in buys if b["material"] == m]
        for row in rows:
            incoming += sum(b["qty"] for b in selected if b["eta"] == row["day"])
            row["planned_balance"] = round(row["balance"] + incoming, 1)
        views.append(dict(material=m, name=item["name"], stock=round(briefing["stock"].get(m, 0), 2), pos=open_pos, first_gap=first_gap,
                          remaining_gap=next((r["day"] for r in rows if r["planned_balance"] < -0.01), None), days=rows, buys=selected))
    return buys, views


def project(ctx, briefing, buys, policy, allow_ot, horizon):
    stock = defaultdict(float, briefing["stock"])
    wip = {oid: dict(o["wip"]) for oid, o in ctx.orders.items()}
    last = dict(briefing["last_product_on_station"])
    completion, results = {}, []
    score = 0
    for day in range(ctx.day, horizon + 1):
        ctx.receipts(stock, day, buys)
        runs, overtime, used, blocked = dispatch(ctx, day, wip, stock, last, allow_ot, policy)
        results.append(dict(runs=runs, overtime=overtime, used=used, blocked=blocked))
        for oid, o in ctx.orders.items():
            left = o["qty"] - wip[oid][ctx.routes[o["product"]][-1]]
            if left <= 0:
                completion.setdefault(oid, day)
            elif day >= o["due"]:
                score += o["penalty_per_day"]
        score += sum(overtime.values()) * ctx.master["overtime"]["cost_per_min"]
    for oid, o in ctx.orders.items():
        route = ctx.routes[o["product"]]
        if oid not in completion:
            progress = sum(min(1, wip[oid][s] / o["qty"]) for s in route) / len(route)
            score += (1 - progress) * o["penalty_per_day"] * (1.1 if o["due"] <= horizon + 2 else 0.4)
    return score, completion, results


def build_plan(master, briefing, facts, profile):
    ctx = PlanningContext(master, briefing, facts, profile)
    stop = max(ctx.day, min(ctx.last_day, ctx.day + 17))
    if briefing["finished"]:
        return dict(plan=None, day=ctx.day, stations=[], orders=[], materials=[], approvals=[], reasons=[],
                    events=[], profile=profile, tomorrow=[], ready=False)
    buys, materials = replenish(ctx, briefing, demand_schedule(ctx, briefing, stop), stop)
    horizon = min(ctx.last_day, ctx.day + 4)
    choices = [(False, "balanced"), (True, "balanced"), (True, "flow"), (False, "due")]
    # Reuse the winning policy for the longer projection consumed by the dashboard.
    selected = min(
        ((project(ctx, briefing, buys, policy, allow_ot, horizon), i, allow_ot, policy)
         for i, (allow_ot, policy) in enumerate(choices)),
        key=lambda x: (x[0][0], x[1]),
    )
    _, _, use_ot, policy = selected
    _, completion, projections = project(ctx, briefing, buys, policy, use_ot, min(stop, ctx.day + 9))
    first = projections[0]
    plan = dict(day=ctx.day, runs=[{k: run[k] for k in ("order", "station", "qty")} for run in first["runs"]],
                overtime=first["overtime"], purchases=[{k: b[k] for k in ("material", "supplier", "qty", "expedite")} for b in buys])
    stations = []
    for station in ctx.stations:
        future = [dict(day=d, capacity=ctx.capacity(station, d),
                       scheduled=projections[d - ctx.day]["used"][station] if d - ctx.day < len(projections) else None)
                  for d in range(ctx.day, min(stop, ctx.day + 6) + 1)]
        full = ctx.master["stations"][station]["capacity_min_per_day"]
        stations.append(dict(id=station, name=ctx.master["stations"][station]["name"], status=ctx.status[station],
                             minutes=first["used"][station], capacity=future[0]["capacity"],
                             overtime=plan["overtime"].get(station, 0), future=future,
                             return_day=next((r["day"] for r in future if r["capacity"] == full), None),
                             historical_loss=round(profile["downtime"].get(station, 0))))
    orders = []
    for o in sorted(ctx.orders.values(), key=lambda o: (o["due"], -o["rush"], -o["penalty_per_day"], o["id"])):
        eta = completion.get(o["id"])
        route = ctx.routes[o["product"]]
        risk = (eta is None and o["due"] <= min(stop, ctx.day + 9)) or (eta is not None and eta > o["due"])
        reasons = set(first["blocked"].get(o["id"], ()))
        if risk and not reasons:
            for projected in projections[1:4]:
                reasons.update(projected["blocked"].get(o["id"], ()))
        if risk and not reasons:
            reasons.add("Remaining route workload exceeds the available planning slots")
        orders.append(dict(o, route=route, eta=eta, risk=risk, reasons=sorted(reasons), completion=o["wip"][route[-1]]))
    approvals = []
    for b in buys:
        if b["expedite"]:
            approvals.append(f'Expedite {b["qty"]:,} {b["material"]} from {b["supplier"]}. {b["reason"]}')
    if plan["overtime"]:
        total = sum(plan["overtime"].values())
        approvals.append(f'Approve {total} minutes of overtime at RM {total * master["overtime"]["cost_per_min"]:,.2f}.')
    for f in facts:
        if f["review"] and f["message"]["day"] == ctx.day:
            approvals.append(f'{f["message"]["id"]} · {summary(f)} {f["note"]}'.strip())
    reasons = [
        "Jobs are sequenced by due-date slack, daily penalty, available WIP and product changeovers.",
        "The material plan uses dated BOM demand, adjusted receipts and a reserve based on historical orders and supplier reliability.",
        f'{sum(o["risk"] for o in orders)} orders are projected late or exceed the forecast horizon before their due date.',
    ]
    return dict(plan=plan, day=ctx.day, stations=stations, orders=orders, materials=materials, approvals=approvals,
                reasons=reasons, events=[], profile=profile, runs=first["runs"], tomorrow=projections[1]["runs"] if len(projections) > 1 else [],
                ready=True)
