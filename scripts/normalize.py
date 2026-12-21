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
    """Week number -> start time (ms) from a scoreboard response.

    Fleaflicker sometimes omits startEpochMilli for a week; fill the gap from
    the neighbouring weeks (0 for the first, else previous start + 7 days).
    """
    out = []
    for p in raw.get("eligibleSchedulePeriods", []):
        start = p.get("startEpochMilli")
        out.append({"week": int(p.get("ordinal", 0)),
                    "start": int(start) if start not in (None, "") else None,
                    "now": bool(p.get("isNow"))})
    out.sort(key=lambda r: r["week"])
    for i, r in enumerate(out):
        if r["start"] is None:
            r["start"] = 0 if i == 0 else out[i - 1]["start"] + 7 * 24 * 3600 * 1000
    return out


def scoreboard(raw):
    week = raw["schedulePeriod"]["ordinal"]
    games = []
    for g in raw.get("games", []):
        home, away = g.get("home"), g.get("away")
        if not home or not away:
            continue
        hs = _num((g.get("homeScore") or {}).get("score"), 0.0)
        as_ = _num((g.get("awayScore") or {}).get("score"), 0.0)
        games.append({"week": week, "home": home["id"], "away": away["id"],
                      "home_score": hs, "away_score": as_,
                      "final": bool(g.get("isFinalScore"))})
    return games


def transactions(raw):
    out = []
    for it in raw.get("items", []):
        tr = it.get("transaction") or {}
        player = ((tr.get("player") or {}).get("proPlayer")) or {}
        kind = {"": "ADD", "TRANSACTION_CLAIM": "CLAIM",
                "TRANSACTION_DROP": "DROP"}.get(tr.get("type", ""), tr.get("type", "OTHER"))
        out.append({"t": int(it["timeEpochMilli"]), "kind": kind,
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
