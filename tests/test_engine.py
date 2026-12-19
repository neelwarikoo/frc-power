"""Unit tests for the rating, OPR and rivalry maths. Run: python -m unittest discover tests"""
import math
import random
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pipeline"))

import engine as E  # noqa: E402


def match(red, blue, rs, bs, level="qm", num=1, skip=()):
    return {"level": level, "set": 1, "num": num, "red": list(red), "blue": list(blue),
            "rs": float(rs), "bs": float(bs), "skip": set(skip)}


def event(key, matches, start="2024-03-01"):
    return {"key": key, "name": key, "type": 0, "start": start, "matches": matches}


class NormalizeTests(unittest.TestCase):
    def raw(self, red, blue, rs, bs, **kw):
        m = {"comp_level": "qm", "set_number": 1, "match_number": 1, "alliances": {
            "red": {"score": rs, "team_keys": [f"frc{t}" for t in red]},
            "blue": {"score": bs, "team_keys": [f"frc{t}" for t in blue]}}}
        m.update(kw)
        return m

    def test_drops_unplayed_and_malformed(self):
        good = self.raw([1, 2, 3], [4, 5, 6], 50, 40)
        unplayed = self.raw([1, 2, 3], [4, 5, 6], -1, -1)
        none_score = self.raw([1, 2, 3], [4, 5, 6], None, None)
        two_team = self.raw([1, 2], [4, 5, 6], 50, 40)
        dupes = self.raw([1, 2, 3], [3, 5, 6], 50, 40)
        junk = {"alliances": None}
        out = E.normalize_matches([good, unplayed, none_score, two_team, dupes, junk])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["red"], [1, 2, 3])

    def test_playoffs_sorted_after_quals(self):
        q = self.raw([1, 2, 3], [4, 5, 6], 1, 0, match_number=2)
        f = self.raw([1, 2, 3], [4, 5, 6], 1, 0, comp_level="f")
        qq = self.raw([1, 2, 3], [4, 5, 6], 1, 0, match_number=1)
        out = E.normalize_matches([f, q, qq])
        self.assertEqual([m["level"] for m in out], ["qm", "qm", "f"])
        self.assertEqual([m["num"] for m in out[:2]], [1, 2])


class OprTests(unittest.TestCase):
    def test_recovers_noise_free_contributions(self):
        rng = random.Random(3)
        teams = list(range(100, 124))
        truth = {t: rng.uniform(5, 40) for t in teams}
        quals, count = [], 0
        for _ in range(120):
            six = rng.sample(teams, 6)
            r, b = six[:3], six[3:]
            count += 1
            quals.append(match(r, b, sum(truth[t] for t in r), sum(truth[t] for t in b), num=count))
        opr = E.compute_opr(quals, ridge=1e-9)
        err = max(abs(opr[t] - truth[t]) for t in teams)
        self.assertLess(err, 0.01)

    def test_ridge_pulls_toward_average_not_zero(self):
        quals = [match([1, 2, 3], [4, 5, 6], 60, 30, num=i) for i in range(1, 6)]
        opr = E.compute_opr(quals)
        avg = (60 + 30) / 2 / 3
        self.assertTrue(all(abs(v - avg) < 12 for v in opr.values()))
        self.assertGreater(opr[1], avg)
        self.assertLess(opr[4], avg)

    def test_too_little_data_returns_nothing(self):
        self.assertEqual(E.compute_opr([match([1, 2, 3], [4, 5, 6], 9, 8)]), {})


class RatingTests(unittest.TestCase):
    def test_first_match_is_zero_sum_and_winner_gains(self):
        eng = E.Engine()
        eng.add_season(2024, [event("e1", [match([1, 2, 3], [4, 5, 6], 80, 40)])])
        win, lose = eng.rating[1], eng.rating[4]
        self.assertGreater(win, E.BASE_RATING)
        self.assertLess(lose, E.BASE_RATING)
        total = sum(eng.rating.values()) - 6 * E.BASE_RATING
        self.assertAlmostEqual(total, 0.0, places=6)

    def test_upset_moves_ratings_more_than_expected_result(self):
        def run(first_winner_is_favourite):
            eng = E.Engine()
            warmup = [match([1, 2, 3], [7, 8, 9], 90, 30, num=i) for i in range(1, 9)]
            eng.add_season(2024, [event("e1", warmup)])
            before = eng.rating[1]
            res = (60, 50) if first_winner_is_favourite else (50, 60)
            eng.add_season(2025, [event("e2", [match([1, 2, 3], [4, 5, 6], *res)])])
            drift = E.BASE_RATING + E.SEASON_RETAIN * (before - E.BASE_RATING)
            return abs(eng.rating[1] - drift)
        self.assertGreater(run(False), run(True))

    def test_surrogate_gets_no_rating_change(self):
        eng = E.Engine()
        eng.add_season(2024, [event("e1", [match([1, 2, 3], [4, 5, 6], 80, 40, skip=[1])])])
        self.assertEqual(eng.rating[1], E.BASE_RATING)
        self.assertNotEqual(eng.rating[2], E.BASE_RATING)
        self.assertEqual(eng.team_seasons[1][2024]["w"], 0)

    def test_ratings_fade_toward_average_between_seasons(self):
        eng = E.Engine()
        eng.add_season(2022, [event("e1", [match([1, 2, 3], [4, 5, 6], 80, 40)])])
        after = eng.rating[1]
        eng.add_season(2023, [])
        eng.add_season(2024, [])
        gap = after - E.BASE_RATING
        self.assertAlmostEqual(eng.rating[1] - E.BASE_RATING, gap * E.SEASON_RETAIN ** 2, places=6)

    def test_margin_multiplier_range(self):
        self.assertAlmostEqual(E.mov_multiplier(0, 50), E.MOV_MIN)
        self.assertAlmostEqual(E.mov_multiplier(1000, 50), E.MOV_MAX)
        self.assertLess(E.mov_multiplier(5, 50), E.mov_multiplier(25, 50))

    def test_expected_score(self):
        self.assertAlmostEqual(E.expected_score(7500, 7500), 0.5)
        self.assertAlmostEqual(E.expected_score(7500 + E.RATING_SCALE, 7500), 10 / 11)


