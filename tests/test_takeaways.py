"""Takeaways (8 Dec 2026): every rule on small fixtures, the templates, the validation gate, the manifest ownership, the jobs, and a
cross-check of the real data-local feed. Rules and wording: jobs/dashjobs/takeaways.py; decisions round 27 (page repo)."""
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml
from conftest import FIX, ROOT

from dashjobs import markets, pe, publish, validate
from dashjobs import takeaways as tk

M = tk.MINUS
EPOCH = date(1970, 1, 1)


# ---- small builders ------------------------------------------------------------------------------------------------------------
def row(rid, label, w1, stale=False):
    return {"id": rid, "label": label, "stale": stale, "returns": {"1W": {"value": w1, "status": "ok" if w1 is not None else "na_young"}}}


def section(rows, sid="s", kind="funds", as_of="2026-12-04"):
    return {"section": sid, "kind": kind, "as_of": as_of, "generated_at": "2026-12-04T22:00:00Z", "rows": rows}


def ind(rsis):
    return {"section": "s", "as_of": "2026-12-04", "generated_at": "2026-12-04T22:00:00Z",
            "series": [{"id": i, "d": [1, 2], "p": [1, 1], "ma50": [None, None], "ma200": [None, None], "rsi": [50.0, v]} for i, v in rsis.items()]}


def ep(d):
    return (d - EPOCH).days


WEEK = date(2026, 12, 4)


def mseries(sid, label, pts, stale=False, last=WEEK):
    """pts: [(x, y)] oldest first, one per week ending `last`."""
    n = len(pts)
    from dashjobs.momentum import classify
    return {"id": sid, "label": label, "ticker": sid.upper(), "stale": stale, "stale_reason": "fetch_failed" if stale else None,
            "quadrant": classify(*pts[-1]), "d": [ep(last - timedelta(weeks=n - 1 - i)) for i in range(n)],
            "x": [p[0] for p in pts], "y": [p[1] for p in pts]}


def mdoc(series, stale=False):
    return {"chart": "c", "section": "s", "as_of": WEEK.isoformat(), "last_success": "2026-12-05T00:00:00Z", "stale": stale,
            "stale_reason": "benchmark_failed" if stale else None, "benchmark": {"label": "Bench"}, "series": series}


