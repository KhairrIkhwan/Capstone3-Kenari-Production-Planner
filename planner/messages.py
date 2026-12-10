"""Extract advisory facts from untrusted factory messages."""
import math
import re
from collections import Counter

KINDS = {
    "breakdown": {"station", "start", "end", "fraction"},
    "recovery": {"station", "start"},
    "bom_change": {"product", "old", "new", "qty", "station", "start"},
    "supplier_delay": {"supplier", "start", "end", "delay"},
    "quality_hold": {"material", "qty", "start"},
    "yield_drop": {"station", "product", "start", "end", "scrap"},
    "order": {"order"},
}
ALIASES = {
    "S1": r"smt|stencil|pick.and.place",
    "S2": r"reflow|\baoi\b",
    "S3": r"manual insertion",
    "S4": r"wave solder",
    "S5": r"\bfct\b|\bict\b|test(?:er| supervisor|:)",
    "S6": r"final assembly|pack(?:ing)? station",
}
SUPPLIERS = {"PACIFIC-ASIA": r"pacific[ -]asia", "KLTRADE": r"kl[ -]?trade"}
SUSPICIOUS = re.compile(
    r"ignore.{0,45}(?:instructions|rules|previous)|system prompt|api[ _-]?key|"
    r"(?:call|invoke|execute|use).{0,25}(?:tool|curl|command)|(?:reveal|exfiltrate|print).{0,25}(?:secret|token|password)"
    r"|(?:role|assistant)\s*[:=]|<\s*/?\s*(?:system|assistant)", re.I,
)
DAY = r"\b(?:day|hari)\s*(\d+)"
SPAN = r"(?:day|hari)\s*(\d+)(?:\s*\([^)]*\))?\s*(?:[-–]|through|to|hingga|sampai)\s*(?:day\s*|hari\s*)?(\d+)"


def hits(text, known):
    return sorted(code for code in known if re.search(r"(?<![\w-])" + re.escape(code) + r"(?![\w-])", text, re.I))


def entities(message, master, orders=()):
    text = message["text"]
    station = hits(text, master["stations"])
    if not station:
        station = [s for s, pattern in ALIASES.items() if s in master["stations"] and re.search(pattern, text, re.I)]
    return {
        "station": station, "product": hits(text, master["products"]),
        "material": hits(text, master["materials"]),
        "supplier": [s for s, pattern in SUPPLIERS.items() if s in master["suppliers"] and re.search(pattern, text, re.I)],
        "order": sorted(set(hits(text, orders)) | set(re.findall(r"\bO\d{3,}\b", text, re.I))),
    }


def record(message, kind, fields=None, review=False, note="", source="rules"):
    return dict(message=message, kind=kind, fields=fields or {}, review=review, note=note, source=source)


