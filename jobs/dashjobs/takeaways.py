"""Takeaways (8 Dec 2026): short, rule-based facts at the top of the pages, generated here from the data the jobs publish.

One module holds every rule and every sentence template, so the wording is the same on every page. The page only renders.

Files: takeaways/<page>/<topic>.json, one per page and topic, written by the job that owns the topic (TOPIC_JOB):
markets -> momentum, performance, technicals; pe -> valuation; yields -> yield-curve. Each file holds one entry per block of the
page (the section id; "yields" for the yield-curve cards), each with its cards. A card carries the structured facts (names, values,
dates), the rendered lines as `parts` (text, names with a reference to the data, numbers with a reference to the published value)
and the plain `text` of each line, which is the parts joined.

Numbers are formatted exactly as the page formats the same figure (heatmap: fmtPct; RSI: toFixed(1); P/E: toFixed(1); yields:
toFixed(2)), with JavaScript's toFixed rounding (half away from zero on the exact binary value), so a number in a sentence is the
number in the table or chart. Yield slopes and moves are computed from the yields as the table shows them (2 decimals), so they add
up for a reader.

validate_doc() is the gate: a file is rejected if a name in it is not the name in that section's data, or a number differs from
the published figure (looked up directly in the published files, not through the rules). A rejected file is not published: the
previous one stays, marked stale ("validation_failed").

Rules: the owner's specification of 8 Dec 2026 (docs/decisions.md in the page repo, round 27). General: only fresh rows (stale rows and n/a values
are left out, and listed in `excluded`); ties broken by name; British English; factual, no advice or forecasts; a rule that finds
nothing says so in a neutral line."""
from __future__ import annotations

import math
from decimal import ROUND_HALF_UP, Decimal

from .validate import ValidationError

SCHEMA_VERSION = 1
TOPIC_JOB = {"momentum": "markets", "performance": "markets", "technicals": "markets", "valuation": "pe", "yield-curve": "yields"}
TOPICS = tuple(TOPIC_JOB)
CARD_LABELS = {"momentum": "Momentum", "performance": "Performance", "technicals": "Technicals", "valuation": "Valuation",
               "yield-curve": "Yield curve", "yield-moves": "Yield moves"}
LOOKBACK = "1W"
RSI_HIGH, RSI_LOW, RSI_MAX_LISTED = Decimal(70), Decimal(30), 5
PE_MONTHS = 120                                    # 10-year average: the last 120 monthly points, as the chart's average
SLOPE_SHORT = ("3M", "6M", "1Y")                   # 10Y minus the first of these both curves have
CLOSE_TO_INVERTING = Decimal("0.25")               # percentage points
MOVE_TENORS = ("3M", "1Y", "3Y", "5Y")
DEFAULT_EXCLUDE_FROM_MOVES = ("tr", "ru")           # Turkey, Russia: yields in the teens and thirties dwarf every other move
MINUS = "−"                                   # the page's minus sign (format.js fmtPct)
YIELDS_BLOCK = "yields"
_EPOCH = 719163                                    # date(1970, 1, 1).toordinal()


def owner(entry_or_topic) -> str | None:
    """The job that owns a manifest entry (by its topic)."""
    topic = entry_or_topic.get("topic") if isinstance(entry_or_topic, dict) else entry_or_topic
    return TOPIC_JOB.get(topic)


# ---- numbers, formatted as the page formats them ----------------------------------------------------------------------------
def js_round(x: float, digits: int) -> Decimal:
    """JavaScript's Number.prototype.toFixed rounding on the exact binary value: half away from zero."""
    q = Decimal(abs(x)).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)
    return -q if x < 0 else q


def fixed(x: float, digits: int) -> str:
    """toFixed(digits) of the absolute value (the sign is added by the caller)."""
    return str(abs(js_round(x, digits)))


def _sign(x) -> str:
    return "+" if x > 0 else MINUS if x < 0 else ""


def fmt_pct(v: float) -> str:
    """format.js fmtPct: sign of the raw value, two decimals, the page's minus sign."""
    return f"{_sign(v)}{fixed(v, 2)}%"


def fmt_rsi(v: float) -> str:
    return fixed(v, 1)


def fmt_pe(v: float) -> str:
    return fixed(v, 1)


def fmt_signed(v: float, digits: int, unit: str = "") -> str:
    r = js_round(v, digits)
    return f"{_sign(r)}{abs(r)}{unit}"


def fmt_bp(v: int) -> str:
    return f"{_sign(v)}{abs(int(v))} bp"


def _mean(vals):
    return math.fsum(vals) / len(vals)


def _key(label: str, tie: str = ""):
    return (label.casefold(), label, tie)


# ---- parts and lines ----------------------------------------------------------------------------------------------------------
def T(text: str) -> dict:
    return {"t": text}


def N(label: str, ref: dict) -> dict:
    return {"name": label, "ref": ref}


def V(text: str, value, src: dict, tone: str | None = None) -> dict:
    return {"num": text, "value": value, "src": src, "tone": tone}


def part_text(p: dict) -> str:
    return p["t"] if "t" in p else p["name"] if "name" in p else p["num"]


def line(key: str, parts: list[dict]) -> dict:
    return {"key": key, "parts": parts, "text": "".join(part_text(p) for p in parts)}


def joined(items: list[list[dict]], sep: str = ", ") -> list[dict]:
    out: list[dict] = []
    for i, it in enumerate(items):
        if i:
            out.append(T(sep))
        out += it
    return out


def _excluded_note(excluded: list[dict]) -> list[dict]:
    if not excluded:
        return []
    why = {"stale": "stale", "n/a": "no figure", "no_10y": "less than 10 years of data", "no_week": "not in the latest week"}
    items = [[N(e["label"], e["ref"]), T(f" ({why.get(e['reason'], e['reason'])})")] for e in excluded]
    return [line("excluded", [T("Left out: ")] + joined(items) + [T(".")])]


def card(cid: str, *, as_of: str | None, as_of_kind: str, lines: list[dict], notes: list[dict], facts: dict,
         last_success: str | None, stale: bool = False, stale_reason: str | None = None, as_of_from: str | None = None) -> dict:
    return {"id": cid, "label": CARD_LABELS[cid], "as_of": as_of, "as_of_from": as_of_from if as_of_from != as_of else None,
            "as_of_kind": as_of_kind, "last_success": last_success, "stale": bool(stale), "stale_reason": stale_reason if stale else None,
            "lines": lines, "notes": notes, "facts": facts}


