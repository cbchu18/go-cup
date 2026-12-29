"""Download league data from the public Fleaflicker API and save data/league.json.

No login or password is needed: the league endpoints only take a league id.
Run:  python scripts/fetch_data.py
"""
import json, sys, time, urllib.parse, urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import normalize

ROOT = Path(__file__).resolve().parent.parent
BASE = "https://www.fleaflicker.com/api/"
DELAY = 0.3          # seconds between requests, to be polite
MAX_PAGES = 80


def get(endpoint, **params):
    url = BASE + endpoint + "?" + urllib.parse.urlencode(params)
    last = None
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "go-cup-league-site/1.0"})
            with urllib.request.urlopen(req, timeout=30) as r:
                data = json.loads(r.read().decode("utf-8"))
            time.sleep(DELAY)
            return data
        except Exception as e:               # network hiccup or temporary server error
            last = e
            time.sleep(2 * (attempt + 1))
    raise RuntimeError("Fleaflicker request failed: %s (%s)" % (url, last))


def fetch_all(cfg, fetch=get):
    base = dict(sport=cfg["sport"], league_id=cfg["league_id"])
    season = cfg["season"]

    # standings, and a check that every team has a manager name in config.json
    standings = normalize.standings(fetch("FetchLeagueStandings", season=season, **base))
    known = {int(k) for k in cfg["teams"]}
    missing = [s for s in standings if s["team_id"] not in known]
    if missing:
        raise SystemExit("config.json has no manager name for team(s): " +
                         ", ".join("%s (id %s, owner %s)" % (m["name"], m["team_id"], m["owner"]) for m in missing))

    # week boundaries and the current week come from the scoreboard responses
    first = fetch("FetchLeagueScoreboard", season=season, **base)
    periods = normalize.periods(first)
    real = {p["week"]: p["start"] for p in periods if p["start"] is not None}
    now = next((p["week"] for p in periods if p["now"]), None)
    current = now or int(first["schedulePeriod"]["ordinal"])      # the default scoreboard is the current week
    games = []
    for p in periods:
        if p["week"] > current:
            break
        raw = first if first["schedulePeriod"]["ordinal"] == p["week"] else \
            fetch("FetchLeagueScoreboard", season=season, scoring_period=p["week"], **base)
        for q in normalize.periods(raw):                          # any response may carry the real start times
            if q["start"] is not None:
                real.setdefault(q["week"], q["start"])
        games += normalize.scoreboard(raw)
    for p in periods:
        p["start"] = real.get(p["week"])
    periods = normalize.fill_starts(periods, season)

    # transactions: newest first, 30 per page; stop at the start of this season
    since = int(datetime.fromisoformat(cfg["transactions_since"]).replace(tzinfo=timezone.utc).timestamp() * 1000)
    txs, offset = [], 0
    for _ in range(MAX_PAGES):
        raw = fetch("FetchLeagueTransactions", result_offset=offset, **base)
        page = normalize.transactions(raw)
        txs += [t for t in page if t["t"] >= since]
        offset = raw.get("resultOffsetNext")
        if not page or offset is None or any(t["t"] < since for t in page):
            break

    # players, best season total first, until each position has three rostered players
    players, offset = [], 0
    for _ in range(MAX_PAGES):
        raw = fetch("FetchPlayerListing", sort="SORT_SEASON_TOTAL", sort_season=season,
                    result_offset=offset, **base)
        players += normalize.players(raw)
        offset = raw.get("resultOffsetNext")
        owned = {}
        for p in players:
            if p["owner"] in known:
                owned[p["pos"]] = owned.get(p["pos"], 0) + 1
        if all(owned.get(pos, 0) >= 3 for pos in ("QB", "RB", "WR", "TE", "K", "D/ST")) or offset is None:
            break

    return {"fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "season": season, "current_week": current, "periods": periods,
            "standings": standings, "games": games, "transactions": txs, "players": players}


def fetch_boxscores(cfg, games, cache, fetch=get):
    """Add a compact box score for each final game not in the cache. Returns (cache, notes)."""
    base = dict(sport=cfg["sport"], league_id=cfg["league_id"])
    notes = []
    for g in games:
        if not g.get("final") or not g.get("id") or (g["id"] in cache and cache[g["id"]].get("v") == normalize.BOX_VERSION):
            continue
        try:
            box = normalize.boxscore(fetch("FetchLeagueBoxscore", fantasy_game_id=g["id"], scoring_period=g["week"], **base))
        except Exception as e:                      # one bad game should not stop the weekly update
            notes.append("box score skipped for game %s: %s" % (g["id"], str(e)[:60]))
            continue
        box["week"] = g["week"]
        cache[g["id"]] = box
    return cache, notes


def starter_total(raw):
    """Points scored by the starting lineup in a FetchRoster response. None if it has no starters."""
    slots = [s for g in raw.get("groups", []) if g.get("group") == "START" for s in g.get("slots", [])]
    players = [s["leaguePlayer"] for s in slots if (s.get("leaguePlayer") or {}).get("proPlayer")]
    return round(sum(normalize._pts(p)[0] for p in players), 2) if players else None


