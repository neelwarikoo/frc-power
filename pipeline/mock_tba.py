#!/usr/bin/env python3
"""A fake TBA v3 server serving made-up FRC seasons, for tests and the demo.

Every team, event and match here is invented. The responses use the same
shapes as the real API (teams, events/simple, matches/simple, districts,
media) including ETags, so the real pipeline runs against it unchanged:

    python pipeline/mock_tba.py --port 8765 &
    python pipeline/build.py --key mock-key --api-base http://127.0.0.1:8765/api/v3 --today 2026-12-17
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import math
import random
import struct
import threading
import zlib
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MOCK_KEY = "mock-key"
GAME_BASE = {2019: 17.0, 2022: 14.0, 2023: 15.0, 2024: 19.0, 2025: 22.0, 2026: 18.0}  # points per robot
WORD_A = ["Iron", "Copper", "Silver", "Rapid", "Quantum", "Northern", "Gear", "Torque", "Volt", "Granite",
          "Cobalt", "Arc", "Hydra", "Vector", "Titan", "Rocket"]
WORD_B = ["Owls", "Wolves", "Falcons", "Forge", "Cyclones", "Mechanics", "Pioneers", "Rangers", "Bears",
          "Sparks", "Voyagers", "Bots", "Hawks", "Giants", "Engineers"]
PLACES = [
    ("Seattle", "WA", "USA", "pnw"), ("Portland", "OR", "USA", "pnw"), ("Boise", "ID", "USA", "pnw"),
    ("Spokane", "WA", "USA", "pnw"), ("Houston", "TX", "USA", "fit"), ("Austin", "TX", "USA", "fit"),
    ("Dallas", "TX", "USA", "fit"), ("Detroit", "MI", "USA", "fim"), ("Ann Arbor", "MI", "USA", "fim"),
    ("Grand Rapids", "MI", "USA", "fim"), ("Toronto", "ON", "Canada", "ont"), ("Ottawa", "ON", "Canada", "ont"),
    ("San Jose", "CA", "USA", None), ("Sacramento", "CA", "USA", None), ("Denver", "CO", "USA", None),
    ("Miami", "FL", "USA", None), ("Istanbul", "", "Turkey", None), ("Haifa", "", "Israel", None),
    ("Monterrey", "NL", "Mexico", None),
]
DISTRICTS = {"pnw": "Pacific Northwest", "fit": "FIRST In Texas", "fim": "FIRST In Michigan", "ont": "Ontario"}
N_EVENTS = 12


def tiny_png_b64(rgb_a, rgb_b, size=16):
    rows = b""
    for y in range(size):
        rows += b"\x00" + b"".join(bytes(rgb_a if (x // 4 + y // 4) % 2 == 0 else rgb_b) for x in range(size))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))
    return base64.b64encode(png).decode()


def _match(key, level, set_no, num, red, blue, rs, bs, t, surrogate=(), dq=()):
    def side(teams, score, sur, d):
        return {"score": score, "team_keys": [f"frc{x}" for x in teams],
                "surrogate_team_keys": [f"frc{x}" for x in sur if x in teams],
                "dq_team_keys": [f"frc{x}" for x in d if x in teams]}
    winner = "red" if rs > bs else "blue" if bs > rs else ""
    return {"key": key, "comp_level": level, "set_number": set_no, "match_number": num,
            "alliances": {"red": side(red, rs, surrogate, dq), "blue": side(blue, bs, surrogate, dq)},
            "winning_alliance": winner, "event_key": key.split("_")[0], "time": t}


class World:
    """All the invented data, plus the true skills the tests compare against."""

    def __init__(self, seed=7, n_teams=520):
        rng = random.Random(seed)
        self.rng = rng
        self.years = sorted(GAME_BASE)
        self.teams = {}
        for n in sorted(rng.sample(range(1, 9500), n_teams)):
            place = rng.choice(PLACES)
            rookie = min(2025, 1992 + int(33 * (n / 9500) ** 0.9))
            retire = rng.randint(max(rookie, 2019), 2025) if rng.random() < 0.25 else None
            base, walk, skill = rng.gauss(0, 0.45), 0.0, {}
            for y in self.years:
                walk += rng.gauss(0, 0.1)
                skill[y] = math.exp(base + walk)
            self.teams[n] = {
                "number": n, "nickname": f"{rng.choice(WORD_A)} {rng.choice(WORD_B)}",
                "city": place[0], "state": place[1], "country": place[2], "district": place[3],
                "rookie": rookie, "retire": retire, "skill": skill,
                "avatar": tiny_png_b64((rng.randrange(30, 200), rng.randrange(30, 200), rng.randrange(30, 200)),
                                       (240, 240, 240)) if rng.random() < 0.5 else None,
            }
        self.events = {}     # year -> [event dicts]
        self.matches = {}    # event key -> [match dicts]
        for y in self.years:
            self._build_season(y)
        self._extras()

    # ---- season generation ----------------------------------------------

    def _build_season(self, year):
        rng = self.rng
        participants = [n for n, t in self.teams.items()
                        if t["rookie"] <= year and (t["retire"] is None or year <= t["retire"]) and rng.random() < 0.93]
        slots = [[] for _ in range(N_EVENTS)]
        for n in participants:
            for k in rng.sample(range(N_EVENTS), 2 if rng.random() < 0.2 else 1):
                slots[k].append(n)
        self.events[year] = []
        for k, roster in enumerate(slots):
            if len(roster) < 24:
                continue
            start = date(year, 3, 1) + timedelta(days=7 * (k // 2) + 3 * (k % 2))
            key = f"{year}evt{k:02d}"
            self.events[year].append({
                "key": key, "name": f"{year} Invented Regional {k + 1}", "event_type": 1 if k % 2 == 0 else 0,
                "start_date": start.isoformat(), "end_date": (start + timedelta(days=2)).isoformat(), "year": year,
            })
            self.matches[key] = self._gen_event(key, year, roster, 1_700_000_000 + k * 1000)

    def _score(self, year, team_ids):
        total = sum(GAME_BASE[year] * self.teams[t]["skill"][year] for t in team_ids)
        return max(0, int(round(total * (1 + self.rng.gauss(0, 0.12)) + self.rng.gauss(0, 3))))

    def _gen_event(self, key, year, roster, t0):
        rng = self.rng
        out, played = [], {t: 0 for t in roster}
        n_quals = len(roster) * 10 // 6
        for i in range(1, n_quals + 1):
            six = sorted(roster, key=lambda t: (played[t], rng.random()))[:6]
            rng.shuffle(six)
            red, blue = six[:3], six[3:]
            for t in six:
                played[t] += 1
            sur = [six[0]] if rng.random() < 0.01 else []
            dq = [six[1]] if rng.random() < 0.003 else []
            unplayed = i > n_quals - 2 and key.endswith("03")        # leave two matches unplayed at one event
            rs, bs = (-1, -1) if unplayed else (self._score(year, red), self._score(year, blue))
            out.append(_match(f"{key}_qm{i}", "qm", 1, i, red, blue, rs, bs, t0 + i * 400, sur, dq))
        seeds = sorted(roster, key=lambda t: -(self.teams[t]["skill"][year] * math.exp(rng.gauss(0, 0.3))))[:24]
        alliances = [[seeds[k], seeds[15 - k], seeds[16 + k]] for k in range(8)]

        def play(level, set_no, num, a, b):
            while True:
                rs, bs = self._score(year, a), self._score(year, b)
                if rs != bs:
                    break
            out.append(_match(f"{key}_{level}{set_no}m{num}", level, set_no, num, a, b, rs, bs,
                              t0 + 60_000 + len(out) * 500))
            return a if rs > bs else b

        qf = [play("qf", s, 1, alliances[x], alliances[y]) for s, (x, y) in enumerate([(0, 7), (3, 4), (1, 6), (2, 5)], 1)]
        sf = [play("sf", 1, 1, qf[0], qf[1]), play("sf", 2, 1, qf[2], qf[3])]
        wins = {0: 0, 1: 0}
        n = 0
        while max(wins.values()) < 2:
            n += 1
            w = play("f", 1, n, sf[0], sf[1])
            wins[0 if w is sf[0] else 1] += 1
        return out

    def _extras(self):
        """Things the pipeline has to ignore or survive."""
        rng = self.rng
        year = 2026
        ghost = [9999, 9998] + rng.sample(sorted(self.teams), 4)
        # Offseason event (type 99) with a team that exists nowhere else.
        off = {"key": f"{year}off01", "name": "Invented Offseason", "event_type": 99,
               "start_date": "2026-08-01", "end_date": "2026-08-02", "year": year}
        self.events[year].append(off)
        self.matches[off["key"]] = [
            _match(f"{off['key']}_qm{i}", "qm", 1, i, ghost[:3], ghost[3:], 50 + i, 20, 1_800_000_000 + i)
            for i in range(1, 10)
        ]
        # An event that has not happened yet.
        fut = {"key": f"{year}future", "name": "Invented Future Event", "event_type": 0,
               "start_date": "2027-02-20", "end_date": "2027-02-22", "year": year}
        self.events[year].append(fut)
        self.matches[fut["key"]] = [
            _match(f"{fut['key']}_qm{i}", "qm", 1, i, ghost[:3], ghost[3:], 40, 10, 1_900_000_000 + i)
            for i in range(1, 10)
        ]
        # 2021 style: events exist but have no head-to-head matches.
        self.events[2021] = [{"key": f"2021virt{k}", "name": "Invented Virtual Event", "event_type": 0,
                              "start_date": f"2021-04-{10 + k:02d}", "end_date": f"2021-04-{12 + k:02d}", "year": 2021}
                             for k in range(3)]
        for e in self.events[2021]:
            self.matches[e["key"]] = []
        self.events[2020] = []

    # ---- TBA-shaped payloads ---------------------------------------------

    def teams_page(self, page):
        nums = sorted(self.teams)[page * 500:(page + 1) * 500]
        return [{
            "key": f"frc{n}", "team_number": n, "nickname": self.teams[n]["nickname"],
            "name": f"Invented Sponsor & {self.teams[n]['nickname']} Robotics", "city": self.teams[n]["city"],
            "state_prov": self.teams[n]["state"], "country": self.teams[n]["country"],
            "rookie_year": self.teams[n]["rookie"], "website": f"https://example.org/team{n}",
            "school_name": "Invented High School",
        } for n in nums]

    def districts(self, year):
        if year not in GAME_BASE:
            return []
        return [{"abbreviation": ab, "display_name": name, "key": f"{year}{ab}", "year": year}
                for ab, name in DISTRICTS.items()]

    def district_team_keys(self, key):
        ab = key[4:]
        return [f"frc{n}" for n, t in sorted(self.teams.items()) if t["district"] == ab]

    def media(self, n, year):
        t = self.teams.get(n)
        if not t or not t["avatar"] or year not in GAME_BASE:
            return []
        return [{"type": "avatar", "details": {"base64Image": t["avatar"]}}]


# --------------------------------------------------------------------------
# HTTP server
# --------------------------------------------------------------------------

def make_handler(world, log):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body=b"", etag=None):
            self.send_response(code)
            if etag:
                self.send_header("ETag", etag)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = self.path.split("?")[0]
            if self.headers.get("X-TBA-Auth-Key") != MOCK_KEY:
                log.append((path, 401))
                return self._send(401, b'{"Error":"bad key"}')
            data = self.route(path[len("/api/v3"):] if path.startswith("/api/v3") else path)
            if data is None:
                log.append((path, 404))
                return self._send(404, b'{"Error":"not found"}')
            body = json.dumps(data).encode()
            etag = '"' + hashlib.md5(body).hexdigest() + '"'
            if self.headers.get("If-None-Match") == etag:
                log.append((path, 304))
                return self._send(304, b"", etag)
            log.append((path, 200))
            self._send(200, body, etag)

        def route(self, p):
            parts = p.strip("/").split("/")
            try:
                if parts[0] == "teams" and len(parts) == 2:
                    return world.teams_page(int(parts[1]))
                if parts[0] == "events" and len(parts) == 3:
                    return [dict(e, city="Invented City") for e in world.events.get(int(parts[1]), [])]
                if parts[0] == "event" and len(parts) == 3 and parts[2] == "matches":
                    return None
                if parts[0] == "event" and len(parts) == 4 and parts[2:] == ["matches", "simple"]:
                    return world.matches.get(parts[1])
                if parts[0] == "districts":
                    return world.districts(int(parts[1]))
                if parts[0] == "district" and parts[2:] == ["teams", "keys"]:
                    return world.district_team_keys(parts[1])
                if parts[0] == "team" and parts[2] == "media":
                    return world.media(int(parts[1][3:]), int(parts[3]))
            except (ValueError, IndexError):
                return None
            return None

    return Handler


class MockTBA:
    def __init__(self, seed=7, n_teams=520, port=0):
        self.world = World(seed, n_teams)
        self.log = []
        self.server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(self.world, self.log))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base(self):
        return f"http://127.0.0.1:{self.server.server_address[1]}/api/v3"

    def start(self):
        self.thread.start()
        return self.base

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--teams", type=int, default=520)
    a = ap.parse_args()
    m = MockTBA(a.seed, a.teams, a.port)
    print(f"Mock TBA at {m.base} (key: {MOCK_KEY})", flush=True)
    m.server.serve_forever()
