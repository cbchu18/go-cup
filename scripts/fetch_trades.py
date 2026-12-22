"""Download every completed trade and what each traded player scored afterwards.

Saves data/trades.json. Only team ids, player names and points are saved
(no Fleaflicker usernames or team nicknames).
Run from GitHub: Actions > "Fetch trade history" > Run workflow.
"""
import json, sys, time, datetime as dt
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fetch_data, normalize

ROOT = Path(__file__).resolve().parent.parent


def fetch_trades(cfg, fetch):
    base = dict(sport=cfg["sport"], league_id=cfg["league_id"], filter="TRADES_COMPLETED")
    out, offset, seen = [], 0, set()
    while offset is not None and len(seen) < 2000:
        raw = fetch("FetchTrades", result_offset=offset, **base)
        rows = raw.get("trades", [])
        for t in rows:
            if t["id"] in seen:
                continue
            seen.add(t["id"])
            when = int(t.get("approvedOn") or t["proposedOn"])
            d = dt.datetime.fromtimestamp(when / 1000, dt.timezone.utc)
            sides = []
            for s in t["teams"]:
                sides.append(dict(
                    team=s["team"]["id"],
                    got=[dict(id=p["proPlayer"]["id"], name=p["proPlayer"].get("nameFull", ""),
                              pos=p["proPlayer"].get("position", ""), weeks=[])
                         for p in s.get("playersObtained", [])],
                    released=[p["proPlayer"].get("nameFull", "") for p in s.get("playersReleased", [])],
                    picks=[[p.get("season"), (p.get("slot") or {}).get("round")] for p in s.get("picksObtained", [])]))
            out.append(dict(id=t["id"], t=when, season=d.year if d.month >= 3 else d.year - 1, sides=sides))
        nxt = raw.get("resultOffsetNext")
        offset = nxt if rows and nxt and nxt > offset else None
    return sorted(out, key=lambda r: r["t"])


def patient(fetch, pauses=(20, 60, 120), sleep=time.sleep):
    """Fleaflicker refuses requests that come too fast, so wait and ask again."""
    def ask(endpoint, **params):
        for wait in pauses:
            try:
                return fetch(endpoint, **params)
            except Exception:
                sleep(wait)
        return fetch(endpoint, **params)
    return ask


def lineup(raw):
    """{team_id: {player_id: [points, started]}} from one box score."""
    ids = {side: raw["game"][side]["id"] for side in ("away", "home")}
    out = {i: {} for i in ids.values()}
    for grp in raw.get("lineups", []):
        kind = grp.get("group")
        if kind not in ("START", None):
            continue
        for slot in grp.get("slots", []):
            for side, tid in ids.items():
                p = slot.get(side)
                if p and p.get("proPlayer"):
                    pts, _ = normalize._pts(p)
                    out[tid][p["proPlayer"]["id"]] = [round(pts, 2), 1 if kind == "START" else 0]
    return out


def add_points(cfg, trades, fetch, cache):
    """Fill in weekly points. `cache` keeps what was already downloaded, so a rerun only asks for gaps."""
    base = dict(sport=cfg["sport"], league_id=cfg["league_id"])
    traded = {p["id"] for t in trades for s in t["sides"] for p in s["got"]}
    weeks_c, games_c, box_c = (cache.setdefault(k, {}) for k in ("weeks", "games", "boxes"))
    notes = []

    def games_of(season, w):
        key = "%d:%d" % (season, w)
        if key in games_c:
            return games_c[key]
        raw = fetch("FetchLeagueScoreboard", season=season, scoring_period=w, **base)
        if str(season) not in weeks_c:
            weeks_c[str(season)] = [[p["week"], p["start"]] for p in normalize.fill_starts(normalize.periods(raw), season)]
        games = [[g["id"], g["home"], g["away"]] for g in normalize.scoreboard(raw) if g["final"]]
        if games:
            games_c[key] = games
        return games

    for season in sorted({t["season"] for t in trades}):
        mine = [t for t in trades if t["season"] == season]
        if str(season) not in weeks_c:
            try:
                games_of(season, 1)
            except Exception as e:
                notes.append("%d: no scoreboard (%s)" % (season, str(e)[-60:]))
                continue
        plist = weeks_c.get(str(season)) or []
        plist = plist or [[p["week"], p["start"]] for p in
                          normalize.fill_starts([dict(week=w, start=None) for w in range(1, 18)], season)]
        boxes = 0
        for w, start in plist:
            live = [t for t in mine if t["t"] < start + normalize.WEEK_MS]
            if not live or w > 18:
                continue
            try:
                games = games_of(season, w)
            except Exception as e:
                notes.append("%d week %d: no scoreboard (%s)" % (season, w, str(e)[-60:]))
                continue
            wanted = {s["team"] for t in live for s in t["sides"]}
            rosters = {}
            for gid, home, away in games:
                if home not in wanted and away not in wanted:
                    continue
                if gid not in box_c:
                    try:
                        got = lineup(fetch("FetchLeagueBoxscore", fantasy_game_id=gid, scoring_period=w, **base))
                    except Exception as e:
                        notes.append("%d week %d game %s: no box score (%s)" % (season, w, gid, str(e)[-60:]))
                        continue
                    if not any(got.values()):
                        continue
                    box_c[gid] = {str(t): {str(i): v for i, v in r.items() if i in traded} for t, r in got.items()}
                rosters.update(box_c[gid])
                boxes += 1
            for t in live:
                for s in t["sides"]:
                    for pl in s["got"]:
                        hit = rosters.get(str(s["team"]), {}).get(str(pl["id"]))
                        if hit:
                            pl["weeks"].append([w] + hit)
        print("%d: %d trades, %d box scores" % (season, len(mine), boxes))
    return notes


def main(fetch=fetch_data.get):
    cfg = json.loads((ROOT / "config.json").read_text())
    path = ROOT / "data" / "trades.json"
    cache = json.loads(path.read_text()).get("cache", {}) if path.exists() else {}
    fetch = patient(fetch)
    trades = fetch_trades(cfg, fetch)
    if not trades:
        raise SystemExit("No trades came back, so nothing was saved.")
    print("trades found:", len(trades))
    notes = add_points(cfg, trades, fetch, cache)
    (ROOT / "data").mkdir(exist_ok=True)
    path.write_text(json.dumps(dict(v=2, trades=trades, notes=notes, cache=cache), separators=(",", ":")))
    got = [p for t in trades for s in t["sides"] for p in s["got"]]
    print("traded players with points found: %d of %d" % (sum(1 for p in got if p["weeks"]), len(got)))
    for n in notes[:40]:
        print(n)
    print("gaps left: %d%s" % (len(notes), " (run again to fill them)" if notes else " - complete"))


if __name__ == "__main__":
    fetch_data.DELAY = 1.0
    main()
