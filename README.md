# FRC Power

A Statlocker-style lookup site for FIRST Robotics Competition teams. Search a team, see its rating, stats and rivals. Everything is calculated from [The Blue Alliance](https://www.thebluealliance.com) match data.

It has two parts:

- `pipeline/` is Python. It downloads match data from 2002 onward, calculates ratings, stats and rivalries, and writes JSON to `site/data/`.
- `site/` is a static website (plain HTML, CSS and JavaScript). It only reads that JSON, so it needs no server code and no API key.

## Try it with invented data

No key needed. This builds `dist/demo.html`, a single file you can open in a browser:

    pip install numpy requests
    python pipeline/make_demo.py

## Run it on real data

1. Get a free read key from your account page on thebluealliance.com.
2. Build the data (the first run makes a few thousand requests and takes a while; later runs are fast because responses are cached in `.cache/`):

       export TBA_KEY=your-key
       python pipeline/build.py

3. View the site:

       cd site && python -m http.server 8000

   then open http://localhost:8000.

## Nightly refresh

`.github/workflows/nightly.yml` rebuilds the data every night and publishes the site on GitHub Pages. Add your key as a repository secret named `TBA_KEY`, and set Pages to deploy from GitHub Actions.

## The rating

- Everyone starts at 7,500. The scale is nominally 0 to 15,000 but has no hard limits.
- An alliance's strength is the average rating of its three teams. Win chance follows the Elo curve (a 2,500-point gap is 10 to 1 odds).
- After each match every team moves by `K x margin x (result - expected)`. Bigger upsets and bigger winning margins move it more, and a team's first matches of a season move it more.
- Each offseason, ratings drift a quarter of the way back toward 7,500, because the game changes every year.
- Surrogate and disqualified teams get no credit or blame for that match.

## The stats

- **OPR** is solved per event from qualification scores (least squares with light shrinkage).
- **OPR vs average** and **Score vs average** are percentages against that season's average, so they are comparable across years. +40% means 40% above the average.
- **Recent** covers the last two seasons. **All time** weights each season by `0.5 ^ (seasons ago / 4)`, so older years count less.
- **Rivalries** need at least 3 meetings to appear in "Beaten most" and "Lost to most". "Played with most" counts shared alliances.

All tuning values are constants at the top of `pipeline/engine.py`.

## Things to know

- TBA has the rookie season, not an exact founding date, so the page shows the rookie season.
- Region is the team's district when it belongs to one (for example Pacific Northwest, FIRST In Texas), otherwise its state or country.
- Only official events count (regionals, districts, championships). Offseason events are ignored.
- 2020 and 2021 have little or no head-to-head data, so those seasons add almost nothing.
- Icons come from TBA's team avatars. Teams without one show no icon.

## Tests

    python -m unittest discover tests

The tests run the real pipeline against `pipeline/mock_tba.py`, a fake TBA server with invented data, and check that ratings track hidden "true skill".
