"""Helper for writing the Coffin Corner.
  python scripts/column.py                 print the latest roster snapshot with season averages
  python scripts/column.py notes.json      add the column to data/picks.json
notes.json: {"intro": "...", "games": {game_id: {"label", "text", "pick": team_id, "score": "101-95"}}}
"""
import json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
B = json.loads((ROOT / "data" / "boxscores.json").read_text())
league = json.loads((ROOT / "data" / "league.json").read_text())
names = json.loads((ROOT / "config.json").read_text())["teams"]     # manager display names, as on the rest of the site
season, week = max(tuple(int(x) for x in k.split("-")[1:]) for k in B if k.startswith("preview-"))
snap = B["preview-%d-%d" % (season, week)]

pts = {}
for k, box in B.items():
    if box.get("season") == season and box.get("week", 99) < week and "teams" in box:
        for t in box["teams"].values():
            for r in t["starters"] + t["bench"]:
                bye = r[5] if len(r) > 5 else r[4]
                if not bye:
                    pts.setdefault((r[0], r[1]), {})[box["week"]] = r[2]


def row(r, inj, bye):
    got = pts.get((r[0], r[1]), {}).values()
    tag = "BYE" if bye else (inj[0] if inj else "")
    return [r[0], r[1], round(sum(got) / len(got), 1) if got else None, tag]


games = {}
for gid, box in snap["games"].items():
    g = next(x for x in league["games"] if x["id"] == gid)
    teams = []
    for tid in (str(g["home"]), str(g["away"])):
        t = box["teams"][tid]
        teams.append(dict(id=int(tid), name=names[tid], starters=[row(r, r[4], r[5]) for r in t["starters"]],
                          bench=[row(r, r[3], r[4]) for r in t["bench"]], ir=[row(r, r[2], 0) for r in t["ir"]]))
    games[gid] = teams

if len(sys.argv) < 2:
    print("season", season, "week", week, "taken", snap["taken"])
    for gid, teams in games.items():
        print("\nGAME", gid)
        for t in teams:
            print(t["id"], t["name"])
            for part in ("starters", "bench", "ir"):
                print("  " + part + ": " + "; ".join("%s %s %s %s" % tuple(r) for r in t[part]))
else:
    notes = json.loads(Path(sys.argv[1]).read_text())
    out = ROOT / "data" / "picks.json"
    picks = json.loads(out.read_text()) if out.exists() else {}
    picks["%d-%d" % (season, week)] = dict(as_of=snap["taken"], intro=notes.get("intro", ""),
        games=[dict(id=gid, teams=games[gid], **n) for gid, n in notes["games"].items()])
    out.write_text(json.dumps(picks, separators=(",", ":")))
    print("Saved", out)
