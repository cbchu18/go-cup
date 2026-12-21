# Go Cup Football

A league site that rebuilds itself every week from Fleaflicker. It replaces the commissioner's
weekly spreadsheet: money standings, scores, transactions, the draft, awards and rules, all on
one mobile-friendly page.

No logins or passwords are involved. Fleaflicker's league data is read through its public API
using only the league id (95529).

## Set it up (about 10 minutes, free)

1. Create a new **public** repository on GitHub (for example `go-cup`). GitHub Pages is free only
   for public repositories on a free account.
2. Upload everything in this folder to it, keeping the folder structure. The hidden `.github`
   folder must come along, because it holds the weekly schedule.
3. In the repository go to **Settings > Pages** and set **Source** to **GitHub Actions**.
4. Go to the **Actions** tab, open **Update league site**, and press **Run workflow**.
5. After a minute or two the site is live at `https://YOUR-NAME.github.io/go-cup/`.

From then on it refreshes every Tuesday morning on its own.

## What you maintain

| File | When to change it |
| --- | --- |
| `data/draft.csv` | Once a year, after the live draft. One row per player: manager, position, player, NFL team, price. The draft is done on Yahoo, so Fleaflicker has no draft data. |
| `config.json` | If a manager's team changes, or after the playoffs. Set `"final_places"` to the three champions, for example `["James E.", "Calvin C.", "Shawn D."]`. Until then, place payouts follow the current standings. |
| `data/rules.txt` | When the rules change. Lines starting with `-` are rules, other lines are section titles. |

`data/league.json` and `data/history.json` are written by the weekly job. The history file is
what powers the "change since last week" numbers, so leave it alone.

## How the numbers are worked out

The rules from the old spreadsheet are in `scripts/build_site.py`:

- $40 weekly high score, counted from the Fleaflicker scoreboard. It applies to all teams in the playoff weeks too.
- $40 fantasy MVP and $30 per position leader, from season point totals of rostered players. If the MVP leads a position, the runner-up at that position gets the $30.
- $250 regular-season #1 seed, from the Fleaflicker standings.
- 60% / 30% / 10% of ($2,450 plus the transaction pool) for 1st / 2nd / 3rd.
- $1 per waiver claim or free agent add goes into the pool. Drops and trades do not count.
- Teams ranked below the playoff cutoff each pay the $2.50 trophy plate.

## Checks that were run

- `python tests/fetch_test.py` runs the download and parsing code against saved Fleaflicker
  responses, with no network.
- The Fleaflicker standings, Week 14 scoreboard, transactions and player-points responses for
  this league were compared against the spreadsheet by hand. The scores and awards match.
  Transactions match except for two typos in the spreadsheet ("Shadeur Sanders" and
  "Anthony Anderson").

The very first run on GitHub is the first time the full download runs against the live API, so
check the **Actions** tab if the site does not appear. A failed run leaves the last good site in place.

## Things to know

- The page shows manager names from `config.json`. Fleaflicker usernames and team logos are not used.
- The site is public to anyone with the link. If you want it private, other free hosts that
  support a password can serve the same `site/` folder.
- `data/league.json` starts as a snapshot built from the Week 14 spreadsheet so the site can
  build before the first live run. The first run replaces it.