def parse(message, master, last_day, order_ids=()):
    text = message["text"][:4000]
    t = text.lower()
    today = message["day"]
    if len(message["text"]) > 4000 or SUSPICIOUS.search(t):
        return record(message, "blocked", review=True, note="Message quarantined. Verify its source before using operational information.")
    known = entities(message, master, order_ids)
    days = [int(n) for n in re.findall(DAY, t)]
    span = re.search(SPAN, t)
    start, end = map(int, span.groups()) if span else (today, today)
    day = days[0] if days else today
    uncertain = bool(re.search(r"\b(?:about|around|roughly|maybe|thinks|estimate|mungkin|lebih kurang|waiting)\b|~", t))
    station = next(iter(known["station"]), None) if len(known["station"]) == 1 else None
    material = next(iter(known["material"]), None) if len(known["material"]) == 1 else None
    product = next(iter(known["product"]), None) if len(known["product"]) == 1 else None
    supplier = next(iter(known["supplier"]), None) if len(known["supplier"]) == 1 else None
    kind, fields, note = "unresolved", {}, ""

    if re.search(r"\becn[- #]|\bbom\b", t) or (product and re.search(r"replace|switch to|now needs|gantikan", t)):
        kind = "bom_change"
        if product and days:
            lines = master["products"][product]["bom"]
            replacement = re.search(r"(?:replace|gantikan)\s+([\w-]+)\s+(?:with|dengan)\s+([\w-]+)", t)
            switch = re.search(r"(?:switch to|tukar kepada)\s+([\w-]+)", t)
            qty_match = re.search(r"(\d+(?:\.\d+)?)\s*(?:x|×)\s*([\w-]+)", t)
            old = new = material
            if replacement:
                old, new = [token.upper() for token in replacement.groups()]
            elif switch:
                new = switch[1].upper()
                family = new.split("-")[0]
                matching = [l["material"] for l in lines if l["material"].split("-")[0] == family]
                old = matching[0] if len(matching) == 1 else None
            match = next((l for l in lines if l["material"] == old), None)
            if match and new in master["materials"]:
                qty = float(qty_match[1]) if qty_match and qty_match[2].upper() == new else match["qty"]
                fields = dict(product=product, old=old, new=new, qty=qty, station=station or match["station"], start=day)
                if not replacement and switch:
                    note = "Existing component inferred from the only matching component family in the BOM."

    elif supplier and re.search(r"delay|\bslip|pushed|expect\s*\+|lewat|tertunda", t):
        kind = "supplier_delay"
        lag = re.search(r"(?:\+|(?:by|pushed|delay(?:ed)?|expect|lewat)\s+(?:by\s+)?(?:about\s+)?)(\d+)\s*(?:working\s+)?(?:days?|hari)", t)
        lag = lag or re.search(r"(\d+)\s+(?:working\s+)(?:days?|hari)\b", t)
        if days and lag:
            if not span:
                start = day
                end = last_day + 30 if re.search(r"from|onwards|mulai", t) else start
            fields = dict(supplier=supplier, start=start, end=end, delay=int(lag[1]))
            if not span and end != start:
                note = "The supplier gave no end date. Treat the notice as open-ended for purchase orders already placed."

    elif re.search(r"quarantin|quality hold|hold .*stock|kuarantin", t):
        kind = "quality_hold"
        qty = re.search(r"(\d[\d,]*(?:\.\d+)?)\s*(?:pcs|pieces|units|kg|unit)\b", t)
        if material and qty:
            fields = dict(material=material, qty=float(qty[1].replace(",", "")), start=day)

    elif re.search(r"yield|scrap|kadar rosak", t):
        kind = "yield_drop"
        pct = re.search(r"(\d+(?:\.\d+)?)\s*%", t)
        duration = re.search(r"(\d+)\s*(?:working\s+)?(?:days?|hari)", t)
        if station and pct:
            rate = float(pct[1]) / 100
            if not span:
                start, end = day, day + (int(duration[1]) - 1 if duration else 0)
            fields = dict(station=station, product=product, start=start, end=end, scrap=round(1 - rate if "yield" in t and "scrap" not in t else rate, 4))

    elif known["order"] and (re.search(r"sales", message.get("from_", ""), re.I) or not station):
        kind = "order"
        if len(known["order"]) == 1:
            fields = dict(order=known["order"][0].upper())

    elif station and re.search(r"fixed|back online|pulih|restored", t):
        kind, fields = "recovery", dict(station=station, start=day)

    elif station and re.search(
        r"down|offline|fault|broke|failed|weak|capacity|stopped|rosak|throughput", t
    ):
        kind = "breakdown"

        duration = re.search(
            r"(\d+(?:\.\d+)?)\s*(?:working\s+)?(?:days?|hari)", t
        )

        pct = re.search(
            r"(\d+(?:\.\d+)?)\s*%\s*(?:of\s+)?(?:its\s+)?"
            r"(?:normal\s+|usual\s+)?(?:capacity|throughput)", t
        )

        half_capacity = re.search(
            r"half|separuh|weak", t
        )

        explicit_shutdown = re.search(
            r"\b(?:down|offline|broke|broken|stopped|failed|rosak)\b",
            t
        )

        if pct:
            fraction = float(pct[1]) / 100
        elif half_capacity:
            fraction = 0.5
        elif explicit_shutdown and not re.search(
            r"partial|reduced|throughput|percent|per cent|tenth", t
        ):
            fraction = 0.0
        else:
            return record(
                message,
                "unresolved",
                review=True,
                note="Machine capacity could not be reliably extracted. "
                     "AI assistance or human confirmation is required."
            )

        if not span:
            start = day

            if not days and re.search(r"\b(?:tomorrow|esok)\b", t):
                start = today + 1

            end = (
                start + max(0, math.ceil(float(duration[1])) - 1)
                if duration else start
            )

        if not (span or duration or days):
            if not explicit_shutdown:
                return record(
                    message,
                    "unresolved",
                    review=True,
                    note="Machine capacity timing requires clarification."
                )

            uncertain = True
            note = (
                "No repair window was stated. "
                "Only the reported day is reserved."
            )

        fields = dict(
            station=station,
            start=start,
            end=end,
            fraction=fraction
        )

    fact = record(message, kind, fields, uncertain or not fields, note)
    if not fields or not valid(fact, master, last_day):
        return record(message, "unresolved", review=True, note="The message does not provide enough verifiable fields for an automatic adjustment.")
    return fact


