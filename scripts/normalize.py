"""Turn raw Fleaflicker API responses into small, stable records.

Only the fields the site needs are kept, so the repo stays small and the rest of the
code never depends on the full API shape.
"""

def _num(x, default=None):
    try:
        return float(x["value"])
    except Exception:
        return default


def standings(raw):
    out = []
    for div in raw.get("divisions", []):
        for t in div.get("teams", []):
            rec = t.get("recordOverall", {})
            owners = t.get("owners") or [{}]
            out.append({
                "team_id": t["id"], "name": t.get("name", ""),
                "owner": "",
                "wins": rec.get("wins", 0), "losses": rec.get("losses", 0),
                "ties": rec.get("ties", 0), "rank": rec.get("rank"),
                "pf": _num(t.get("pointsFor"), 0.0), "pa": _num(t.get("pointsAgainst"), 0.0),
                "streak": (t.get("streak") or {}).get("formatted", ""),
            })
    return sorted(out, key=lambda r: (r["rank"] is None, r["rank"]))


def periods(raw):
    """Week number -> start time (ms) from a scoreboard response; start is None when Fleaflicker omits it."""
    out = []
    for p in raw.get("eligibleSchedulePeriods", []):
        start = p.get("startEpochMilli")
        out.append({"week": int(p.get("ordinal", 0)),
                    "start": int(start) if start not in (None, "") else None,
                    "now": bool(p.get("isNow"))})
    out.sort(key=lambda r: r["week"])
    return out


WEEK_MS = 7 * 24 * 3600 * 1000


def season_week1(season):
    """Fallback start of week 1: the Tuesday after Labor Day, 10:00 UTC (matches Fleaflicker's real values)."""
    import datetime as dt
    d = dt.date(int(season), 9, 1)
    while d.weekday() != 0:                       # first Monday of September = Labor Day
        d += dt.timedelta(days=1)
    d += dt.timedelta(days=1)
    return int(dt.datetime(d.year, d.month, d.day, 10, tzinfo=dt.timezone.utc).timestamp() * 1000)


def fill_starts(plist, season=None):
    """Fill missing week starts from the nearest known week (whole weeks apart);
    with none known, count from the NFL calendar for the season."""
    known = {p["week"]: p["start"] for p in plist if p["start"] is not None and p["start"] > 10 ** 12}
    if not known and season:
        known = {1: season_week1(season)}
    for p in plist:
        if p["start"] is None or p["start"] <= 10 ** 12:
            if known:
                w0 = min(known, key=lambda w: abs(w - p["week"]))
                p["start"] = known[w0] + (p["week"] - w0) * WEEK_MS
            else:
                p["start"] = 0
    return plist


def scoreboard(raw):
    week = raw["schedulePeriod"]["ordinal"]
    games = []
    for g in raw.get("games", []):
        home, away = g.get("home"), g.get("away")
        if not home or not away:
            continue
        hs = _num((g.get("homeScore") or {}).get("score"), 0.0)
        as_ = _num((g.get("awayScore") or {}).get("score"), 0.0)
        flag = ("c" if g.get("isChampionshipGame") else "t" if g.get("isThirdPlaceGame")
                else "x" if g.get("isConsolation") else "p" if g.get("isPlayoffs") else "")
        games.append({"week": week, "id": str(g.get("id", "")), "home": home["id"], "away": away["id"],
                      "home_score": hs, "away_score": as_, "flag": flag,
                      "final": bool(g.get("isFinalScore"))})
    return games


def transactions(raw):
    out = []
    for it in raw.get("items", []):
        tr = it.get("transaction") or {}
        player = ((tr.get("player") or {}).get("proPlayer")) or {}
        kind = {"": "ADD", "TRANSACTION_CLAIM": "CLAIM",
                "TRANSACTION_DROP": "DROP"}.get(tr.get("type", ""), tr.get("type", "OTHER"))
        bid = tr.get("bidAmount", tr.get("bid_amount"))
        out.append({"t": int(it["timeEpochMilli"]), "kind": kind, "bid": int(bid) if bid not in (None, "") else None,
                    "team": (tr.get("team") or {}).get("id"),
                    "player": player.get("nameFull", ""), "pos": player.get("position", ""),
                    "nfl": player.get("proTeamAbbreviation", "")})
    return out