def pedoc(slug, name, avg, cur, n=130, stale=False):
    """A monthly series of n points: all `avg` except the last, `cur` (so the 10-year average is close to avg)."""
    months = [(2026 - (n - 1 - i) // 12, 12 - (n - 1 - i) % 12) for i in range(n)]
    ser = [[f"{y}-{m:02d}", float(avg)] for y, m in months]
    ser[-1][1] = float(cur)
    return {"slug": slug, "name": name, "stale": stale, "last_point": ser[-1][0], "last_success": "2026-12-05T00:00:00Z", "series": ser}


def ydoc(code, name, latest, earlier, stale=False):
    pts = lambda d, day: {t: {"value": v, "date": day, "kind": "D"} for t, v in d.items()}  # noqa: E731
    return {"country": code, "name": name, "stale": stale, "as_of": "2026-12-04", "last_success": "2026-12-05T00:00:00Z",
            "curves": [{"id": "latest", "label": "Latest", "date": "2026-12-04", "points": pts(latest, "2026-12-04")},
                       {"id": "1m", "label": "1 month earlier", "date": "2026-11-04", "points": pts(earlier, "2026-11-04")},
                       {"id": "6m", "label": "6 months earlier", "date": "2026-06-04", "points": {}},
                       {"id": "1y", "label": "1 year earlier", "date": "2025-12-04", "points": {}}]}


def texts(card):
    return [ln["text"] for ln in card["lines"]]


# ---- number formats: the page's ------------------------------------------------------------------------------------------------
def test_F1_numbers_use_javascripts_toFixed_rounding_and_the_pages_minus_sign():
    assert tk.fixed(24.25, 1) == "24.3" and tk.fixed(24.35, 1) == "24.4"          # half away from zero on the exact binary value
    assert tk.fmt_pct(-6.38) == f"{M}6.38%" and tk.fmt_pct(1.5) == "+1.50%" and tk.fmt_pct(0.0) == "0.00%"
    assert tk.fmt_signed(-0.04, 2) == f"{M}0.04" and tk.fmt_signed(0.0, 2) == "0.00" and tk.fmt_bp(-30) == f"{M}30 bp"
    assert tk.fmt_rsi(74.2) == "74.2" and tk.fmt_pe(28.94) == "28.9"


# ---- performance ---------------------------------------------------------------------------------------------------------------
def test_P1_best_and_worst_two_1W_returns_with_values():
    s = section([row("a", "Alpha", 1.0), row("b", "Bravo", 3.5), row("c", "Charlie", -2.25), row("d", "Delta", 0.5), row("e", "Echo", -4.0)])
    c = tk.performance_card(s)
    assert texts(c) == ["Best 1W: Bravo +3.50%, Alpha +1.00%.", f"Worst 1W: Echo {M}4.00%, Charlie {M}2.25%."]
    tones = [p["tone"] for p in c["lines"][0]["parts"] + c["lines"][1]["parts"] if "num" in p]
    assert tones == ["good", "good", "bad", "bad"]
    assert c["as_of"] == "2026-12-04" and c["label"] == "Performance" and not c["stale"]


def test_P2_ties_are_broken_by_name():
    s = section([row("z", "Zulu", 2.0), row("a", "Alpha", 2.0), row("m", "Mike", -1.0), row("b", "Bravo", -1.0), row("x", "Xray", 0.0)])
    f = tk.rule_performance(s["rows"])
    assert [c["label"] for c in f["best"]] == ["Alpha", "Zulu"] and [c["label"] for c in f["worst"]] == ["Bravo", "Mike"]


@pytest.mark.parametrize("n,best,worst", [(1, 1, 0), (2, 1, 1), (3, 2, 1), (4, 2, 2)])
def test_P3_fewer_than_four_candidates_never_list_a_row_twice(n, best, worst):
    rows = [row(f"r{i}", f"Row {i}", float(i)) for i in range(n)]
    f = tk.rule_performance(rows)
    assert (len(f["best"]), len(f["worst"])) == (best, worst)
    assert not {c["id"] for c in f["best"]} & {c["id"] for c in f["worst"]}


def test_P4_none_found_gives_a_neutral_line_and_fx_wording():
    c = tk.performance_card(section([row("a", "Alpha", None)]))
    assert texts(c) == ["No fund has a fresh 1W figure."]
    fx = tk.performance_card(section([row("a", "EURUSD", 1.0), row("b", "EURGBP", -1.0)], kind="fx"))
    assert texts(fx) == ["Highest 1W: EURUSD +1.00%.", f"Lowest 1W: EURGBP {M}1.00%."]
    assert fx["notes"][0]["text"] == "A positive change means the euro strengthened."
    assert texts(tk.performance_card(section([row("a", "EURUSD", None)], kind="fx"))) == ["No exchange rate has a fresh 1W figure."]


def test_P5_stale_and_na_rows_are_left_out_and_named():
    s = section([row("a", "Alpha", 9.0, stale=True), row("b", "Bravo", None), row("c", "Charlie", 1.0), row("d", "Delta", -1.0)])
    c = tk.performance_card(s)
    assert texts(c) == ["Best 1W: Charlie +1.00%.", f"Worst 1W: Delta {M}1.00%."]
    assert c["notes"][-1]["text"] == "Left out: Alpha (stale), Bravo (no figure)."
    every_stale = tk.performance_card(section([row("a", "Alpha", 9.0, stale=True)]))
    assert every_stale["stale"] and every_stale["stale_reason"] == "no_fresh_rows"


# ---- technicals ----------------------------------------------------------------------------------------------------------------
def test_T1_overbought_and_oversold_most_extreme_first_strictly_beyond_70_and_30():
    rows = [row(i, n, 0.0) for i, n in (("a", "Alpha"), ("b", "Bravo"), ("c", "Charlie"), ("d", "Delta"), ("e", "Echo"))]
    c = tk.technicals_card(section(rows), ind({"a": 72.4, "b": 81.0, "c": 70.0, "d": 30.0, "e": 21.5}))
    assert texts(c) == ["Overbought (RSI above 70): Bravo 81.0, Alpha 72.4.", "Oversold (RSI below 30): Echo 21.5."]


def test_T2_ties_by_name_and_at_most_five_then_plus_n_more():
    names = ["Golf", "Alpha", "Foxtrot", "Bravo", "Echo", "Delta", "Charlie"]
    rows = [row(n.lower(), n, 0.0) for n in names]
    c = tk.technicals_card(section(rows), ind({n.lower(): 25.0 for n in names}))
    assert texts(c) == ["Overbought (RSI above 70): none.", "Oversold (RSI below 30): Alpha 25.0, Bravo 25.0, Charlie 25.0, Delta 25.0, Echo 25.0, +2 more."]
    assert c["facts"]["more_oversold"] == 2


def test_T3_none_found_gives_one_neutral_line():
    c = tk.technicals_card(section([row("a", "Alpha", 0.0)]), ind({"a": 55.0}))
    assert texts(c) == ["No fund has an RSI above 70 or below 30."]
    fx = tk.technicals_card(section([row("a", "EURUSD", 0.0)], kind="fx"), ind({"a": 55.0}))
    assert texts(fx) == ["No exchange rate has an RSI above 70 or below 30."]


def test_T4_stale_rows_and_missing_rsi_are_left_out():
    rows = [row("a", "Alpha", 0.0, stale=True), row("b", "Bravo", 0.0), row("c", "Charlie", 0.0)]
    c = tk.technicals_card(section(rows), ind({"a": 90.0, "b": None, "c": 75.0}))
    assert texts(c)[0] == "Overbought (RSI above 70): Charlie 75.0."
    assert c["notes"][-1]["text"] == "Left out: Alpha (stale), Bravo (no figure)."


# ---- momentum ------------------------------------------------------------------------------------------------------------------
def test_R1_three_leading_furthest_from_the_centre_and_a_move_up_from_improving():
    doc = mdoc([mseries("a", "Alpha", [(101, 101), (102, 102)]),          # Leading, Leading
                mseries("b", "Bravo", [(99, 103), (101, 108)]),           # Improving -> Leading: flagged
                mseries("c", "Charlie", [(104, 104), (105, 105)]),
                mseries("d", "Delta", [(101, 101), (100.5, 100.5)]),      # fourth: not listed
                mseries("e", "Echo", [(95, 95), (90, 90)])])              # Lagging, far away: not Leading
    c = tk.momentum_card(doc)
    assert texts(c) == ["Leading, furthest from the centre: Bravo (moved up from Improving), Charlie, Alpha."]
    assert [x["moved_up"] for x in c["facts"]["leading"]] == [True, False, False]
    assert c["as_of"] == "2026-12-04" and c["as_of_kind"] == "week"
    assert c["notes"][0]["text"] == "Against Bench; distance from the centre (100, 100) of the chart."


def test_R2_ties_by_name_and_fewer_than_three_leading():
    doc = mdoc([mseries("z", "Zulu", [(103, 104)]), mseries("a", "Alpha", [(104, 103)]), mseries("l", "Lima", [(95, 95)])])
    assert texts(tk.momentum_card(doc)) == ["Leading, furthest from the centre: Alpha, Zulu."]


def test_R3_no_leading_names_up_to_two_improving_or_says_so():
    doc = mdoc([mseries("a", "Alpha", [(99, 101)]), mseries("b", "Bravo", [(95, 110)]), mseries("c", "Charlie", [(98, 102)]),
                mseries("d", "Delta", [(105, 95)])])
    assert texts(tk.momentum_card(doc)) == ["No fund is in the Leading quadrant.", "Improving, furthest from the centre: Bravo, Charlie."]
    doc = mdoc([mseries("d", "Delta", [(105, 95)])])
    assert texts(tk.momentum_card(doc)) == ["No fund is in the Leading quadrant.", "No fund is in the Improving quadrant either."]


def test_R4_stale_series_left_out_and_a_stale_chart_marks_the_card():
    doc = mdoc([mseries("a", "Alpha", [(110, 110)], stale=True), mseries("b", "Bravo", [(101, 101)]),
                mseries("c", "Charlie", [(120, 120)], last=WEEK - timedelta(weeks=1))])
    c = tk.momentum_card(doc)
    assert texts(c) == ["Leading, furthest from the centre: Bravo."]
    assert c["notes"][-1]["text"] == "Left out: Alpha (stale), Charlie (not in the latest week)."
    s = tk.momentum_card(mdoc([mseries("b", "Bravo", [(101, 101)])], stale=True))
    assert s["stale"] and s["stale_reason"] == "benchmark_failed"


def test_R5_the_previous_point_counts_only_when_it_is_exactly_one_week_earlier():
    s = mseries("b", "Bravo", [(99, 103), (101, 108)])
    s["d"][0] -= 7                                                        # a two-week gap: no "one week earlier" quadrant
    c = tk.momentum_card(mdoc([s]))
    assert texts(c) == ["Leading, furthest from the centre: Bravo."]


# ---- valuation -----------------------------------------------------------------------------------------------------------------
def test_V1_two_furthest_above_and_below_with_current_pe_and_percentage():
    docs = [pedoc("a", "Alpha", 20, 30), pedoc("b", "Bravo", 20, 24), pedoc("c", "Charlie", 20, 21), pedoc("d", "Delta", 20, 15),
            pedoc("e", "Echo", 20, 18)]
    c = tk.valuation_card(docs)
    a = c["facts"]["above"][0]
    assert a["pe"] == 30 and a["pct"] == float(tk.js_round((30 / a["avg_10y"] - 1) * 100, 1))
    assert texts(c)[0].startswith("Furthest above the 10-year average: Alpha 30.0 (+") and ", Bravo 24.0 (+" in texts(c)[0]
    assert texts(c)[1].startswith(f"Furthest below the 10-year average: Delta 15.0 ({M}") and ", Echo 18.0 (" in texts(c)[1]
    assert c["notes"][0]["text"] == "Current P/E against the 10-year average P/E. December 2026 is the current month, so its value is provisional, as on the chart."
    later = tk.valuation_card(docs, now_iso="2027-01-02T03:00:00Z")      # the source has not added January yet: December is complete
    assert later["notes"][0]["text"] == "Current P/E against the 10-year average P/E." and later["facts"]["provisional"] is False
    assert c["as_of"] == "2026-12" and c["as_of_kind"] == "month"


def test_V2_ties_by_name_fewer_than_two_and_none_found():
    c = tk.valuation_card([pedoc("z", "Zulu", 20, 25), pedoc("a", "Alpha", 20, 25)])
    assert texts(c)[0].startswith("Furthest above the 10-year average: Alpha 25.0") and texts(c)[1] == "No index is below its 10-year average."
    c = tk.valuation_card([pedoc("a", "Alpha", 20, 15)])
    assert texts(c)[0] == "No index is above its 10-year average." and texts(c)[1].startswith("Furthest below the 10-year average: Alpha 15.0")


def test_V3_stale_indices_and_series_shorter_than_ten_years_are_left_out():
    c = tk.valuation_card([pedoc("a", "Alpha", 20, 40, stale=True), pedoc("b", "Bravo", 20, 40, n=119), pedoc("c", "Charlie", 20, 22)])
    assert texts(c)[0].startswith("Furthest above the 10-year average: Charlie 22.0")
    assert c["notes"][-1]["text"] == "Left out: Alpha (stale), Bravo (less than 10 years of data)."
    assert tk.valuation_card([pedoc("a", "Alpha", 20, 40, stale=True)])["stale"]


# ---- yield curve: inversion ----------------------------------------------------------------------------------------------------
def test_Y1_newly_inverted_uninverted_still_inverted_and_close_to_inverting():
    docs = [ydoc("aa", "Newland", {"3M": 4.10, "10Y": 4.00}, {"3M": 3.90, "10Y": 4.00}),       # -0.10 now, +0.10 before: newly
            ydoc("bb", "Brightland", {"3M": 3.00, "10Y": 3.50}, {"3M": 3.60, "10Y": 3.50}),    # +0.50 now, -0.10 before: no longer
            ydoc("cc", "Coldland", {"3M": 5.00, "10Y": 4.00}, {"3M": 5.00, "10Y": 4.50}),      # -1.00 and -0.50: still
            ydoc("dd", "Dryland", {"3M": 3.00, "10Y": 3.20}, {"3M": 3.00, "10Y": 3.60}),       # +0.20, fell from +0.60: close
            ydoc("ee", "Eastland", {"3M": 3.00, "10Y": 3.20}, {"3M": 3.10, "10Y": 3.20}),      # +0.20, rose from +0.10: not close
            ydoc("ff", "Flatland", {"3M": 3.00, "10Y": 3.25}, {"3M": 3.00, "10Y": 3.60})]      # +0.25: not under 0.25
    c = tk.yield_cards(docs)[0]
    assert texts(c) == [f"Newly inverted: Newland {M}0.10 (from +0.10).", f"No longer inverted: Brightland +0.50 (from {M}0.10).",
                        f"Still inverted: Coldland {M}1.00.", "Close to inverting: Dryland +0.20 (from +0.60)."]
    assert c["notes"][0]["text"] == "Slope: 10Y minus 3M yield, in percentage points, against one month earlier."


def test_Y2_fallback_3M_then_6M_then_1Y_and_the_note_says_which():
    docs = [ydoc("aa", "Ayland", {"6M": 4.5, "1Y": 4.4, "10Y": 4.0}, {"6M": 4.0, "1Y": 4.0, "10Y": 4.2}),
            ydoc("bb", "Beeland", {"1Y": 4.5, "10Y": 4.0}, {"3M": 4.0, "1Y": 3.9, "10Y": 4.2}),          # 3M only a month earlier: 1Y
            ydoc("cc", "Ceeland", {"3M": 4.5, "6M": 9.0, "10Y": 4.0}, {"3M": 4.0, "6M": 1.0, "10Y": 4.2}),
            ydoc("dd", "Deeland", {"10Y": 4.0}, {"10Y": 4.2})]                                            # no short tenor: n/a
    inv = tk.rule_inversion(docs)
    assert {c["label"]: c["short"] for c in inv["newly_inverted"]} == {"Ayland": "6M", "Beeland": "1Y", "Ceeland": "3M"}
    c = tk.yield_cards(docs)[0]
    assert c["notes"][0]["text"] == "Slope: 10Y minus 3M yield, in percentage points, against one month earlier (6M for Ayland; 1Y for Beeland, where 3M is missing on one of the two dates)."
    assert c["notes"][-1]["text"] == "Left out: Deeland (no figure)."


def test_Y3_slopes_use_the_yields_as_shown_and_none_found_is_neutral():
    # 4.004 and 4.0049 both show as 4.00: the slope is 0.00, not inverted, not "close" (it did not fall)
    d = ydoc("aa", "Ayland", {"3M": 4.0049, "10Y": 4.004}, {"3M": 4.0, "10Y": 4.0})
    assert tk.slope_of(d)["slope"] == 0.0
    assert texts(tk.yield_cards([d])[0]) == ["No curve is inverted or close to inverting."]
    stale = ydoc("bb", "Beeland", {"3M": 5.0, "10Y": 4.0}, {"3M": 5.0, "10Y": 4.0}, stale=True)
    c = tk.yield_cards([d, stale])[0]
    assert texts(c) == ["No curve is inverted or close to inverting."] and c["notes"][-1]["text"] == "Left out: Beeland (stale)."


# ---- yield curve: moves --------------------------------------------------------------------------------------------------------
def test_Y4_biggest_rises_and_falls_one_per_country_at_3M_1Y_3Y_5Y_only():
    docs = [ydoc("aa", "Ayland", {"3M": 4.30, "1Y": 4.00, "10Y": 9.00}, {"3M": 4.00, "1Y": 4.10, "10Y": 4.00}),   # 3M +30, 1Y -10; 10Y ignored
            ydoc("bb", "Beeland", {"1Y": 3.20, "5Y": 3.45}, {"1Y": 3.00, "5Y": 3.00}),                           # 1Y +20, 5Y +45: 5Y
            ydoc("cc", "Ceeland", {"3Y": 2.00}, {"3Y": 2.40}),                                                  # -40
            ydoc("dd", "Deeland", {"3Y": 2.00}, {"3Y": 2.05})]                                                  # -5
    c = tk.yield_cards(docs)[1]
    assert texts(c) == ["Biggest rises: Beeland 5Y +45 bp, Ayland 3M +30 bp.", f"Biggest falls: Ceeland 3Y {M}40 bp, Ayland 1Y {M}10 bp."]
    assert c["label"] == "Yield moves"


def test_Y5_the_exclusion_list_leaves_countries_out_and_the_note_says_so():
    docs = [ydoc("tr", "Turkey", {"3M": 40.0}, {"3M": 35.0}), ydoc("ru", "Russia", {"3M": 10.0}, {"3M": 15.0}),
            ydoc("aa", "Ayland", {"3M": 4.1}, {"3M": 4.0})]
    c = tk.yield_cards(docs)[1]
    assert texts(c) == ["Biggest rises: Ayland 3M +10 bp.", "No yield at 3M, 1Y, 3Y or 5Y fell over the month."]
    assert c["notes"][0]["text"].endswith("Turkey and Russia are left out of the moves.")
    by_name = tk.yield_cards(docs, exclude=["Ayland"])[1]                    # names work as well as codes
    assert texts(by_name)[0] == "Biggest rises: Turkey 3M +500 bp." and by_name["notes"][0]["text"].endswith("Ayland is left out of the moves.")


def test_Y6_ties_by_country_name_and_bp_from_the_yields_as_shown():
    docs = [ydoc("zz", "Zedland", {"5Y": 4.104}, {"5Y": 4.0}), ydoc("aa", "Ayland", {"5Y": 4.1049}, {"5Y": 4.0})]
    mv = tk.rule_moves(docs, exclude=[])
    assert [(c["label"], c["bp"]) for c in mv["rises"]] == [("Ayland", 10), ("Zedland", 10)]


# ---- the validation gate -------------------------------------------------------------------------------------------------------
def _published(tmp_path):
    sec = {**section([row("a", "Alpha", 2.0), row("b", "Bravo", -1.0)]), "section": "s", "title": "S", "lookbacks": ["1W"]}
    files = {"sections/s.json": sec, "indicators/s.json": ind({"a": 75.0, "b": 25.0})}
    for rel, d in files.items():
        publish.write_json(tmp_path / rel, d)
    return lambda rel: publish.read_json(tmp_path / rel)


def test_G1_a_correct_document_passes_and_a_wrong_name_or_number_is_rejected(tmp_path):
    read = _published(tmp_path)
    good = tk.doc("p", "performance", [{"section": "s", "cards": [tk.performance_card(read("sections/s.json"))]}], "2026-12-05T00:00:00Z")
    tk.validate_doc(good, read)
    tech = tk.doc("p", "technicals", [{"section": "s", "cards": [tk.technicals_card(read("sections/s.json"), read("indicators/s.json"))]}], "x")
    tk.validate_doc(tech, read)
    bad = json.loads(json.dumps(good))
    bad["blocks"][0]["cards"][0]["lines"][0]["parts"][1]["name"] = "Alfa"
    bad["blocks"][0]["cards"][0]["lines"][0]["text"] = bad["blocks"][0]["cards"][0]["lines"][0]["text"].replace("Alpha", "Alfa")
    with pytest.raises(validate.ValidationError, match="not in the data"):
        tk.validate_doc(bad, read)
    bad = json.loads(json.dumps(good))
    bad["blocks"][0]["cards"][0]["lines"][0]["parts"][3]["value"] = 2.01
    with pytest.raises(validate.ValidationError, match="differs from the published"):
        tk.validate_doc(bad, read)
    bad = json.loads(json.dumps(good))
    bad["blocks"][0]["cards"][0]["lines"][0]["parts"][3]["num"] = "+2.0%"
    bad["blocks"][0]["cards"][0]["lines"][0]["text"] = "".join(tk.part_text(p) for p in bad["blocks"][0]["cards"][0]["lines"][0]["parts"])
    with pytest.raises(validate.ValidationError, match="as shown"):
        tk.validate_doc(bad, read)
    bad = json.loads(json.dumps(good))
    bad["blocks"][0]["cards"][0]["lines"][0]["text"] += " Buy."
    with pytest.raises(validate.ValidationError, match="does not match its parts"):
        tk.validate_doc(bad, read)
    bad = json.loads(json.dumps(good))
    bad["blocks"][0]["cards"][0]["facts"]["best"][0]["value"] = 9.0
    with pytest.raises(validate.ValidationError, match="fact"):
        tk.validate_doc(bad, read)


def test_G2_a_rejected_document_is_not_published_and_the_previous_one_stays_marked_stale(tmp_path):
    read = _published(tmp_path)
    good = tk.doc("p", "performance", [{"section": "s", "cards": [tk.performance_card(read("sections/s.json"))]}], "x")
    bad = json.loads(json.dumps(good))
    bad["blocks"][0]["cards"][0]["lines"][0]["parts"][3]["value"] = 5.0
    prev = {"takeaways/p/performance.json": good}
    files, entries, keep, notes = tk.publish("markets", {"takeaways/p/performance.json": bad}, read_new=read, read_prev=prev.get,
                                             prev_manifest={}, enabled=True)
    assert files["takeaways/p/performance.json"]["stale"] and files["takeaways/p/performance.json"]["stale_reason"] == "validation_failed"
    assert files["takeaways/p/performance.json"]["blocks"][0]["cards"][0]["stale"] and "rejected" in notes[0]
    files, entries, keep, notes = tk.publish("markets", {"takeaways/p/performance.json": bad}, read_new=read, read_prev=lambda r: None,
                                             prev_manifest={}, enabled=True)
    assert files == {} and entries == {} and notes


# ---- manifest ownership --------------------------------------------------------------------------------------------------------
def test_O1_no_job_removes_another_jobs_takeaways_and_a_disabled_job_touches_nothing():
    prev = {"takeaways": {"p/valuation": {"path": "takeaways/p/valuation.json", "as_of": "2026-12", "page": "p", "topic": "valuation"},
                          "fixed-income/yield-curve": {"path": "x", "as_of": "2026-12-04", "page": "fixed-income", "topic": "yield-curve"},
                          "gone/performance": {"path": "y", "as_of": "2026-12-04", "page": "gone", "topic": "performance"}}}
    _, entries, keep, _ = tk.publish("markets", {}, read_new=None, read_prev=None, prev_manifest=prev, enabled=True)
    m = publish.merge_manifest(prev, generated_at="2026-12-05T00:00:00Z", updates={"takeaways": entries}, keep={"takeaways": keep})
    assert set(m["takeaways"]) == {"p/valuation", "fixed-income/yield-curve"}         # markets dropped only its own old page
    assert tk.publish("pe", {}, read_new=None, read_prev=None, prev_manifest=prev, enabled=False)[2] is None


def test_O2_commit_merge_keeps_the_other_jobs_takeaway_entries_after_a_push_race():
    import commit_data
    assert commit_data.TAKEAWAY_JOB == tk.TOPIC_JOB
    theirs = {"generated_at": "a", "takeaways": {"p/valuation": {"topic": "valuation", "path": "new-pe"},
                                                 "p/performance": {"topic": "performance", "path": "old-markets"}}}
    mine = {"generated_at": "b", "takeaways": {"p/valuation": {"topic": "valuation", "path": "old-pe"},
                                               "p/performance": {"topic": "performance", "path": "new-markets"}}}
    out = json.loads(commit_data.merge_shared("data/manifest.json", "markets", json.dumps(theirs).encode(), json.dumps(mine).encode()))
    assert out["takeaways"] == {"p/valuation": {"topic": "valuation", "path": "new-pe"}, "p/performance": {"topic": "performance", "path": "new-markets"}}


# ---- the jobs ------------------------------------------------------------------------------------------------------------------
def _prod():
    return yaml.safe_load((ROOT / "config" / "universe.yaml").read_text(encoding="utf-8"))


def test_J1_markets_and_pe_jobs_publish_their_topics_and_keep_each_others(tmp_path, pe_cfg):
    prod = _prod()
    today = date(2026, 11, 6)
    markets.run(prod, lambda t: __import__("test_universe")._bars(t, today), today=today, now=datetime(2026, 11, 6, 22, 40, tzinfo=timezone.utc),
                data_dir=tmp_path / "data", work_dir=tmp_path / "work", sleep=lambda s: None)
    m = json.loads((tmp_path / "data/manifest.json").read_text())
    tk_entries = m["takeaways"]
    pages = prod["takeaways"]["pages"]
    assert {f"{p}/performance" for p in pages} <= set(tk_entries)
    assert {k for k in tk_entries if k.endswith("/momentum")} == {"countries-regions/momentum", "us-sectors/momentum", "eu-sectors/momentum"}
    assert "fixed-income/technicals" not in tk_entries and not any(k.startswith(("asset-classes/", "volatility/")) for k in tk_entries)
    read = lambda rel: publish.read_json(tmp_path / "data" / rel)  # noqa: E731
    for e in tk_entries.values():
        d = read(e["path"])
        tk.validate_doc(d, read)
        assert e["as_of"] == d["as_of"] and tk.owner(e) == "markets"
    cr = read("takeaways/countries-regions/performance.json")
    assert [b["section"] for b in cr["blocks"]] == ["equity-regions", "equity-countries"]
    pages_html = {i["url"]: (FIX / "pe" / f"{i['slug']}.html").read_text(encoding="utf-8") for i in pe_cfg["indices"]}
    pe_map = {**pe_cfg, "indices": [dict(i, pages=["us-majors-factors"]) for i in pe_cfg["indices"]]}
    pe.run(pe_map, lambda u: pages_html[u], today=date(2026, 11, 7), now=datetime(2026, 11, 8, 3, 7, tzinfo=timezone.utc),
           data_dir=tmp_path / "data", work_dir=tmp_path / "work", sleep=lambda s: None, universe=prod)
    after = json.loads((tmp_path / "data/manifest.json").read_text())
    assert {k: v for k, v in after["takeaways"].items() if tk.owner(v) == "markets"} == tk_entries
    assert "us-majors-factors/valuation" in after["takeaways"]
    tk.validate_doc(read("takeaways/us-majors-factors/valuation.json"), read)


def test_J2_a_universe_without_takeaways_writes_none(cfg, tmp_path):
    from conftest import seed_markets
    seed_markets(tmp_path, cfg)
    assert json.loads((tmp_path / "data/manifest.json").read_text()).get("takeaways") == {}
    assert not (tmp_path / "data" / "takeaways").exists()


def test_J3_the_yields_job_writes_the_yield_curve_cards_from_every_published_country(tmp_path):
    from dashjobs.yields import job
    data = tmp_path / "data"
    prod = _prod()
    man = {"schema_version": 1, "generated_at": "2026-12-01T00:00:00Z", "status": "status.json",
           "sections": {s["id"]: {"path": f"sections/{s['id']}.json", "as_of": "2026-12-01"} for s in prod["sections"]},
           "history": {s["id"]: {"path": f"history/{s['id']}.json", "as_of": "2026-12-01"} for s in prod["sections"]},
           "indicators": {s["id"]: {"path": f"indicators/{s['id']}.json", "as_of": "2026-12-01"} for s in prod["sections"] if s.get("indicators")},
           "pe": {}, "yields": {}}
    for b in ("sections", "history", "indicators"):
        for e in man[b].values():
            publish.write_json(data / e["path"], {})
    for code, name, lat, ear in (("aa", "Ayland", {"3M": 4.1, "10Y": 4.0}, {"3M": 3.9, "10Y": 4.0}), ("tr", "Turkey", {"3M": 40.0, "10Y": 30.0}, {"3M": 41.0, "10Y": 31.0})):
        d = ydoc(code, name, lat, ear)
        publish.write_json(data / f"yields/{code}.json", d)
        man["yields"][code] = {"path": f"yields/{code}.json", "as_of": d["as_of"], "name": name}
    publish.write_json(data / "manifest.json", man)
    publish.write_json(data / "status.json", {"schema_version": 1, "sources": {}})
    # nothing attempted (only=[]): the job republishes, and the takeaways come from the published files of every country
    job.run({"countries": ["aa", "tr"], "takeaways_exclude_from_moves": ["tr"]}, None, today=date(2026, 12, 5), data_dir=data,
            work_dir=tmp_path / "work", only=["zz"], universe=prod)
    d = publish.read_json(data / "takeaways/fixed-income/yield-curve.json")
    cards = d["blocks"][0]["cards"]
    assert [c["id"] for c in cards] == ["yield-curve", "yield-moves"]
    assert texts(cards[0])[0] == f"Newly inverted: Ayland {M}0.10 (from +0.10)." and texts(cards[0])[1] == f"Still inverted: Turkey {M}10.00."
    assert cards[1]["notes"][0]["text"].endswith("Turkey is left out of the moves.")
    assert json.loads((data / "manifest.json").read_text())["takeaways"]["fixed-income/yield-curve"]["topic"] == "yield-curve"


# ---- cross-check: the real local feed ------------------------------------------------------------------------------------------
def test_X1_every_takeaway_in_data_local_matches_the_published_data():
    d = ROOT / "data-local"
    man = publish.read_json(d / "manifest.json")
    if not man or not man.get("takeaways"):
        pytest.skip("no takeaways in data-local yet (run the markets, pe and yields jobs into data-local)")
    read = lambda rel: publish.read_json(d / rel)  # noqa: E731
    checked = 0
    for key, e in man["takeaways"].items():
        doc = read(e["path"])
        assert doc is not None, key
        if doc.get("stale_reason") == "validation_failed":          # kept from an earlier run on purpose: its numbers are the old ones
            continue
        tk.validate_doc(doc, read)
        for b in doc["blocks"]:
            for c in b["cards"]:
                for ln in c["lines"]:
                    for p in ln["parts"]:
                        if "num" in p:
                            checked += 1
                            assert p["num"] == tk.FORMAT[p["src"]["k"]](tk.published_value(p["src"], read))
    assert checked > 0


# ---- added after the fresh-context review (8 Dec 2026) ---------------------------------------------------------------------------
def test_P6_ties_at_the_shown_precision_are_broken_by_name():
    f = tk.rule_performance([row("z", "Zeta", 1.2349), row("a", "Alpha", 1.2341), row("m", "Mike", -3.0)])
    assert [c["label"] for c in f["best"]] == ["Alpha", "Zeta"]


def test_T5_rsi_thresholds_and_order_use_the_rsi_as_shown():
    rows = [row("a", "Alpha", 0.0), row("b", "Bravo", 0.0), row("c", "Charlie", 0.0), row("d", "Delta", 0.0)]
    c = tk.technicals_card(section(rows), ind({"a": 70.03, "b": 29.97, "c": 70.06, "d": 70.14}))
    assert texts(c) == ["Overbought (RSI above 70): Charlie 70.1, Delta 70.1.", "Oversold (RSI below 30): none."]


def test_Y7_a_stale_country_with_the_exclusion_list_and_a_country_in_both_lists():
    docs = [ydoc("aa", "Ayland", {"3M": 4.30, "5Y": 3.80}, {"3M": 4.00, "5Y": 4.00}),           # +30 at 3M and -20 at 5Y: in both lists
            ydoc("bb", "Beeland", {"3M": 9.0}, {"3M": 1.0}, stale=True),                         # stale: left out, named
            ydoc("ru", "Russia", {"3M": 20.0}, {"3M": 10.0})]                                     # excluded by the config list
    c = tk.yield_cards(docs)[1]
    assert texts(c) == ["Biggest rises: Ayland 3M +30 bp.", f"Biggest falls: Ayland 5Y {M}20 bp."]
    assert [n["text"] for n in c["notes"]] == ["Latest curve against the curve one month earlier, at 3M, 1Y, 3Y and 5Y; one tenor per country. "
                                               "Russia is left out of the moves.", "Left out: Beeland (stale)."]


def test_G3_a_name_from_another_section_a_wrong_count_or_a_wrong_tenor_is_rejected(tmp_path):
    read = _published(tmp_path)
    good = tk.doc("p", "performance", [{"section": "s", "cards": [tk.performance_card(read("sections/s.json"))]}], "x")
    other = json.loads(json.dumps(good))
    other["blocks"][0]["section"] = "t"                                   # the same names, shown under another block
    with pytest.raises(validate.ValidationError, match="not in the data of the block"):
        tk.validate_doc(other, read)
    names = ["Alpha", "Bravo", "Charlie", "Delta", "Echo", "Foxtrot", "Golf"]
    sec = {**section([row(n.lower(), n, 0.0) for n in names]), "title": "S", "lookbacks": ["1W"]}
    publish.write_json(tmp_path / "sections/s.json", sec)
    publish.write_json(tmp_path / "indicators/s.json", ind({n.lower(): 80.0 for n in names}))
    tech = tk.doc("p", "technicals", [{"section": "s", "cards": [tk.technicals_card(sec, read("indicators/s.json"))]}], "x")
    tk.validate_doc(tech, read)
    bad = json.loads(json.dumps(tech))
    ln = bad["blocks"][0]["cards"][0]["lines"][0]
    more = next(p for p in ln["parts"] if p.get("src", {}).get("k") == "more")
    more["num"], more["value"] = "+3", 3
    ln["text"] = "".join(tk.part_text(p) for p in ln["parts"])
    with pytest.raises(validate.ValidationError, match="differs from the published"):
        tk.validate_doc(bad, read)
    for code, lat, ear in (("aa", {"5Y": 3.45}, {"5Y": 3.0}),):
        publish.write_json(tmp_path / f"yields/{code}.json", ydoc(code, "Ayland", lat, ear))
    y = tk.doc("fixed-income", "yield-curve", [{"section": "yields", "cards": tk.yield_cards([read("yields/aa.json")], exclude=[])}], "x")
    tk.validate_doc(y, read)
    bad = json.loads(json.dumps(y))
    ln = bad["blocks"][0]["cards"][1]["lines"][0]
    i = next(i for i, p in enumerate(ln["parts"]) if p.get("src", {}).get("k") == "bp")
    assert ln["parts"][i - 1] == {"t": " 5Y "}
    ln["parts"][i - 1]["t"] = " 3Y "
    ln["text"] = "".join(tk.part_text(p) for p in ln["parts"])
    with pytest.raises(validate.ValidationError, match="tenor"):
        tk.validate_doc(bad, read)


def test_G4_an_index_outside_the_blocks_selector_is_rejected(tmp_path):
    for d in (pedoc("a", "Alpha", 20, 30), pedoc("b", "Bravo", 20, 10)):
        publish.write_json(tmp_path / f"pe/{d['slug']}.json", d)
    read = lambda rel: publish.read_json(tmp_path / rel)  # noqa: E731
    v = tk.doc("p", "valuation", [{"section": "s", "cards": [tk.valuation_card([read("pe/a.json"), read("pe/b.json")])]}], "x")
    tk.validate_doc(v, read, {"s": {"a", "b"}})
    with pytest.raises(validate.ValidationError, match="not in the data of the block"):
        tk.validate_doc(v, read, {"s": {"a"}})


def test_J4_a_crash_in_the_rules_never_stops_the_job_and_keeps_the_previous_takeaways_stale(tmp_path, monkeypatch):
    prod = _prod()
    today = date(2026, 11, 6)
    run = lambda: markets.run(prod, lambda t: __import__("test_universe")._bars(t, today), today=today,  # noqa: E731
                              now=datetime(2026, 11, 6, 22, 40, tzinfo=timezone.utc), data_dir=tmp_path / "data", work_dir=tmp_path / "work",
                              sleep=lambda s: None)
    run()
    before = json.loads((tmp_path / "data/manifest.json").read_text())["takeaways"]

    def boom(*a, **k):
        raise KeyError("an odd published file")
    monkeypatch.setattr(tk, "markets_docs", boom)
    res = run()                                                            # the job still publishes its sections
    assert any("takeaways not built: KeyError" in n for n in res["takeaways"])
    after = json.loads((tmp_path / "data/manifest.json").read_text())["takeaways"]
    assert set(after) == set(before)
    d = publish.read_json(tmp_path / "data" / after["fx/performance"]["path"])
    assert d["stale"] and d["blocks"][0]["cards"][0]["stale_reason"] == "validation_failed"


def test_X2_data_local_with_a_manifest_must_have_takeaways():
    m = publish.read_json(ROOT / "data-local" / "manifest.json")
    if not m:
        pytest.skip("no data-local folder")
    assert m.get("takeaways"), "data-local has a manifest but no takeaways: run the markets, pe and yields jobs into data-local"
