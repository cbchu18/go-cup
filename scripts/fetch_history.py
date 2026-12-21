"""One-time job: download final standings and every weekly score for earlier seasons.

Saves data/seasons.json (standings) and data/scores_history.json (weekly scores).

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


def fetch_scores(cfg, seasons, fetch=fetch_data.get):
    """{season: {week: [[home_id, away_id, home_score, away_score], ...]}} for final games only."""
    base = dict(sport=cfg["sport"], league_id=cfg["league_id"])
    out, notes = {}, []
    for season in sorted(seasons):
        y = int(season)
        try:
            first = fetch("FetchLeagueScoreboard", season=y, scoring_period=1, **base)
        except Exception as e:
            notes.append("%s scores: no data (%s)" % (season, str(e)[:60]))
            continue
        weeks = sorted({p["week"] for p in normalize.periods(first)}) or list(range(1, 18))
        got = {}
        for w in weeks:
            if w > 18:
                break
            try:
                raw = first if w == 1 else fetch("FetchLeagueScoreboard", season=y, scoring_period=w, **base)
                games = [g for g in normalize.scoreboard(raw) if g["final"]]
            except Exception as e:
                notes.append("%s week %d: skipped (%s)" % (season, w, str(e)[:50]))
                continue
            if games:
                got[str(w)] = [[g["home"], g["away"], g["home_score"], g["away_score"], g["flag"]] for g in games]
        out[season] = got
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
    scores, snotes = fetch_scores(cfg, seasons)
    (ROOT / "data" / "scores_history.json").write_text(json.dumps(scores, separators=(",", ":")))
    for y in sorted(scores):
        n = sum(len(g) for g in scores[y].values())
        print(y, "weeks with scores:", len(scores[y]), "games:", n)
    champs = {}
    cp = ROOT / "data" / "champions.json"
    if cp.exists():
        champs = json.loads(cp.read_text())
    for y in sorted(scores):
        tag = {}
        for w, games in scores[y].items():
            for g in games:
                if len(g) > 4 and g[4]:
                    tag[g[4]] = tag.get(g[4], 0) + 1
        champ = [g for games in scores[y].values() for g in games if len(g) > 4 and g[4] == "c"]
        if champ:
            h, a, hs, as_ = champ[-1][:4]
            win = h if hs >= as_ else a
            print(y, "championship game winner:", cfg["teams"].get(str(win), "team %s" % win),
                  "| your list:", champs.get(y, "-"))
        else:
            print(y, "no championship game flagged; flags seen:", tag or "none")
    for n in notes + snotes:
        print(n)


if __name__ == "__main__":
    main()
