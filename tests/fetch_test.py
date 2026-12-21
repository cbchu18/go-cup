"""Offline check of the fetch and normalize code, using saved API responses (no network)."""
import json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import fetch_data

FX = ROOT / "tests" / "fixtures"
load = lambda n: json.loads((FX / n).read_text())
calls = []

def fake(endpoint, **p):
    calls.append((endpoint, p.get("scoring_period"), p.get("result_offset")))
    if endpoint == "FetchLeagueStandings":
        return load("standings.json")
    if endpoint == "FetchLeagueScoreboard":
        w = p.get("scoring_period")
        if w is None:
            return load("scoreboard_current.json")
        sb = load("scoreboard_14.json")
        sb["schedulePeriod"]["ordinal"] = w
        if w != 14:
            sb["games"] = []
        return sb
    if endpoint == "FetchLeagueTransactions":
        page = load("transactions_page.json")
        if p.get("result_offset"):
            page = {"items": [], "resultOffsetNext": None}
        return page
    if endpoint == "FetchPlayerListing":
        page = load("players_page.json")
        if p.get("result_offset"):
            page = {"players": [], "resultOffsetNext": None}
        return page
    raise AssertionError(endpoint)

cfg = json.loads((ROOT / "config.json").read_text())
out = fetch_data.fetch_all(cfg, fetch=fake)

st = out["standings"]
assert [s["rank"] for s in st] == list(range(1, 13)), "standings order"
assert st[0]["team_id"] == 684786 and (st[0]["wins"], st[0]["losses"]) == (11, 3) and st[0]["pf"] == 1701.65
assert out["current_week"] == 15 and len(out["periods"]) == 17
w14 = [g for g in out["games"] if g["week"] == 14]
assert len(w14) == 6 and max(max(g["home_score"], g["away_score"]) for g in w14) == 168.15 and min(min(g["home_score"], g["away_score"]) for g in w14) == 79.85
assert all(g["final"] for g in w14)
kinds = {t["kind"] for t in out["transactions"]}
assert {"ADD", "CLAIM", "DROP"} <= kinds, kinds
assert out["transactions"][0]["player"] == "Ted Hurst" and out["transactions"][0]["kind"] == "ADD"
burrow = out["players"][0]
assert burrow["name"] == "Joe Burrow" and abs(burrow["total"] - 353.85) < 0.01 and burrow["owner"] == 684786
# weeks 1-14 requested by number (week 15 came from the default call), transactions paged until a short page
assert sorted({c[1] for c in calls if c[0] == "FetchLeagueScoreboard" and c[1]}) == list(range(1, 15))
print("fetch/normalize checks passed:", len(out["games"]), "games,", len(out["transactions"]), "transactions,", len(out["players"]), "players")


def _missing_start_test():
    import normalize
    raw = {"eligibleSchedulePeriods": [{"ordinal": 1}, {"ordinal": 2, "startEpochMilli": "1000"},
                                      {"ordinal": 3}, {"ordinal": 4, "startEpochMilli": "9", "isNow": True}]}
    p = normalize.periods(raw)
    assert [x["week"] for x in p] == [1, 2, 3, 4], p
    assert p[0]["start"] == 0 and p[2]["start"] == 1000 + 7 * 86400000, p
    assert p[3]["now"] and all(isinstance(x["start"], int) for x in p)
    print("missing start-time check passed")


_missing_start_test()
