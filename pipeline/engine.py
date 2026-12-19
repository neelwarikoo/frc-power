"""FRC power engine: Elo-style ratings, OPR, season stats and rivalries.

Pure computation with no network access. Input is match data in The Blue
Alliance (TBA) "simple match" format, run through ``normalize_matches``.
Output is plain dicts that ``build.py`` writes out as JSON.

Rating model
------------
* Every team starts at BASE_RATING (7500). Ratings are not clamped; 0 to
  15,000 is the nominal range, not a hard wall.
* An alliance's strength is the mean of its three teams' ratings.
* Win chance follows the Elo logistic curve with RATING_SCALE as the gap that
  gives 10:1 odds.
* After each match every team moves by K * margin_multiplier * (result - expected).
  K is larger in a team's first matches of a season.
* At the start of every season all ratings are pulled SEASON_RETAIN of the way
  back toward the mean, because the game (and the robots) change every year.
"""
from __future__ import annotations

import math
from collections import defaultdict

import numpy as np

BASE_RATING = 7500.0
RATING_SCALE = 2500.0       # rating gap that gives 10:1 odds
K_BASE = 140.0
K_EARLY_BONUS = 1.5         # a team's first match of a season uses K * (1 + 1.5)
K_EARLY_TAU = 25.0          # ...fading with matches played this season
MOV_MIN = 0.75              # margin-of-victory multiplier for a photo finish
MOV_MAX = 1.5               # ...and for a blowout
MOV_CAP = 0.6               # margin (as share of the average alliance score) that counts as a blowout
SEASON_RETAIN = 0.75        # share of (rating - 7500) kept into the next season
HALF_LIFE = 4.0             # seasons; weight of old seasons in "all time" stats
OPR_RIDGE = 0.5             # mild shrinkage toward the event average
MIN_QUALS_FOR_OPR = 4
LEVEL_ORDER = {"qm": 0, "ef": 1, "qf": 2, "sf": 3, "f": 4}
PAIR_SHIFT = 16             # team numbers must stay below 65536


# --------------------------------------------------------------------------
# Match normalisation
# --------------------------------------------------------------------------

def team_num(key: str) -> int:
    return int(key[3:])


def normalize_matches(raw):
    """Turn TBA 'simple' matches into compact dicts, dropping unusable ones.

    Dropped: unplayed matches (score -1 / None), and anything that is not a
    clean 3 v 3 with six different teams.
    """
    out = []
    for m in raw or []:
        try:
            al = m["alliances"]
            red, blue = al["red"], al["blue"]
            rs, bs = red.get("score"), blue.get("score")
            rt = [team_num(k) for k in red["team_keys"]]
            bt = [team_num(k) for k in blue["team_keys"]]
            skip = set()
            for side in (red, blue):
                for k in (side.get("surrogate_team_keys") or []) + (side.get("dq_team_keys") or []):
                    skip.add(team_num(k))
        except (KeyError, TypeError, ValueError):
            continue
        if rs is None or bs is None or rs < 0 or bs < 0:
            continue
        if len(rt) != 3 or len(bt) != 3 or len(set(rt + bt)) != 6:
            continue
        out.append({
            "level": m.get("comp_level", "qm"),
            "set": m.get("set_number") or 1,
            "num": m.get("match_number") or 0,
            "red": rt, "blue": bt,
            "rs": float(rs), "bs": float(bs),
            "skip": skip,
        })
    out.sort(key=lambda m: (LEVEL_ORDER.get(m["level"], 9), m["set"], m["num"]))
    return out


# --------------------------------------------------------------------------
# Small maths helpers
# --------------------------------------------------------------------------

def expected_score(ra: float, rb: float) -> float:
    return 1.0 / (1.0 + 10.0 ** (-(ra - rb) / RATING_SCALE))


def mov_multiplier(margin: float, mean_alliance: float) -> float:
    frac = margin / mean_alliance if mean_alliance > 0 else 0.0
    return MOV_MIN + (MOV_MAX - MOV_MIN) * min(frac, MOV_CAP) / MOV_CAP


