#!/usr/bin/env python3
"""Download TBA data, compute ratings and stats, and write the site's JSON.

    export TBA_KEY=your-read-key
    python pipeline/build.py                # everything since 2002 -> site/data/

The first run makes a few thousand requests and takes a while. Everything is
cached in .cache/, so later runs only ask TBA about events that could still
have changed.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import sys
import time
from bisect import bisect_left
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine import (  # noqa: E402
    BASE_RATING, HALF_LIFE, K_BASE, RATING_SCALE, SEASON_RETAIN, Engine, normalize_matches,
)
from tba import DEFAULT_BASE, TBA, TBAError  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
# Regionals, districts, district/world championships, festivals and remote events.
# Offseason (99), preseason (100) and unlabeled (-1) events are left out on purpose.
OFFICIAL_TYPES = {0, 1, 2, 3, 4, 5, 6, 7}
DAY = 86400


def log(msg):
    print(msg, flush=True)


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "unknown"


def rnd(x, n=4):
    return None if x is None else round(x, n)


def fallback_region(info):
    country = (info.get("country") or "").strip()
    state = (info.get("state_prov") or "").strip()
    if country in ("USA", "United States") and state:
        return {"code": "us-" + slug(state), "name": f"{state}, USA", "type": "state"}
    if country and state and country in ("Canada", "Australia"):
        return {"code": slug(country) + "-" + slug(state), "name": f"{state}, {country}", "type": "state"}
    if country:
        return {"code": slug(country), "name": country, "type": "country"}
    return {"code": "unknown", "name": "Unknown location", "type": "unknown"}


def location(info):
    return ", ".join(p for p in (info.get("city"), info.get("state_prov"), info.get("country")) if p)


# --------------------------------------------------------------------------
# Fetching
# --------------------------------------------------------------------------

def fetch_all_teams(tba):
    teams, page = {}, 0
    while True:
        chunk = tba.get(f"/teams/{page}") or []
        if not chunk:
            return teams
        for t in chunk:
            teams[int(t["team_number"])] = t
        page += 1


def load_seasons(tba, engine, first, last, today, workers):
    for year in range(first, last + 1):
        list_age = 30 * DAY if year < today.year else 0
        raw_events = tba.get(f"/events/{year}/simple", max_age=list_age) or []
        events = [
            e for e in raw_events
            if e.get("event_type") in OFFICIAL_TYPES and e.get("start_date") and e["start_date"] <= today.isoformat()
        ]

        def fetch(e):
            ended = date.fromisoformat(e.get("end_date") or e["start_date"])
            age = math.inf if (today - ended).days > 14 else 0
            try:
                return tba.get(f"/event/{e['key']}/matches/simple", max_age=age)
            except TBAError as exc:
                log(f"  warning: skipping {e['key']}: {exc}")
                return None

        with ThreadPoolExecutor(workers) as pool:
            raw = list(pool.map(fetch, events))
        engine.add_season(year, [
            {"key": e["key"], "name": e.get("name") or e["key"], "type": e.get("event_type"),
             "start": e["start_date"], "matches": normalize_matches(m)}
            for e, m in zip(events, raw)
        ])
        info = engine.season_info[year]
        log(f"{year}: {info['events']} events, {info['matches']} matches")


def fetch_regions(tba, year, teams, numbers):
    """District membership for the latest season that has districts; otherwise state/country."""
    region_of = {}
    for y in range(year, year - 4, -1):
        districts = tba.get(f"/districts/{y}", max_age=DAY) or []
        if not districts:
            continue
        for d in districts:
            keys = tba.get(f"/district/{d['key']}/teams/keys", max_age=0) or []
            for k in keys:
                n = int(k[3:])
                if n not in region_of:
                    region_of[n] = {"code": d["abbreviation"].lower(), "name": d["display_name"], "type": "district"}
        break
    for n in numbers:
        if n not in region_of:
            region_of[n] = fallback_region(teams.get(n, {}))
    return region_of


def fetch_avatars(tba, year, numbers, workers):
    def one(n):
        try:
            media = tba.get(f"/team/frc{n}/media/{year}", max_age=7 * DAY) or []
        except TBAError:
            return n, None
        for m in media:
            if m.get("type") == "avatar":
                b64 = (m.get("details") or {}).get("base64Image")
                if b64 and len(b64) < 30000:
                    return n, b64
        return n, None

    with ThreadPoolExecutor(workers) as pool:
        return {n: a for n, a in pool.map(one, sorted(numbers)) if a}


# --------------------------------------------------------------------------
# Output
# --------------------------------------------------------------------------

def write_json(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def stat_block(b):
    if b is None:
        return None
    return {
        "seasons": b["seasons"], "matches": b["matches"], "record": b["record"],
        "win_rate": rnd(b["win_rate"]), "opr_pct": rnd(b["opr_pct"]), "score_pct": rnd(b["score_pct"]),
    }


def write_site_data(engine, teams, region_of, avatars, st, out: Path, first_season):
    numbers = sorted(engine.rating)
    active = engine.active_teams(st["active_years"])
    ranked = sorted(active, key=lambda t: -engine.rating[t])
    rank = {t: i + 1 for i, t in enumerate(ranked)}
    asc = sorted(engine.rating[t] for t in ranked)

    by_region = defaultdict(list)
    for t in ranked:
        by_region[region_of[t]["code"]].append(t)
    region_rank = {t: (i + 1, len(ts)) for ts in by_region.values() for i, t in enumerate(ts)}

    teams_dir = out / "teams"
    if teams_dir.exists():
        shutil.rmtree(teams_dir)
    teams_dir.mkdir(parents=True)

    rows = []
    for t in numbers:
        info = teams.get(t, {})
        seasons = engine.team_seasons[t]
        summ = engine.summarize(t, st["ref_year"], st["recent_from"])
        is_active = t in active
        rating = engine.rating[t]
        peak, peak_year = engine.peak[t]
        nickname = info.get("nickname") or f"Team {t}"

        season_rows = [
            {"year": y, "events": s["events"], "matches": s["qm"], "record": [s["w"], s["l"], s["t"]],
             "opr": rnd(s["opr"], 1), "opr_pct": rnd(s["opr_pct"]), "score_pct": rnd(s["score_pct"]),
             "rating": round(s["rating"])}
            for y, s in sorted(seasons.items(), reverse=True)
        ]
        event_rows = [
            {"year": y, "key": e["key"], "name": e["name"], "quals": e["quals"],
             "opr": rnd(e["opr"], 1), "opr_pct": rnd(e["opr_pct"])}
            for y, s in sorted(seasons.items(), reverse=True) if y >= st["recent_from"]
            for e in s["event_list"]
        ]
        doc = {
            "number": t, "nickname": nickname, "name": info.get("name"),
            "city": info.get("city"), "state": info.get("state_prov"), "country": info.get("country"),
            "rookie_year": info.get("rookie_year"), "website": info.get("website"),
            "active": is_active, "first_season": min(seasons), "last_season": max(seasons),
            "region": region_of[t],
            "avatar": avatars.get(t),
            "rating": {
                "value": round(rating),
                "rank": rank.get(t), "of": len(ranked),
                "region_rank": region_rank[t][0] if is_active else None,
                "region_of": region_rank[t][1] if is_active else None,
                "percentile": round(100.0 * bisect_left(asc, rating) / len(asc), 1) if is_active and asc else None,
                "peak": round(peak), "peak_year": peak_year,
                "history": [[y, round(r)] for y, r in engine.history[t]],
            },
            "stats": {
                "recent": stat_block(summ["recent"]), "all_time": stat_block(summ["all_time"]),
                "seasons": season_rows, "events": event_rows,
            },
            "rivalries": engine.rivalries(t),
        }
        write_json(teams_dir / f"{t}.json", doc)
        rows.append([t, nickname, round(rating), 1 if is_active else 0, region_of[t]["code"],
                     location(info), rank.get(t, 0)])

    regions = {}
    for t in numbers:
        r = region_of[t]
        entry = regions.setdefault(r["code"], {"name": r["name"], "type": r["type"], "active": 0})
        entry["active"] += 1 if t in active else 0

    write_json(out / "index.json", {
        "fields": ["number", "name", "rating", "active", "region", "location", "rank"],
        "rows": rows, "regions": regions,
    })
    write_json(out / "meta.json", {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "first_season": first_season, "latest_season": st["latest"], "season_complete": st["complete"],
        "ref_season": st["ref_year"], "recent_from": st["recent_from"],
        "teams": len(numbers), "active_teams": len(active),
        "params": {"base_rating": BASE_RATING, "scale": RATING_SCALE, "k": K_BASE,
                   "season_retain": SEASON_RETAIN, "half_life_seasons": HALF_LIFE},
    })
    return len(numbers), len(active)


# --------------------------------------------------------------------------

def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--key", default=os.environ.get("TBA_KEY"), help="TBA read API key (or set TBA_KEY)")
    p.add_argument("--first-season", type=int, default=2002)
    p.add_argument("--last-season", type=int, help="default: this year")
    p.add_argument("--out", default=str(ROOT / "site" / "data"))
    p.add_argument("--cache", default=str(ROOT / ".cache" / "tba"))
    p.add_argument("--api-base", default=DEFAULT_BASE)
    p.add_argument("--workers", type=int, default=8)
    p.add_argument("--no-avatars", action="store_true")
    p.add_argument("--today", help="pretend it is this date (YYYY-MM-DD); for testing")
    args = p.parse_args(argv)

    today = date.fromisoformat(args.today) if args.today else date.today()
    last = args.last_season or today.year
    started = time.time()
    tba = TBA(args.key, args.cache, base=args.api_base)

    log("Fetching teams...")
    teams = fetch_all_teams(tba)
    log(f"{len(teams)} teams on TBA")

    engine = Engine()
    load_seasons(tba, engine, args.first_season, last, today, args.workers)
    engine.finalize()

    st = engine.season_status()
    if st is None:
        log("No match data found; nothing to write.")
        return 1
    numbers = sorted(engine.rating)
    active = engine.active_teams(st["active_years"])
    log(f"{len(numbers)} teams rated, {len(active)} active in {sorted(st['active_years'])}")

    region_of = fetch_regions(tba, st["ref_year"], teams, numbers)
    avatars = {} if args.no_avatars else fetch_avatars(tba, st["ref_year"], active, args.workers)

    n, n_active = write_site_data(engine, teams, region_of, avatars, st, Path(args.out), args.first_season)
    log(f"Wrote {n} team files ({n_active} active) to {args.out} in {time.time() - started:.0f}s; "
        f"requests: {tba.counts}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
