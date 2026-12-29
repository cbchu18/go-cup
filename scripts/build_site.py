"""Compute standings, payouts and awards from data/league.json and write site/index.html.

Run:  python scripts/build_site.py
Inputs : config.json, data/league.json (from fetch_data.py), data/draft.csv,
         data/rules.txt, data/history.json
Outputs: site/index.html, data/history.json (updated)
"""
import bisect, csv, json, sys
import normalize
import finals
import keepers
import trades as tradebook
import leaders as leaderbook
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
POS_ORDER = ["QB", "RB", "WR", "TE", "D/ST", "K"]
POS_LABEL = {"D/ST": "DEF"}


def week_of(t, starts):
    return max(1, bisect.bisect_right(starts, t))


def _norm(vals):
    lo, hi = min(vals.values()), max(vals.values())
    return {k: (0.5 if hi == lo else (v - lo) / (hi - lo)) for k, v in vals.items()}


def power_table(k, weeks, by_week, names, reg):
    """Power rankings using the first k completed weeks, or None if too early.

    Score = 35% all-play record (win % if you played every team every week)
          + 25% average of the last 3 weeks + 20% points per game + 20% win %.
    """
    wk = weeks[:k]
    reg_weeks = [w for w in wk if w <= reg]
    if not reg_weeks:
        return None
    mgr = list(names.values())
    wins = {m: 0.0 for m in mgr}; games = {m: 0 for m in mgr}
    ap_w = {m: 0 for m in mgr}; ap_g = {m: 0 for m in mgr}
    pf = {m: 0.0 for m in mgr}
    for w in reg_weeks:
        sc = {}
        for g in by_week[w]:
            h, a = names[g["home"]], names[g["away"]]
            sc[h], sc[a] = g["home_score"], g["away_score"]
            games[h] += 1; games[a] += 1
            pf[h] += g["home_score"]; pf[a] += g["away_score"]
            if g["home_score"] > g["away_score"]: wins[h] += 1
            elif g["home_score"] < g["away_score"]: wins[a] += 1
            else: wins[h] += .5; wins[a] += .5
        for m, v in sc.items():
            ap_g[m] += len(sc) - 1
            ap_w[m] += sum(1 for o, x in sc.items() if o != m and x < v) + .5 * sum(1 for o, x in sc.items() if o != m and x == v)
    form = {}
    for m in mgr:
        recent = []
        for w in wk[-3:]:
            for g in by_week[w]:
                if names[g["home"]] == m: recent.append(g["home_score"])
                if names[g["away"]] == m: recent.append(g["away_score"])
        form[m] = sum(recent) / len(recent) if recent else 0.0
    ap = {m: ap_w[m] / ap_g[m] if ap_g[m] else 0.0 for m in mgr}
    wp = {m: wins[m] / games[m] if games[m] else 0.0 for m in mgr}
    ppg = {m: pf[m] / games[m] if games[m] else 0.0 for m in mgr}
    n_ap, n_form, n_ppg, n_wp = _norm(ap), _norm(form), _norm(ppg), _norm(wp)
    score = {m: 100 * (.35 * n_ap[m] + .25 * n_form[m] + .20 * n_ppg[m] + .20 * n_wp[m]) for m in mgr}
    order = sorted(mgr, key=lambda m: (-score[m], -ap[m], -ppg[m]))
    out = {}
    for i, m in enumerate(order):
        out[m] = dict(rank=i + 1, score=round(score[m], 1), allplay="%d-%d" % (round(ap_w[m]), ap_g[m] - round(ap_w[m])),
                      ap_pct=round(ap[m], 3), form=round(form[m], 2), ppg=round(ppg[m], 2),
                      luck=round(wins[m] - ap[m] * games[m], 1), wins=wins[m], games=games[m])
    return out


def idle_scores(boxes, season, names):
    """{week: {manager: points}} for teams that had no matchup that week."""
    out = {}
    for key, row in (boxes or {}).items():
        if key.startswith("idle-%d-" % int(season)):
            out[int(key.rsplit("-", 1)[1])] = {names[int(t)]: v for t, v in row.items() if int(t) in names}
    return out


def recap_for(w, by_week, names, cfg, power_now, power_prev, weekly_high_pay, state=None, hall_ctx=None, box_for=None, idle=None):
    games = by_week[w]
    sc = {}
    rows = []
    for g in games:
        h, a = names[g["home"]], names[g["away"]]
        sc[h], sc[a] = g["home_score"], g["away_score"]
        win, lose = (h, a) if g["home_score"] >= g["away_score"] else (a, h)
        rows.append(dict(home=h, away=a, hs=g["home_score"], as_=g["away_score"],
                         winner=win, loser=lose, ws=sc[win], ls=sc[lose], margin=round(abs(g["home_score"] - g["away_score"]), 2)))
    for m, v in (idle or {}).items():
        sc.setdefault(m, v)
    playoff = w > cfg["regular_season_weeks"]
    top = max(sc, key=lambda m: sc[m]); bot = min(sc, key=lambda m: sc[m])
    blow = max(rows, key=lambda r: r["margin"]); close = min(rows, key=lambda r: r["margin"])
    f = lambda m: m
    bullets = []
    bullets.append("%s led the league with %.2f points%s." % (top, sc[top], " and collects the $%d weekly high" % weekly_high_pay))
    bullets.append("%s ran away from %s, winning by %.2f." % (blow["winner"], blow["loser"], blow["margin"]) if blow["margin"] >= 25
                   else "The biggest margin was only %.2f, %s over %s." % (blow["margin"], blow["winner"], blow["loser"]))
    if close["margin"] < 10:
        bullets.append("Closest finish: %s edged %s by %.2f." % (close["winner"], close["loser"], close["margin"]))
    else:
        bullets.append("Nothing was close. The tightest game was %s over %s by %.2f." % (close["winner"], close["loser"], close["margin"]))
    low_line = "%s had the lowest score at %.2f." % (bot, sc[bot])
    if not playoff:
        low_line += " That counts toward the season-low side bet."
    bullets.append(low_line)
    unlucky = max((r for r in rows), key=lambda r: sc[r["loser"]])
    beaten = sum(1 for m, v in sc.items() if m != unlucky["loser"] and v < sc[unlucky["loser"]])
    if beaten >= 6:
        bullets.append("Hard luck: %s scored %.2f, better than %d other teams, and still lost to %s." % (
            unlucky["loser"], sc[unlucky["loser"]], beaten, unlucky["winner"]))
    lucky = min((r for r in rows), key=lambda r: sc[r["winner"]])
    above = sum(1 for m, v in sc.items() if m != lucky["winner"] and v > sc[lucky["winner"]])
    if above >= 5:
        bullets.append("Lucky win: %s scored only %.2f, behind %d other teams, but still beat %s." % (
            lucky["winner"], sc[lucky["winner"]], above, lucky["loser"]))
    if power_now and power_prev:
        moves = sorted(((power_prev[m]["rank"] - power_now[m]["rank"], m) for m in power_now), reverse=True)
        up, down = moves[0], moves[-1]
        parts = []
        if up[0] >= 2: parts.append("%s climbed %d spots to #%d" % (up[1], up[0], power_now[up[1]]["rank"]))
        if down[0] <= -2: parts.append("%s slid %d spots to #%d" % (down[1], -down[0], power_now[down[1]]["rank"]))
        if parts: bullets.append("Power rankings: " + " and ".join(parts) + ".")
    if playoff:
        bullets.append("Playoff week: all teams are eligible for the weekly high score.")
    bullets = [b.replace("..", ".") for b in bullets]
    head = "%s: %.2f points tops the week" % (top, sc[top])
    return dict(week=w, label=("Playoffs, week %d" if playoff else "Week %d") % w, playoff=playoff,
                headline=head, bullets=bullets, featured=featured(w, rows, sc, state, names, hall_ctx, cfg["season"], box_for) if state else [], games=sorted(rows, key=lambda r: -r["margin"]),
                teams=len(sc), partial=len(sc) < len(names))