class StatsTests(unittest.TestCase):
    def test_pct_vs_average_and_decay(self):
        eng = E.Engine()
        for year, strong in ((2022, 120), (2023, 60), (2024, 60)):
            ms = []
            for i in range(1, 7):
                ms.append(match([1, 2, 3], [4, 5, 6], strong, 60, num=i))
                ms.append(match([1, 7, 8], [4, 9, 10], 60, 60, num=10 + i))
            eng.add_season(year, [event(f"{year}e", ms, f"{year}-03-01")])
        eng.finalize()
        s = eng.team_seasons[1]
        self.assertGreater(s[2022]["score_pct"], 0.19)        # about 20% above the 2022 field average
        self.assertGreater(s[2022]["score_pct"], s[2023]["score_pct"])
        st = eng.season_status()
        out = eng.summarize(1, st["ref_year"], st["recent_from"])
        # Recent leaves out 2022; all-time includes it but at a reduced weight.
        self.assertEqual(out["recent"]["seasons"], 2)
        self.assertEqual(out["all_time"]["seasons"], 3)
        raw_avg = sum(s[y]["score_pct"] for y in s) / 3
        self.assertGreater(out["all_time"]["score_pct"], out["recent"]["score_pct"])
        self.assertLess(out["all_time"]["score_pct"], max(s[y]["score_pct"] for y in s))
        self.assertLess(out["all_time"]["score_pct"], raw_avg + 1e-9)

    def test_season_status_flags_partial_season(self):
        eng = E.Engine()
        for year, n in ((2023, 10), (2024, 10), (2025, 2)):
            evs = [event(f"{year}e{i}", [match([1, 2, 3], [4, 5, 6], 50, 40)], f"{year}-03-0{i + 1}")
                   for i in range(n)]
            eng.add_season(year, evs)
        st = eng.season_status()
        self.assertEqual(st["latest"], 2025)
        self.assertFalse(st["complete"])
        self.assertEqual(st["active_years"], {2024, 2025})
        self.assertEqual(st["ref_year"], 2024)


class RivalryTests(unittest.TestCase):
    def build(self):
        eng = E.Engine()
        ms = [
            match([1, 2, 3], [4, 5, 6], 50, 40, num=1),     # 1,2,3 win
            match([1, 2, 7], [4, 8, 9], 30, 45, num=2),     # 4,8,9 win
            match([1, 2, 3], [4, 5, 6], 20, 20, num=3),     # tie
            match([1, 5, 3], [4, 2, 6], 55, 10, num=4),     # 1,5,3 win
        ]
        eng.add_season(2024, [event("e", ms)])
        eng.finalize()
        return eng

    def test_opponent_and_partner_counts(self):
        eng = self.build()
        r = eng.rivalries(1, min_faced=1)
        faced = {row[0]: row[1:] for row in r["most_faced"]}
        self.assertEqual(faced[4], [4, 2, 1, 1])             # faced 4 four times: 2 wins, 1 loss, 1 tie
        self.assertEqual(faced[2], [1, 1, 0, 0])             # opposed 2 once (match 4): won
        partners = {row[0]: row[1:] for row in r["most_played_with"]}
        self.assertEqual(partners[2], [3, 1, 1, 1])          # with 2 in matches 1,2,3: W, L, T
        self.assertEqual(partners[3], [3, 2, 0, 1])          # with 3 in matches 1,3,4: W, T, W

    def test_pairs_are_symmetric(self):
        eng = self.build()
        a = {row[0]: row[1:] for row in eng.rivalries(1, min_faced=1)["most_faced"]}[4]
        b = {row[0]: row[1:] for row in eng.rivalries(4, min_faced=1)["most_faced"]}[1]
        self.assertEqual((a[0], a[1], a[2], a[3]), (b[0], b[2], b[1], b[3]))

    def test_min_faced_filters_small_samples(self):
        eng = self.build()
        beaten = [row[0] for row in eng.rivalries(1, min_faced=3)["most_beaten"]]
        # Teams 4 and 6 were each faced 3+ times; both lost twice to team 1, 6 at the better rate (2/3 vs 2/4).
        # Teams faced only once or twice, such as 5 and 8, are left out.
        self.assertEqual(beaten, [6, 4])

    def test_every_match_is_counted_once_per_opponent(self):
        rng = random.Random(1)
        teams = list(range(1, 31))
        ms = []
        for i in range(1, 60):
            six = rng.sample(teams, 6)
            ms.append(match(six[:3], six[3:], rng.randint(0, 90), rng.randint(0, 90), num=i))
        eng = E.Engine()
        eng.add_season(2024, [event("e", ms)])
        eng.finalize()
        # Each match: 9 opponent pairs, counted from both sides.
        self.assertEqual(int(eng._opp[1][:, 0].sum()), len(ms) * 9 * 2)
        # Each match: 3 partner pairs per alliance x 2 alliances, counted from both sides.
        self.assertEqual(int(eng._par[1][:, 0].sum()), len(ms) * 3 * 2 * 2)


if __name__ == "__main__":
    unittest.main()