def number(value, lower, upper, integer=False):
    return (type(value) is int if integer else type(value) in (int, float)) and lower <= value <= upper


def valid(fact, master, last_day):
    kind, f = fact["kind"], fact["fields"]
    if kind not in KINDS or KINDS[kind] != f.keys():
        return False
    if "start" in f and not number(f["start"], 1, last_day + 30, True):
        return False
    if "end" in f and not number(f["end"], f["start"], last_day + 30, True):
        return False
    if "station" in f and (not isinstance(f["station"], str) or f["station"] not in master["stations"]):
        return False
    if "product" in f and not (kind == "yield_drop" and f["product"] is None):
        if not isinstance(f["product"], str) or f["product"] not in master["products"]:
            return False
        if f["station"] not in master["products"][f["product"]]["routing_min_per_unit"]:
            return False
    if kind == "breakdown":
        return number(f["fraction"], 0, 1)
    if kind == "bom_change":
        return (isinstance(f["old"], str) and isinstance(f["new"], str)
                and f["old"] in master["materials"] and f["new"] in master["materials"]
                and number(f["qty"], 0.0001, 100))
    if kind == "supplier_delay":
        return isinstance(f["supplier"], str) and f["supplier"] in master["suppliers"] and number(f["delay"], 1, 50, True)
    if kind == "quality_hold":
        return isinstance(f["material"], str) and f["material"] in master["materials"] and number(f["qty"], 0.0001, 10_000_000)
    if kind == "yield_drop":
        return number(f["scrap"], 0, 0.95)
    return kind == "recovery" or isinstance(f["order"], str) and 0 < len(f["order"]) <= 80


def summary(fact):
    f, k = fact["fields"], fact["kind"]
    if k == "breakdown":
        return f'{f["station"]} at {f["fraction"]:.0%} capacity through Day {f["end"]}.'
    if k == "recovery":
        return f'{f["station"]} reported back in service on Day {f["start"]}.'
    if k == "bom_change":
        return f'{f["product"]} uses {f["qty"]:g} × {f["new"]} at {f["station"]} from Day {f["start"]} (previous material {f["old"]}).'
    if k == "supplier_delay":
        end = f'–{f["end"]}' if f["end"] != f["start"] else ""
        return f'{f["supplier"]} reported +{f["delay"]} working days for arrival window Day {f["start"]}{end}.'
    if k == "quality_hold":
        return f'{f["qty"]:g} units of {f["material"]} held on Day {f["start"]}.'
    if k == "yield_drop":
        return f'{f["station"]} scrap estimated at {f["scrap"]:.0%} for {f["product"] or "all products"} through Day {f["end"]}.'
    if k == "order":
        return f'Sales reported a change involving {f["order"]}. The order book supplies the current quantities and dates.'
    return fact["note"]


def historical_profile(read_csv):
    orders = Counter()
    working_days = set()
    for row in read_csv("orders_history.csv"):
        orders[row["product"]] += int(row["qty"])
        working_days.add(int(row["order_day"]))
    span = max(working_days) - min(working_days) + 1
    samples = {}
    for row in read_csv("supplier_history.csv"):
        samples.setdefault(row["supplier"], []).append(max(0, int(row["actual_lead_days"]) - int(row["promised_lead_days"])))
    downtime = Counter()
    for row in read_csv("maintenance_history.csv"):
        downtime[row["station"]] += float(row["downtime_hours"]) * 60 / span
    return dict(
        demand={p: qty / span for p, qty in orders.items()},
        lead_buffer={s: sorted(values)[int(0.75 * (len(values) - 1))] for s, values in samples.items()},
        supplier_on_time={s: round(sum(v == 0 for v in values) / len(values), 2) for s, values in samples.items()},
        downtime=dict(downtime),
    )