DEFAULT_ERAS = [{"key": "nopp", "name": "No PPR (2010-2018)", "from": 0, "to": 2018},
                {"key": "ppr5", "name": "0.5 PPR (2019 on)", "from": 2019, "to": 9999}]


def era_of(season, eras):
    for e in eras:
        if e["from"] <= season <= e["to"]:
            return e["key"]
    return eras[-1]["key"]


def hall_of(cfg, league, hist, seasons, names):
    """All-time weekly high and low scores, overall and by scoring era."""
    eras = cfg.get("eras") or DEFAULT_ERAS
    alumni = {str(k): v for k, v in (cfg.get("alumni") or {}).items()}
    team_names = {}
    for y, rows in (seasons or {}).items():
        for r in rows:
            team_names[r["team_id"]] = r["team"]

    former = cfg.get("former_managers") or []

    def who(tid, season=None):
        for f in former:
            if int(f["team_id"]) == int(tid) and season is not None and f["from"] <= season <= f["to"]:
                return f["name"]
        if tid in names:
            return names[tid]
        if str(tid) in alumni:
            return alumni[str(tid)]
        return "Former manager (%s)" % team_names.get(tid, "team %s" % tid)

    recs = []
    for y, weeks in (hist or {}).items():
        for w, games in weeks.items():
            for h, a, hs, as_, *_flag in games:
                recs += [(int(y), int(w), h, hs), (int(y), int(w), a, as_)]
    for g in league["games"]:
        if g["final"]:
            recs += [(league["season"], g["week"], g["home"], g["home_score"]),
                     (league["season"], g["week"], g["away"], g["away_score"])]
    first = int(cfg.get("first_season", 2010))
    recs = [r for r in recs if r[3] > 0 and r[0] >= first]
    cats = [{"key": "all", "name": "All time", "pick": lambda y: True}] + [
        {"key": e["key"], "name": e["name"], "pick": (lambda e: lambda y: e["from"] <= y <= e["to"])(e)} for e in eras]
    fame, shame = {}, {}
    for c in cats:
        sub = [r for r in recs if c["pick"](r[0])]
        fmt = lambda r: dict(season=r[0], week=r[1], mgr=who(r[2], r[0]), score=round(r[3], 2))
        fame[c["key"]] = [fmt(r) for r in sorted(sub, key=lambda r: (-r[3], r[0], r[1]))[:5]]
        shame[c["key"]] = [fmt(r) for r in sorted(sub, key=lambda r: (r[3], r[0], r[1]))[:5]]
    return dict(ready=bool(hist), eras=[{"key": c["key"], "name": c["name"]} for c in cats],
                fame=fame, shame=shame, seasons=len(hist or {}) + 1, scores=recs, who=who, era_key=lambda y: era_of(y, eras))


def week_history(cfg, hall, hist, season, through):
    """Facts about the coming week, drawn from earlier seasons. None once the season is over."""
    reg, first, who = cfg["regular_season_weeks"], int(cfg.get("first_season", 2010)), hall["who"]
    week = through + 1
    if week > reg + 3 or not hist:
        return None
    games, rounds = [], {}          # every past game; playoff week -> round (3 final, 2 semifinal)
    for y, wk in hist.items():
        y = int(y)
        if y < first or y >= season:
            continue
        po = sorted({int(w) for w, gl in wk.items() for g in gl if len(g) > 4 and g[4] in ("p", "c")})
        for i, w in enumerate(po):
            rounds[(y, w)] = 3 - (len(po) - 1 - i)
        for w, gl in wk.items():
            for g in gl:
                if g[2] > 0 and g[3] > 0:
                    a, b = (who(g[0], y), g[2]), (who(g[1], y), g[3])
                    win, lose = (a, b) if a[1] >= b[1] else (b, a)
                    games.append(dict(y=y, w=int(w), win=win[0], ws=win[1], lose=lose[0], ls=lose[1], flag=g[4] if len(g) > 4 else ""))
    same = [g for g in games if g["w"] == week]
    if not same:
        return None
    facts = []
    def add(icon, title, text):
        facts.append(dict(icon=icon, title=title, text=text))
    def top(counter):
        best = max(counter.values())
        return " and ".join(sorted(m for m, v in counter.items() if v == best)), best
    scores = [(g["ws"], g["win"], g["y"]) for g in same] + [(g["ls"], g["lose"], g["y"]) for g in same]
    rnd = week - reg

    # playoff history for this round, whatever week number it fell on
    if rnd in (2, 3):
        flag = ("p",) if rnd == 2 else ("c",)
        pg = [g for g in games if rounds.get((g["y"], g["w"])) == rnd and g["flag"] in flag]
        name = "semifinal" if rnd == 2 else "championship game"
        if pg:
            wins, apps = {}, {}
            for g in pg:
                wins[g["win"]] = wins.get(g["win"], 0) + 1
                for m in (g["win"], g["lose"]):
                    apps[m] = apps.get(m, 0) + 1
            m, n = top(apps)
            add("\U0001F3AF", "Regulars", "%s: %d %s appearances since %d, more than anyone else." % (m, n, name, first))
            never = sorted(x for x, v in apps.items() if v >= 2 and not wins.get(x))
            if never:
                add("\U0001F9F1", "The wall", "%s: never won a %s, despite playing in more than one." % (" and ".join(never), name))
            else:
                m, n = top(wins)
                add("\U0001F3C5", "Closer", "%s: %d %s wins, the most." % (m, n, name))
            hi = max(pg, key=lambda g: g["ws"])
            add("\U0001F680", "Biggest %s score" % name, "%s put up %.2f against %s in %d." % (hi["win"], hi["ws"], hi["lose"], hi["y"]))
            close = min(pg, key=lambda g: g["ws"] - g["ls"])
            add("\U0001F62E", "Closest %s" % name, "%s survived %s by %.2f in %d." % (close["win"], close["lose"], close["ws"] - close["ls"], close["y"]))

    hi, lo = max(scores), min(scores)
    used = any(hi[1] in f["text"] and "%.2f" % hi[0] in f["text"] for f in facts)
    if not used:
        add("\U0001F525", "Week %d record" % week, "%s scored %.2f in %d, the best week %d on record." % (hi[1], hi[0], hi[2], week))
    add("\U0001F9CA", "Week %d low" % week, "%s managed just %.2f in %d." % (lo[1], lo[0], lo[2]))
    blow = max(same, key=lambda g: g["ws"] - g["ls"])
    add("\U0001F4A5", "Biggest beatdown", "%s beat %s by %.2f in week %d of %d." % (blow["win"], blow["lose"], blow["ws"] - blow["ls"], week, blow["y"]))
    heart = max(same, key=lambda g: g["ls"])
    add("\U0001F494", "Heartbreaker", "%s scored %.2f in %d and still lost to %s." % (heart["lose"], heart["ls"], heart["y"], heart["win"]))
    ugly = min(same, key=lambda g: g["ws"])
    add("\U0001F340", "Ugliest win", "%s won with only %.2f in %d." % (ugly["win"], ugly["ws"], ugly["y"]))
    rec = {}
    for g in same:
        rec.setdefault(g["win"], [0, 0])[0] += 1
        rec.setdefault(g["lose"], [0, 0])[1] += 1
    reg_rec = {m: r for m, r in rec.items() if sum(r) >= 8}
    if reg_rec:
        pct = lambda m: reg_rec[m][0] / sum(reg_rec[m])
        a, b = max(reg_rec, key=pct), min(reg_rec, key=pct)
        add("\U0001F4C5", "Owns week %d" % week, "%s is %d-%d in week %d games." % (a, reg_rec[a][0], reg_rec[a][1], week))
        add("\U0001F648", "Dreads week %d" % week, "%s is %d-%d in week %d games." % (b, reg_rec[b][0], reg_rec[b][1], week))
    last = [s for s in scores if s[2] == season - 1]
    if last:
        s = max(last)
        add("\u23EA", "One year ago", "%s led week %d of %d with %.2f." % (s[1], week, s[2], s[0]))
    ten = [g for g in same if g["y"] == season - 10]
    if ten:
        g = max(ten, key=lambda g: g["ws"] - g["ls"])
        add("\U0001F570\uFE0F", "Ten years ago", "In week %d of %d, %s beat %s %.2f to %.2f." % (week, g["y"], g["win"], g["lose"], g["ws"], g["ls"]))
    # playoff weeks keep the round facts first; ten is plenty
    for f in facts:
        f["text"] = f["text"].replace("..", ".")
    return dict(week=week, label={1: "Quarterfinals", 2: "Semifinals", 3: "Championship week"}.get(rnd, "Regular season"), facts=facts[:10])