# ---- rule 1: performance (1W, best and worst) -----------------------------------------------------------------------------------
def rule_performance(rows: list[dict], lookback: str = LOOKBACK) -> dict:
    """The 2 best and the 2 worst returns over `lookback`, fresh rows only, ties by name. With fewer than 4 candidates the two
    lists never share a row: the best take ceil(n/2) (at most 2), the worst the rest (at most 2)."""
    cand, excluded = [], []
    for r in rows:
        v = (r.get("returns", {}).get(lookback) or {}).get("value")
        if r.get("stale"):
            excluded.append({"id": r["id"], "label": r["label"], "reason": "stale"})
        elif not isinstance(v, (int, float)) or not math.isfinite(v):
            excluded.append({"id": r["id"], "label": r["label"], "reason": "n/a"})
        else:
            cand.append({"id": r["id"], "label": r["label"], "value": float(v)})
    n = len(cand)
    k_best = min(2, math.ceil(n / 2))
    shown = lambda c: js_round(c["value"], 2)  # noqa: E731   ranked as shown: two figures that look equal are ordered by name
    best = sorted(cand, key=lambda c: (-shown(c), *_key(c["label"], c["id"])))[:k_best]
    rest = [c for c in cand if c not in best]
    worst = sorted(rest, key=lambda c: (shown(c), *_key(c["label"], c["id"])))[:min(2, n - k_best)]
    return {"lookback": lookback, "best": best, "worst": worst, "n": n, "excluded": excluded}


# ---- rule 2: technicals (RSI above 70 / below 30) -------------------------------------------------------------------------------
def rule_technicals(rows: list[dict], series: list[dict]) -> dict:
    """Every fresh row whose latest 14-day RSI is above 70 (overbought) or below 30 (oversold), most extreme first, ties by name;
    at most 5 listed in each, the rest counted."""
    rsi_of = {s["id"]: (s["rsi"][-1] if s.get("rsi") else None) for s in series}
    over, under, excluded = [], [], []
    for r in rows:
        v = rsi_of.get(r["id"])
        if r.get("stale"):
            excluded.append({"id": r["id"], "label": r["label"], "reason": "stale"})
            continue
        if not isinstance(v, (int, float)) or not math.isfinite(v):
            excluded.append({"id": r["id"], "label": r["label"], "reason": "n/a"})
            continue
        c = {"id": r["id"], "label": r["label"], "rsi": float(v)}
        shown = js_round(v, 1)                       # the RSI as shown (1 decimal): "above 70" never lists a 70.0
        if shown > RSI_HIGH:
            over.append(c)
        elif shown < RSI_LOW:
            under.append(c)
    over.sort(key=lambda c: (-js_round(c["rsi"], 1), *_key(c["label"], c["id"])))
    under.sort(key=lambda c: (js_round(c["rsi"], 1), *_key(c["label"], c["id"])))
    return {"overbought": over[:RSI_MAX_LISTED], "more_overbought": max(0, len(over) - RSI_MAX_LISTED),
            "oversold": under[:RSI_MAX_LISTED], "more_oversold": max(0, len(under) - RSI_MAX_LISTED),
            "n": len(rows) - len(excluded), "excluded": excluded}


# ---- rule 3: momentum (Leading quadrant, furthest from the centre) -------------------------------------------------------------
def _quadrant(x: float, y: float) -> str:
    from .momentum import classify                       # the chart's own rule (inclusive, epsilon 1e-6)
    return classify(x, y)


def rule_momentum(doc: dict) -> dict:
    """The 3 funds in the Leading quadrant furthest from (100, 100), in the chart's own units, at the latest completed week (the
    chart's as_of); each flagged when its point one week earlier was in Improving. Fewer than 3 Leading: those there are. None:
    up to 2 Improving funds, by the same distance. Stale series are left out."""
    from datetime import date
    week = (date.fromisoformat(doc["as_of"]).toordinal() - _EPOCH) if doc.get("as_of") else None
    cand, excluded = [], []
    for s in doc.get("series", []):
        ref = {"k": "mom", "chart": doc["chart"], "id": s["id"]}
        if s.get("stale"):
            excluded.append({"id": s["id"], "label": s["label"], "reason": "stale"})
            continue
        if not s.get("d") or s["d"][-1] != week:
            excluded.append({"id": s["id"], "label": s["label"], "reason": "no_week"})
            continue
        x, y = s["x"][-1], s["y"][-1]
        prev = _quadrant(s["x"][-2], s["y"][-2]) if len(s["d"]) >= 2 and s["d"][-2] == week - 7 else None
        cand.append({"id": s["id"], "label": s["label"], "ref": ref, "quadrant": s["quadrant"], "x": x, "y": y,
                     "distance": round(math.hypot(x - 100.0, y - 100.0), 4), "prev_quadrant": prev})
    order = lambda c: (-c["distance"], *_key(c["label"], c["id"]))  # noqa: E731
    leading = sorted([c for c in cand if c["quadrant"] == "Leading"], key=order)[:3]
    improving = [] if leading else sorted([c for c in cand if c["quadrant"] == "Improving"], key=order)[:2]
    for c in leading:
        c["moved_up"] = c["prev_quadrant"] == "Improving"
    return {"week": doc.get("as_of"), "benchmark": (doc.get("benchmark") or {}).get("label"), "leading": leading, "improving": improving,
            "n": len(cand), "excluded": excluded}


# ---- rule 4: valuation (P/E against the 10-year average) ------------------------------------------------------------------------
def pe_numbers(doc: dict) -> dict | None:
    """Current P/E (the last monthly point), the 10-year average (the last 120 points, as the chart) and the percentage difference
    ((current / average - 1) x 100, rounded as shown: 1 decimal). None when the series is shorter than 10 years."""
    vals = [v for _, v in doc.get("series", [])]
    if len(vals) < PE_MONTHS:
        return None
    cur, avg = vals[-1], _mean(vals[-PE_MONTHS:])
    return {"pe": cur, "avg_10y": round(avg, 4), "pct": float(js_round((cur / avg - 1) * 100, 1)), "month": doc["last_point"]}


