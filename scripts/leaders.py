"""Where this season's position leaders rank against past seasons (data/leaders.json)."""


def build(raw, who, awards, season):
    """awards is the Money tab data: {"mvp": card, "QB": {..., "top": [cards]}, ...}."""
    if not raw or not raw.get("seasons"):
        return {"ready": False}
    past = {}
    for y, rows in raw["seasons"].items():
        if int(y) >= season:
            continue
        for name, pos, pts, team in rows:
            if pts > 0:
                pos = "DEF" if pos == "D/ST" else pos
                past.setdefault(pos, []).append(dict(player=name, pts=pts, season=int(y), mgr=who(team, int(y))))
    if not past:
        return {"ready": False}
    out, years = {}, sorted(int(y) for y in raw["seasons"] if int(y) < season)

    def place(best, rows):
        every = rows + [dict(player=best["player"], pts=best["pts"], season=season, mgr=best["mgr"], now=True)]
        every.sort(key=lambda r: (-r["pts"], r["season"]))
        rank = 1 + sum(1 for r in rows if r["pts"] > best["pts"])
        return dict(rank=rank, of=len(rows) + 1, top=every[:5], record=max(rows, key=lambda r: r["pts"]))

    for key, card in awards.items():
        if key == "mvp":
            out[key] = place(card, [r for rows in past.values() for r in rows])
        elif card.get("top") and past.get(key):
            out[key] = place(card["top"][0], past[key])
    return dict(ready=True, pos=out, first=years[0], last=years[-1])