def ir_report(boxes, hall):
    """Injured-reserve use for every season with saved box scores."""
    who, out = hall["who"], []
    seasons = {}
    for b in (boxes or {}).values():
        if b.get("season") and b.get("week"):
            seasons.setdefault(int(b["season"]), []).append(b)
    for season, games in sorted(seasons.items(), reverse=True):
        weeks, ir, lines, seen, last = {}, {}, {}, {}, {}
        for b in games:
            w = b["week"]
            for tid, t in b["teams"].items():
                m = who(int(tid), season)
                seen.setdefault(m, set()).add(w)
                for p in t.get("ir", []):
                    ir.setdefault((m, p[0]), {})[w] = p
                for p in t["starters"]:
                    lines.setdefault((m, p[0]), {})[w] = p[2]
                if w >= last.get(m, (0, None))[0]:
                    last[m] = (w, t.get("ir", []))
        if not seen:
            continue
        stints = []
        for (m, name), wk in ir.items():
            after = [v for w, v in lines.get((m, name), {}).items() if w > min(wk) and w not in wk]
            stints.append(dict(m=m, player=name, pos=wk[min(wk)][1], weeks=len(wk), starts=len(after), pts=round(sum(after), 1)))
        table = []
        for m, ws in seen.items():
            mine = [s for s in stints if s["m"] == m]
            used = {w for (x, _), wk in ir.items() if x == m for w in wk}
            table.append(dict(m=m, used=len(used), of=len(ws), players=len(mine), starts=sum(s["starts"] for s in mine),
                              pts=round(sum(s["pts"] for s in mine), 1)))
        table.sort(key=lambda r: (-r["used"], -r["pts"], r["m"]))
        newest = max(w for ws in seen.values() for w in ws)
        now = []
        for m, (w, players) in last.items():
            for p in players:
                inj = p[2] if len(p) > 2 and p[2] else None
                if w == newest:
                    now.append(dict(m=m, player=p[0], pos=p[1], note=inj[1] if inj else ""))
        out.append(dict(season=season, through=newest, table=table, now=sorted(now, key=lambda r: r["m"]),
                        best=sorted([s for s in stints if s["starts"]], key=lambda s: -s["pts"])[:5],
                        waits=sorted([s for s in stints if not s["starts"]], key=lambda s: (-s["weeks"], s["m"]))[:5],
                        stints=len(stints), paid=sum(1 for s in stints if s["starts"])))
    return out


def bid_report(boxes, hall):
    """Waiver bidding for every season saved."""
    out = []
    for k, v in sorted((boxes or {}).items(), reverse=True):
        if not k.startswith("bids-") or not v.get("claims"):
            continue
        season = int(k[5:])
        rows = [dict(player=c["player"], pos=c["pos"], m=hall["who"](c["team"], season), bid=c["bid"], bids=c["bids"],
                     next=c["next"], t=c["t"]) for c in v["claims"]]
        war = [r for r in rows if r["bids"] > 1]
        out.append(dict(season=season, claims=len(rows), contested=len(war),
                        most=sorted(war, key=lambda r: (-r["bids"], -r["bid"], -r["t"]))[:8],
                        close=sorted([r for r in war if r["bid"] - r["next"] <= 2], key=lambda r: (r["bid"] - r["next"], -r["bid"]))[:8],
                        over=sorted([r for r in rows if r["bid"] > (r["next"] or 0)], key=lambda r: (-(r["bid"] - (r["next"] or 0)), -r["bid"]))[:6]))
    return out


def alltime(cfg, hall, seasons, hist=None):
    """Champions list, title counts and all-time regular-season records by manager."""
    first = int(cfg.get("first_season", 2010))
    champs = {int(y): n for y, n in (cfg.get("champions") or {}).items() if int(y) >= first}
    who = hall["who"]
    agg = {}
    for y, rows in sorted((seasons or {}).items()):
        if int(y) < first:
            continue
        for r in rows:
            m = who(r["team_id"], int(y))
            a = agg.setdefault(m, dict(mgr=m, seasons=0, w=0, l=0, t=0, pf=0.0, pa=0.0))
            a["seasons"] += 1; a["w"] += r["wins"]; a["l"] += r["losses"]; a["t"] += r["ties"]
            a["pf"] += r["pf"]; a["pa"] += r["pa"]
    # playoff results from flagged games, when the scoreboard provides them
    flags = {}
    for y, weeks in (hist or {}).items():
        if int(y) < first:
            continue
        for w, games in weeks.items():
            for g in games:
                if len(g) > 4 and g[4] in ("c", "t", "p"):
                    flags.setdefault(int(y), []).append((int(w), g))
    po = {}
    finals = {}
    for y, gl in flags.items():
        for w, g in gl:
            h, a, hs, as_, f = g
            if f in ("c", "p"):
                for tid, mine, theirs in ((h, hs, as_), (a, as_, hs)):
                    m = who(tid, y)
                    r = po.setdefault(m, dict(w=0, l=0))
                    r["w" if mine > theirs else "l"] += mine != theirs
            if f == "c":
                win, lose = (h, a) if hs >= as_ else (a, h)
                finals[y] = dict(champ=who(win, y), runner=who(lose, y))
    titles = {}
    for y, n in sorted(champs.items()):
        titles.setdefault(n, []).append(y)
        agg.setdefault(n, dict(mgr=n, seasons=0, w=0, l=0, t=0, pf=0.0, pa=0.0))
    sappo = {int(y): n for y, n in (cfg.get("sappo") or {}).items() if int(y) >= first}
    sap_count = {}
    for n in sappo.values():
        sap_count[n] = sap_count.get(n, 0) + 1
        agg.setdefault(n, dict(mgr=n, seasons=0, w=0, l=0, t=0, pf=0.0, pa=0.0))
    table = []
    for a in agg.values():
        g = a["w"] + a["l"] + a["t"]
        table.append(dict(mgr=a["mgr"], seasons=a["seasons"], w=a["w"], l=a["l"], t=a["t"],
                          pct=round((a["w"] + a["t"] / 2) / g, 3) if g else 0.0,
                          pf=round(a["pf"], 2), pa=round(a["pa"], 2), titles=len(titles.get(a["mgr"], [])), sappo=sap_count.get(a["mgr"], 0),
                          pow=po.get(a["mgr"], dict(w=0, l=0))["w"], pol=po.get(a["mgr"], dict(w=0, l=0))["l"],
                          finals=sum(1 for f in finals.values() if f["champ"] == a["mgr"] or f["runner"] == a["mgr"])))
    table.sort(key=lambda r: (-r["titles"], -r["pct"], -r["pf"]))
    through = max((int(y) for y in (seasons or {}) if int(y) >= first), default=None)
    return dict(ready=bool(champs or table or sappo), through=through,
                hasPlayoffs=bool(po),
                sappo=[dict(season=y, mgr=n) for y, n in sorted(sappo.items(), reverse=True)],
                sappoCounts=sorted([dict(mgr=n, count=c, years=sorted(y for y, m in sappo.items() if m == n)) for n, c in sap_count.items()], key=lambda r: (-r["count"], r["years"][0])),
                champions=[dict(season=y, mgr=n, runner=(finals.get(y) or {}).get("runner", "")) for y, n in sorted(champs.items(), reverse=True)],
                titles=sorted([dict(mgr=n, count=len(v), years=v) for n, v in titles.items()], key=lambda r: (-r["count"], r["years"][0])),
                table=table)


