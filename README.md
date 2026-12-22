# Fantasy league site

A small static site for a private fantasy football league. It rebuilds itself weekly with
GitHub Actions and is published with GitHub Pages.

## Workflows (Actions tab)

| Workflow | When to run |
| --- | --- |
| Update league site | Runs weekly on its own. Run by hand after changing data. |
| Fetch past seasons | Once, after a season ends. |
| Fetch trade history | Once, after a season ends. |
| Fetch past leaders | Once, after a season ends. |

Run **Update league site** after any of the fetch jobs. GitHub may pause the weekly schedule
after a long quiet stretch, so check it before each new season.

## Files to maintain

| File | When to change it |
| --- | --- |
| `config.json` | Each new season, when managers change, or after the playoffs. |
| `data/draft.csv` | After the draft. |
| `data/rules.txt` | When rules change. |
| `data/champions.json` | After the championship. |

The other files in `data/` are written by the workflows. Leave them alone.

## Tests

`python tests/fetch_test.py` runs without a network connection.