def rule_valuation(docs: list[dict]) -> dict:
    """The 2 indices furthest above and the 2 furthest below their 10-year average P/E, by the percentage difference (as shown),
    ties by name. Stale indices and indices with less than 10 years of monthly data are left out."""
    cand, excluded = [], []
    for d in docs:
        ref = {"k": "pe", "slug": d["slug"]}
        if d.get("stale"):
            excluded.append({"id": d["slug"], "label": d["name"], "reason": "stale"})
            continue
        nums = pe_numbers(d)
        if nums is None:
            excluded.append({"id": d["slug"], "label": d["name"], "reason": "no_10y"})
            continue
        cand.append({"id": d["slug"], "label": d["name"], "ref": ref, **nums})
    above = sorted([c for c in cand if c["pct"] > 0], key=lambda c: (-c["pct"], *_key(c["label"], c["id"])))[:2]
    below = sorted([c for c in cand if c["pct"] < 0], key=lambda c: (c["pct"], *_key(c["label"], c["id"])))[:2]
    month = max((c["month"] for c in cand), default=max((d["last_point"] for d in docs), default=None))
    return {"above": above, "below": below, "month": month, "n": len(cand), "excluded": excluded}


# ---- rule 5: yield curve (inversion, and moves over one month) -----------------------------------------------------------------
def _curve(doc: dict, cid: str) -> dict | None:
    return next((c for c in doc.get("curves", []) if c["id"] == cid), None)


def _y2(curve: dict | None, tenor: str) -> Decimal | None:
    """A yield as the table shows it (2 decimals), or None when the tenor is empty."""
    p = (curve or {}).get("points", {}).get(tenor)
    return js_round(p["value"], 2) if p and isinstance(p.get("value"), (int, float)) else None


def slope_of(doc: dict) -> dict | None:
    """10Y minus the shortest of 3M, 6M, 1Y that both the latest curve and the curve one month earlier have (with 10Y), from the
    yields as shown. None when no such pair exists."""
    latest, m1 = _curve(doc, "latest"), _curve(doc, "1m")
    if latest is None or m1 is None or _y2(latest, "10Y") is None or _y2(m1, "10Y") is None:
        return None
    for short in SLOPE_SHORT:
        if _y2(latest, short) is not None and _y2(m1, short) is not None:
            return {"short": short, "slope": float(_y2(latest, "10Y") - _y2(latest, short)), "slope_1m": float(_y2(m1, "10Y") - _y2(m1, short)),
                    "date": latest["date"], "date_1m": m1["date"]}
    return None


def rule_inversion(docs: list[dict]) -> dict:
    """slope = 10Y minus 3M (6M, then 1Y, where 3M is missing), now and one month earlier. Newly inverted: < 0 now, >= 0 a month
    earlier. No longer inverted: >= 0 now, < 0 a month earlier. Still inverted: < 0 both. Close to inverting: 0 <= slope < 0.25
    now and lower than a month earlier. Each list by slope, lowest first, ties by name."""
    out = {"newly_inverted": [], "uninverted": [], "still_inverted": [], "close": []}
    excluded, n = [], 0
    for d in docs:
        if d.get("stale"):
            excluded.append({"id": d["country"], "label": d["name"], "reason": "stale"})
            continue
        s = slope_of(d)
        if s is None:
            excluded.append({"id": d["country"], "label": d["name"], "reason": "n/a"})
            continue
        n += 1
        c = {"id": d["country"], "label": d["name"], "ref": {"k": "yield", "code": d["country"]}, **s}
        now, before = Decimal(str(s["slope"])), Decimal(str(s["slope_1m"]))
        if now < 0 and before >= 0:
            out["newly_inverted"].append(c)
        elif now >= 0 and before < 0:
            out["uninverted"].append(c)
        elif now < 0 and before < 0:
            out["still_inverted"].append(c)
        elif 0 <= now < CLOSE_TO_INVERTING and now < before:
            out["close"].append(c)
    for k in out:
        out[k].sort(key=lambda c: (c["slope"], *_key(c["label"], c["id"])))
    return {**out, "n": n, "excluded": excluded}


def _excluded_from_moves(doc: dict, names) -> bool:
    keys = {str(x).strip().casefold() for x in names}
    return doc["country"].casefold() in keys or doc["name"].casefold() in keys


def rule_moves(docs: list[dict], exclude=DEFAULT_EXCLUDE_FROM_MOVES) -> dict:
    """The 2 biggest rises and the 2 biggest falls in yield over one month (latest curve against the curve one month earlier), at
    3M, 1Y, 3Y and 5Y only, in basis points from the yields as shown, one entry per country in each list (its largest move that
    way; ties by tenor order), ties by country name. Countries in `exclude` (codes or names) are left out."""
    rises, falls, excluded, left_out, n = [], [], [], [], 0
    for d in docs:
        if _excluded_from_moves(d, exclude):
            left_out.append({"id": d["country"], "label": d["name"]})
            continue
        if d.get("stale"):
            excluded.append({"id": d["country"], "label": d["name"], "reason": "stale"})
            continue
        latest, m1 = _curve(d, "latest"), _curve(d, "1m")
        moves = []
        for i, t in enumerate(MOVE_TENORS):
            a, b = _y2(latest, t), _y2(m1, t)
            if a is not None and b is not None:
                moves.append((int((a - b) * 100), i, t))
        if not moves:
            excluded.append({"id": d["country"], "label": d["name"], "reason": "n/a"})
            continue
        n += 1
        base = {"id": d["country"], "label": d["name"], "ref": {"k": "yield", "code": d["country"]}, "date": latest["date"], "date_1m": m1["date"]}
        up = max((m for m in moves if m[0] > 0), key=lambda m: (m[0], -m[1]), default=None)
        down = min((m for m in moves if m[0] < 0), key=lambda m: (m[0], m[1]), default=None)
        if up:
            rises.append({**base, "tenor": up[2], "bp": up[0]})
        if down:
            falls.append({**base, "tenor": down[2], "bp": down[0]})
    rises.sort(key=lambda c: (-c["bp"], *_key(c["label"], c["id"])))
    falls.sort(key=lambda c: (c["bp"], *_key(c["label"], c["id"])))
    return {"rises": rises[:2], "falls": falls[:2], "tenors": list(MOVE_TENORS), "left_out": left_out, "n": n, "excluded": excluded}


