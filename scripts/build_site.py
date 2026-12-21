"""Compute standings, payouts and awards from data/league.json and write site/index.html.

Run:  python scripts/build_site.py
Inputs : config.json, data/league.json (from fetch_data.py), data/draft.csv,
         data/rules.txt, data/history.json
Outputs: site/index.html, data/history.json (updated)
"""
import bisect, csv, json, sys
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


def recap_for(w, by_week, names, cfg, power_now, power_prev, weekly_high_pay):
    games = by_week[w]
    sc = {}
    rows = []
    for g in games:
        h, a = names[g["home"]], names[g["away"]]
        sc[h], sc[a] = g["home_score"], g["away_score"]
        win, lose = (h, a) if g["home_score"] >= g["away_score"] else (a, h)
        rows.append(dict(home=h, away=a, hs=g["home_score"], as_=g["away_score"],
                         winner=win, loser=lose, ws=sc[win], ls=sc[lose], margin=round(abs(g["home_score"] - g["away_score"]), 2)))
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
                headline=head, bullets=bullets, games=sorted(rows, key=lambda r: -r["margin"]),
                teams=len(sc), partial=len(sc) < len(names))


def compute(league, cfg, rules, draft_rows, history):
    names = {int(k): v for k, v in cfg["teams"].items()}
    pay = cfg["payouts"]
    starts = [p["start"] for p in sorted(league["periods"], key=lambda p: p["week"])]

    # ---- completed weeks and scores
    by_week = {}
    for g in league["games"]:
        by_week.setdefault(g["week"], []).append(g)
    weeks = [w for w in sorted(by_week) if by_week[w] and all(g["final"] for g in by_week[w])]
    scores = {m: [] for m in names.values()}
    highs, blow = [], []
    low = None        # (score, manager) over the regular season
    blowout = None    # (margin, winner, loser) over the regular season
    for w in weeks:
        wk_scores = {}
        wk_margin = 0.0
        for g in by_week[w]:
            h, a = names[g["home"]], names[g["away"]]
            wk_scores[h], wk_scores[a] = g["home_score"], g["away_score"]
            margin = abs(g["home_score"] - g["away_score"])
            wk_margin = max(wk_margin, margin)
            if w <= cfg["regular_season_weeks"]:
                win, lose = (h, a) if g["home_score"] > g["away_score"] else (a, h)
                if blowout is None or margin > blowout[0]:
                    blowout = (margin, win, lose)
        for m in scores:
            scores[m].append(wk_scores.get(m, 0.0))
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
    for t in sorted(league["transactions"], key=lambda t: t["t"]):
        if t["kind"] in ("ADD", "CLAIM"):
            tx_rows.append([names[t["team"]], "Waiver" if t["kind"] == "CLAIM" else "Free Agent",
                            week_of(t["t"], starts_sorted), t["player"]])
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

    # ---- money
    top_seed = next(m for m, r in rank_of.items() if r == 1)
    place_pool = cfg["base_pool"] + pool
    final = cfg.get("final_places")
    money = {}
    for m in names.values():
        wh = highs.count(m) * pay["weekly_high"]
        mv = pay["mvp"] if pos_out["mvp"]["mgr"] == m else 0
        ps = sum(pay["position"] for k in leaders if pos_out[k]["mgr"] == m)
        sd = pay["top_seed"] if m == top_seed else 0
        r = rank_of[m]
        if final:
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
    recaps = []
    for i, w in enumerate(weeks):
        pn = power_table(i + 1, weeks, by_week, names, reg)
        pp = power_table(i, weeks, by_week, names, reg) if i else None
        recaps.append(recap_for(w, by_week, names, cfg, pn, pp, pay["weekly_high"]))
    recaps.reverse()

    data = dict(teams=teams_out, weeks=["Week %d" % w for w in weeks], scores=scores, highs=highs, blow=blow,
        pos=pos_out, tx=tx_rows, draft=draft, rules=rules, power=power, recaps=recaps,
        side=dict(seed=top_seed, victor=blowout[1], loser=blowout[2], margin=round(blowout[0], 2),
                  victim=low[1], low=round(low[0], 2)),
        meta=dict(regularWeeks=cfg["regular_season_weeks"], playoffTeams=cfg["playoff_teams"], through=through, season=cfg["season"], title=cfg["title"],
                  updated=datetime.now(timezone.utc).strftime("%b %d, %Y"), pool=pool))
    return data, history


def render(data, template_path):
    html = Path(template_path).read_text()
    blob = "const DATA = " + json.dumps(data, separators=(",", ":"), ensure_ascii=False) + ";"
    assert "/*__DATA__*/" in html
    return html.replace("/*__DATA__*/", blob.replace("</", "<\\/"))


def load_inputs(root=ROOT):
    cfg = json.loads((root / "config.json").read_text())
    league = json.loads((root / "data" / "league.json").read_text())
    rules = [l.rstrip() for l in (root / "data" / "rules.txt").read_text().splitlines() if l.strip()]
    with open(root / "data" / "draft.csv", newline="") as f:
        draft = list(csv.DictReader(f))
    hp = root / "data" / "history.json"
    history = json.loads(hp.read_text()) if hp.exists() else {}
    return cfg, league, rules, draft, history


def main():
    cfg, league, rules, draft, history = load_inputs()
    data, history = compute(league, cfg, rules, draft, history)
    out = ROOT / "site"
    out.mkdir(exist_ok=True)
    (out / "index.html").write_text(render(data, ROOT / "templates" / "index.html"))
    (ROOT / "data" / "history.json").write_text(json.dumps(history, indent=1))
    print("Built site/index.html through week", data["meta"]["through"])


if __name__ == "__main__":
    sys.exit(main())
