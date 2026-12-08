"""P/E plausibility check (8 Dec 2026): a provisional current month more than 25% away from the previous month, or a completed month
more than 25% away from the value published for it last time, is held back (chart, averages, takeaways) and listed in status.json.
The four cases are the source's provisional December 2026 values seen on 8 Dec 2026."""
import json
from datetime import date, datetime, timezone

import pytest
import yaml

from conftest import FIX, ROOT, seed_markets
from dashjobs import pe, publish, takeaways as tk, worldperatio as w

# (slug, November 2026 as published, the source's provisional December 2026) - the real values of 8 Dec 2026
TODAY_CASES = [("brazil", 10.7987, 0.2541), ("emerging-markets", 14.4137, 4.3297),
               ("south-korea", 10.9453, 6.6539), ("taiwan", 27.8007, 20.7224)]


def months(end: str, n: int) -> list[str]:
    y, m = int(end[:4]), int(end[5:7])
    out = []
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    return out[::-1]


def series(end: str, values_tail: list[float], n: int = 240, base: float = 12.0) -> list[tuple[str, float]]:
    ms = months(end, n)
    vals = [base] * (n - len(values_tail)) + list(values_tail)
    return list(zip(ms, vals))


@pytest.mark.parametrize("slug,nov,dec", TODAY_CASES)
def test_H1_todays_four_provisional_december_values_are_held_back(slug, nov, dec):
    raw = series("2026-12", [nov, dec])
    published = [list(p) for p in raw[:-1]]                       # last week's file ends in November with the same value
    out, held = w.hold_back(raw, published, "2026-12", 25)
    assert out == raw[:-1] and out[-1] == ("2026-11", nov)
    assert held == [{"month": "2026-12", "value": dec, "reference": nov, "reference_month": "2026-11",
                     "change_pct": round((dec / nov - 1) * 100, 1), "kind": "provisional_current_month", "kept": None}]


def test_H2_a_normal_month_is_kept_and_exactly_25_percent_is_kept():
    for nov, dec in ((22.0, 22.1), (20.0, 25.0), (20.0, 15.0)):
        raw = series("2026-12", [nov, dec])
        assert w.hold_back(raw, [list(p) for p in raw[:-1]], "2026-12", 25) == (raw, [])
    raw = series("2026-12", [20.0, 25.02])                          # just over: held
    assert w.hold_back(raw, None, "2026-12", 25)[1][0]["kind"] == "provisional_current_month"


def test_H3_a_completed_month_revised_by_more_than_25_percent_keeps_the_published_value():
    published = [list(p) for p in series("2026-11", [8.1779, 8.0569])]          # November published while provisional
    raw = series("2026-12", [8.1779, 10.7987, 8.2])                              # November completed, +34%; December near the kept Nov
    out, held = w.hold_back(raw, published, "2026-12", 25)
    assert out[-2] == ("2026-11", 8.0569) and out[-1] == ("2026-12", 8.2)
    assert [h["kind"] for h in held] == ["revised_completed_month"] and held[0]["kept"] == 8.0569 and held[0]["value"] == 10.7987


def test_H3b_the_current_month_is_compared_with_the_previous_month_as_published():
    published = [list(p) for p in series("2026-11", [8.0, 8.0])]
    raw = series("2026-12", [8.0, 12.0, 12.1])                                   # Nov revised +50% (held), Dec 12.1 is +51% on 8.0
    out, held = w.hold_back(raw, published, "2026-12", 25)
    assert out[-1] == ("2026-11", 8.0) and [h["kind"] for h in held] == ["revised_completed_month", "provisional_current_month"]
    raw = series("2026-12", [8.0, 9.0, 9.1])                                     # a +12.5% revision is accepted
    assert w.hold_back(raw, published, "2026-12", 25) == (raw, [])


def test_H4_a_month_held_back_while_provisional_is_checked_again_once_complete():
    published = [list(p) for p in series("2026-11", [10.7987])]                  # December was held back, never published
    raw = series("2027-01", [10.7987, 0.30, 10.5])                               # January run: December completed, still 0.30
    out, held = w.hold_back(raw, published, "2027-01", 25)
    assert out[-1] == ("2026-11", 10.7987)
    assert [(h["month"], h["kind"]) for h in held] == [("2026-12", "new_month"), ("2027-01", "after_held_month")]
    fixed = series("2027-01", [10.7987, 10.2, 10.5])                             # the source corrects December: both published
    assert w.hold_back(fixed, published, "2027-01", 25) == (fixed, [])


def test_H5_no_previous_file_still_checks_the_provisional_month_and_older_history_is_not_judged():
    raw = series("2026-12", [30.0, 10.0, 10.2, 0.2541])                          # an old jump in history: not checked (no reference)
    out, held = w.hold_back(raw, None, "2026-12", 25)
    assert out == raw[:-1] and [h["month"] for h in held] == ["2026-12"]
    done = series("2026-11", [10.0, 0.2541])                                     # last point is not the current month: nothing to do
    assert w.hold_back(done, None, "2026-12", 25) == (done, [])