def places_from_games(league, names):
    """[champion, runner-up, third] from the flagged final games, once both are final; else None."""
    def last(flag):
        g = [x for x in league["games"] if x["final"] and x.get("flag") == flag]
        return g[-1] if g else None
    c, t = last("c"), last("t")
    if not c or not t:
        return None
    win, lose = (c["home"], c["away"]) if c["home_score"] >= c["away_score"] else (c["away"], c["home"])
    third = t["home"] if t["home_score"] >= t["away_score"] else t["away"]
    return [names[win], names[lose], names[third]]


def brackets(cfg, hall, seasons, hist, league):
    """Playoff and consolation brackets for every season that has flagged games."""
    first = int(cfg.get("first_season", 2010))
    who = hall["who"]
    sappo_file = {int(y): n for y, n in (cfg.get("sappo") or {}).items()}
    src = {int(y): [(int(w), g) for w, gl in weeks.items() for g in gl if len(g) > 4 and g[4]]
           for y, weeks in (hist or {}).items() if int(y) >= first}
    cur = [(g["week"], [g["home"], g["away"], g["home_score"], g["away_score"], g.get("flag", "")])
           for g in league["games"] if g["final"] and g.get("flag")]
    if cur:
        src[int(league["season"])] = cur
    out = []
    for y in sorted(src):
        games = src[y]

        def card(g, y=y):
            h, a, hs, as_ = g[:4]
            return dict(a=dict(m=who(h, y), s=hs, id=h), b=dict(m=who(a, y), s=as_, id=a),
                        w="a" if hs > as_ else ("b" if as_ > hs else ""))

        def winner(c):
            return c["a"]["id"] if c["w"] == "a" else (c["b"]["id"] if c["w"] == "b" else None)

        def name_of(c, side):
            return c[side]["m"]

        def arrange(rounds_cards):
            """Order earlier rounds so the games that feed a later game sit next to each other."""
            for k in range(len(rounds_cards) - 2, -1, -1):
                nxt, cur_round = rounds_cards[k + 1], rounds_cards[k]
                pos = {}
                for i, c in enumerate(nxt):
                    pos[c["a"]["id"]] = 2 * i
                    pos[c["b"]["id"]] = 2 * i + 1
                rounds_cards[k] = sorted(cur_round, key=lambda c: pos.get(winner(c), 99))

        # playoffs: championship and third-place game share the last week
        pw = sorted({w for w, g in games if g[4] in ("p", "c", "t")})
        done = any(g[4] == "c" for _, g in games)
        rounds_cards, tags = [], []
        for i, w in enumerate(pw):
            if done and i == len(pw) - 1:
                rounds_cards.append([card(g) for ww, g in games if ww == w and g[4] == "c"])
                tags.append("Championship")
            else:
                rounds_cards.append([card(g) for ww, g in games if ww == w and g[4] == "p"])
                tags.append("")
        arrange(rounds_cards)
        rounds = []
        for i, w in enumerate(pw):
            label = "Final" if i == len(pw) - 1 else ("Semifinals" if i == len(pw) - 2 else "Round %d" % (i + 1))
            gl = list(rounds_cards[i])
            tg = [tags[i]] * len(gl)
            if not done:
                label = {1: "Quarterfinals", 2: "Semifinals"}.get(w - cfg["regular_season_weeks"], "Playoffs")
            if done and i == len(pw) - 1:
                for ww, g in games:
                    if ww == w and g[4] == "t":
                        gl.append(card(g)); tg.append("Third place")
            rounds.append(dict(label=label, games=gl, tags=tg))
        # consolation: round 1, then a final between the winners and a loser's game between the losers
        cw = sorted({w for w, g in games if g[4] == "x"})
        cons, prev = [], None
        for i, w in enumerate(cw):
            cards = [card(g) for ww, g in games if ww == w and g[4] == "x"]
            if i == 0:
                cons.append(dict(label="Consolation" if len(cw) == 1 else "Consolation, round 1", games=cards, tags=[""] * len(cards)))
            else:
                wins = {winner(c) for c in prev}
                fin = [c for c in cards if c["a"]["id"] in wins and c["b"]["id"] in wins]
                rest = [c for c in cards if c not in fin]
                cons.append(dict(label="Consolation, round 2", games=fin + rest,
                                 tags=["Consolation final"] * len(fin) + ["Loser's game"] * len(rest)))
                pos = {}
                for j, c in enumerate(fin + rest):
                    pos[c["a"]["id"]] = 2 * j; pos[c["b"]["id"]] = 2 * j + 1
                cons[0]["games"] = sorted(cons[0]["games"], key=lambda c: pos.get(winner(c), pos.get(c["a"]["id"] if c["w"] == "b" else c["b"]["id"], 99)))
            prev = cards
        res = {}
        if done and rounds and rounds[-1]["games"]:
            f = rounds[-1]["games"][0]
            if f["w"]:
                res["champ"] = name_of(f, f["w"])
                res["runner"] = name_of(f, "b" if f["w"] == "a" else "a")
            for g, tg in zip(rounds[-1]["games"], rounds[-1]["tags"]):
                if tg == "Third place" and g["w"]:
                    res["third"] = name_of(g, g["w"])
        if len(cons) > 1:
            lg = [g for g, tg in zip(cons[1]["games"], cons[1]["tags"]) if tg == "Loser's game" and g["w"]]
            if lg:
                res["sappo"] = name_of(lg[0], "b" if lg[0]["w"] == "a" else "a")
        if "sappo" not in res and y in sappo_file:
            res["sappo"] = sappo_file[y]
        out.append(dict(season=y, playoffs=rounds, consolation=cons, result=res))
    return out


def h2h_data(cfg, hall, hist, league):
    """Every game since the first season as [season, week, home_idx, away_idx, home_score, away_score, flag]."""
    first = int(cfg.get("first_season", 2010))
    who = hall["who"]
    names, idx = [], {}

    def ix(n):
        if n not in idx:
            idx[n] = len(names)
            names.append(n)
        return idx[n]
    games = []
    for y, weeks in (hist or {}).items():
        if int(y) < first:
            continue
        for w, gl in weeks.items():
            for g in gl:
                h, a, hs, as_ = g[:4]
                if hs == 0 and as_ == 0:
                    continue
                games.append([int(y), int(w), ix(who(h, int(y))), ix(who(a, int(y))), hs, as_, g[4] if len(g) > 4 else ""])
    for g in league["games"]:
        if g["final"] and (g["home_score"] or g["away_score"]):
            y = int(league["season"])
            games.append([y, g["week"], ix(who(g["home"], y)), ix(who(g["away"], y)), g["home_score"], g["away_score"], g.get("flag", "")])
    games.sort(key=lambda r: (r[0], r[1]))
    return dict(names=names, games=games)


def charts_data(league, cfg, names, boxes):
    """Season series for the Charts tab: rank and record by week, weekly scores, lineup efficiency."""
    reg = cfg["regular_season_weeks"]
    finals = [g for g in league["games"] if g["final"]]
    weeks = sorted({g["week"] for g in finals})
    mgrs = list(names.values())
    score = {m: {} for m in mgrs}
    for g in finals:
        score[names[g["home"]]][g["week"]] = g["home_score"]
        score[names[g["away"]]][g["week"]] = g["away_score"]
    for week, row in idle_scores(cfg.get("all_boxes", boxes), league["season"], names).items():
        for m, v in row.items():
            score[m].setdefault(week, v)
    cum = {m: [0.0, 0, 0.0, 0] for m in mgrs}       # wins, losses, points, ties
    rank, rec = {m: [] for m in mgrs}, {m: [] for m in mgrs}
    for w in [x for x in weeks if x <= reg]:
        for g in [x for x in finals if x["week"] == w]:
            for me, mine, theirs in ((g["home"], g["home_score"], g["away_score"]), (g["away"], g["away_score"], g["home_score"])):
                c = cum[names[me]]
                c[2] += mine
                if mine > theirs: c[0] += 1
                elif mine < theirs: c[1] += 1
                else: c[3] += 1
        order = sorted(mgrs, key=lambda m: (-(cum[m][0] + cum[m][3] / 2.0), -cum[m][2]))
        for i, m in enumerate(order):
            rank[m].append(i + 1)
            rec[m].append("%d-%d" % (cum[m][0], cum[m][1]) + ("-%d" % cum[m][3] if cum[m][3] else ""))
    reg_weeks = [x for x in weeks if x <= reg]
    final_order = sorted(mgrs, key=lambda m: rank[m][-1] if rank[m] else 99)
    eff = {m: [0.0, 0.0, 0] for m in mgrs}
    inv = {v: k for k, v in names.items()}
    for b in (boxes or {}).values():
        for tid, t in b["teams"].items():
            m = names.get(int(tid))
            if m and t.get("optimum"):
                eff[m][0] += t["total"]; eff[m][1] += t["optimum"]; eff[m][2] += 1
    return dict(weeks=weeks, regWeeks=reg_weeks, mgrs=final_order,
                rank=[rank[m] for m in final_order], rec=[rec[m] for m in final_order],
                score=[[score[m].get(w) for w in weeks] for m in final_order],
                eff=[dict(mgr=m, actual=round(eff[m][0], 1), best=round(eff[m][1], 1), n=eff[m][2]) for m in final_order if eff[m][2]])