def fetch_idle(cfg, league, cache, fetch=get):
    """Weekly scores for teams with no matchup (late playoff weeks). Their lineups still count for the weekly high."""
    base = dict(sport=cfg["sport"], league_id=cfg["league_id"])
    season = int(league["season"])
    everyone = [r["team_id"] for r in league["standings"]]
    saved, notes = 0, []
    weeks = {}
    for g in league["games"]:
        weeks.setdefault(g["week"], []).append(g)
    for week, games in sorted(weeks.items()):
        if not all(g.get("final") for g in games):
            continue
        playing = {g[side] for g in games for side in ("home", "away")}
        idle = [t for t in everyone if t not in playing]
        if not idle:
            continue

        def lineup(team):
            return starter_total(fetch("FetchRoster", season=season, team_id=team, scoring_period=week, **base))
        # check the method against a team whose official score is known before trusting it
        test = games[0]
        got = lineup(test["home"])
        if got is None or abs(got - test["home_score"]) > 1:
            notes.append("week %d idle scores not saved: lineup adds to %s, official score is %s" % (week, got, test["home_score"]))
            continue
        row = cache.setdefault("idle-%d-%d" % (season, week), {})
        for team in idle:
            total = lineup(team)
            if total is not None:
                row[str(team)] = total
                saved += 1
    return saved, notes


def fetch_preview(cfg, league, cache, fetch=get):
    """Snapshot both rosters for the coming week's games. Only taken while nobody has scored yet."""
    base = dict(sport=cfg["sport"], league_id=cfg["league_id"])
    week = league["current_week"]
    games = [g for g in league["games"] if g["week"] == week and g.get("id")]
    if not games or any(g.get("final") or g.get("home_score") or g.get("away_score") for g in games):
        return 0
    boxes = {}
    for g in games:
        box = normalize.boxscore(fetch("FetchLeagueBoxscore", fantasy_game_id=g["id"], scoring_period=week, **base))
        if any(t["total"] for t in box["teams"].values()) or not all(t["starters"] for t in box["teams"].values()):
            return 0
        boxes[g["id"]] = box
    taken = datetime.now(timezone.utc).isoformat(timespec="seconds")
    cache["preview-%d-%d" % (int(league["season"]), week)] = dict(taken=taken, games=boxes)
    return len(boxes)


def fetch_bids(cfg, fetch=get):
    """Every resolved waiver claim with how much competition it had. Losing bidders are not saved."""
    since = datetime.strptime(cfg["transactions_since"], "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000
    claims, offset = [], 0
    for _ in range(100):                              # 30 items a page; stop well before anything runs away
        params = dict(sport=cfg["sport"], league_id=cfg["league_id"])
        if offset:
            params["result_offset"] = offset
        raw = fetch("FetchLeagueActivity", **params)
        for it in raw.get("items", []):
            tr = it.get("transaction") or {}
            teams = tr.get("waiverResolutionTeams")
            if not teams:
                continue
            valid = [w for w in teams if not w.get("invalidationReason")]
            lost = [int(w.get("bid") or 0) for w in valid if w.get("loser")]
            p = (tr.get("player") or {}).get("proPlayer") or {}
            claims.append(dict(t=int(it["timeEpochMilli"]), player=p.get("nameFull", ""), pos=p.get("position", ""),
                               team=(tr.get("team") or {}).get("id"), bid=int(tr.get("bidAmount") or 0),
                               bids=1 + len(lost), next=max(lost) if lost else None))
        following = raw.get("resultOffsetNext")
        older = any(int(it["timeEpochMilli"]) < since for it in raw.get("items", []))
        if older or not following or following <= offset:
            break
        offset = following
    return [c for c in claims if c["t"] >= since]


def main():
    cfg = json.loads((ROOT / "config.json").read_text())
    cfg.setdefault("transactions_since", "%d-02-10" % cfg["season"])
    league = fetch_all(cfg)
    (ROOT / "data").mkdir(exist_ok=True)
    (ROOT / "data" / "league.json").write_text(json.dumps(league, separators=(",", ":")))
    bp = ROOT / "data" / "boxscores.json"
    cache = json.loads(bp.read_text()) if bp.exists() else {}
    cache, notes = fetch_boxscores(cfg, league["games"], cache)
    for g in league["games"]:          # tag each box score with its season, so old ones stay usable in later years
        if g.get("id") in cache:
            cache[g["id"]].setdefault("season", int(league["season"]))
    try:                                              # bids are a bonus: never fail the weekly update over them
        claims = fetch_bids(cfg)
        if claims:
            cache["bids-%d" % int(league["season"])] = dict(claims=claims)
        print("Waiver claims with bids: %d" % len(claims))
    except Exception as e:
        print("waiver bids skipped: %s" % str(e)[:80])
    try:
        saved, idle_notes = fetch_idle(cfg, league, cache)
        print("Scores for teams without a matchup: %d" % saved)
        for note in idle_notes:
            print(note)
    except Exception as e:
        print("idle team scores skipped: %s" % str(e)[:80])
    try:
        print("Roster snapshot: %d games" % fetch_preview(cfg, league, cache))
    except Exception as e:
        print("roster snapshot skipped: %s" % str(e)[:80])
    bp.write_text(json.dumps(cache, separators=(",", ":")))
    print("Box scores saved: %d games (%d notes)" % (len(cache), len(notes)))
    for n in notes[:10]:
        print(n)
    print("Saved %d standings rows, %d games, %d transactions, %d players (current week %d)" % (
        len(league["standings"]), len(league["games"]), len(league["transactions"]),
        len(league["players"]), league["current_week"]))


if __name__ == "__main__":
    main()
