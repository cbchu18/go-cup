"""Keepers: end-of-season rosters, keeper values and a top-3 suggestion for each team.

League rules (data/rules.txt): a player's keeper value is the highest of his draft price, the highest
winning FAAB bid on him by any team at any point, or $1 if he was never drafted or bid on. His keeper
price next season is that value plus $10, counted against the $200 draft cap. A player who was kept
before carries last season's price as his draft price, so he rises by another $10.

Everything is computed from data the site already has. Nothing here is fetched.
"""
import math
import re

KEEPER_BONUS = 10
DRAFT_CAP = 200


def _norm(s):
    s = re.sub(r"[.'’`]", "", str(s).lower())
    s = re.sub(r"\b(jr|sr|ii|iii|iv|v)\b", "", s)
    return re.sub(r"[^a-z0-9]", "", s)


def _match(name, keys):
    """Match a name to a box-score name; tolerates typos like Nabirs/Nabers."""
    import difflib
    k = _norm(name)
    if k in keys:
        return k
    near = difflib.get_close_matches(k, list(keys), n=1, cutoff=0.86)
    return near[0] if near else None


def _sev(inj):
    if not inj:
        return ""
    label = {"OUT": "Out", "QUESTIONABLE": "Questionable", "DOUBTFUL": "Doubtful", "IR": "Injured reserve", "PUP": "PUP"}.get(str(inj[2]).upper(), str(inj[2]).title())
    return label + (" (%s)" % inj[1] if inj[1] else "")