WAVE_NAMES = ["Thursday and Sunday's early games", "Sunday's late-afternoon games", "Sunday night", "Monday night"]


def story_of(W, L, bw, bl, ws, ls):
    """How a matchup unfolded, from per-wave points, top starters and bench points."""
    out = []
    cw = cl = 0.0
    diffs = []
    for k in range(4):
        has = any(x[3] == k + 1 for x in bw["starters"] + bl["starters"])
        cw += bw["waves"][k]; cl += bl["waves"][k]
        if has:
            diffs.append((k, round(cw - cl, 2), round(cw, 2), round(cl, 2)))
    if diffs:
        signs = [1 if d[1] > 0.005 else (-1 if d[1] < -0.005 else 0) for d in diffs]
        nz = [x for x in signs if x]
        changes = sum(1 for a, b in zip(nz, nz[1:]) if a != b)
        first = diffs[0]
        trail = min(diffs, key=lambda d: d[1])
        if all(x > 0 for x in signs):
            if first[1] >= 30:
                out.append("%s opened a %.0f-point lead in %s and never looked back." % (W, first[1], WAVE_NAMES[first[0]]))
            else:
                out.append("%s led after every window and held on." % W)
        elif trail[1] < 0:
            k = trail[0]
            rest_w = round(ws - trail[2], 1); rest_l = round(ls - trail[3], 1)
            out.append("%s led by %.1f after %s, but %s outscored them %.1f to %.1f the rest of the way." % (
                L, -trail[1], WAVE_NAMES[k], W, rest_w, rest_l))
        if changes >= 2:
            out.append("The lead changed hands %d times." % changes)
        last = diffs[-1][0]
        if last >= 2 and len(diffs) > 1:
            before = diffs[-2]
            late_l = sum(1 for x in bl["starters"] if x[3] == last + 1)
            if late_l and 0 < before[1] <= 25 and all(x > 0 for x in signs[-2:]):
                out.append("Going into %s, %s led %.1f to %.1f with %d of %s's starters still to play." % (
                    WAVE_NAMES[last], W, before[2], before[3], late_l, L))
    both = [(x[2], x[0], x[1], W) for x in bw["starters"]] + [(x[2], x[0], x[1], L) for x in bl["starters"]]
    if both:
        top = max(both)
        out.append("%s's %s had the best score of any starter, %.1f." % (top[3], top[1], top[0]))
        dud = min(both)
        if dud[0] <= 1.0:
            out.append("%s's %s gave them %s." % (dud[3], dud[1], "nothing" if dud[0] <= 0 else "only %.1f" % dud[0]))
    left = bl["optimum"] - bl["total"]
    if bl["optimum"] and bl["optimum"] > ws + 0.005:
        out.append("A perfect lineup would have given %s %.1f and the win. They left %.1f on the bench." % (L, bl["optimum"], left))
    elif left >= 12:
        out.append("%s left %.1f points on the bench." % (L, left))
    return " ".join(out)


def _pick(opts, w, i):
    return opts[(w * 7 + i) % len(opts)]


def featured(w, rows, sc, state, names, hall_ctx, season, box_for=None):
    """The four weekly matchup categories, each with a short auto-written blurb."""
    rank = {m: 1 + sum(1 for v in sc.values() if v > sc[m]) for m in sc}
    n = len(sc)
    def ord_(k): return "%d%s" % (k, "th" if 10 <= k % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(k % 10, "th"))
    def vs_avg(m):
        return sc[m] - state[m]["avg"]
    def hist_line(m, high):
        if not hall_ctx:
            return ""
        r = hall_ctx(sc[m], high)
        if r and r[0] <= 10:
            return " %s's %.2f is the %s-%s score in %s history." % (
                m, sc[m], ord_(r[0]), "highest" if high else "lowest", r[1])
        return ""
    out = []
    def entry(key, title, blurb, r, text):
        bx = box_for(w, r["winner"], r["loser"]) if box_for else None
        out.append(dict(key=key, title=title, blurb=blurb, winner=r["winner"], loser=r["loser"],
                        story=story_of(r["winner"], r["loser"], bx[0], bx[1], r["ws"], r["ls"]) if bx else "",
                        waves=[bx[0]["waves"], bx[1]["waves"]] if bx else None,
                        ws=r["ws"], ls=r["ls"], margin=r["margin"], total=round(r["ws"] + r["ls"], 2),
                        rank_w=rank[r["winner"]], rank_l=rank[r["loser"]], n=n, text=text))
    # FML: highest combined score
    r = max(rows, key=lambda r: r["ws"] + r["ls"])
    W, L = r["winner"], r["loser"]
    beaten = sum(1 for m, v in sc.items() if m not in (W, L) and v < r["ls"])
    t = _pick([
        "%s and %s put up %.2f points between them, the most of any matchup this week, and %s came out ahead %.2f to %.2f.",
        "A shootout. %s and %s combined for %.2f points, and %s outlasted them %.2f to %.2f.",
    ], w, 0)
    text = t % (W, L, r["ws"] + r["ls"], W, r["ws"], r["ls"])
    text += " %s's score ranked %s of %d" % (W, ord_(rank[W]), n)
    text += (", and %s's %.2f would have beaten %d other teams, but it was not enough." % (L, r["ls"], beaten)) if beaten >= 6 else \
            (" and %s finished %s." % (L, ord_(rank[L])))
    text += hist_line(W, True)
    entry("fml", "FML matchup", "Highest combined score of the week.", r, text)
    # Surf and Turf: biggest blowout
    r = max(rows, key=lambda r: r["margin"])
    W, L = r["winner"], r["loser"]
    d = vs_avg(L)
    t = _pick([
        "%s rolled over %s %.2f to %.2f, a %.2f-point gap.",
        "No contest. %s beat %s %.2f to %.2f for a %.2f-point margin.",
    ], w, 1)
    text = t % (W, L, r["ws"], r["ls"], r["margin"])
    text += " %s had the week's #%d score and %s had #%d." % (W, rank[W], L, rank[L])
    if d <= -15:
        text += " %s came in %.1f points under their season average." % (L, -d)
    text += hist_line(W, True) or hist_line(L, False)
    entry("surf", "Surf and Turf matchup", "Biggest blowout of the week.", r, text)
    # Game of inches: closest
    r = min(rows, key=lambda r: r["margin"])
    W, L = r["winner"], r["loser"]
    t = _pick([
        "%s edged %s %.2f to %.2f, separated by %.2f points.",
        "It came down to the wire. %s held off %s %.2f to %.2f, a margin of just %.2f.",
    ], w, 2)
    text = t % (W, L, r["ws"], r["ls"], r["margin"])
    if r["margin"] <= 1:
        text += " Less than a point, so one extra catch for %s could have flipped it." % L
    elif r["margin"] <= 3:
        text += " A single play going the other way could have changed the winner."
    elif r["margin"] >= 10:
        text += " Nothing was truly close this week."
    entry("inches", "Game of Inches matchup", "Closest margin of victory.", r, text)
    # Sappo: lowest combined score
    r = min(rows, key=lambda r: r["ws"] + r["ls"])
    W, L = r["winner"], r["loser"]
    t = _pick([
        "%s and %s combined for only %.2f points, the lowest of any matchup. %s took it %.2f to %.2f.",
        "Not much offense here. %s and %s managed %.2f points between them, and %s got the win %.2f to %.2f.",
    ], w, 3)
    text = t % (W, L, r["ws"] + r["ls"], W, r["ws"], r["ls"])
    lowm = min(sc, key=lambda m: sc[m])
    if lowm in (W, L):
        text += " %s had the lowest score of the week." % lowm
    d = vs_avg(L)
    if d <= -15:
        text += " %s was %.1f points below their average." % (L, -d)
    text += hist_line(lowm, False) if lowm in (W, L) else ""
    entry("sappo", "Sappo matchup", "Lowest combined score of the week.", r, text)
    return out


