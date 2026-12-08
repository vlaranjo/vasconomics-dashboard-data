"""worldperatio.com adapter: plain HTTP, parse detailPE_data (decisions D11 / F9)."""
from __future__ import annotations

import re
from datetime import date

import requests


class ParseError(Exception):
    pass


_BLOCK = re.compile(r"detailPE_data\s*=\s*\[(.*?)\]\s*;", re.S)
_POINT = re.compile(r"Date\.UTC\(\s*(\d{4})\s*,\s*(\d{1,2})\s*,\s*(\d{1,2})\s*\)\s*,\s*(-?[0-9]*\.?[0-9]+)")


def fetch_page(url: str, user_agent: str, timeout: int = 40) -> str:
    r = requests.get(url, headers={"User-Agent": user_agent}, timeout=timeout)
    r.raise_for_status()
    return r.text


def parse_series(html: str) -> list[tuple[str, float]]:
    """Return [("YYYY-MM", value), ...]. Date.UTC months are zero-based, so month = m + 1."""
    m = _BLOCK.search(html)
    if not m:
        raise ParseError("detailPE_data not found")
    pts = _POINT.findall(m.group(1))
    if not pts:
        raise ParseError("detailPE_data has no points")
    return [(f"{int(y):04d}-{int(mo) + 1:02d}", float(v)) for y, mo, _d, v in pts]


def validate_series(series: list[tuple[str, float]], run_date: date, first_point: str | None = None) -> None:
    """Per-index checks (m1-plan section 4). Raises ParseError."""
    if len(series) < 200:
        raise ParseError(f"only {len(series)} points (need at least 200)")
    prev = None
    for ym, v in series:
        y, mo = int(ym[:4]), int(ym[5:7])
        idx = y * 12 + mo
        if prev is not None and idx != prev + 1:
            raise ParseError(f"dates not strictly monthly at {ym}")
        prev = idx
        if not (0 < v < 500):
            raise ParseError(f"value {v} out of range at {ym}")
    ly, lm = int(series[-1][0][:4]), int(series[-1][0][5:7])
    last = date(ly, lm, 1)
    if (run_date - last).days > 45:  # the last point is dated the first of its month
        raise ParseError(f"last point {series[-1][0]} is too old for run date {run_date}")
    if first_point and series[0][0] != first_point:
        raise ParseError(f"first point {series[0][0]} != expected {first_point}")


DEFAULT_MAX_MONTH_CHANGE_PCT = 25.0


def hold_back(series: list[tuple[str, float]], published: list | None, current_month: str,
              max_change_pct: float = DEFAULT_MAX_MONTH_CHANGE_PCT) -> tuple[list[tuple[str, float]], list[dict]]:
    """Plausibility check (8 Dec 2026). A change of more than `max_change_pct` either way is held back:
    - a completed month (before `current_month`) published before, against the value published for it last time: the published
      value stays ("revised_completed_month");
    - the provisional current month (even when a previous run published it), and a month not published before (a completed month
      held back while provisional),
      against the month before it as it will be published: the series ends before it ("provisional_current_month" or
      "new_month"), and any later month is held back with it ("after_held_month"), so the series stays strictly monthly.
    Returns (the series to publish, the points held back: month, value, reference, reference_month, change_pct, kind, kept)."""
    pub = {ym: float(v) for ym, v in (published or [])}
    pub_end = max(pub) if pub else None
    lim = float(max_change_pct)
    out, held = [], []

    def over(v, ref):
        return abs((v / ref - 1) * 100) > lim

    for i, (ym, v) in enumerate(series):
        ref = pub.get(ym)
        if ym < current_month and ref is not None:
            if ref > 0 and over(v, ref):
                held.append({"month": ym, "value": v, "reference": ref, "reference_month": ym,
                             "change_pct": round((v / ref - 1) * 100, 1), "kind": "revised_completed_month", "kept": ref})
                v = ref
            out.append((ym, v))
            continue
        is_new = ym == current_month or bool(pub_end and ym > pub_end)   # the current month always: it may be published already
        if is_new and out and over(v, out[-1][1]):
            pm, pv = out[-1]
            held.append({"month": ym, "value": v, "reference": pv, "reference_month": pm, "change_pct": round((v / pv - 1) * 100, 1),
                         "kind": "provisional_current_month" if ym == current_month else "new_month", "kept": None})
            held += [{"month": m2, "value": v2, "reference": None, "reference_month": ym, "change_pct": None,
                      "kind": "after_held_month", "kept": None} for m2, v2 in series[i + 1:]]
            break
        out.append((ym, v))
    return out, held


def averages(series: list[tuple[str, float]]) -> tuple[float, float]:
    vals = [v for _, v in series]
    last120 = vals[-120:]
    return round(sum(last120) / len(last120), 2), round(sum(vals) / len(vals), 2)
