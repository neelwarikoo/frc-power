#!/usr/bin/env python3
"""Build a single-file demo (dist/demo.html) from the invented mock data.

Everything in the demo is made up: it exists to show the interface without a
TBA key. It never touches site/data unless you pass --into-site.

    python pipeline/make_demo.py
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import build  # noqa: E402
from mock_tba import MOCK_KEY, MockTBA  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
BANNER = ('<p class="demo-banner">Demo with invented teams and matches. '
          'Run pipeline/build.py with a TBA key to see real data.</p>')


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "dist" / "demo.html"))
    ap.add_argument("--fragment", action="store_true", help="write a page fragment (no <html>/<head>/<body>) for artifact hosts")
    ap.add_argument("--into-site", action="store_true", help="also leave the data in site/data for local viewing")
    args = ap.parse_args(argv)

    mock = MockTBA(seed=7, n_teams=520)
    base = mock.start()
    work = Path(tempfile.mkdtemp(prefix="frc-demo-"))
    data = ROOT / "site" / "data" if args.into_site else work / "data"
    try:
        build.main(["--key", MOCK_KEY, "--api-base", base, "--today", "2026-12-17",
                    "--out", str(data), "--cache", str(work / "cache")])
    finally:
        mock.stop()

    bundle = {"data/index.json": json.loads((data / "index.json").read_text(encoding="utf-8")),
              "data/meta.json": json.loads((data / "meta.json").read_text(encoding="utf-8"))}
    for f in sorted((data / "teams").glob("*.json")):
        bundle[f"data/teams/{f.stem}.json"] = json.loads(f.read_text(encoding="utf-8"))

    html = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
    css = (ROOT / "site" / "style.css").read_text(encoding="utf-8")
    js = (ROOT / "site" / "app.js").read_text(encoding="utf-8")
    payload = json.dumps(bundle, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    html = html.replace('<link rel="stylesheet" href="style.css">', f"<style>\n{css}\n</style>")
    html = html.replace('<script src="app.js"></script>',
                        f"<script>window.FRC_BUNDLE = {payload};</script>\n<script>\n{js.replace('</script', '<\\/script')}\n</script>")
    html = html.replace('<main id="main"', BANNER + '\n<main id="main"', 1)
    if args.fragment:
        body = re.search(r"<body>(.*)</body>", html, re.S).group(1)
        head = re.search(r"<head>(.*)</head>", html, re.S).group(1)
        fonts = re.search(r'<link rel="stylesheet" href="https://fonts[^>]*>', head).group(0)
        style = re.search(r"<style>.*?</style>", head, re.S).group(0)
        desc = ("A lookup site for FIRST Robotics Competition teams, shown here with invented teams and matches. "
                "Search a team number or name, then open its overview, stats and rivalries tabs. "
                "Each team has an Elo-style rating on a 0 to 15,000 scale.")
        html = f'<title>FRC Power</title>\n<meta name="claude:search" content="{desc}">\n{fonts}\n{style}\n{body}'
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    print(f"Wrote {out} ({out.stat().st_size / 1e6:.1f} MB, {len(bundle) - 2} teams)")


if __name__ == "__main__":
    main()