def compute(league, cfg, rules, draft_rows, history, hist=None, seasons=None, boxes=None):
    names = {int(k): v for k, v in cfg["teams"].items()}
    pay = cfg["payouts"]
    starts = [p["start"] for p in normalize.fill_starts(sorted(league["periods"], key=lambda p: p["week"]), cfg.get("season", 2026))]

    # ---- completed weeks and scores
    by_week = {}
    for g in league["games"]:
        by_week.setdefault(g["week"], []).append(g)
    weeks = [w for w in sorted(by_week) if by_week[w] and all(g["final"] for g in by_week[w])]
    scores = {m: [] for m in names.values()}
    idle = idle_scores(cfg.get("all_boxes", boxes), league["season"], names)
    highs, blow = [], []
    low = None        # (score, manager) over the regular season
    blowout = None    # (margin, winner, loser) over the whole season
    for w in weeks:
        wk_scores = {}
        wk_margin = 0.0
        for g in by_week[w]:
            h, a = names[g["home"]], names[g["away"]]
            wk_scores[h], wk_scores[a] = g["home_score"], g["away_score"]
            margin = abs(g["home_score"] - g["away_score"])
            wk_margin = max(wk_margin, margin)
            win, lose = (h, a) if g["home_score"] > g["away_score"] else (a, h)
            if blowout is None or margin > blowout[0]:      # any week, playoffs and consolation included
                blowout = (margin, win, lose)
        for m, v in idle.get(w, {}).items():
            wk_scores.setdefault(m, v)
        for m in scores:
            scores[m].append(wk_scores.get(m))
        highs.append(max(wk_scores, key=lambda m: wk_scores[m]))
        blow.append(round(wk_margin, 2))
        if w <= cfg["regular_season_weeks"]:
            for m, s in wk_scores.items():
                if low is None or s < low[0]:
                    low = (s, m)

    # ---- standings
    st = sorted(league["standings"], key=lambda r: r["rank"])
    rank_of = {names[r["team_id"]]: r["rank"] for r in st}
    rec_of = {names[r["team_id"]]: r for r in st}

    # ---- transactions (adds only cost money)
    starts_sorted = starts
    tx_rows = []
    claims = [t for t in league["transactions"] if t["kind"] == "CLAIM"]
    bids_known = any(t.get("bid") for t in claims)       # Fleaflicker leaves a bid out when it is $0
    for t in sorted(league["transactions"], key=lambda t: t["t"]):
        if t["kind"] in ("ADD", "CLAIM"):
            bid = (t.get("bid") or 0) if (bids_known and t["kind"] == "CLAIM") else None
            tx_rows.append([names[t["team"]], "Waiver" if t["kind"] == "CLAIM" else "Free Agent",
                            week_of(t["t"], starts_sorted), t["player"], t.get("pos", ""), bid, t["t"]])
    tx_count = {m: 0 for m in names.values()}
    for r in tx_rows:
        tx_count[r[0]] += 1
    pool = len(tx_rows) * pay["transaction_fee"]

    # ---- player awards (rostered players only, season total through the last full week)
    owned = [p for p in league["players"] if p.get("owner") in names]
    owned.sort(key=lambda p: -p["total"])
    mvp = owned[0]
    leaders = {}
    for pos in POS_ORDER:
        cands = [p for p in owned if p["pos"] == pos]
        pick = cands[0]
        if pick is mvp and len(cands) > 1:   # MVP's position pays the runner-up
            pick = cands[1]
        leaders[POS_LABEL.get(pos, pos)] = pick
    def card(p):
        return {"player": p["name"], "mgr": names[p["owner"]], "pts": round(p["total"], 2)}
    pos_out = {"mvp": dict(card(mvp), pos=POS_LABEL.get(mvp["pos"], mvp["pos"]))}
    pos_out.update({k: card(v) for k, v in leaders.items()})
    for pos in POS_ORDER:                # the three best at each position, for comparison
        pos_out[POS_LABEL.get(pos, pos)]["top"] = [card(p) for p in owned if p["pos"] == pos][:3]

    # ---- money
    top_seed = next(m for m, r in rank_of.items() if r == 1)
    place_pool = cfg["base_pool"] + pool
    final = cfg.get("final_places") or places_from_games(league, names)
    # once the playoffs start, place money only counts when it is locked in
    pg = [g for g in league["games"] if g["final"] and g.get("flag") == "p"]
    playoffs_on = bool(pg) and not final
    alive, finalists = set(), set()
    if playoffs_on:
        alive = {m for m, r in rank_of.items() if r <= cfg["playoff_teams"]}
        for g in pg:
            win, lose = (g["home"], g["away"]) if g["home_score"] >= g["away_score"] else (g["away"], g["home"])
            alive.discard(names[lose])
            if g["week"] == cfg["regular_season_weeks"] + 2:      # semifinal winner: second place or better
                finalists.add(names[win])
        semis_done = bool(finalists)
        if semis_done:                                            # semifinal losers still play for third
            third = {names[g["home"] if g["home_score"] < g["away_score"] else g["away"]]
                     for g in pg if g["week"] == cfg["regular_season_weeks"] + 2}
    money = {}
    for m in names.values():
        wh = highs.count(m) * pay["weekly_high"]
        mv = pay["mvp"] if pos_out["mvp"]["mgr"] == m else 0
        ps = sum(pay["position"] for k in leaders if pos_out[k]["mgr"] == m)
        sd = pay["top_seed"] if m == top_seed else 0
        r = rank_of[m]
        if playoffs_on:
            place_rank = 2 if m in finalists else None
        elif final:
            place_rank = final.index(m) + 1 if m in final else None
        else:
            place_rank = r if r <= 3 else None
        pl = pay["place_pct"][place_rank - 1] * place_pool if place_rank else 0
        if r > cfg["playoff_teams"]:
            pl -= pay["trophy_plate"]
        money[m] = dict(weekHigh=wh, mvp=mv, pos=ps, seed=sd, place=round(pl, 2),
                        tx=tx_count[m] * pay["transaction_fee"])
    for m, d in money.items():
        d["payout"] = round(d["weekHigh"] + d["mvp"] + d["pos"] + d["seed"] + d["place"] - d["tx"], 2)

    # ---- week-over-week change
    through = weeks[-1] if weeks else 0
    prior = [int(k) for k in history if int(k) < through]
    prev = history[str(max(prior))] if prior else {}
    teams_out = []
    for m in sorted(names.values(), key=lambda m: rank_of[m]):
        d = money[m]
        p0 = prev.get(m, d["payout"])
        rec = rec_of[m]
        teams_out.append(dict(rank=rank_of[m], name=m, dues=cfg["dues"], tx=tx_count[m],
            weekHigh=d["weekHigh"], mvp=d["mvp"], pos=d["pos"], seed=d["seed"], place=d["place"],
            po=("" if not playoffs_on else "final" if m in finalists else "third" if finalists and m in third
                else "alive" if m in alive else "out"),
            payout=d["payout"], prev=round(p0, 2), change=round(d["payout"] - p0, 2),
            record="%d-%d%s" % (rec["wins"], rec["losses"], ("-%d" % rec["ties"]) if rec.get("ties") else ""),
            pf=round(rec["pf"], 2), team=rec["name"]))
    history = dict(history)
    history[str(through)] = {m: money[m]["payout"] for m in money}

    # ---- draft
    draft = []
    for m in sorted(names.values(), key=lambda m: rank_of[m]):
        pl = [dict(pos=r["pos"], name=(r["player"] + (" " + r["nfl"] if r["nfl"] else "")), price=int(r["price"]))
              for r in draft_rows if r["manager"] == m]
        spent = sum(p["price"] for p in pl)
        draft.append(dict(mgr=m, players=pl, spent=spent, unused=200 - spent, n=len(pl)))

    # ---- power rankings and weekly recaps
    reg = cfg["regular_season_weeks"]
    pnow = power_table(len(weeks), weeks, by_week, names, reg)
    pprev = power_table(len(weeks) - 1, weeks, by_week, names, reg) if len(weeks) > 1 else None
    power = []
    if pnow:
        for m in sorted(pnow, key=lambda m: pnow[m]["rank"]):
            d = dict(pnow[m]); d["name"] = m
            d["prev"] = pprev[m]["rank"] if pprev else d["rank"]
            d["record"] = rec_of[m]["wins"], rec_of[m]["losses"]
            d["record"] = "%d-%d" % d["record"]
            power.append(d)
    # the table as it stood after every week so far
    power_hist = []
    for k in range(1, len(weeks) + 1):
        tab = power_table(k, weeks, by_week, names, reg)
        if tab:
            power_hist.append(dict(week=weeks[k - 1], rows=[dict(name=m, rank=d["rank"], score=d["score"], allplay=d["allplay"],
                form=d["form"], ppg=d["ppg"], luck=d["luck"], record="%d-%d" % (int(d["wins"]), int(d["games"] - d["wins"])))
                for m, d in sorted(tab.items(), key=lambda kv: kv[1]["rank"])]))
    # playoff rankings: only between the end of the regular season and the final, only teams still playing for money
    po_power = []
    if pnow and len(weeks) and weeks[-1] >= reg and not final:
        for t in teams_out:
            if t["po"] in ("alive", "final", "third") or (not t["po"] and t["rank"] <= cfg["playoff_teams"]):
                i = [j for j, w in enumerate(weeks) if w > reg]
                pts_po = [scores[t["name"]][j] for j in i if scores[t["name"]][j] is not None]
                avg = sum(pts_po) / len(pts_po) if pts_po else None
                form = pnow[t["name"]]["form"]
                po_power.append(dict(name=t["name"], seed=t["rank"], form=form, avg=round(avg, 2) if avg is not None else None,
                    score=round(.6 * avg + .4 * form if avg is not None else form, 1)))
        po_power.sort(key=lambda r: (-r["score"], r["seed"]))
    # running record and scoring average after each completed week
    state, run = {}, {m: dict(w=0, l=0, pts=0.0, n=0) for m in names.values()}
    for w in weeks:
        for g in by_week[w]:
            for m, mine, theirs in ((names[g["home"]], g["home_score"], g["away_score"]),
                                    (names[g["away"]], g["away_score"], g["home_score"])):
                run[m]["pts"] += mine; run[m]["n"] += 1
                if w <= reg:
                    run[m]["w"] += mine > theirs; run[m]["l"] += mine < theirs
        state[w] = {m: dict(w=v["w"], l=v["l"], avg=(v["pts"] / v["n"] if v["n"] else 0.0)) for m, v in run.items()}
    hall = hall_of(cfg, league, hist or {}, seasons or {}, {int(k): v for k, v in cfg["teams"].items()})
    br = brackets(cfg, hall, seasons or {}, hist or {}, league)
    cfg_s = dict(cfg, sappo=dict({str(b["season"]): b["result"]["sappo"] for b in br if "sappo" in b["result"]}, **(cfg.get("sappo") or {})))
    ek = hall["era_key"](league["season"])
    era_scores = [r[3] for r in hall["scores"] if hall["era_key"](r[0]) == ek]
    era_name = next(e["name"] for e in hall["eras"] if e["key"] == ek)
    def hall_ctx(score, high):
        if not hall["ready"]:
            return None
        k = 1 + sum(1 for v in era_scores if (v > score if high else v < score))
        return k, era_name
    inv = {v: k for k, v in names.items()}
    box_index = {(b["week"], frozenset(int(t) for t in b["teams"])): b for b in (boxes or {}).values()}
    def box_for(w, W, L):
        b = box_index.get((w, frozenset((inv[W], inv[L]))))
        return (b["teams"][str(inv[W])], b["teams"][str(inv[L])]) if b else None
    recaps = []
    for i, w in enumerate(weeks):
        pn = power_table(i + 1, weeks, by_week, names, reg)
        pp = power_table(i, weeks, by_week, names, reg) if i else None
        recaps.append(recap_for(w, by_week, names, cfg, pn, pp, pay["weekly_high"], state[w], hall_ctx, box_for, idle.get(w)))
    recaps.reverse()


    # ---- home page extras
    cur = league.get("current_week") or (weeks[-1] if weeks else 1)
    kick = None
    for b in (boxes or {}).values():
        if weeks and b["week"] == weeks[-1]:
            for tid, t in b["teams"].items():
                for p_ in t.get("starters", []):
                    if p_[1] == "K" and (kick is None or p_[2] > kick["pts"]):
                        kick = dict(player=p_[0], pts=p_[2], mgr=names.get(int(tid), ""), week=b["week"])
    slate = [dict(home=names[g["home"]], away=names[g["away"]], hs=g["home_score"], as_=g["away_score"], final=g["final"], flag=g.get("flag", ""))
             for g in league["games"] if g["week"] == cur]
    champ_, second_, third_, sappo_ = finals.finals(league["games"], names)
    home = dict(current=cur, kicker=kick, slate=slate, champion=champ_, second=second_, third=third_, sappo=sappo_)

    data = dict(home=home, teams=teams_out, weeks=["Week %d" % w for w in weeks], scores=scores, highs=highs, blow=blow,
        pos=pos_out, tx=tx_rows, draft=draft, rules=rules, power=power, powerHist=power_hist, bids=bid_report(cfg.get("all_boxes", boxes), hall), ir=ir_report(cfg.get("all_boxes", boxes), hall), twih=week_history(cfg, hall, hist or {}, int(league["season"]), through), poPower=po_power, recaps=recaps, hall={k: hall[k] for k in ("ready", "eras", "fame", "shame", "seasons")}, alltime=dict(alltime(cfg_s, hall, seasons or {}, hist or {}), brackets=br), h2h=h2h_data(cfg, hall, hist or {}, league), charts=charts_data(league, cfg, names, boxes),
        side=dict(seed=top_seed, victor=blowout[1], loser=blowout[2], margin=round(blowout[0], 2),
                  victim=low[1], low=round(low[0], 2)),
        meta=dict(txBids=bids_known, playoffsOn=playoffs_on, prizes=[round(p * place_pool, 2) for p in pay["place_pct"]], placesFinal=bool(final), firstSeason=cfg.get("first_season", 2010), regularWeeks=cfg["regular_season_weeks"], playoffTeams=cfg["playoff_teams"], through=through, season=cfg["season"], title=cfg["title"],
                  updated=datetime.now(timezone.utc).strftime("%b %d, %Y"), pool=pool))
    data["keepers"] = keepers.build(cfg, names, boxes, draft_rows, tx_rows, cfg.get("injuries"))
    data["leaders"] = leaderbook.build(cfg.get("leaders"), hall["who"], data["pos"], cfg["season"])
    data["trades"] = tradebook.build(cfg.get("trades"), hall["who"], hist, cfg.get("champions"), league)
    return data, history


