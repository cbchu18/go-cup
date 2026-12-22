"""Turn data/trades.json into the Trades page: who won each trade, and each manager's record."""
import datetime as dt
from collections import Counter

EVEN = 10          # started points: closer than this is a draw
CLEAR = 50
ROBBERY = 150
NOBODY = 15        # if the better side got fewer than this, nobody really won


def _n(x):
    return "{:,.1f}".format(x)


def _join(names):
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def build(raw, who, hist=None, champions=None, league=None):
    if not raw or not raw.get("trades"):
        return {"ready": False}
    champs = {int(y): n for y, n in (champions or {}).items()}
    playoffs = {}
    for y, weeks in (hist or {}).items():
        for games in weeks.values():
            for g in games:
                if len(g) > 4 and g[4] in ("p", "c", "t"):
                    playoffs.setdefault(int(y), set()).update((g[0], g[1]))

    trades = []
    for t in sorted(raw["trades"], key=lambda r: r["t"]):
        y = t["season"]
        sides = []
        for s in t["sides"]:
            players = []
            for p in s["got"]:
                started = [w[1] for w in p["weeks"] if w[2]]
                players.append(dict(name=p["name"], pos=p["pos"], pts=round(sum(started), 1),
                                    all=round(sum(w[1] for w in p["weeks"]), 1), starts=len(started)))
            players.sort(key=lambda p: (-p["pts"], p["name"]))
            m = who(s["team"], y)
            finish = "c" if champs.get(y) == m else ("p" if s["team"] in playoffs.get(y, ()) else "")
            sides.append(dict(m=m, pts=round(sum(p["pts"] for p in players), 1),
                              all=round(sum(p["all"] for p in players), 1), players=players,
                              picks=["%s round %s pick" % (a, b) for a, b in s.get("picks", [])],
                              finish=finish))
        sides.sort(key=lambda s: -s["pts"])
        top, second = sides[0], sides[1]
        margin = round(top["pts"] - second["pts"], 1)
        if top["pts"] < NOBODY:
            verdict, winner = "Nobody won", None
        elif margin < EVEN:
            verdict, winner = "Too close to call", None
        else:
            verdict = "Robbery" if margin >= ROBBERY else "Clear win" if margin >= CLEAR else "Slight edge"
            winner = top["m"]
        when = dt.datetime.fromtimestamp(t["t"] / 1000, dt.timezone.utc) - dt.timedelta(hours=6)
        live = bool(league) and y == league.get("season") and y not in champs
        trades.append(dict(season=y, date="%s %d, %d" % (when.strftime("%b"), when.day, when.year),
                           sides=sides, margin=margin, verdict=verdict, winner=winner, live=live,
                           story=_story(sides, margin, winner, live)))

    return dict(ready=True, list=trades, table=_table(trades), supers=_supers(trades),
                even=EVEN, clear=CLEAR, robbery=ROBBERY)


def _story(sides, margin, winner, live):
    top, second = sides[0], sides[1]
    bits = []
    if top["pts"] < NOBODY:
        bits.append("Neither side got much out of this one in their starting lineup.")
    elif winner is None:
        bits.append("%s and %s came out almost level, %s points to %s." % (top["m"], second["m"], _n(top["pts"]), _n(second["pts"])))
    else:
        others = _join(["%s for %s" % (_n(s["pts"]), s["m"]) for s in sides[1:]])
        bits.append("%s %s the better end: %s started points against %s." %
                    (winner, "is getting" if live else "got", _n(top["pts"]), others))
        star = top["players"][0]
        if len(top["players"]) > 1 and star["pts"] >= 0.6 * top["pts"]:
            bits.append("%s did most of the work with %s." % (star["name"], _n(star["pts"])))
    for s in sides:
        benched = [p for p in s["players"] if p["all"] - p["pts"] >= 60]
        if benched:
            p = max(benched, key=lambda p: p["all"] - p["pts"])
            bits.append("%s left %s of %s\u2019s points on the bench." % (s["m"], _n(p["all"] - p["pts"]), p["name"]))
            break
    champ = next((s for s in sides if s["finish"] == "c"), None)
    if champ:
        if winner is None:
            bits.append("%s went on to win the title that season." % champ["m"])
        elif champ["m"] == winner:
            bits.append("%s went on to win the title." % winner)
        else:
            bits.append("%s had the last laugh and won the title anyway." % champ["m"])
    if live:
        bits.append("This season is still being played, so it can change.")
    return " ".join(bits)


def _table(trades):
    rows = {}
    for t in trades:
        for s in t["sides"]:
            r = rows.setdefault(s["m"], dict(m=s["m"], n=0, w=0, l=0, e=0, net=0.0, partners=Counter()))
            r["n"] += 1
            others = [o for o in t["sides"] if o is not s]
            r["net"] += s["pts"] - sum(o["pts"] for o in others) / len(others)
            r["partners"].update(o["m"] for o in others)
            if t["winner"] is None and s in t["sides"][:2]:
                r["e"] += 1
            elif t["winner"] == s["m"]:
                r["w"] += 1
            else:
                r["l"] += 1
    for r in rows.values():
        r["net"] = round(r["net"], 1)
        best = max(r["partners"].values())
        names = sorted(n for n, c in r.pop("partners").items() if c == best)
        r["partner"] = ("%s (%d)" % (names[0], best)) if len(names) == 1 and best > 1 else "\u2013"
    return sorted(rows.values(), key=lambda r: (-r["net"], r["m"]))


def _supers(trades):
    out = []

    def card(label, big, text):
        out.append(dict(label=label, big=big, text=text))

    decided = [t for t in trades if t["winner"]]
    if decided:
        t = max(decided, key=lambda t: t["margin"])
        a = t["sides"][0]
        card("Biggest robbery", a["m"], "Won by %s points on %s, led by %s." % (_n(t["margin"]), t["date"], a["players"][0]["name"]))
    real = [t for t in trades if t["sides"][0]["pts"] >= NOBODY and not t["live"]]
    if real:
        t = min(real, key=lambda t: t["margin"])
        a, b = t["sides"][0], t["sides"][1]
        card("Closest call", "%s pts" % _n(t["margin"]), "%s edged %s on the trade of %s." % (a["m"], b["m"], t["date"]))
    every = [(p, s, t) for t in trades for s in t["sides"] for p in s["players"]]
    if every:
        p, s, t = max(every, key=lambda x: x[0]["pts"])
        card("Best single pickup", p["name"], "%s points in %d starts for %s in %d." % (_n(p["pts"]), p["starts"], s["m"], t["season"]))
        c = Counter(p["name"] for p, _, _ in every)
        top = max(c.values())
        if top > 1:
            names = sorted(n for n, k in c.items() if k == top)
            card("Most traded player", _join(names), "Moved %d times. Couldn\u2019t find a home." % top)
    return out
