#!/usr/bin/env python3
"""Controlled security tests against the local stack. Standard library only.

Bounded on purpose: at most a few hundred requests, synthetic accounts, loopback targets only.
    python3 scripts/security_test.py [http://localhost:8080]
Exit code is the number of failed checks.
"""
import hashlib
import http.cookiejar
import json
import re
import sys
import time
import urllib.error
import urllib.request
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8080").rstrip("/")
if urlparse(BASE).hostname not in ("localhost", "127.0.0.1"):
    sys.exit("Refusing: this script only tests a local stack you run yourself.")
BROWSER = "Mozilla/5.0 (X11; Linux x86_64) edxso-security-test"
results = []


def check(area: str, name: str, ok: bool, detail: str) -> None:
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {area:<14} {name:<58} {detail}")


class Client:
    def __init__(self, agent: str = BROWSER):
        self.agent = agent
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def __call__(self, method: str, path: str, body=None, **headers):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(BASE + path, data, {"User-Agent": self.agent, "Content-Type": "application/json", **headers}, method=method)
        try:
            with self.opener.open(req, timeout=10) as r:
                return r.status, r.read().decode(errors="replace"), r.headers
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode(errors="replace"), e.headers

    def proof(self) -> dict:
        """Solve the sign-up challenge, if the deployment has one."""
        status, text, _ = self("GET", "/api/auth/challenge")
        if status != 200:
            return {}
        c = json.loads(text)
        n = 0
        while int.from_bytes(hashlib.sha256(f"{c['nonce']}:{n}".encode()).digest()[:4]) >> (32 - c["bits"]):
            n += 1
        return {"challenge": c["nonce"], "solution": str(n)}

    def register(self):
        email = f"sectest-{uuid.uuid4().hex[:10]}@example.test"
        for _ in range(40):  # wait out the edge's sign-up limit
            status, *_ = r = self("POST", "/api/auth/register", {"email": email, "password": "fictional test pass", **self.proof()})
            if status != 429:
                break
            time.sleep(3)
        assert status == 201, r
        return email


def burst(n: int, workers: int, fn):
    start = time.monotonic()
    with ThreadPoolExecutor(workers) as ex:
        codes = Counter(ex.map(fn, range(n)))
    return codes, n / (time.monotonic() - start)


def show(codes) -> str:
    return ", ".join(f"{k}: {v}" for k, v in sorted(codes.items()))


print(f"target {BASE}, {time.strftime('%Y-%m-%d %H:%M:%S %Z')}\n")

# ---------------------------------------------------------------- access control
alice, bob, anon = Client(), Client(), Client()
alice_email = alice.register()
bob.register()
_, text, _ = alice("POST", "/api/generate", {"product_name": "Fictional Kite"}, **{"Idempotency-Key": uuid.uuid4().hex})
job = json.loads(text)["job_id"]
for who, client, want in (("owner", alice, 200), ("other user", bob, 404), ("anonymous", anon, 401)):
    status, *_ = client("GET", f"/api/jobs/{job}")
    check("authorization", f"{who} reads a job", status == want, f"{status}")
status, *_ = bob("GET", f"/api/jobs/{job}/result")
check("storage", "other user downloads the video", status == 404, f"{status}")
status, text, _ = anon("GET", f"/media/{job}.svg")
check("storage", "video is not on a public path", "Simulated video" not in text, f"{status}, {'app shell' if '<div id=' in text else 'no content'}")
status, *_ = bob("GET", "/api/admin/stats")
check("authorization", "user calls an admin function", status == 403, f"{status}")
status, *_ = bob("POST", "/api/admin/credits", {"email": alice_email, "amount": 100, "note": "self grant"})
check("authorization", "user grants credits", status == 403, f"{status}")
status, *_ = Client()("POST", "/api/auth/logout", {}, **{"Sec-Fetch-Site": "cross-site"})
check("csrf", "cross-site POST", status == 403, f"{status}")

# ---------------------------------------------------------------- exposure
for path in ("/docs", "/openapi.json", "/metrics", "/healthz", "/readyz", "/.env", "/.git/config", "/api/openapi.json", "/api/metrics"):
    status, text, _ = anon("GET", path)
    check("exposure", f"GET {path}", status in (403, 404), f"{status}{', app shell' if '<div id=' in text else ''}")
_, page, headers = anon("GET", "/")
bundle = page + "".join(anon("GET", a)[1] for a in re.findall(r'(?:src|href)="(/assets/[^"]+)"', page))
leaks = re.findall(r"EDXSO-PROPRIETARY-PROMPT|postgres(?:ql)?://|redis://|_DB_PASSWORD|edxso_(?:api|worker)|sourceMappingURL|https?://(?:localhost|127\.0\.0\.1):\d+", bundle)
check("exposure", "secrets, prompts, internal hosts in the bundle", not leaks, f"{len(bundle)} bytes searched, found {sorted(set(leaks))}")
for h in ("Content-Security-Policy", "X-Content-Type-Options", "X-Frame-Options", "Referrer-Policy", "Permissions-Policy"):
    check("headers", h, h in headers, (headers.get(h) or "missing")[:60])
check("headers", "server version hidden", not re.search(r"\d", headers.get("Server", "")), headers.get("Server", "absent"))

# ---------------------------------------------------------------- automation and abuse
status, *_ = Client("python-requests/2.32")("GET", "/")
check("bots", "declared scripting client", status == 403, f"{status}")
status, *_ = Client()("POST", "/api/auth/register", {"email": f"bot-{uuid.uuid4().hex[:8]}@example.test", "password": "fictional test pass"})
check("bots", "sign-up without a solved challenge", status in (422, 429), f"{status}")

codes, rate = burst(300, 20, lambda _: Client()("GET", "/")[0])
check("scraping", "300 anonymous page loads", codes[429] > 0, f"{rate:.0f}/s, {show(codes)}")
time.sleep(5)
codes, rate = burst(300, 5, lambda _: alice("GET", "/api/jobs?limit=20")[0])
check("scraping", "300 list reads in one session (bulk extraction)", codes[429] > 0, f"{rate:.0f}/s, {show(codes)}")
time.sleep(5)
codes, rate = burst(60, 5, lambda _: bob("GET", f"/api/jobs/{uuid.uuid4()}")[0])
check("scraping", "60 guessed job IDs find nothing", codes[200] == 0, f"{show(codes)}")
time.sleep(5)
codes, rate = burst(30, 3, lambda i: Client()("POST", "/api/auth/login", {"email": alice_email, "password": f"wrong guess {i:04d}"})[0])
check("brute force", "30 wrong passwords for one account", codes[429] >= 15, f"{show(codes)}")

print(f"\n{sum(results)} of {len(results)} checks passed")
sys.exit(results.count(False))