def render(data, template_path):
    html = Path(template_path).read_text()
    blob = "const DATA = " + json.dumps(data, separators=(",", ":"), ensure_ascii=False) + ";"
    assert "/*__DATA__*/" in html
    return html.replace("/*__DATA__*/", blob.replace("</", "<\\/"))


def doink_review(col, boxes):
    """How a week's column did once it is over: each pick graded, plus players far above or below their average."""
    games, players, bench = [], [], []
    for g in col["games"]:
        box = (boxes or {}).get(g["id"])
        if not box:
            return None
        sides = [(t, box["teams"].get(str(t["id"]))) for t in g["teams"]]
        if not all(b and b["total"] for _, b in sides):
            return None
        for t, b in sides:
            avg = {(r[0], r[1]): r[2] for part in ("starters", "bench", "ir") for r in t[part] if r[2] is not None}
            for r in b["starters"]:
                hurt = len(r) > 4 and r[4] and not r[2]              # did not play: not a flop
                if (r[0], r[1]) in avg and not hurt:
                    players.append(dict(name=r[0], pos=r[1], mgr=t["name"], pts=r[2], avg=avg[(r[0], r[1])],
                                        diff=round(r[2] - avg[(r[0], r[1])], 1)))
            bench += [dict(name=r[0], mgr=t["name"], pts=r[2]) for r in b["bench"]]
        (pt, pb), (ot, ob) = sorted(sides, key=lambda s: s[0]["id"] != g["pick"])
        mine, theirs = (float(x) for x in g["score"].split("-"))
        got, other = pb["total"], ob["total"]
        said, was = mine - theirs, got - other
        if was > 0:
            verdict = "hit"
            note = ("Right winner, and close on the margin." if abs(was - said) <= 8 else
                    "Right winner. I said by %.0f, and it was by %.0f." % (said, was))
        else:
            verdict = "miss" if was < 0 else "tie"
            worst = max(((pt["name"], got - mine), (ot["name"], other - theirs)), key=lambda x: abs(x[1]))
            note = "Doinked. %s won by %.0f, and %s finished %.0f %s my number." % (
                ot["name"], -was, worst[0], abs(worst[1]), "above" if worst[1] > 0 else "below")
        games.append(dict(title=(g.get("label") or "").split(" \u00b7 ")[-1], emoji=g.get("emoji", ""), pick=pt["name"],
                          other=ot["name"], said=g["score"], was="%.2f-%.2f" % (got, other), verdict=verdict, note=note))
    players.sort(key=lambda p: -p["diff"])
    return dict(games=games, hits=sum(g["verdict"] == "hit" for g in games),
                misses=sum(g["verdict"] == "miss" for g in games),
                up=[p for p in players[:4] if p["diff"] > 0], down=[p for p in players[::-1][:4] if p["diff"] < 0],
                bench=max(bench, key=lambda p: p["pts"]) if bench else None)


