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
    raw = {"eligibleSchedulePeriods": [{"ordinal": 1}, {"ordinal": 2, "startEpochMilli": "1788861600000"},
                                      {"ordinal": 3}, {"ordinal": 4, "startEpochMilli": "1789466400000", "isNow": True}]}
    p = normalize.periods(raw)
    assert [x["week"] for x in p] == [1, 2, 3, 4] and p[0]["start"] is None and p[3]["now"], p
    f = normalize.fill_starts(p)
    assert f[0]["start"] == 1788861600000 - 7 * 86400000 and f[2]["start"] == 1788861600000 + 7 * 86400000, f
    assert [x["start"] for x in normalize.fill_starts([{"week": 1, "start": None, "now": False}])] == [0]
    # transactions: a bid is read when present, absent otherwise
    tx = normalize.transactions({"items": [
        {"timeEpochMilli": "5", "transaction": {"type": "TRANSACTION_CLAIM", "bidAmount": 12, "player": {"proPlayer": {"nameFull": "A B"}}, "team": {"id": 1}}},
        {"timeEpochMilli": "4", "transaction": {"type": "TRANSACTION_CLAIM", "player": {"proPlayer": {"nameFull": "C D"}}, "team": {"id": 1}}}]})
    assert tx[0]["bid"] == 12 and tx[1]["bid"] is None, tx
    print("missing start-time check passed")


_missing_start_test()


def _history_scores_test():
    import fetch_history
    fx = json.loads((ROOT / "tests" / "fixtures" / "scoreboard_14.json").read_text())
    def fake(endpoint, **k):
        assert endpoint == "FetchLeagueScoreboard"
        if k["season"] == 2009:
            raise RuntimeError("HTTP 404")
        raw = dict(fx); raw["schedulePeriod"] = {"ordinal": k["scoring_period"]}
        return raw
    cfg = {"sport": "NFL", "league_id": 1}
    out, notes = fetch_history.fetch_scores(cfg, {"2009": [], "2010": []}, fake, pause=0)
    assert "2009" not in out and notes, notes
    wk = out["2010"]
    assert len(wk) == 17 and len(wk["3"]) == 6 and len(wk["3"][0]) == 5, {k: len(v) for k, v in wk.items()}
    # a re-run keeps weeks it already has and only fetches the missing ones
    calls = []
    def counting(endpoint, **k):
        calls.append(k["scoring_period"])
        return fake(endpoint, **k)
    prior = {"2010": {str(w): [[1, 2, 100.0, 90.0, ""]] for w in range(1, 17)}}
    out2, _ = fetch_history.fetch_scores(cfg, {"2010": []}, counting, existing=prior, pause=0)
    assert set(calls) <= {1, 17, 18}, calls                   # only week 1 (to learn the weeks) and the empty ones
    assert out2["2010"]["5"] == [[1, 2, 100.0, 90.0, ""]] and len(out2["2010"]) == 17
    print("history score fetch check passed")


_history_scores_test()


def _boxscore_test():
    import normalize
    fx = ROOT / "tests" / "fixtures" / "boxscore.json"
    if not fx.exists():
        print("box score check skipped (tests/fixtures/boxscore.json not uploaded)")
        return
    raw = json.loads(fx.read_text())
    b = normalize.boxscore(raw)
    away, home = b["teams"]["678346"], b["teams"]["678487"]
    assert away["waves"] == [113.8, 5.0, 0.0, 0.0] and abs(away["total"] - 118.8) < 0.01, away["waves"]
    assert home["waves"] == [82.0, 0.0, 16.6, 0.0] and abs(home["total"] - 98.6) < 0.01, home["waves"]
    assert away["optimum"] == 141.1 and home["optimum"] == 103.9
    assert len(away["starters"]) == 9 and len(away["bench"]) == 5      # injured-reserve slot is ignored
    assert away["ir"][0][2] == ["IR", "Hamstring", "OUT"] and any(r[3] == ["IRD", "Ankle", "OUT"] and r[4] == 1 for r in away["bench"]) and b["v"] == normalize.BOX_VERSION
    calls = []
    def fake(endpoint, **k):
        calls.append(k["fantasy_game_id"])
        if k["fantasy_game_id"] == "bad":
            raise RuntimeError("HTTP 500")
        return raw
    games = [dict(id="58972512", week=14, final=True), dict(id="bad", week=14, final=True),
             dict(id="x", week=15, final=False), dict(id="old", week=3, final=True)]
    cache, notes = fetch_data.fetch_boxscores({"sport": "NFL", "league_id": 1}, games, {"old": {"v": normalize.BOX_VERSION}}, fake)
    assert set(cache) == {"old", "58972512"} and calls == ["58972512", "bad"] and len(notes) == 1, (cache.keys(), calls, notes)
    # a version-1 cached game is fetched again so it gains the injury fields
    c2, n2 = fetch_data.fetch_boxscores({"sport": "NFL", "league_id": 1}, [dict(id="58972512", week=14, final=True)], {"58972512": {"id": "x"}}, fake)
    assert c2["58972512"]["v"] == normalize.BOX_VERSION
    print("box score checks passed")