# ---- templates ----------------------------------------------------------------------------------------------------------------
def _noun(kind: str, plural: bool = False) -> str:
    if kind == "fx":
        return "exchange rates" if plural else "exchange rate"
    return "funds" if plural else "fund"


def _row_ref(sid: str, rid: str) -> dict:
    return {"k": "row", "section": sid, "id": rid}


def performance_card(section: dict) -> dict:
    sid, kind = section["section"], section.get("kind", "funds")
    f = rule_performance(section["rows"])
    lines = []
    item = lambda c: [N(c["label"], _row_ref(sid, c["id"])), T(" "),  # noqa: E731
                      V(fmt_pct(c["value"]), c["value"], {"k": "ret", "section": sid, "id": c["id"], "lookback": LOOKBACK},
                        "good" if c["value"] > 0 else "bad" if c["value"] < 0 else None)]
    best_word, worst_word = ("Highest", "Lowest") if kind == "fx" else ("Best", "Worst")
    if not f["best"]:
        lines.append(line("none", [T(f"No {_noun(kind)} has a fresh 1W figure.")]))
    else:
        lines.append(line("best", [T(f"{best_word} 1W: ")] + joined([item(c) for c in f["best"]]) + [T(".")]))
        if f["worst"]:
            lines.append(line("worst", [T(f"{worst_word} 1W: ")] + joined([item(c) for c in f["worst"]]) + [T(".")]))
    notes = ([line("fx", [T("A positive change means the euro strengthened.")])] if kind == "fx" else []) + \
        _excluded_note([{**e, "ref": _row_ref(sid, e["id"])} for e in f["excluded"]])
    facts = {"lookback": f["lookback"], "best": [_fact(c, _row_ref(sid, c["id"])) for c in f["best"]],
             "worst": [_fact(c, _row_ref(sid, c["id"])) for c in f["worst"]], "n": f["n"],
             "excluded": [{**e, "ref": _row_ref(sid, e["id"])} for e in f["excluded"]]}
    return card("performance", as_of=section["as_of"], as_of_kind="date", lines=lines, notes=notes, facts=facts,
                last_success=section.get("generated_at"), stale=f["n"] == 0 and bool(section["rows"]), stale_reason="no_fresh_rows")


def _fact(c: dict, ref: dict) -> dict:
    return {k: v for k, v in c.items() if k != "ref"} | {"ref": ref}


def technicals_card(section: dict, indicators: dict) -> dict:
    sid, kind = section["section"], section.get("kind", "funds")
    f = rule_technicals(section["rows"], indicators.get("series", []))
    item = lambda c: [N(c["label"], _row_ref(sid, c["id"])), T(" "), V(fmt_rsi(c["rsi"]), c["rsi"], {"k": "rsi", "section": sid, "id": c["id"]})]  # noqa: E731

    def lst(key, head, cs, more):
        if not cs:
            return line(key, [T(f"{head}: none.")])
        more_part = [T(", "), V(f"+{more}", more, {"k": "more", "section": sid, "side": key}), T(" more")] if more else []
        return line(key, [T(f"{head}: ")] + joined([item(c) for c in cs]) + more_part + [T(".")])
    if not f["overbought"] and not f["oversold"]:
        lines = [line("none", [T(f"No {_noun(kind)} has an RSI above 70 or below 30.")])]
    else:
        lines = [lst("overbought", "Overbought (RSI above 70)", f["overbought"], f["more_overbought"]),
                 lst("oversold", "Oversold (RSI below 30)", f["oversold"], f["more_oversold"])]
    exc = [{**e, "ref": _row_ref(sid, e["id"])} for e in f["excluded"]]
    facts = {"rsi_period": 14, "overbought": [_fact(c, _row_ref(sid, c["id"])) for c in f["overbought"]], "more_overbought": f["more_overbought"],
             "oversold": [_fact(c, _row_ref(sid, c["id"])) for c in f["oversold"]], "more_oversold": f["more_oversold"], "n": f["n"], "excluded": exc}
    return card("technicals", as_of=indicators.get("as_of") or section["as_of"], as_of_kind="date", lines=lines,
                notes=[line("rsi", [T("Latest 14-day RSI.")])] + _excluded_note(exc), facts=facts,
                last_success=indicators.get("generated_at"), stale=f["n"] == 0 and bool(section["rows"]), stale_reason="no_fresh_rows")


def momentum_card(doc: dict) -> dict:
    f = rule_momentum(doc)
    name = lambda c: [N(c["label"], c["ref"])] + ([T(" (moved up from Improving)")] if c.get("moved_up") else [])  # noqa: E731
    if f["leading"]:
        lines = [line("leading", [T("Leading, furthest from the centre: ")] + joined([name(c) for c in f["leading"]]) + [T(".")])]
    else:
        lines = [line("no_leading", [T("No fund is in the Leading quadrant.")])]
        lines.append(line("improving", [T("Improving, furthest from the centre: ")] + joined([name(c) for c in f["improving"]]) + [T(".")])
                     if f["improving"] else line("no_improving", [T("No fund is in the Improving quadrant either.")]))
    exc = [{**e, "ref": {"k": "mom", "chart": doc["chart"], "id": e["id"]}} for e in f["excluded"]]
    notes = [line("benchmark", [T(f"Against {f['benchmark']}; distance from the centre (100, 100) of the chart.")])] if f["benchmark"] else []
    facts = {"week": f["week"], "benchmark": f["benchmark"], "leading": [_fact(c, c["ref"]) for c in f["leading"]],
             "improving": [_fact(c, c["ref"]) for c in f["improving"]], "n": f["n"], "excluded": exc}
    return card("momentum", as_of=doc.get("as_of"), as_of_kind="week", lines=lines, notes=notes + _excluded_note(exc), facts=facts,
                last_success=doc.get("last_success"), stale=bool(doc.get("stale")), stale_reason=doc.get("stale_reason"))