def players(raw):
    out = []
    for p in raw.get("players", []):
        pp = p.get("proPlayer", {})
        out.append({"name": pp.get("nameFull", ""), "pos": pp.get("position", ""),
                    "nfl": pp.get("proTeamAbbreviation", ""),
                    "total": _num(p.get("seasonTotal"), 0.0),
                    "owner": (p.get("owner") or {}).get("id")})
    return out


# ---- box scores: points by "wave" (kickoff window), best/worst starters, bench points ----
try:
    from zoneinfo import ZoneInfo
    _ET = ZoneInfo("America/New_York")
except Exception:                                   # no tz database: fall back to a fixed offset
    from datetime import timezone, timedelta
    _ET = timezone(timedelta(hours=-5))
from datetime import datetime as _dt


def wave_of(start_ms):
    """Fleaflicker's four scoring windows: 1 Thu + Sunday early, 2 Sunday late afternoon, 3 Sunday night, 4 Monday."""
    d = _dt.fromtimestamp(int(start_ms) / 1000, _ET)
    h = d.hour + d.minute / 60
    if d.weekday() == 0:
        return 4
    if d.weekday() == 6:
        return 1 if h < 15 else (2 if h < 19 else 3)
    return 1


def _pts(p):
    rg = (p.get("requestedGames") or [{}])[0]
    return float(((rg.get("pointsActual") or {}).get("value")) or 0.0), rg


def _inj(pp):
    """Fleaflicker's injury label for a player, or 0: [short label, body part, severity]."""
    i = pp.get("injury") or {}
    if not i:
        return 0
    return [i.get("typeAbbreviaition") or i.get("typeAbbreviation") or "", i.get("description", ""), i.get("severity", "")]


BOX_VERSION = 2          # version 2 also keeps injury labels, bye flags and the injured-reserve list


def boxscore(raw):
    g = raw["game"]
    ids = {"away": g["away"]["id"], "home": g["home"]["id"]}
    teams = {i: dict(waves=[0.0, 0.0, 0.0, 0.0], total=0.0, optimum=0.0, starters=[], bench=[], ir=[]) for i in ids.values()}
    for grp in raw.get("lineups", []):
        kind = grp.get("group")
        for slot in grp.get("slots", []):
            for side, tid in ids.items():
                p = slot.get(side)
                if not p or not p.get("proPlayer"):
                    continue
                pp = p["proPlayer"]
                if kind not in ("START", None):          # injured-reserve slots: no points, just who was stashed
                    teams[tid]["ir"].append([pp.get("nameFull", ""), pp.get("position", ""), _inj(pp)])
                    continue
                pts, rg = _pts(p)
                bye = 1 if (rg or {}).get("isBye") else 0
                row = [pp.get("nameFull", ""), pp.get("position", ""), round(pts, 2)]
                if kind == "START":
                    w = wave_of(rg["game"]["startTimeEpochMilli"]) if rg.get("game") else 0
                    if w:
                        teams[tid]["waves"][w - 1] += pts
                    teams[tid]["total"] += pts
                    teams[tid]["starters"].append(row + [w, _inj(pp), bye])
                else:
                    teams[tid]["bench"].append(row + [_inj(pp), bye])
    for side, key in (("away", "pointsAway"), ("home", "pointsHome")):
        opt = (((raw.get(key) or {}).get("total") or {}).get("optimum") or {}).get("value")
        teams[ids[side]]["optimum"] = float(opt or 0.0)
    for t in teams.values():
        t["waves"] = [round(x, 2) for x in t["waves"]]
        t["total"] = round(t["total"], 2)
    return {"id": str(g.get("id", "")), "v": BOX_VERSION, "teams": {str(k): v for k, v in teams.items()}}
