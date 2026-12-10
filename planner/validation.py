"""Enforce the simulator contract before an execution request."""
import math
from collections import defaultdict


class InvalidPlan(ValueError):
    pass


def validate(master, briefing, plan):
    def require(condition, explanation):
        if not condition:
            raise InvalidPlan(explanation)

    require(isinstance(plan, dict) and set(plan) == {"day", "runs", "overtime", "purchases"}, "Invalid plan envelope")
    require(type(plan["day"]) is int and plan["day"] == briefing["day"] and not briefing["finished"], "Planning day has changed")
    orders = {o["id"]: o for o in briefing["orders"]}
    stations = master["stations"]
    regular = defaultdict(int)
    overtime = plan["overtime"]
    require(isinstance(overtime, dict) and len(overtime) <= len(stations), "Invalid overtime")
    for s, minutes in overtime.items():
        require(s in stations and type(minutes) is int and 0 < minutes <= master["overtime"]["max_min_per_station_per_day"], "Invalid overtime limits")
    require(isinstance(plan["runs"], list) and len(plan["runs"]) <= len(orders) * len(stations), "Invalid run count")
    products = dict(briefing["last_product_on_station"])
    stations_seen = []
    runs_seen = set()
    for r in plan["runs"]:
        require(isinstance(r, dict) and set(r) == {"order", "station", "qty"}, "Invalid run fields")
        oid, s, qty = r["order"], r["station"], r["qty"]
        require(isinstance(oid, str) and oid in orders and isinstance(s, str) and s in stations, "Run references an unknown order or station")
        product = orders[oid]["product"]
        routing = master["products"][product]["routing_min_per_unit"]
        require((oid, s) not in runs_seen and s in routing and type(qty) is int and 0 < qty <= 1_000_000, "Invalid run route, duplicate or quantity")
        runs_seen.add((oid, s))
        stations_seen.append(s)
        regular[s] += qty * routing[s] + (stations[s]["setup_min"] if products[s] != product else 0)
        products[s] = product
    require(stations_seen == sorted(stations_seen), "Runs must be in station order")
    for s, minutes in regular.items():
        require(minutes <= stations[s]["capacity_min_per_day"] + overtime.get(s, 0) + 1e-6, "Runs exceed absolute station capacity")
    buys = plan["purchases"]
    materials = master["materials"]
    require(isinstance(buys, list) and len(buys) <= len(materials) * 2, "Invalid purchase count")
    purchased = set()
    for b in buys:
        require(isinstance(b, dict) and set(b) == {"material", "supplier", "qty", "expedite"}, "Invalid purchase fields")
        m, s, qty, exp = b["material"], b["supplier"], b["qty"], b["expedite"]
        require(isinstance(m, str) and m in materials and isinstance(s, str) and type(exp) is bool and type(qty) is int, "Invalid purchase values")
        opt = next((o for o in materials[m]["supplier_options"] if o["supplier"] == s), None)
        require(opt and (m, s, exp) not in purchased and opt["moq"] <= qty <= 10_000_000 and qty % opt["order_multiple"] == 0, "Invalid supplier, MOQ or purchase multiple")
        purchased.add((m, s, exp))


def preflight(master, briefing, plan, dry_run):
    """Trim simulated shortfalls and check again. Purchases never change at this gate."""
    validate(master, briefing, plan)
    changes = []
    for _ in range(4):
        result = dry_run(plan)
        if result.get("error") or result.get("warnings") or len(result.get("runs", [])) != len(plan["runs"]):
            raise InvalidPlan("Simulator dry-run rejected this plan")
        if len(result.get("purchases", [])) != len(plan["purchases"]):
            raise InvalidPlan("Simulator dry-run changed the purchase count")
        for requested, applied in zip(plan["purchases"], result["purchases"]):
            if any(requested[k] != applied[k] for k in requested):
                raise InvalidPlan("Simulator dry-run changed a purchase")
        if all(not r["limited_by"] for r in result["runs"]):
            return plan, result, changes
        adjusted = []
        for r, applied in zip(plan["runs"], result["runs"]):
            qty = applied["done"] + applied.get("scrapped", 0)
            if r["qty"] != qty:
                changes.append(f'{r["order"]} at {r["station"]}: {r["qty"]} → {qty} units ({applied["limited_by"]}).')
            if qty > 0:
                adjusted.append(dict(r, qty=qty))
        overtime = {}
        for s, req in plan["overtime"].items():
            cap = result["capacity_used"][s]
            used = min(req, math.ceil(cap["used"] - (cap["capacity"] - req)))
            if used > 0:
                overtime[s] = used
        plan = dict(plan, runs=adjusted, overtime=overtime)
        validate(master, briefing, plan)
    raise InvalidPlan("Dry-run could not produce an executable plan within four attempts")
