"""Download every completed trade and what each traded player scored afterwards.

Saves data/trades.json. Only team ids, player names and points are saved
(no Fleaflicker usernames or team nicknames).
Run from GitHub: Actions > "Fetch trade history" > Run workflow.
"""
import json, sys, datetime as dt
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


def add_points(cfg, trades, fetch):
    base = dict(sport=cfg["sport"], league_id=cfg["league_id"])
    notes = []
    for season in sorted({t["season"] for t in trades}):
        mine = [t for t in trades if t["season"] == season]
        try:
            first = fetch("FetchLeagueScoreboard", season=season, scoring_period=1, **base)
        except Exception as e:
            notes.append("%d: no scoreboard (%s)" % (season, str(e)[-60:]))
            continue
        plist = normalize.fill_starts(normalize.periods(first), season)
        if not plist:
            plist = normalize.fill_starts([dict(week=w, start=None) for w in range(1, 18)], season)
        boxes = players = 0
        for p in plist:
            w, end = p["week"], p["start"] + normalize.WEEK_MS
            live = [t for t in mine if t["t"] < end]
            if not live or w > 18:
                continue
            try:
                raw = first if w == 1 else fetch("FetchLeagueScoreboard", season=season, scoring_period=w, **base)
                games = [g for g in normalize.scoreboard(raw) if g["final"]]
            except Exception as e:
                notes.append("%d week %d: no scoreboard (%s)" % (season, w, str(e)[-60:]))
                continue
            wanted = {s["team"] for t in live for s in t["sides"]}
            rosters = {}
            for g in games:
                if g["home"] in wanted or g["away"] in wanted:
                    try:
                        got = lineup(fetch("FetchLeagueBoxscore", fantasy_game_id=g["id"], scoring_period=w, **base))
                        rosters.update(got)
                        boxes += 1
                        players += sum(len(v) for v in got.values())
                    except Exception as e:
                        notes.append("%d week %d game %s: no box score (%s)" % (season, w, g["id"], str(e)[-60:]))
            for t in live:
                for s in t["sides"]:
                    for pl in s["got"]:
                        hit = rosters.get(s["team"], {}).get(pl["id"])
                        if hit:
                            pl["weeks"].append([w] + hit)
        print("%d: %d trades, %d box scores, %d player lines" % (season, len(mine), boxes, players))
    return notes


def main(fetch=fetch_data.get):
    cfg = json.loads((ROOT / "config.json").read_text())
    trades = fetch_trades(cfg, fetch)
    if not trades:
        raise SystemExit("No trades came back, so nothing was saved.")
    print("trades found:", len(trades))
    notes = add_points(cfg, trades, fetch)
    (ROOT / "data").mkdir(exist_ok=True)
    (ROOT / "data" / "trades.json").write_text(json.dumps(dict(v=1, trades=trades, notes=notes), separators=(",", ":")))
    got = [p for t in trades for s in t["sides"] for p in s["got"]]
    print("traded players with points found: %d of %d" % (sum(1 for p in got if p["weeks"]), len(got)))
    for n in notes[:40]:
        print(n)


if __name__ == "__main__":
    main()
