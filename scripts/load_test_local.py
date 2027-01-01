"""
Concurrency, latency and restaurant-isolation run against a local API over `scripts/seed_load_dataset.py` data.

    ORDURA_LOAD_POOL=4 python scripts/load_test_local.py serve            # one process, production pool size
    python scripts/load_test_local.py run --users 50 --seconds 30
    python scripts/load_test_local.py race --users 20                      # many screens accept one order at once

Each simulated user signs in to one restaurant and repeats the calls of its screens. Every answer is checked:
a branch or order that belongs to another restaurant counts as a leak and makes the run fail. `race` changes one
open order per restaurant, so repeated runs use the open orders up.
"""

from __future__ import annotations

import argparse
import asyncio
from collections import defaultdict
import json
import os
from pathlib import Path
import random
import sys
import time

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

BASE = "http://127.0.0.1:8000"
MANAGER = ("/orders?page_size=20", "/orders/summary?days=30", "/actions/feed?branch_id={b}", "/catalog/pricing",
           "/insights/dayparts?branch_id={b}", "/insights/items?branch_id={b}", "/catalog/items", "/auth/me")
CASHIER = ("/order-ops/queue?branch_id={b}",)


def percentile(values: list[float], share: float) -> float:
    return sorted(values)[min(len(values) - 1, int(len(values) * share))]


def serve() -> None:
    """The real app on one worker, with the connection count production gets through the Supabase pooler."""
    import uvicorn

    from backend.app.core import database

    size = int(os.environ.get("ORDURA_LOAD_POOL", "4"))
    database._build_pool_kwargs = lambda _testing, **_kw: {"pool_size": size, "max_overflow": 0}
    from backend.app.main import app

    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="warning")


async def sign_in(http: httpx.AsyncClient, email: str) -> dict:
    answer = await http.post("/api/v1/auth/login", json={"email": email,
                                                        "password": os.environ["ORDURA_DEV_SEED_PASSWORD"]})
    answer.raise_for_status()
    http_headers = {"Authorization": f"Bearer {answer.json()['access_token']}"}
    branches = (await http.get("/api/v1/branches", headers=http_headers)).json()
    return {"headers": http_headers, "branches": [b["id"] for b in branches], "email": email}


def foreign_branches(body: object, own: set[str]) -> int:
    """Counts `branch_id` values anywhere in an answer that are not the caller's own."""
    if isinstance(body, dict):
        here = 1 if body.get("branch_id") and body["branch_id"] not in own else 0
        return here + sum(foreign_branches(v, own) for v in body.values())
    return sum(foreign_branches(v, own) for v in body) if isinstance(body, list) else 0


async def run(users: int, seconds: int, tenants: int, think: float) -> int:
    spent: dict[str, list[float]] = defaultdict(list)
    failures: dict[str, int] = defaultdict(int)
    leaks = foreign_reads = 0
    limits = httpx.Limits(max_connections=users + 5)
    async with httpx.AsyncClient(base_url=BASE, timeout=60, limits=limits) as http:
        people = {}
        for t in range(1, tenants + 1):
            for who in ("admin", "cashier"):
                people[who, t] = await sign_in(http, f"{who}@load-{t}.example")
        orders = {t: (await http.get("/api/v1/orders?page_size=5", headers=people["admin", t]["headers"])
                      ).json()["items"][0]["id"] for t in range(1, tenants + 1)}
        stop = time.perf_counter() + seconds

        async def one(n: int) -> None:
            nonlocal leaks, foreign_reads
            t = 1 + n % tenants
            who = "cashier" if n % 5 < 2 else "admin"
            me, rng = people[who, t], random.Random(n)
            own = set(people["admin", t]["branches"])
            await asyncio.sleep(rng.random() * think)
            while time.perf_counter() < stop:
                path = rng.choice(CASHIER if who == "cashier" else MANAGER)
                started = time.perf_counter()
                try:
                    answer = await http.get("/api/v1" + path.format(b=me["branches"][0]), headers=me["headers"])
                    if answer.status_code != 200:
                        failures[f"{path} {answer.status_code}"] += 1
                    leaks += foreign_branches(answer.json(), own)
                except httpx.HTTPError as exc:
                    failures[f"{path} {type(exc).__name__}"] += 1
                spent[path].append((time.perf_counter() - started) * 1000)
                if rng.random() < 0.1:
                    other = orders[1 + t % tenants]
                    denied = await http.get(f"/api/v1/orders/{other}", headers=me["headers"])
                    foreign_reads += 1
                    leaks += denied.status_code != 404
                await asyncio.sleep(think * (0.5 + rng.random()))

        await asyncio.gather(*(one(n) for n in range(users)))
    every = [v for values in spent.values() for v in values]
    report = {"users": users, "seconds": seconds, "requests": len(every),
              "requests_per_second": round(len(every) / seconds, 1), "failures": dict(failures),
              "foreign_order_reads_tried": foreign_reads, "leaks": leaks,
              "p50_ms": round(percentile(every, .5)), "p95_ms": round(percentile(every, .95)),
              "max_ms": round(max(every)),
              "paths": {p: {"n": len(v), "p50": round(percentile(v, .5)), "p95": round(percentile(v, .95))}
                        for p, v in sorted(spent.items())}}
    print(json.dumps(report, indent=1))
    return 1 if leaks or failures else 0


async def race(users: int, tenants: int) -> int:
    """One order, many simultaneous accepts: with separate keys, then one repeated key as after a double tap."""
    wrong = 0
    async with httpx.AsyncClient(base_url=BASE, timeout=60) as http:
        for t in range(1, tenants + 1):
            me = await sign_in(http, f"admin@load-{t}.example")
            queue = (await http.get(f"/api/v1/order-ops/queue?branch_id={me['branches'][0]}&stage=active&page_size=20",
                                    headers=me["headers"])).json()["items"]
            waiting = [o for o in queue if o["operational_status"] == "PENDING_RESTAURANT"][:2]
            if len(waiting) < 2:
                print(f"restaurant {t}: no two open orders left")
                wrong += 1
                continue
            for order, repeated in zip(waiting, (False, True)):
                path = f"/api/v1/order-ops/{order['order_id']}"
                answers = await asyncio.gather(*(http.post(
                    path + "/transitions", headers=me["headers"],
                    json={"target_status": "ACCEPTED", "expected_version": order["version"],
                          "idempotency_key": f"race-{0 if repeated else n}"}) for n in range(users)))
                codes = sorted(a.status_code for a in answers)
                applied = sum(a.status_code == 200 and not a.json()["idempotent_replay"] for a in answers)
                events = (await http.get(path, headers=me["headers"])).json()["events"]
                accepted = sum(e["to_status"] == "ACCEPTED" for e in events)
                right = applied == accepted == 1 and set(codes) <= {200, 409}
                wrong += not right
                print(f"restaurant {t}, {'one key' if repeated else 'separate keys'}: applied {applied}, "
                      f"recorded {accepted}, answers {dict((c, codes.count(c)) for c in set(codes))}")
    return 1 if wrong else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("serve", "run", "race"))
    parser.add_argument("--users", type=int, default=50)
    parser.add_argument("--seconds", type=int, default=30)
    parser.add_argument("--tenants", type=int, default=10)
    parser.add_argument("--think", type=float, default=3.0, help="average seconds between a user's calls")
    options = parser.parse_args()
    if options.mode == "serve":
        serve()
    elif options.mode == "race":
        raise SystemExit(asyncio.run(race(options.users, options.tenants)))
    else:
        raise SystemExit(asyncio.run(run(options.users, options.seconds, options.tenants, options.think)))