def valuation_card(docs: list[dict], now_iso: str | None = None) -> dict:
    f = rule_valuation(docs)
    # an index whose latest month is older than the card's (e.g. its current month held back as implausible) says which month
    item = lambda c: [N(c["label"], c["ref"]), T(" "), V(fmt_pe(c["pe"]), c["pe"], {"k": "pe", "slug": c["id"]}), T(" ("),  # noqa: E731
                      V(fmt_signed(c["pct"], 1, "%"), c["pct"], {"k": "pct", "slug": c["id"]}),
                      T(")" if c["month"] == f["month"] else f", {_month_short(c['month'])})")]
    lines = [line("above", [T("Furthest above the 10-year average: ")] + joined([item(c) for c in f["above"]]) + [T(".")]) if f["above"]
             else line("none_above", [T("No index is above its 10-year average.")]),
             line("below", [T("Furthest below the 10-year average: ")] + joined([item(c) for c in f["below"]]) + [T(".")]) if f["below"]
             else line("none_below", [T("No index is below its 10-year average.")])]
    month = f["month"]
    exc = [{**e, "ref": {"k": "pe", "slug": e["id"]}} for e in f["excluded"]]
    current = bool(month) and (now_iso is None or now_iso[:7] == month)       # the month the job runs in: still moving
    notes = [line("basis", [T("Current P/E against the 10-year average P/E." + (
        f" {_month_name(month)} is the current month, so its value is provisional, as on the chart." if current else ""))])]
    facts = {"month": month, "provisional": current, "above": [_fact(c, c["ref"]) for c in f["above"]],
             "below": [_fact(c, c["ref"]) for c in f["below"]], "n": f["n"], "excluded": exc}
    return card("valuation", as_of=month, as_of_kind="month", lines=lines, notes=notes + _excluded_note(exc), facts=facts,
                last_success=max((d.get("last_success") or "" for d in docs), default=None) or None,
                stale=bool(docs) and all(d.get("stale") for d in docs), stale_reason="all_stale")


_MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
_MONTH_FULL = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


def _month_short(ym: str) -> str:
    return f"{_MON[int(ym[5:7]) - 1]} {ym[:4]}"


def _month_name(ym: str) -> str:
    y, m = ym.split("-")
    return f"{_MONTH_FULL[int(m) - 1]} {y}"


def _and_parts(items: list[list[dict]]) -> list[dict]:
    """"A", "A and B", "A, B and C" (British: no comma before "and")."""
    if len(items) <= 1:
        return [p for it in items for p in it]
    return joined(items[:-1]) + [T(" and ")] + items[-1]


def yield_cards(docs: list[dict], exclude=DEFAULT_EXCLUDE_FROM_MOVES) -> list[dict]:
    inv, mv = rule_inversion(docs), rule_moves(docs, exclude)
    fresh = [d for d in docs if not d.get("stale")]
    dates = sorted({d["as_of"] for d in fresh if d.get("as_of")} or {d["as_of"] for d in docs if d.get("as_of")})
    as_of, as_of_from = (dates[-1], dates[0]) if dates else (None, None)
    last = max((d.get("last_success") or "" for d in docs), default="") or None
    all_stale = bool(docs) and all(d.get("stale") for d in docs)

    def slope_item(c, with_before=False):
        parts = [N(c["label"], c["ref"]), T(" "), V(fmt_signed(c["slope"], 2), c["slope"], {"k": "slope", "code": c["id"], "short": c["short"]})]
        if with_before:
            parts += [T(" (from "), V(fmt_signed(c["slope_1m"], 2), c["slope_1m"], {"k": "slope_1m", "code": c["id"], "short": c["short"]}), T(")")]
        return parts
    lines = []
    for key, head, before in (("newly_inverted", "Newly inverted", True), ("uninverted", "No longer inverted", True),
                              ("still_inverted", "Still inverted", False), ("close", "Close to inverting", True)):
        if inv[key]:
            lines.append(line(key, [T(f"{head}: ")] + joined([slope_item(c, before) for c in inv[key]]) + [T(".")]))
    if not lines:
        lines.append(line("none", [T("No curve is inverted or close to inverting.")]))
    shown = [c for k in ("newly_inverted", "uninverted", "still_inverted", "close") for c in inv[k]]
    other = {}
    for c in shown:
        if c["short"] != "3M":
            other.setdefault(c["short"], []).append(c)
    fb: list[dict] = []
    for i, (short, cs) in enumerate(sorted(other.items(), key=lambda kv: SLOPE_SHORT.index(kv[0]))):
        fb += ([T("; ")] if i else []) + [T(f"{short} for ")] + _and_parts([[N(c["label"], c["ref"])] for c in sorted(cs, key=lambda c: _key(c["label"], c["id"]))])
    inv_notes = [line("basis", [T("Slope: 10Y minus 3M yield, in percentage points, against one month earlier")]
                      + ([T(" (")] + fb + [T(", where 3M is missing on one of the two dates).")] if fb else [T(".")]))]
    inv_exc = [{**e, "ref": {"k": "yield", "code": e["id"]}} for e in inv["excluded"]]
    inv_facts = {k: [_fact(c, c["ref"]) for c in inv[k]] for k in ("newly_inverted", "uninverted", "still_inverted", "close")} | {
        "slope": "10Y minus 3M (6M, then 1Y, where 3M is missing)", "threshold_close": float(CLOSE_TO_INVERTING), "n": inv["n"], "excluded": inv_exc}

    def move_item(c):
        return [N(c["label"], c["ref"]), T(f" {c['tenor']} "), V(fmt_bp(c["bp"]), c["bp"], {"k": "bp", "code": c["id"], "tenor": c["tenor"]})]
    tenors = "3M, 1Y, 3Y or 5Y"
    mlines = [line("rises", [T("Biggest rises: ")] + joined([move_item(c) for c in mv["rises"]]) + [T(".")]) if mv["rises"]
              else line("no_rises", [T(f"No yield at {tenors} rose over the month.")]),
              line("falls", [T("Biggest falls: ")] + joined([move_item(c) for c in mv["falls"]]) + [T(".")]) if mv["falls"]
              else line("no_falls", [T(f"No yield at {tenors} fell over the month.")])]
    left = mv["left_out"]
    mnotes = [line("basis", [T("Latest curve against the curve one month earlier, at 3M, 1Y, 3Y and 5Y; one tenor per country.")]
                   + ([T(" ")] + _and_parts([[N(c["label"], {"k": "yield", "code": c["id"]})] for c in left])
                      + [T(f" {'is' if len(left) == 1 else 'are'} left out of the moves.")] if left else []))]
    mv_exc = [{**e, "ref": {"k": "yield", "code": e["id"]}} for e in mv["excluded"]]
    mv_facts = {"rises": [_fact(c, c["ref"]) for c in mv["rises"]], "falls": [_fact(c, c["ref"]) for c in mv["falls"]], "tenors": mv["tenors"],
                "left_out": [{**c, "ref": {"k": "yield", "code": c["id"]}} for c in mv["left_out"]], "n": mv["n"], "excluded": mv_exc}
    common = dict(as_of=as_of, as_of_from=as_of_from, as_of_kind="date", last_success=last, stale=all_stale, stale_reason="all_stale")
    return [card("yield-curve", lines=lines, notes=inv_notes + _excluded_note(inv_exc), facts=inv_facts, **common),
            card("yield-moves", lines=mlines, notes=mnotes + _excluded_note(mv_exc), facts=mv_facts, **common)]