def test_H6_the_threshold_is_a_config_setting_in_the_production_config():
    cfg = yaml.safe_load((ROOT / "config" / "pe_index_map.yaml").read_text(encoding="utf-8"))
    assert cfg["max_month_change_pct"] == 25
    raw = series("2026-12", [27.8007, 20.7224])                                  # Taiwan, -25.5%: kept with a 30% threshold
    assert w.hold_back(raw, None, "2026-12", 30) == (raw, [])


def _html(points: list[tuple[str, float]]) -> str:
    return "<script>detailPE_data = [" + "".join(f"[Date.UTC({ym[:4]}, {int(ym[5:]) - 1}, 1),{v:.4f}]," for ym, v in points) + "];</script>"


def test_H7_the_job_holds_the_point_back_from_the_file_the_averages_and_the_takeaways_and_lists_it_in_status(tmp_path, cfg, pe_cfg):
    universe = seed_markets(tmp_path, cfg)
    prod_tk = yaml.safe_load((ROOT / "config" / "universe.yaml").read_text(encoding="utf-8"))["takeaways"]
    universe = {**universe, "takeaways": {**prod_tk, "pages": ["us-majors-factors"],
                                          "valuation": {"us-majors": {"page": "us-majors-factors"}}}}
    pe_map = {**pe_cfg, "max_month_change_pct": 25,
              "indices": [{"slug": "brazil", "name": "MSCI Brazil", "url": "u-br", "pages": ["us-majors-factors"], "group": "G"},
                          {"slug": "normal", "name": "Normal", "url": "u-no", "pages": ["us-majors-factors"], "group": "G"}]}
    nov = {"u-br": series("2026-11", [10.5, 10.7987], base=10.0), "u-no": series("2026-11", [20.0, 21.0], base=20.0)}
    kw = dict(data_dir=tmp_path / "data", work_dir=tmp_path / "work", sleep=lambda s: None, universe=universe)
    pe.run(pe_map, lambda u: _html(nov[u]), today=date(2026, 11, 28), now=datetime(2026, 11, 28, 3, 7, tzinfo=timezone.utc), **kw)
    dec = {"u-br": nov["u-br"] + [("2026-12", 0.2541)], "u-no": nov["u-no"] + [("2026-12", 21.5)]}
    res = pe.run(pe_map, lambda u: _html(dec[u]), today=date(2026, 12, 8), now=datetime(2026, 12, 8, 3, 7, tzinfo=timezone.utc), **kw)
    read = lambda rel: publish.read_json(tmp_path / "data" / rel)  # noqa: E731
    br, no = read("pe/brazil.json"), read("pe/normal.json")
    assert br["last_point"] == "2026-11" and br["series"][-1] == ["2026-11", 10.7987] and br["stale"] is False
    assert br["avg_10y"] == w.averages([tuple(p) for p in nov["u-br"]])[0]       # December is not in the averages
    assert no["last_point"] == "2026-12" and no["series"][-1] == ["2026-12", 21.5]
    st = read("status.json")["sources"]["worldperatio"]
    assert st["held_back"] == res["held_back"] == [{"slug": "brazil", "name": "MSCI Brazil", "month": "2026-12", "value": 0.2541,
                                                    "reference": 10.7987, "reference_month": "2026-11", "change_pct": -97.6,
                                                    "kind": "provisional_current_month", "kept": None}]
    assert st["max_month_change_pct"] == 25 and st["ok"] is True and st["stale"] is False and st["failed"] == []
    val = read("takeaways/us-majors-factors/valuation.json")
    tk.validate_doc(val, read)
    text = json.dumps(val, ensure_ascii=False)
    assert "0.3" not in text and "0.2541" not in text
    card = val["blocks"][0]["cards"][0]
    items = card["facts"]["above"] + card["facts"]["below"]
    assert {i["id"]: i["month"] for i in items} == {"brazil": "2026-11", "normal": "2026-12"}
    assert "MSCI Brazil 10.8 (" in " ".join(ln["text"] for ln in card["lines"]) and ", Nov 2026)" in " ".join(ln["text"] for ln in card["lines"])


@pytest.mark.parametrize("slug,nov,dec", TODAY_CASES)
def test_H1b_held_back_even_when_last_weeks_file_already_has_the_bad_point(slug, nov, dec):
    raw = series("2026-12", [nov, dec])
    out, held = w.hold_back(raw, [list(p) for p in raw], "2026-12", 25)           # the live files of 6 Dec 2026 hold December
    assert out == raw[:-1] and [h["kind"] for h in held] == ["provisional_current_month"]
