"""Simple async load test: N concurrent virtual users with think time.

    python loadtest.py http://localhost:8000 500 60 /tmp/tokens.json
Clients browse services, check availability, open their bookings and profile; staff open the
dashboard, today's calendar and client list. Prints throughput and latency percentiles.
"""
import asyncio
import json
import random
import statistics
import sys
import time
from datetime import date, timedelta

import httpx

BASE, USERS, SECONDS, TOKENS = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
THINK_MIN, THINK_MAX = (float(x) for x in (sys.argv[5:7] or ["0.5", "2.0"]))
tok = json.load(open(TOKENS))
lat, errors, codes = [], 0, {}
d1 = (date.today() + timedelta(days=2)).isoformat()
today = date.today().isoformat()
CLIENT = ["/api/services?outlet=1", f"/api/availability?outlet=1&service=1&date={d1}",
          f"/api/availability?outlet=1&service=2&date={d1}", "/api/appointments?limit=20", "/api/me/client",
          "/api/outlets", "/api/notifications?limit=20"]
STAFF = ["/api/dashboard", f"/api/appointments?outlet=1&start__date={today}&limit=500", "/api/clients?limit=50",
         "/api/staff?outlet=1&limit=100", "/api/notifications?limit=20"]


async def user(i, client, stop):
    global errors
    is_staff = i % 10 == 0  # 10% staff, 90% clients
    token = random.choice(tok["staff"] if is_staff else tok["clients"])
    paths = STAFF if is_staff else CLIENT
    headers = {"Authorization": f"Bearer {token}"}
    await asyncio.sleep(random.random() * 5)  # ramp up
    while time.time() < stop:
        p = random.choice(paths)
        t = time.perf_counter()
        try:
            r = await client.get(BASE + p, headers=headers)
            codes[r.status_code] = codes.get(r.status_code, 0) + 1
            if r.status_code >= 400:
                errors += 1
        except Exception:
            errors += 1
            codes["exc"] = codes.get("exc", 0) + 1
        lat.append((time.perf_counter() - t) * 1000)
        await asyncio.sleep(random.uniform(THINK_MIN, THINK_MAX))  # think time between taps


async def main():
    limits = httpx.Limits(max_connections=USERS, max_keepalive_connections=USERS)
    async with httpx.AsyncClient(timeout=30, limits=limits) as c:
        stop = time.time() + SECONDS
        t0 = time.time()
        await asyncio.gather(*(user(i, c, stop) for i in range(USERS)))
        dur = time.time() - t0
    lat.sort()
    q = lambda p: lat[min(len(lat) - 1, int(len(lat) * p))]
    print(f"users={USERS} duration={dur:.0f}s requests={len(lat)} rps={len(lat)/dur:.0f} errors={errors} codes={codes}")
    print(f"latency ms: p50={q(.5):.0f} p90={q(.9):.0f} p95={q(.95):.0f} p99={q(.99):.0f} mean={statistics.mean(lat):.0f}")

asyncio.run(main())
