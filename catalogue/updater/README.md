# Monthly price check

Re-reads every price in `catalogue/hu/*.json` from the service's own page. An unchanged price gets
a new `checkedOn`. Anything else is only listed, for a person to check: no price is ever changed
and nothing is ever deleted. Python 3.12, standard library only. GitHub runs it on the 1st of each month
(`.github/workflows/prices.yml`) and puts the list in one open issue, "Prices to check".

By hand, in `catalogue/`:

    python3 -m updater --country HU [--only SERVICE_ID] [--dry-run] [--report FILE]
    python3 -m updater --only-dates OLD_DIR NEW_DIR   # fails unless only the dates differ
    python3 -m unittest discover -s updater/tests -t .

## Parts

- `fetch.py`: one request at a time per site, 3 seconds apart, our own User-Agent, `robots.txt`
  obeyed, 5 MB at most. 401, 403, 429 or a bot check is "blocked": the site is left alone.
- `read.py`: finds the amounts. A `Reader` is `read(page_text, plans) -> {planId: Reading}`, so an
  AI reader can be added. The run does not take a reader's word: the quote must stand on the page
  and hold the amount.
- `decide.py`: `same`, `changed`, `odd` (more than 50% apart), `wrong_currency`, `not_found`,
  `blocked`.
- `report.py`: the list and the issue.

## sources.json

One entry per service with prices. `form`:

- `text`: the words on the page. `source`: the page as sent, for data inside it.
- `google_feed`, `xbox`: the public data the page itself loads.
- `none`: not readable yet, with the reason.

The address is the plan's `sourceUrl`. `needsHungary: true` reads it through `PRICE_PROXY_URL`
(an HTTP proxy address; `{country}` becomes `HU`), and skips it while that is not set. To use it
in GitHub, add it as a secret and pass it to the "Read the prices" step with `env`.

A rule is a list of regular expressions. Every one must be found, and all that is found must be
one price; otherwise the plan is listed. `{price}` is the amount to take, `{other}` one to step
over, `{gap}` up to 12 lines with no amount. Tie each pattern to the plan's own heading or product
code, so that a redesign finds nothing rather than a neighbour's price.

## When the list says a price could not be read

Open the page. If the price is the same, the page's layout changed: fix the rule. If the price
changed, edit the price file and its `checkedOn` by hand (`python3 check.py hu/*.json`).