def compute_opr(quals, ridge: float = OPR_RIDGE):
    """Offensive Power Rating per team from one event's qualification matches.

    Least squares on 'alliance score = sum of its three teams' contributions',
    shrunk lightly toward the event average so early-event numbers are sane.
    """
    teams = sorted({t for m in quals for t in m["red"] + m["blue"]})
    if len(quals) < MIN_QUALS_FOR_OPR or len(teams) < 6:
        return {}
    idx = {t: i for i, t in enumerate(teams)}
    a = np.zeros((2 * len(quals), len(teams)))
    b = np.zeros(2 * len(quals))
    for i, m in enumerate(quals):
        for t in m["red"]:
            a[2 * i, idx[t]] = 1.0
        for t in m["blue"]:
            a[2 * i + 1, idx[t]] = 1.0
        b[2 * i], b[2 * i + 1] = m["rs"], m["bs"]
    mu = b.mean() / 3.0
    gram = a.T @ a + ridge * np.eye(len(teams))
    x = np.linalg.solve(gram, a.T @ (b - 3.0 * mu)) + mu
    return {t: float(x[idx[t]]) for t in teams}


# --------------------------------------------------------------------------
# Pair tables (rivalries)
# --------------------------------------------------------------------------

def _aggregate(keys, cols):
    uk, inv = np.unique(keys, return_inverse=True)
    table = np.stack(
        [np.bincount(inv, weights=np.asarray(c, dtype=np.float64), minlength=len(uk)) for c in cols],
        axis=1,
    )
    return uk, table.astype(np.int64)


def _opp_rows(red, blue, out):
    a = np.repeat(red, 3, axis=1).ravel().astype(np.int64)
    b = np.tile(blue, (1, 3)).ravel().astype(np.int64)
    o = np.repeat(out, 9)
    keys = np.concatenate([(a << PAIR_SHIFT) | b, (b << PAIR_SHIFT) | a])
    oo = np.concatenate([o, -o])
    return keys, [np.ones(len(keys)), oo == 1, oo == -1, oo == 0]


def _par_rows(red, blue, out):
    ks, os_ = [], []
    for alliance, res in ((red, out), (blue, -out)):
        for i, j in ((0, 1), (0, 2), (1, 2)):
            a = alliance[:, i].astype(np.int64)
            b = alliance[:, j].astype(np.int64)
            ks += [(a << PAIR_SHIFT) | b, (b << PAIR_SHIFT) | a]
            os_ += [res, res]
    keys = np.concatenate(ks)
    oo = np.concatenate(os_)
    return keys, [np.ones(len(keys)), oo == 1, oo == -1, oo == 0]


def _merge(chunks):
    keys = np.concatenate([c[0] for c in chunks])
    table = np.concatenate([c[1] for c in chunks])
    uk, inv = np.unique(keys, return_inverse=True)
    merged = np.stack(
        [np.bincount(inv, weights=table[:, i].astype(np.float64), minlength=len(uk)) for i in range(4)],
        axis=1,
    )
    return uk, merged.astype(np.int64)


# --------------------------------------------------------------------------
# Engine
# --------------------------------------------------------------------------

