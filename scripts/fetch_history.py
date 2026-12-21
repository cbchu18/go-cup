"""One-time job: download final standings for earlier seasons and save data/seasons.json.

Only team ids, team names, records and points are saved (no Fleaflicker usernames).
Run from GitHub: Actions > "Fetch past seasons" > Run workflow.
"""
import json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fetch_data, normalize

ROOT = Path(__file__).resolve().parent.parent


def fetch_seasons(cfg, fetch=fetch_data.get, first=2005):
    base = dict(sport=cfg["sport"], league_id=cfg["league_id"])
    out, notes = {}, []
    for season in range(first, cfg["season"]):
        try:
            rows = normalize.standings(fetch("FetchLeagueStandings", season=season, **base))
        except Exception as e:           # season not on Fleaflicker, or the league did not exist yet
            notes.append("%d: no data (%s)" % (season, str(e)[:60]))
            continue
        if not rows:
            notes.append("%d: empty" % season)
            continue
        out[str(season)] = [dict(team_id=r["team_id"], team=r["name"], wins=r["wins"], losses=r["losses"],
                                 ties=r["ties"], rank=r["rank"], pf=r["pf"], pa=r["pa"]) for r in rows]
    return out, notes


def main():
    cfg = json.loads((ROOT / "config.json").read_text())
    seasons, notes = fetch_seasons(cfg)
    known = {int(k) for k in cfg["teams"]}
    (ROOT / "data" / "seasons.json").write_text(json.dumps(seasons, separators=(",", ":")))
    for y in sorted(seasons):
        ids = {r["team_id"] for r in seasons[y]}
        print(y, "teams:", len(ids), "not in config:", len(ids - known))
    unknown = {}
    for y, rows in seasons.items():
        for r in rows:
            if r["team_id"] not in known:
                unknown.setdefault(r["team_id"], []).append((y, r["team"]))
    for tid, v in sorted(unknown.items()):
        print("team id %s: %s" % (tid, "; ".join("%s %s" % x for x in sorted(v))))
    for n in notes:
        print(n)


if __name__ == "__main__":
    main()