# ---- documents per page and topic ----------------------------------------------------------------------------------------------
def doc(page: str, topic: str, blocks: list[dict], now_iso: str) -> dict:
    cards = [c for b in blocks for c in b["cards"]]
    return {"schema_version": SCHEMA_VERSION, "page": page, "topic": topic, "job": TOPIC_JOB[topic], "generated_at": now_iso,
            "as_of": max((c["as_of"] for c in cards if c["as_of"]), default=None),
            "stale": any(c["stale"] for c in cards), "stale_reason": None, "blocks": blocks}


def rel_path(page: str, topic: str) -> str:
    return f"takeaways/{page}/{topic}.json"


def _cfg(universe: dict) -> dict | None:
    return (universe or {}).get("takeaways")


def _page_sections(universe: dict, page: str) -> list[dict]:
    return [s for s in universe["sections"] if s.get("page") == page]


def markets_docs(universe: dict, read, now_iso: str) -> dict[str, dict]:
    """Momentum, performance and technicals for every page of the takeaways config, from the files as they will be published
    (`read(rel)` returns a document or None)."""
    tcfg = _cfg(universe)
    if not tcfg:
        return {}
    charts = {c["section"]: c for c in (universe.get("momentum") or {}).get("charts", [])}
    out = {}
    for page in tcfg["pages"]:
        secs = _page_sections(universe, page)
        blocks = {"momentum": [], "performance": [], "technicals": []}
        for s in secs:
            sec = read(f"sections/{s['id']}.json")
            if sec is None:
                continue
            if s["id"] in charts:
                m = read(f"momentum/{charts[s['id']]['id']}.json")
                if m is not None:
                    blocks["momentum"].append({"section": s["id"], "cards": [momentum_card(m)]})
            blocks["performance"].append({"section": s["id"], "cards": [performance_card(sec)]})
            if s.get("indicators"):
                ind = read(f"indicators/{s['id']}.json")
                if ind is not None:
                    blocks["technicals"].append({"section": s["id"], "cards": [technicals_card(sec, ind)]})
        for topic, bl in blocks.items():
            if bl:
                out[rel_path(page, topic)] = doc(page, topic, bl, now_iso)
    return out


def valuation_docs(universe: dict, read, pe_manifest: dict, now_iso: str) -> dict[str, dict]:
    """Valuation for every block named in the config's `valuation` map: the P/E indices the page's selector lists for that block
    (the manifest's pages and groups, as data.js peOptions), in manifest order."""
    tcfg = _cfg(universe)
    if not tcfg or not tcfg.get("valuation"):
        return {}
    order = [s["id"] for s in universe["sections"]]
    by_page: dict[str, list] = {}
    for sid, spec in sorted(tcfg["valuation"].items(), key=lambda kv: order.index(kv[0]) if kv[0] in order else 999):
        page, groups = spec["page"], spec.get("groups")
        docs = []
        for slug, m in (pe_manifest or {}).items():
            if page in (m.get("pages") or []) and (not groups or (m.get("group") or "") in groups):
                d = read(m["path"])
                if d is not None:
                    docs.append(d)
        if docs:
            by_page.setdefault(page, []).append({"section": sid, "cards": [valuation_card(docs, now_iso)]})
    return {rel_path(p, "valuation"): doc(p, "valuation", bl, now_iso) for p, bl in by_page.items()}


def yield_docs(universe: dict, yields_cfg: dict, read, y_manifest: dict, now_iso: str) -> dict[str, dict]:
    tcfg = _cfg(universe)
    if not tcfg or not tcfg.get("yield_curve_page"):
        return {}
    codes = [c for c in (yields_cfg or {}).get("countries", list((y_manifest or {}).keys())) if c in (y_manifest or {})]
    docs = [d for d in (read(y_manifest[c]["path"]) for c in codes) if d is not None]
    if not docs:
        return {}
    excl = (yields_cfg or {}).get("takeaways_exclude_from_moves", list(DEFAULT_EXCLUDE_FROM_MOVES))
    page = tcfg["yield_curve_page"]
    return {rel_path(page, "yield-curve"): doc(page, "yield-curve", [{"section": YIELDS_BLOCK, "cards": yield_cards(docs, excl)}], now_iso)}


# ---- validation: every name and number against the published data -------------------------------------------------------------
def _find(seq, key, val):
    return next((x for x in seq or [] if x.get(key) == val), None)


def _label_of(ref: dict, read) -> str | None:
    k = ref.get("k")
    if k == "row":
        r = _find((read(f"sections/{ref['section']}.json") or {}).get("rows"), "id", ref["id"])
        return r["label"] if r else None
    if k == "mom":
        s = _find((read(f"momentum/{ref['chart']}.json") or {}).get("series"), "id", ref["id"])
        return s["label"] if s else None
    if k == "pe":
        d = read(f"pe/{ref['slug']}.json")
        return d["name"] if d else None
    if k == "yield":
        d = read(f"yields/{ref['code']}.json")
        return d["name"] if d else None
    return None