class Engine:
    def __init__(self):
        self.rating = {}                         # team -> current rating
        self.history = defaultdict(list)         # team -> [(year, end-of-season rating)]
        self.peak = {}                           # team -> (rating, year)
        self.team_seasons = defaultdict(dict)    # team -> year -> season summary
        self.season_info = {}                    # year -> {events, matches, mean_alliance}
        self._opp_chunks, self._par_chunks = [], []
        self._opp = self._par = None

    # ---- feeding data ----------------------------------------------------

    def add_season(self, year, events):
        """events: list of {key, name, type, start, matches (normalised)}.

        Call once per year in increasing order, including empty years, so
        ratings keep fading for teams that are away.
        """
        for t in self.rating:
            self.rating[t] = BASE_RATING + SEASON_RETAIN * (self.rating[t] - BASE_RATING)

        events = sorted((e for e in events if e["matches"]), key=lambda e: (e["start"], e["key"]))
        if not events:
            self.season_info[year] = {"events": 0, "matches": 0, "mean_alliance": 0.0}
            return

        quals = [m for e in events for m in e["matches"] if m["level"] == "qm"]
        pool = quals or [m for e in events for m in e["matches"]]
        mean_alliance = float(np.mean([s for m in pool for s in (m["rs"], m["bs"])]))
        base_opr = mean_alliance / 3.0

        played = defaultdict(int)
        seas = {}
        r_list, b_list, o_list = [], [], []
        n_matches = 0

        def rec(t):
            if t not in seas:
                seas[t] = {"events": [], "qm": 0, "ssum": 0.0, "w": 0, "l": 0, "t": 0}
            return seas[t]

        for e in events:
            matches = e["matches"]
            opr = compute_opr([m for m in matches if m["level"] == "qm"])
            qcount = defaultdict(int)
            at_event = set()
            for m in matches:
                for t in m["red"] + m["blue"]:
                    at_event.add(t)
                    if m["level"] == "qm" and t not in m["skip"]:
                        qcount[t] += 1
            for t in at_event:
                o = opr.get(t)
                rec(t)["events"].append({
                    "key": e["key"], "name": e["name"], "quals": qcount[t],
                    "opr": o, "opr_pct": (o / base_opr - 1.0) if (o is not None and base_opr > 0) else None,
                })

            for m in matches:
                red, blue = m["red"], m["blue"]
                for t in red + blue:
                    self.rating.setdefault(t, BASE_RATING)
                ra = sum(self.rating[t] for t in red) / 3.0
                rb = sum(self.rating[t] for t in blue) / 3.0
                exp_red = expected_score(ra, rb)
                if m["rs"] > m["bs"]:
                    act_red, outc = 1.0, 1
                elif m["rs"] < m["bs"]:
                    act_red, outc = 0.0, -1
                else:
                    act_red, outc = 0.5, 0
                mult = mov_multiplier(abs(m["rs"] - m["bs"]), mean_alliance)

                for side, own_score, act, exp in (
                    (red, m["rs"], act_red, exp_red),
                    (blue, m["bs"], 1.0 - act_red, 1.0 - exp_red),
                ):
                    for t in side:
                        if t in m["skip"]:        # surrogate or disqualified: no credit, no blame
                            continue
                        k = K_BASE * (1.0 + K_EARLY_BONUS * math.exp(-played[t] / K_EARLY_TAU))
                        self.rating[t] += k * mult * (act - exp)
                        played[t] += 1
                        r = rec(t)
                        r["w" if act == 1.0 else "l" if act == 0.0 else "t"] += 1
                        if m["level"] == "qm":
                            r["qm"] += 1
                            r["ssum"] += own_score
                r_list.append(red)
                b_list.append(blue)
                o_list.append(outc)
                n_matches += 1

        red_a = np.array(r_list, dtype=np.int64)
        blue_a = np.array(b_list, dtype=np.int64)
        out_a = np.array(o_list, dtype=np.int64)
        self._opp_chunks.append(_aggregate(*_opp_rows(red_a, blue_a, out_a)))
        self._par_chunks.append(_aggregate(*_par_rows(red_a, blue_a, out_a)))
        if len(self._opp_chunks) >= 6:           # keep memory flat on long histories
            self._opp_chunks = [_merge(self._opp_chunks)]
            self._par_chunks = [_merge(self._par_chunks)]

        self.season_info[year] = {"events": len(events), "matches": n_matches, "mean_alliance": mean_alliance}

        for t, r in seas.items():
            with_opr = [(e["opr"], e["quals"]) for e in r["events"] if e["opr"] is not None and e["quals"] > 0]
            opr_avg = (sum(o * q for o, q in with_opr) / sum(q for _, q in with_opr)) if with_opr else None
            score_avg = r["ssum"] / r["qm"] if r["qm"] else None
            self.team_seasons[t][year] = {
                "year": year, "events": len(r["events"]), "qm": r["qm"],
                "w": r["w"], "l": r["l"], "t": r["t"],
                "opr": opr_avg,
                "opr_pct": (opr_avg / base_opr - 1.0) if opr_avg is not None and base_opr > 0 else None,
                "score_pct": (score_avg / mean_alliance - 1.0) if score_avg is not None else None,
                "rating": self.rating[t],
                "event_list": r["events"],
            }
            self.history[t].append((year, self.rating[t]))
            if t not in self.peak or self.rating[t] > self.peak[t][0]:
                self.peak[t] = (self.rating[t], year)

    def finalize(self):
        self._opp = _merge(self._opp_chunks) if self._opp_chunks else (np.zeros(0, np.int64), np.zeros((0, 4), np.int64))
        self._par = _merge(self._par_chunks) if self._par_chunks else (np.zeros(0, np.int64), np.zeros((0, 4), np.int64))

    # ---- reading results -------------------------------------------------

    def season_status(self):
        """Which season counts as 'current', and which years make a team active."""
        years = sorted(y for y, i in self.season_info.items() if i["events"] > 0)
        if not years:
            return None
        latest = years[-1]
        prev = years[-2] if len(years) > 1 else None
        complete = prev is None or self.season_info[latest]["events"] >= 0.6 * self.season_info[prev]["events"]
        ref = latest if complete else prev
        return {
            "latest": latest,
            "complete": complete,
            "ref_year": ref,                                   # decay is measured from here
            "recent_from": ref - 1,                            # "recent" = last two full seasons (+ any partial one)
            "active_years": {latest} if complete else {latest, prev},
        }

    def active_teams(self, active_years):
        return {t for t, ys in self.team_seasons.items() if any(y in active_years for y in ys)}

    def summarize(self, team, ref_year, recent_from):
        rows = list(self.team_seasons.get(team, {}).values())
        return {
            "recent": _blend([r for r in rows if r["year"] >= recent_from], ref_year, None),
            "all_time": _blend(rows, ref_year, HALF_LIFE),
        }

    def rivalries(self, team, top=10, min_faced=3):
        res = {"most_faced": [], "most_beaten": [], "most_lost_to": [], "most_played_with": []}
        lo_key, hi_key = team << PAIR_SHIFT, (team + 1) << PAIR_SHIFT

        def rows(tab):
            keys, table = tab
            lo, hi = np.searchsorted(keys, lo_key), np.searchsorted(keys, hi_key)
            return keys[lo:hi] & ((1 << PAIR_SHIFT) - 1), table[lo:hi]

        others, tbl = rows(self._opp)
        if len(others):
            faced, wins, losses = tbl[:, 0], tbl[:, 1], tbl[:, 2]

            def pack(order):
                return [[int(others[i]), int(tbl[i, 0]), int(tbl[i, 1]), int(tbl[i, 2]), int(tbl[i, 3])] for i in order]

            res["most_faced"] = pack(np.lexsort((-wins, -faced))[:top])
            ok = faced >= min_faced
            ratio_w = wins / np.maximum(faced, 1)
            ratio_l = losses / np.maximum(faced, 1)
            order_w = [i for i in np.lexsort((-ratio_w, -wins)) if ok[i] and wins[i] > 0][:top]
            order_l = [i for i in np.lexsort((-ratio_l, -losses)) if ok[i] and losses[i] > 0][:top]
            res["most_beaten"] = pack(order_w)
            res["most_lost_to"] = pack(order_l)

        others, tbl = rows(self._par)
        if len(others):
            order = np.lexsort((-tbl[:, 1], -tbl[:, 0]))[:top]
            res["most_played_with"] = [
                [int(others[i]), int(tbl[i, 0]), int(tbl[i, 1]), int(tbl[i, 2]), int(tbl[i, 3])] for i in order
            ]
        return res