def picks_report(picks, games, boxes):
    """The weekly Coffin Corner column, newest first, each pick marked right or wrong once the game is final."""
    finals = {g["id"]: {str(g["home"]): g["home_score"], str(g["away"]): g["away_score"]} for g in games if g.get("final")}
    out = []
    for key, col in (picks or {}).items():
        season, week = (int(x) for x in key.split("-"))
        rows = []
        for g in col["games"]:
            score = finals.get(g["id"])
            if score is None:                                  # a past season: use the saved box score
                box = (boxes or {}).get(g["id"])
                score = {k: t["total"] for k, t in box["teams"].items()} if box else None
            item = {k: v for k, v in g.items() if k != "id"}
            if score:
                a, b = (score.get(str(t["id"]), 0) for t in g["teams"])
                item["final"] = [a, b]
                item["hit"] = None if a == b else (g["teams"][0 if a > b else 1]["id"] == g["pick"])
            rows.append(item)
        out.append(dict(season=season, week=week, as_of=col["as_of"], intro=col.get("intro", ""), games=rows,
                        review=doink_review(col, boxes)))
    return sorted(out, key=lambda c: (c["season"], c["week"]), reverse=True)


def add_current_draft(arch, draft, league, boxes):
    """Append this season's draft (data/draft.csv) to the past seasons on the Draft history page."""
    season = int(league["season"])
    if not arch or not draft or any(p[0] == season for p in arch["picks"]):
        return arch
    import difflib
    total, weekly = {p["name"]: p["total"] for p in league["players"]}, {}
    for b in (boxes or {}).values():
        if b.get("season") == season and "teams" in b:
            for t in b["teams"].values():
                for r in t["starters"] + t["bench"]:
                    weekly.setdefault(r[0], {})[b["week"]] = r[2]
    known = sorted(set(total) | set(weekly) | {p[2] for p in arch["picks"]})
    last = {(p[1], p[2]): p[4] for p in arch["picks"] if p[0] == season - 1}
    rows = []
    for d in draft:
        name, pos, price = d["player"].strip(), d["pos"].strip(), int(d["price"])
        scored = set(total) | set(weekly)
        if pos in ("DEF", "D/ST"):                             # drafted by city; scores are listed by full team name
            lookup = next((n for n in sorted(scored) if n.startswith(name + " ")), name)
        else:
            if name not in known:                              # tidy spelling slips
                plain = name[:-4] if name.endswith(" III") else name
                near = [plain] if plain in scored else difflib.get_close_matches(name, known, 1, 0.88)
                name = near[0] if near else name
            lookup = name
        pts = total.get(lookup)
        if pts is None and lookup in weekly:
            pts = sum(weekly[lookup].values())
        kept = 2 if last.get((d["manager"], name)) == price - 10 else 0
        rows.append([season, d["manager"], name, "DEF" if pos == "D/ST" else pos, price,
                     None if pts is None else round(pts, 2), kept])
    bids = [r for r in rows if not r[6]]
    spent = sum(r[4] for r in bids) or 1
    share = [round(100 * sum(r[4] for r in bids if test(r[3])) / spent, 1)
             for test in (lambda p: p == "RB", lambda p: p == "WR", lambda p: p == "QB", lambda p: p not in ("RB", "WR", "QB"))]
    return dict(arch, picks=arch["picks"] + rows, spend=arch["spend"] + [[season] + share], draft_last=season)


def load_inputs(root=ROOT):
    cfg = json.loads((root / "config.json").read_text())
    league = json.loads((root / "data" / "league.json").read_text())
    rules = [l.rstrip() for l in (root / "data" / "rules.txt").read_text().splitlines() if l.strip()]
    with open(root / "data" / "draft.csv", newline="") as f:
        draft = list(csv.DictReader(f))
    hp = root / "data" / "history.json"
    history = json.loads(hp.read_text()) if hp.exists() else {}
    def opt(name):
        pth = root / "data" / name
        return json.loads(pth.read_text()) if pth.exists() else {}
    champs = opt("champions.json")
    if champs:
        cfg["champions"] = champs
    sappo = opt("sappo.json")
    if sappo:
        cfg["sappo"] = sappo
    tr = opt("trades.json")
    if tr:
        cfg["trades"] = tr
    ld = opt("leaders.json")
    if ld:
        cfg["leaders"] = ld
    arch = opt("archive.json")
    if arch:
        cfg["archive"] = arch
    inj = opt("injuries.json")
    if inj:
        cfg["injuries"] = inj
    return cfg, league, rules, draft, history, opt("scores_history.json"), opt("seasons.json"), opt("boxscores.json")


def main():
    cfg, league, rules, draft, history, hist, seasons, boxes = load_inputs()
    # box scores pile up across seasons: the current pages use this season's only, the IR report uses all of them
    ids = {g.get("id") for g in league["games"]}
    all_boxes = {k: dict(v, season=v.get("season") or int(league["season"])) if k in ids else v for k, v in (boxes or {}).items()}
    cfg["all_boxes"] = all_boxes
    boxes = {k: v for k, v in all_boxes.items() if k in ids}
    data, history = compute(league, cfg, rules, draft, history, hist, seasons, boxes)
    data["archive"] = add_current_draft(cfg.get("archive"), draft, league, all_boxes)
    pp = ROOT / "data" / "picks.json"
    data["picks"] = picks_report(json.loads(pp.read_text()) if pp.exists() else {}, league["games"], all_boxes)
    out = ROOT / "site"
    out.mkdir(exist_ok=True)
    (out / "index.html").write_text(render(data, ROOT / "templates" / "index.html"))
    (ROOT / "data" / "history.json").write_text(json.dumps(history, indent=1))
    print("Built site/index.html through week", data["meta"]["through"])


if __name__ == "__main__":
    sys.exit(main())