def published_value(src: dict, read):
    """The published figure a number in a takeaway stands for, read straight from the published file."""
    k = src["k"]
    if k == "ret":
        r = _find((read(f"sections/{src['section']}.json") or {}).get("rows"), "id", src["id"])
        return ((r or {}).get("returns", {}).get(src["lookback"]) or {}).get("value")
    if k == "rsi":
        s = _find((read(f"indicators/{src['section']}.json") or {}).get("series"), "id", src["id"])
        return s["rsi"][-1] if s and s.get("rsi") else None
    if k in ("x", "y"):
        s = _find((read(f"momentum/{src['chart']}.json") or {}).get("series"), "id", src["id"])
        return s[k][-1] if s else None
    if k in ("pe", "pct", "avg_10y"):
        d = read(f"pe/{src['slug']}.json")
        vals = [v for _, v in (d or {}).get("series", [])]
        if not vals:
            return None
        if k == "pe":
            return vals[-1]
        if len(vals) < PE_MONTHS:
            return None
        avg = math.fsum(vals[-PE_MONTHS:]) / PE_MONTHS
        return round(avg, 4) if k == "avg_10y" else float(js_round((vals[-1] / avg - 1) * 100, 1))
    if k == "more":                                   # "+N more": fresh rows beyond the threshold, as shown, past the five listed
        sec = read(f"sections/{src['section']}.json") or {}
        rsi = {x["id"]: (x["rsi"][-1] if x.get("rsi") else None) for x in (read(f"indicators/{src['section']}.json") or {}).get("series", [])}
        vals = [js_round(rsi[r["id"]], 1) for r in sec.get("rows", []) if not r.get("stale") and isinstance(rsi.get(r["id"]), (int, float))]
        n = sum(1 for v in vals if (v > RSI_HIGH if src["side"] == "overbought" else v < RSI_LOW))
        return max(0, n - RSI_MAX_LISTED)
    if k in ("slope", "slope_1m", "bp"):
        d = read(f"yields/{src['code']}.json")
        if not d:
            return None
        cur = {c["id"]: c for c in d["curves"]}
        if k == "bp":
            a, b = _y2(cur.get("latest"), src["tenor"]), _y2(cur.get("1m"), src["tenor"])
            return None if a is None or b is None else int((a - b) * 100)
        c = cur.get("latest" if k == "slope" else "1m")
        a, b = _y2(c, "10Y"), _y2(c, src["short"])
        return None if a is None or b is None else float(a - b)
    raise ValidationError(f"unknown number source {k!r}")


FORMAT = {"more": lambda v: f"+{v}", "ret": fmt_pct, "rsi": fmt_rsi, "pe": fmt_pe, "pct": lambda v: fmt_signed(v, 1, "%"),
          "slope": lambda v: fmt_signed(v, 2), "slope_1m": lambda v: fmt_signed(v, 2), "bp": fmt_bp}
# facts: list key -> {field: number source kind}; the source's other keys come from the item's ref (and tenor/short)
FACT_FIELDS = {"best": {"value": "ret"}, "worst": {"value": "ret"}, "overbought": {"rsi": "rsi"}, "oversold": {"rsi": "rsi"},
               "leading": {"x": "x", "y": "y"}, "improving": {"x": "x", "y": "y"},
               "above": {"pe": "pe", "pct": "pct", "avg_10y": "avg_10y"}, "below": {"pe": "pe", "pct": "pct", "avg_10y": "avg_10y"},
               "newly_inverted": {"slope": "slope", "slope_1m": "slope_1m"}, "uninverted": {"slope": "slope", "slope_1m": "slope_1m"},
               "still_inverted": {"slope": "slope", "slope_1m": "slope_1m"}, "close": {"slope": "slope", "slope_1m": "slope_1m"},
               "rises": {"bp": "bp"}, "falls": {"bp": "bp"}}


def _same(a, b) -> bool:
    return isinstance(a, (int, float)) and isinstance(b, (int, float)) and abs(a - b) <= 1e-9


def _src_for(ref: dict, kind: str, item: dict, facts: dict) -> dict:
    src = {"k": kind, **{k: v for k, v in ref.items() if k != "k"}}
    if kind in ("pe", "pct", "avg_10y"):
        src["slug"] = ref["slug"]
    if kind == "ret":
        src["lookback"] = facts.get("lookback", LOOKBACK)
    if kind in ("slope", "slope_1m"):
        src["short"] = item["short"]
    if kind == "bp":
        src["tenor"] = item["tenor"]
    return src


def valuation_slugs(universe: dict, pe_manifest: dict) -> dict[str, set]:
    """Block section -> the P/E slugs its Valuation selector lists (as valuation_docs and data.js peOptions)."""
    out = {}
    for sid, spec in ((_cfg(universe) or {}).get("valuation") or {}).items():
        out[sid] = {slug for slug, m in (pe_manifest or {}).items()
                    if spec["page"] in (m.get("pages") or []) and (not spec.get("groups") or (m.get("group") or "") in spec["groups"])}
    return out


def _in_block(ref: dict, section: str, read, pe_slugs) -> bool:
    """A name belongs to the block it is shown in: a row of that section, a fund of that section's chart, an index of that block's
    P/E selector (when the job knows it), a country on the yield-curve cards."""
    k = ref.get("k")
    if k == "row":
        return ref.get("section") == section
    if k == "mom":
        return (read(f"momentum/{ref['chart']}.json") or {}).get("section") == section
    if k == "pe":
        return pe_slugs is None or ref.get("slug") in pe_slugs.get(section, set())
    if k == "yield":
        return section == YIELDS_BLOCK
    return False


