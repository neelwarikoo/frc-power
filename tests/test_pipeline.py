"""End-to-end test: run the real pipeline against the mock TBA server.

Run: python -m unittest discover tests
"""
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))

import build  # noqa: E402
from mock_tba import MOCK_KEY, MockTBA  # noqa: E402

TODAY = "2026-12-17"


def spearman(xs, ys):
    def ranks(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        for pos, i in enumerate(order):
            r[i] = pos
        return r
    rx, ry = ranks(xs), ranks(ys)
    n = len(xs)
    mx, my = sum(rx) / n, sum(ry) / n
    cov = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    return cov / math.sqrt(sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry))


class PipelineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls.tmp.name)
        cls.out, cls.cache = tmp / "data", tmp / "cache"
        cls.mock = MockTBA(seed=7, n_teams=520)
        cls.base = cls.mock.start()
        cls.args = ["--key", MOCK_KEY, "--api-base", cls.base, "--today", TODAY,
                    "--out", str(cls.out), "--cache", str(cls.cache), "--workers", "4"]
        cls.code = build.main(cls.args)
        cls.first_run_requests = list(cls.mock.log)
        cls.index = json.loads((cls.out / "index.json").read_text(encoding="utf-8"))
        cls.meta = json.loads((cls.out / "meta.json").read_text(encoding="utf-8"))
        cls.world = cls.mock.world

    @classmethod
    def tearDownClass(cls):
        cls.mock.stop()
        cls.tmp.cleanup()

    def rows(self):
        f = self.index["fields"]
        return [dict(zip(f, r)) for r in self.index["rows"]]

    def team(self, n):
        return json.loads((self.out / "teams" / f"{n}.json").read_text(encoding="utf-8"))

    def test_runs_and_writes_files(self):
        self.assertEqual(self.code, 0)
        self.assertEqual(len(list((self.out / "teams").glob("*.json"))), len(self.index["rows"]))
        self.assertEqual(self.meta["latest_season"], 2026)
        self.assertTrue(self.meta["season_complete"])
        self.assertGreater(self.meta["active_teams"], 300)

    def test_offseason_and_future_events_are_ignored(self):
        numbers = {r["number"] for r in self.rows()}
        self.assertNotIn(9999, numbers)
        self.assertNotIn(9998, numbers)
        for r in self.mock.log:
            self.assertNotIn("2026future/matches", r[0])
            self.assertNotIn("2026off01/matches", r[0])   # offseason events are filtered before any match fetch

    def test_ratings_track_true_skill(self):
        rows = [r for r in self.rows() if r["active"]]
        skill = [self.world.teams[r["number"]]["skill"][2026] for r in rows]
        rating = [r["rating"] for r in rows]
        rho = spearman(skill, rating)
        self.assertGreater(rho, 0.75, f"rating vs hidden skill, spearman {rho:.2f}")

    def test_rating_scale_is_sane(self):
        ratings = [r["rating"] for r in self.rows()]
        mean = sum(ratings) / len(ratings)
        self.assertLess(abs(mean - 7500), 600)
        self.assertGreater(min(ratings), 0)
        self.assertLess(max(ratings), 15000)
        self.assertGreater(max(ratings) - min(ratings), 2500)

    def test_opr_percent_tracks_true_skill(self):
        pts, sk = [], []
        for r in self.rows():
            if not r["active"]:
                continue
            s = self.team(r["number"])["stats"]["seasons"][0]
            if s["year"] == 2026 and s["opr_pct"] is not None:
                pts.append(s["opr_pct"])
                sk.append(self.world.teams[r["number"]]["skill"][2026])
        self.assertGreater(spearman(pts, sk), 0.8)
        self.assertLess(abs(sum(pts) / len(pts)), 0.15)      # averages near zero by construction

    def test_ranks_and_regions(self):
        rows = [r for r in self.rows() if r["active"]]
        ranks = sorted(r["rank"] for r in rows)
        self.assertEqual(ranks, list(range(1, len(rows) + 1)))
        by_rank = sorted(rows, key=lambda r: r["rank"])
        self.assertTrue(all(a["rating"] >= b["rating"] for a, b in zip(by_rank, by_rank[1:])))
        self.assertTrue({"pnw", "fit", "fim", "ont"} <= set(self.index["regions"]))
        self.assertEqual(self.index["regions"]["fit"]["name"], "FIRST In Texas")
        ca = [c for c in self.index["regions"] if c.startswith("us-ca")]
        self.assertTrue(ca, "non-district teams fall back to state regions")

    def test_team_file_shape(self):
        top = next(r for r in self.rows() if r["rank"] == 1)
        t = self.team(top["number"])
        self.assertTrue(t["active"])
        self.assertEqual(t["rating"]["rank"], 1)
        self.assertEqual(t["rating"]["value"], top["rating"])
        self.assertEqual(t["rating"]["region_rank"] >= 1, True)
        self.assertIsNotNone(t["stats"]["recent"])
        self.assertIsNotNone(t["stats"]["all_time"])
        self.assertGreater(t["stats"]["recent"]["opr_pct"], 0)
        self.assertEqual(t["stats"]["seasons"][0]["year"], 2026)
        self.assertEqual(t["rookie_year"], self.world.teams[top["number"]]["rookie"])
        for key in ("most_faced", "most_beaten", "most_lost_to", "most_played_with"):
            self.assertIn(key, t["rivalries"])
        self.assertTrue(t["rivalries"]["most_faced"])
        self.assertEqual(t["rating"]["history"][-1], [2026, t["rating"]["value"]])

    def test_avatars_and_inactive_teams(self):
        with_avatar = [r for r in self.rows() if r["active"] and self.world.teams[r["number"]]["avatar"]]
        self.assertTrue(with_avatar)
        self.assertTrue(self.team(with_avatar[0]["number"])["avatar"])
        inactive = [r for r in self.rows() if not r["active"]]
        self.assertTrue(inactive, "mock world has teams that quit before 2026")
        t = self.team(inactive[0]["number"])
        self.assertFalse(t["active"])
        self.assertIsNone(t["rating"]["rank"])
        self.assertLess(t["last_season"], 2026)

    def test_second_run_uses_the_cache(self):
        before = len(self.mock.log)
        code = build.main(self.args)
        self.assertEqual(code, 0)
        second = self.mock.log[before:]
        matches_refetched = [p for p, _ in second if "/matches/simple" in p]
        self.assertEqual(matches_refetched, [], "finished events must not be fetched again")
        self.assertFalse([1 for _, status in second if status == 200], "unchanged data answers 304 or comes from cache")


if __name__ == "__main__":
    unittest.main()