def build(cfg, names, boxes, draft_rows, tx_rows, injuries=None):
    boxes = [b for b in (boxes or {}).values() if b.get("teams")]
    if not boxes or not draft_rows:
        return dict(ready=False)
    boxes.sort(key=lambda b: b["week"])
    through = boxes[-1]["week"]
    mgr_of = {str(k): v for k, v in names.items()}

    # ---------- what every player scored, whoever owned him ----------
    stat = {}          # key -> dict(name, pos, pts, gp, rost, byes, best)
    last_seen = {}     # manager -> (week, roster list)

    def st(name, pos):
        k = _norm(name)
        return stat.setdefault(k, dict(key=k, name=name, pos=pos, pts=0.0, gp=0, rost=0, best=0.0))

    for b in boxes:
        for tid, t in b["teams"].items():
            m = mgr_of.get(str(tid))
            if not m:
                continue
            roster = []
            for s in t.get("starters", []):
                name, pos, pts, wave = s[0], s[1], s[2], s[3]
                inj, bye = (s[4] if len(s) > 4 else 0), (s[5] if len(s) > 5 else 0)
                d = st(name, pos)
                d["pts"] += pts
                if not bye:
                    d["rost"] += 1
                if wave or pts:
                    d["gp"] += 1
                    d["best"] = max(d["best"], pts)
                roster.append((name, pos, inj))
            for s in t.get("bench", []):
                name, pos, pts = s[0], s[1], s[2]
                inj, bye = (s[3] if len(s) > 3 else 0), (s[4] if len(s) > 4 else 0)
                d = st(name, pos)
                d["pts"] += pts
                if not bye:
                    d["rost"] += 1
                if pts:
                    d["gp"] += 1
                    d["best"] = max(d["best"], pts)
                roster.append((name, pos, inj))
            for s in t.get("ir", []):
                st(s[0], s[1])["rost"] += 1
                roster.append((s[0], s[1], s[2] if len(s) > 2 else 0))
            last_seen[m] = (b["week"], roster)
    keys = set(stat)

    # ---------- replacement level: the last starter-sized player at each position ----------
    slots, teams_n = {}, 0
    for b in boxes:
        for t in b["teams"].values():
            teams_n += 1
            for s in t.get("starters", []):
                slots[s[1]] = slots.get(s[1], 0) + 1
    n_teams = len(names)
    repl = {}
    for pos, n in slots.items():
        per_team = n / max(1, teams_n)
        rank = max(1, int(math.ceil(n_teams * per_team)))
        pool = sorted((d["pts"] / d["gp"] for d in stat.values() if d["pos"] == pos and d["gp"] >= 5), reverse=True)
        repl[pos] = pool[min(rank, len(pool)) - 1] if pool else 0.0

    def par(d):
        return d["pts"] - repl.get(d["pos"], 0.0) * d["gp"]

    # ---------- keeper value: draft price, best winning bid anywhere, or $1 ----------
    draft_price = {}
    for r in draft_rows:
        k = _match(r["player"], keys)
        if k:
            draft_price[k] = max(draft_price.get(k, 0), int(r["price"]))
    bid = {}
    for r in tx_rows:
        if r[1] != "Waiver" or not r[5]:
            continue
        k = _match(r[3], keys)
        if k and (k not in bid or r[5] > bid[k][0]):
            bid[k] = (r[5], r[0], r[2])

    spent = sum(draft_price.values())
    got = sum(max(0.0, par(stat[k])) for k in draft_price)
    rate = got / spent if spent else 0.0        # points above replacement that a drafted dollar bought this year

    hurt = {}
    for ij in (injuries or {}).get("players", []):
        k = _match(ij["name"], keys)
        if k:
            hurt[k] = ij

    def row(m, name, pos, inj):
        k = _match(name, keys) or _norm(name)
        d = stat.get(k) or st(name, pos)
        dp, bd = draft_price.get(k, 0), bid.get(k)
        value = max(dp, bd[0] if bd else 0, 1)
        if bd and bd[0] > dp:
            src = "Winning bid of $%d by %s in Week %s" % (bd[0], bd[1], bd[2])
        elif dp:
            src = "Drafted at $%d" % dp
        else:
            src = "Undrafted pickup, $1 minimum"
        price = value + KEEPER_BONUS
        p = par(d)
        flags = []
        label = _sev(inj)
        if label:
            flags.append("Listed as %s" % label)
        if k in hurt:
            flags.append("%s, out %s" % (hurt[k]["injury"], hurt[k].get("out", "for a while")))
        missed = max(0, d["rost"] - d["gp"])
        if d["rost"] >= 6 and missed >= max(3, d["rost"] * .3):
            flags.append("Missed %d of %d games" % (missed, d["rost"]))
        if d["gp"] < 5:
            flags.append("Small sample: %d games" % d["gp"])
        elif d["gp"] >= 6 and d["pts"] >= 80 and d["best"] / d["pts"] >= .3:
            flags.append("A third of his points came in one game")
        return dict(name=d["name"], pos=pos, pts=round(d["pts"], 1), gp=d["gp"], ppg=round(d["pts"] / d["gp"], 1) if d["gp"] else 0.0,
                    par=round(p, 1), value=value, price=price, src=src, drafted=dp, surplus=round(p - rate * price, 1), flags=flags)

    out = {}
    for m in names.values():
        if m not in last_seen:
            continue
        rows = [row(m, n, pos, inj) for n, pos, inj in last_seen[m][1]]
        rows.sort(key=lambda r: -r["surplus"])
        rec = [r for r in rows if r["gp"] >= 6 and r["surplus"] > 0][:3]
        for i, r in enumerate(rec):
            r["rec"] = i + 1
        out[m] = dict(players=rows, top=[r["name"] for r in rec])

    board = []
    for m, t in out.items():
        for r in t["players"]:
            if r["gp"] >= 6 and r["surplus"] > 0:
                board.append(dict(r, mgr=m))
    board.sort(key=lambda r: -r["surplus"])
    board = [{k: v for k, v in r.items() if k != "rec"} for r in board[:15]]

    return dict(ready=True, through=through, cap=DRAFT_CAP, bonus=KEEPER_BONUS, limit=int(cfg.get("keeper_limit", 2)),
                rate=round(rate, 2), repl={k: round(v, 1) for k, v in repl.items()}, teams=out, board=board,
                order=sorted(out, key=lambda m: m))
