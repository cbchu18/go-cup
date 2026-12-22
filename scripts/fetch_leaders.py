"""Download the season point totals of every player who was on a league roster in past seasons.

Saves data/leaders.json. Only team ids, player names and points are saved.
Run from GitHub: Actions > "Fetch past leaders" > Run workflow. It only asks for what is still missing.
"""
import json, sys, time, urllib.parse, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASE = "https://www.fleaflicker.com/api/"
SAMPLE_WEEKS = (1, 7, 14)     # rosters are checked early, mid and late; the latest one says who had him
BATCH = 25


def get(endpoint, params, pauses=(3, 10, 30, 60, 120), delay=1.0, sleep=time.sleep):
    """One request. Fleaflicker refuses requests that come too fast, so wait and ask again."""
    url = BASE + endpoint + "?" + urllib.parse.urlencode(params, doseq=True)
    for wait in list(pauses) + [None]:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "go-cup-league-site/1.0"})
            with urllib.request.urlopen(req, timeout=30) as r:
                data = json.loads(r.read().decode("utf-8"))
            sleep(delay)
            return data
        except Exception as e:
            if wait is None:
                raise RuntimeError(str(e)[:80])
            sleep(wait)


def players_in(node):
    """Every player record inside a response, wherever it sits."""
    if isinstance(node, dict):
        if "proPlayer" in node:
            yield node
        else:
            for v in node.values():
                yield from players_in(v)
    elif isinstance(node, list):
        for v in node:
            yield from players_in(v)


def collect(cfg, seasons, cache, fetch=get):
    """Fill cache["rosters"] and cache["totals"]; return a list of anything that could not be read."""
    base = dict(sport=cfg["sport"], league_id=cfg["league_id"])
    rosters, totals = cache.setdefault("rosters", {}), cache.setdefault("totals", {})
    notes = []
    for y in sorted(seasons):
        for row in seasons[y]:
            for w in SAMPLE_WEEKS:
                key = "%s:%d:%d" % (y, row["team_id"], w)
                if key in rosters:
                    continue
                try:
                    raw = fetch("FetchRoster", dict(base, team_id=row["team_id"], season=int(y), scoring_period=w))
                except Exception as e:
                    notes.append("%s week %d roster %d: %s" % (y, w, row["team_id"], e))
                    continue
                ids = sorted({p["proPlayer"]["id"] for p in players_in(raw)})
                if ids:
                    rosters[key] = ids
                else:
                    notes.append("%s week %d roster %d: empty" % (y, w, row["team_id"]))

        owner = {}
        for w in SAMPLE_WEEKS:                      # later weeks overwrite earlier ones
            for row in seasons[y]:
                for pid in rosters.get("%s:%d:%d" % (y, row["team_id"], w), []):
                    owner[pid] = row["team_id"]
        have = totals.setdefault(y, {})
        for pid, team in owner.items():
            if str(pid) in have:
                have[str(pid)][3] = team
        missing = sorted(p for p in owner if str(p) not in have)
        for i in range(0, len(missing), BATCH):
            chunk, offset = missing[i:i + BATCH], 0
            while offset is not None:
                try:
                    raw = fetch("FetchPlayerListing", dict(base, sort="SORT_SEASON_TOTAL", sort_season=int(y),
                                                            result_offset=offset, **{"filter.player_id": chunk}))
                except Exception as e:
                    notes.append("%s totals: %s" % (y, e))
                    break
                for p in raw.get("players", []):
                    pp, rng = p["proPlayer"], p.get("viewingRange") or {}
                    if pp["id"] not in owner or rng.get("season") != int(y):
                        continue
                    pts = (p.get("viewingActualPoints") or {}).get("value")
                    have[str(pp["id"])] = [pp.get("nameFull", ""), pp.get("position", ""),
                                           round(float(pts or 0), 2), owner[pp["id"]]]
                nxt = raw.get("resultOffsetNext")
                offset = nxt if nxt and nxt > offset else None
        print("%s: %d rostered players, %d with totals" % (y, len(owner), len(have)))
    return notes


def main(fetch=get):
    cfg = json.loads((ROOT / "config.json").read_text())
    first = int(cfg.get("first_season", 2010))
    every = json.loads((ROOT / "data" / "seasons.json").read_text())
    seasons = {y: v for y, v in every.items() if first <= int(y) < cfg["season"]}
    path = ROOT / "data" / "leaders.json"
    cache = json.loads(path.read_text()).get("cache", {}) if path.exists() else {}
    notes = collect(cfg, seasons, cache, fetch)
    out = {y: list(v.values()) for y, v in cache["totals"].items() if v}
    path.write_text(json.dumps(dict(v=1, seasons=out, cache=cache), separators=(",", ":")))
    for n in notes[:40]:
        print(n)
    print("gaps left: %d%s" % (len(notes), " (run again to fill them)" if notes else " - complete"))


if __name__ == "__main__":
    main()