_boxscore_test()

def _calendar_fallback_test():
    import normalize, datetime as dt
    p = normalize.fill_starts([{"week": w, "start": 0, "now": False} for w in (1, 2, 17)], 2026)
    d = dt.datetime.fromtimestamp(p[0]["start"] / 1000, dt.timezone.utc)
    assert (d.year, d.month, d.day, d.hour, d.weekday()) == (2026, 9, 8, 10, 1), d
    assert p[1]["start"] - p[0]["start"] == 7 * 86400000 and p[0]["start"] == 1788861600000, p
    print("calendar fallback check passed")


_calendar_fallback_test()


def _keepers_test():
    import keepers
    names = {1: "Ann A.", 2: "Bob B."}
    box = {"1": {"week": 1, "teams": {
        "1": {"starters": [["Pat Aa", "QB", 20.0, 1, 0, 0], ["Ray Bb", "RB", 10.0, 1, 0, 0]], "bench": [["Cal Cc", "WR", 4.0, 0, 0]], "ir": []},
        "2": {"starters": [["Dan Dd", "TE", 8.0, 1, 0, 0]], "bench": [["Eli Ee", "K", 6.0, 0, 0]], "ir": []}}}}
    draft = [{"manager": "Ann A.", "pos": "QB", "player": "Pat Aa", "nfl": "X", "price": "20"},
             {"manager": "Ann A.", "pos": "RB", "player": "Ray Bb", "nfl": "X", "price": "40"},
             {"manager": "Bob B.", "pos": "TE", "player": "Dan Dd", "nfl": "X", "price": "3"}]
    tx = [["Bob B.", "Waiver", 2, "Pat Aa", "QB", 5, 1], ["Ann A.", "Waiver", 3, "Dan Dd", "TE", 25, 2],
          ["Ann A.", "Free Agent", 4, "Cal Cc", "WR", None, 3], ["Bob B.", "Waiver", 5, "Eli Ee", "K", 0, 4]]
    k = keepers.build({}, names, box, draft, tx)
    assert k["ready"] and k["limit"] == 2 and k["cap"] == 200
    by = {r["name"]: r for t in k["teams"].values() for r in t["players"]}
    assert (by["Pat Aa"]["value"], by["Pat Aa"]["price"]) == (20, 30)      # drafted higher than the later $5 bid
    assert (by["Ray Bb"]["value"], by["Ray Bb"]["price"]) == (40, 50)      # an earlier keeper price carries forward
    assert (by["Dan Dd"]["value"], by["Dan Dd"]["price"]) == (25, 35)      # a bigger winning bid on a drafted player wins
    assert (by["Cal Cc"]["value"], by["Cal Cc"]["price"]) == (1, 11)       # undrafted pickup
    assert (by["Eli Ee"]["value"], by["Eli Ee"]["price"]) == (1, 11)       # a $0 claim is still the $1 minimum
    assert keepers.build({}, names, {}, draft, tx) == {"ready": False}
    print("keeper checks passed")


_keepers_test()
