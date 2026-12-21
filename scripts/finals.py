"""Who won the championship, third place and the Sappo, from the final games."""


def finals(games, names):
    """Champion, runner-up, third place and Sappo from the final playoff and consolation games (None until decided)."""
    games = [g for g in games if g.get("final")]
    champ = second = third = sappo = None
    cg = next((g for g in games if g.get("flag") == "c"), None)
    if cg:
        h, a = names[cg["home"]], names[cg["away"]]
        champ, second = (h, a) if cg["home_score"] > cg["away_score"] else (a, h)
    tg = next((g for g in games if g.get("flag") == "t"), None)
    if tg:
        third = names[tg["home"]] if tg["home_score"] > tg["away_score"] else names[tg["away"]]
    xs = sorted({g["week"] for g in games if g.get("flag") == "x"})
    if len(xs) >= 2:
        prev = [g for g in games if g.get("flag") == "x" and g["week"] == xs[-2]]
        prev_losers = {(g["away"] if g["home_score"] > g["away_score"] else g["home"]) for g in prev}
        lg = next((g for g in games if g.get("flag") == "x" and g["week"] == xs[-1]
                   and g["home"] in prev_losers and g["away"] in prev_losers), None)
        if lg:
            sappo = names[lg["home"]] if lg["home_score"] < lg["away_score"] else names[lg["away"]]
    return champ, second, third, sappo