def _blend(rows, ref_year, half_life):
    """Weighted average of season stats; old seasons count for less if half_life is set."""
    rows = [r for r in rows if r["qm"] > 0 or (r["w"] + r["l"] + r["t"]) > 0]
    if not rows:
        return None
    sums = defaultdict(float)
    for r in rows:
        decay = 1.0 if half_life is None else 0.5 ** (max(ref_year - r["year"], 0) / half_life)
        games = r["w"] + r["l"] + r["t"]
        sums["w"] += r["w"]
        sums["l"] += r["l"]
        sums["t"] += r["t"]
        sums["win_num"] += decay * (r["w"] + 0.5 * r["t"])
        sums["win_den"] += decay * games
        for key in ("opr_pct", "score_pct"):
            if r[key] is not None and r["qm"] > 0:
                sums[key + "_num"] += decay * r["qm"] * r[key]
                sums[key + "_den"] += decay * r["qm"]
    return {
        "seasons": len(rows),
        "matches": int(sums["w"] + sums["l"] + sums["t"]),
        "record": [int(sums["w"]), int(sums["l"]), int(sums["t"])],
        "win_rate": sums["win_num"] / sums["win_den"] if sums["win_den"] else None,
        "opr_pct": sums["opr_pct_num"] / sums["opr_pct_den"] if sums["opr_pct_den"] else None,
        "score_pct": sums["score_pct_num"] / sums["score_pct_den"] if sums["score_pct_den"] else None,
    }