def validate_doc(d: dict, read, pe_slugs: dict | None = None) -> None:
    """Reject a takeaway document whose names are not the data's names (or not of that block's section) or whose numbers are not
    the published numbers. `pe_slugs` (valuation_slugs) checks each index against its block's selector."""
    where = f"takeaways/{d.get('page')}/{d.get('topic')}"
    if d.get("schema_version") != SCHEMA_VERSION or d.get("topic") not in TOPIC_JOB or not isinstance(d.get("blocks"), list):
        raise ValidationError(f"{where}: not a takeaways document")
    for b in d["blocks"]:
        for c in b.get("cards", []):
            cw = f"{where}/{b.get('section')}/{c.get('id')}"
            if not c.get("lines"):
                raise ValidationError(f"{cw}: a card without a line")
            for ln in c["lines"] + c.get("notes", []):
                if ln["text"] != "".join(part_text(p) for p in ln["parts"]):
                    raise ValidationError(f"{cw}: the sentence does not match its parts: {ln['text']!r}")
                for i, p in enumerate(ln["parts"]):
                    if "name" in p:
                        if not _in_block(p["ref"], b.get("section"), read, pe_slugs):
                            raise ValidationError(f"{cw}: {p['name']!r} is not in the data of the block {b.get('section')!r}")
                        lab = _label_of(p["ref"], read)
                        if lab != p["name"]:
                            raise ValidationError(f"{cw}: {p['name']!r} is not in the data (data has {lab!r} for {p['ref']})")
                    elif "num" in p:
                        pub = published_value(p["src"], read)
                        if not _same(p["value"], pub):
                            raise ValidationError(f"{cw}: {p['num']} ({p['value']}) differs from the published {pub} ({p['src']})")
                        if p["num"] != FORMAT[p["src"]["k"]](pub):
                            raise ValidationError(f"{cw}: {p['num']!r} is not the published figure as shown, {FORMAT[p['src']['k']](pub)!r}")
                        if p["src"]["k"] == "bp" and (i == 0 or ln["parts"][i - 1].get("t") != f" {p['src']['tenor']} "):
                            raise ValidationError(f"{cw}: the tenor before {p['num']} is not {p['src']['tenor']}")
            facts = c.get("facts", {})
            for key, fields in FACT_FIELDS.items():
                for item in facts.get(key, []) or []:
                    if not _in_block(item["ref"], b.get("section"), read, pe_slugs):
                        raise ValidationError(f"{cw}: fact {item['label']!r} is not in the data of the block {b.get('section')!r}")
                    lab = _label_of(item["ref"], read)
                    if lab != item["label"]:
                        raise ValidationError(f"{cw}: fact {item['label']!r} is not in the data (data has {lab!r})")
                    for field, kind in fields.items():
                        pub = published_value(_src_for(item["ref"], kind, item, facts), read)
                        if not _same(item.get(field), pub):
                            raise ValidationError(f"{cw}: fact {item['label']} {field} {item.get(field)} differs from the published {pub}")
                    if key in ("above", "below") and item.get("month") != (read(f"pe/{item['ref']['slug']}.json") or {}).get("last_point"):
                        raise ValidationError(f"{cw}: fact {item['label']} month {item.get('month')} is not the published last month")
            for e in (facts.get("excluded") or []) + (facts.get("left_out") or []):
                if not _in_block(e["ref"], b.get("section"), read, pe_slugs):
                    raise ValidationError(f"{cw}: {e['label']!r} is not in the data of the block {b.get('section')!r}")
                lab = _label_of(e["ref"], read)
                if lab != e["label"]:
                    raise ValidationError(f"{cw}: {e['label']!r} is not in the data (data has {lab!r})")


# ---- publishing: validate, fall back, and the manifest entries this job owns ----------------------------------------------------
def mark_stale(prev: dict, reason: str) -> dict:
    d = dict(prev)
    d["stale"], d["stale_reason"] = True, reason
    d["blocks"] = [{**b, "cards": [{**c, "stale": True, "stale_reason": reason} for c in b["cards"]]} for b in prev["blocks"]]
    return d


def publish(job: str, docs: dict[str, dict], *, read_new, read_prev, prev_manifest: dict, enabled: bool,
            pe_slugs: dict | None = None) -> tuple[dict, dict, set | None, list[str]]:
    """(files, manifest entries, keep set for the takeaways block, notes). A document that fails validate_doc is not published:
    the previous file stays, marked stale. `keep` = every entry another job owns, plus this job's entries of this run, so a job
    never removes another job's takeaways (and drops its own for a page no longer configured). `enabled` False (no `takeaways`
    in the universe config): nothing is written and the block is left exactly as published."""
    files, entries, notes = {}, {}, []
    if not enabled:
        return files, entries, None, notes
    for rel, d in docs.items():
        try:
            validate_doc(d, read_new, pe_slugs)
        except Exception as e:  # noqa: BLE001 - a takeaway never stops a job: rejected (or unreadable), the previous file stays, stale
            notes.append(f"{rel}: rejected: {type(e).__name__ + ': ' if not isinstance(e, ValidationError) else ''}{str(e)[:200]}")
            prev = read_prev(rel)
            if not prev or not isinstance(prev.get("blocks"), list):
                continue
            d = mark_stale(prev, "validation_failed")
        files[rel] = d
        entries[f"{d['page']}/{d['topic']}"] = {"path": rel, "as_of": d["as_of"], "page": d["page"], "topic": d["topic"]}
    prev_t = (prev_manifest or {}).get("takeaways") or {}
    keep ={k for k, v in prev_t.items() if owner(v) != job} | set(entries)
    return files, entries, keep, notes


def run_for_job(job: str, build, *, files: dict, data_dir, prev_manifest: dict, universe: dict, manifest: dict) -> list[str]:
    """The common tail of the three jobs: build this job's takeaway documents with `build(read)` from the files as they will be
    published (`files` of this run over what is in `data_dir`), validate them against the same, add them to `files`, and put this
    job's entries into `manifest` (already merged for the job's own blocks). Returns notes for status.json."""
    from pathlib import Path

    from . import publish as pub
    data_dir = Path(data_dir)
    read_new = lambda rel: files[rel] if rel in files else pub.read_json(data_dir / rel)  # noqa: E731
    read_prev = lambda rel: pub.read_json(data_dir / rel)  # noqa: E731
    enabled = bool(_cfg(universe))
    pre: list[str] = []
    try:
        docs = build(read_new) if enabled else {}
    except Exception as e:  # noqa: BLE001 - the rules met data they cannot read: the job still publishes its own data; this job's
        # published takeaways stay, marked stale (validate_doc rejects each old file against the new data, publish keeps it stale)
        pre.append(f"takeaways not built: {type(e).__name__}: {str(e)[:200]}")
        docs = {v["path"]: {"page": v.get("page"), "topic": v.get("topic"), "blocks": None}
                for v in ((prev_manifest or {}).get("takeaways") or {}).values() if owner(v) == job}
    pe_slugs = valuation_slugs(universe, manifest.get("pe")) if job == "pe" else None
    tf, entries, keep, notes = publish(job, docs, read_new=read_new, read_prev=read_prev, prev_manifest=prev_manifest,
                                       enabled=enabled, pe_slugs=pe_slugs)
    notes = pre + notes
    if keep is None:
        return notes
    files.update(tf)
    merged = pub.merge_manifest(manifest, generated_at=manifest["generated_at"], updates={"takeaways": entries}, keep={"takeaways": keep})
    manifest.clear()
    manifest.update(merged)
    return notes
