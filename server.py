#!/usr/bin/env python3
"""
Tailwind — Solana Long-Tail Rotation Radar
Superteam x CoinGecko "Long Tail" hackathon, Analytics track.

Zero dependencies: Python 3.9+ standard library only.

Modes
-----
* Live mode   : COINGECKO_API_KEY is set.
                COINGECKO_PLAN=analyst|pro  -> https://pro-api.coingecko.com/api/v3
                                                header x-cg-pro-api-key
                COINGECKO_PLAN=demo (default when a key is set but plan unset
                is "analyst" for this hackathon; set demo explicitly if needed)
* Sample mode : no key. Serves data/sample.json, clearly labelled in the UI
                and in every API response ("mode": "sample").
                Set ALLOW_KEYLESS=1 to try CoinGecko's keyless public tier
                instead of sample data (rate-limited; onchain may 401).

The API key is read from the environment only and never sent to the browser.
"""
import json
import math
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
SAMPLE = ROOT / "data" / "sample.json"
PORT = int(os.environ.get("PORT", "8787"))
CACHE_TTL = int(os.environ.get("CACHE_TTL_SECONDS", "120"))
SOLANA_RPC = os.environ.get("SOLANA_RPC_URL", "https://api.mainnet-beta.solana.com")

_cache = {"at": 0.0, "payload": None}


# --------------------------------------------------------------------------
# CoinGecko client
# --------------------------------------------------------------------------
def cg_config():
    key = os.environ.get("COINGECKO_API_KEY", "").strip()
    plan = os.environ.get("COINGECKO_PLAN", "analyst").strip().lower()
    if plan in ("analyst", "pro", "lite", "basic"):
        return key, "https://pro-api.coingecko.com/api/v3", "x-cg-pro-api-key"
    return key, "https://api.coingecko.com/api/v3", "x-cg-demo-api-key"


def cg_get(path, params=None):
    key, base, header = cg_config()
    url = base + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    if key:
        req.add_header(header, key)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def safe(fn, default):
    try:
        return fn()
    except Exception as exc:  # keep the dashboard alive on partial failures
        return {"__error__": str(exc), "__default__": default}


# --------------------------------------------------------------------------
# Normalisation + scoring (the "original insight" layer)
# --------------------------------------------------------------------------
def fnum(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def pool_health(pool):
    """0-100 health score from liquidity depth, turnover and buy pressure.

    Long-tail pools die two ways: liquidity too thin to exit, or volume that
    is one-directional (everyone selling). This score penalises both.
    """
    liq = fnum(pool.get("reserve_usd"))
    vol = fnum(pool.get("volume_24h_usd"))
    buys = fnum(pool.get("buys_24h"))
    sells = fnum(pool.get("sells_24h"))
    age_h = fnum(pool.get("age_hours"), 9999)

    depth = 35.0 * max(0.0, min(1.0, (math.log10(liq + 1) - 3) / 3))  # $1k->0, $100k->23, $1M->35
    turnover = vol / liq if liq > 0 else 0.0
    # sweet spot: turning over 0.3x-3x liquidity per day
    turn_score = 30.0 * math.exp(-((math.log10(turnover + 0.01) - 0.0) ** 2) / 1.2) if turnover > 0 else 0.0
    total_tx = buys + sells
    buy_ratio = buys / total_tx if total_tx else 0.5
    pressure = 20.0 * (1.0 - abs(buy_ratio - 0.55) * 2)     # slight buy tilt is healthy
    age_score = 10.0 if age_h >= 72 else (6.0 if age_h >= 24 else 2.0)
    score = max(0.0, min(100.0, depth + turn_score + max(0.0, pressure) + age_score))

    if age_h < 24:
        stage = "newborn"
    elif fnum(pool.get("price_change_24h")) < -25 or buy_ratio < 0.35:
        stage = "fading"
    elif score >= 65 and age_h >= 72:
        stage = "established"
    else:
        stage = "heating"
    return round(score, 1), stage, round(turnover, 2), round(buy_ratio, 2)


def normalise_pools(raw, source):
    pools = []
    items = raw.get("data", []) if isinstance(raw, dict) else []
    included = {}
    if isinstance(raw, dict):
        for inc in raw.get("included", []) or []:
            included[inc.get("id")] = inc.get("attributes", {})
    now = datetime.now(timezone.utc)
    for item in items:
        a = item.get("attributes", {}) if isinstance(item, dict) else {}
        rel = item.get("relationships", {}) if isinstance(item, dict) else {}
        base_id = ((rel.get("base_token") or {}).get("data") or {}).get("id", "")
        base = included.get(base_id, {})
        created = a.get("pool_created_at")
        age_h = 9999.0
        if created:
            try:
                dt = datetime.fromisoformat(created.replace("Z", "+00:00"))
                age_h = max(0.0, (now - dt).total_seconds() / 3600)
            except ValueError:
                pass
        tx = (a.get("transactions") or {}).get("h24") or {}
        pool = {
            "name": a.get("name") or base.get("name") or "Unknown pool",
            "symbol": base.get("symbol") or (a.get("name", "?").split("/")[0].strip()),
            "mint": base.get("address") or base_id.replace("solana_", ""),
            "address": a.get("address", ""),
            "dex": ((rel.get("dex") or {}).get("data") or {}).get("id", ""),
            "price_usd": fnum(a.get("base_token_price_usd")),
            "reserve_usd": fnum(a.get("reserve_in_usd")),
            "volume_24h_usd": fnum((a.get("volume_usd") or {}).get("h24")),
            "price_change_24h": fnum((a.get("price_change_percentage") or {}).get("h24")),
            "buys_24h": fnum(tx.get("buys")),
            "sells_24h": fnum(tx.get("sells")),
            "age_hours": round(age_h, 1),
            "source": source,
        }
        score, stage, turnover, buy_ratio = pool_health(pool)
        pool.update(health=score, stage=stage, turnover=turnover, buy_ratio=buy_ratio)
        pools.append(pool)
    return pools


def narrative_scores(categories, trending_categories):
    """Rank narratives by 24h market-cap change weighted by size, and flag
    where search attention (trending) disagrees with money flow (categories).
    That disagreement is the shareable insight: attention leads or lags flow.
    """
    trending_names = {c.get("name", "").lower() for c in trending_categories}
    out = []
    for c in categories:
        mcap = fnum(c.get("market_cap"))
        change = fnum(c.get("market_cap_change_24h"))
        vol = fnum(c.get("volume_24h"))
        if mcap <= 0:
            continue
        momentum = change * min(1.0, math.log10(mcap) / 10.0)
        attention = c.get("name", "").lower() in trending_names
        if change > 2 and not attention:
            signal = "money first — flow without attention"
        elif change < -2 and attention:
            signal = "attention trap — searches up, money leaving"
        elif change > 2 and attention:
            signal = "confirmed rotation"
        else:
            signal = "quiet"
        out.append({
            "id": c.get("id"), "name": c.get("name"),
            "market_cap": mcap, "volume_24h": vol,
            "change_24h": round(change, 2),
            "momentum": round(momentum, 2),
            "trending_search": attention, "signal": signal,
            "top_coins": c.get("top_3_coins") or [],
        })
    out.sort(key=lambda x: x["momentum"], reverse=True)
    return out


def build_recap(narratives, pools, global_data):
    """One-screen, copy-pasteable daily recap — built to be shared."""
    lines = []
    date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    lines.append(f"Solana Long-Tail Recap · {date} (UTC)")
    if global_data:
        lines.append(
            f"Global mcap ${global_data.get('total_market_cap_usd', 0)/1e12:.2f}T "
            f"({global_data.get('market_cap_change_24h', 0):+.1f}% 24h), "
            f"SOL dominance {global_data.get('sol_dominance', 0):.1f}%"
        )
    if narratives:
        top = narratives[0]
        lines.append(f"Leading narrative: {top['name']} {top['change_24h']:+.1f}% — {top['signal']}.")
        traps = [n for n in narratives if "attention trap" in n["signal"]]
        if traps:
            lines.append(f"Attention trap to avoid: {traps[0]['name']} (searches hot, money leaving).")
    if pools:
        healthy = sorted(pools, key=lambda p: p["health"], reverse=True)[:3]
        lines.append("Healthiest long-tail pools: " + ", ".join(
            f"{p['symbol']} (health {p['health']:.0f}, liq ${p['reserve_usd']:,.0f})" for p in healthy))
        newborns = [p for p in pools if p["stage"] == "newborn"]
        lines.append(f"{len(newborns)} newborn pools (<24h) in view — most long-tail launches die here; "
                     "check liquidity depth before chasing volume.")
    lines.append("Data: CoinGecko API + CoinGecko Onchain (Solana). Not financial advice.")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Data assembly
# --------------------------------------------------------------------------
def load_sample():
    with open(SAMPLE, encoding="utf-8") as fh:
        data = json.load(fh)
    data["mode"] = "sample"
    data["mode_note"] = ("SAMPLE DATA — set COINGECKO_API_KEY to switch to live "
                         "CoinGecko data. Numbers below are illustrative.")
    return finalise(data)


def load_live():
    errors = {}

    def grab(name, path, params=None):
        try:
            return cg_get(path, params)
        except Exception as exc:
            errors[name] = str(exc)
            return None

    global_raw = grab("global", "/global")
    categories_raw = grab("categories", "/coins/categories", {"order": "market_cap_desc"})
    trending_raw = grab("trending", "/search/trending")
    trending_pools_raw = grab(
        "trending_pools", "/onchain/networks/solana/trending_pools",
        {"include": "base_token,quote_token,dex", "duration": "24h"})
    new_pools_raw = grab(
        "new_pools", "/onchain/networks/solana/new_pools",
        {"include": "base_token,quote_token,dex"})

    g = (global_raw or {}).get("data", {}) if isinstance(global_raw, dict) else {}
    global_data = {
        "total_market_cap_usd": fnum((g.get("total_market_cap") or {}).get("usd")),
        "market_cap_change_24h": fnum(g.get("market_cap_change_percentage_24h_usd")),
        "sol_dominance": fnum((g.get("market_cap_percentage") or {}).get("sol")),
        "active_cryptocurrencies": g.get("active_cryptocurrencies"),
    }
    trending_categories = []
    trending_coins = []
    if isinstance(trending_raw, dict):
        for c in trending_raw.get("categories", []) or []:
            trending_categories.append({"name": c.get("name"), "id": c.get("id")})
        for c in trending_raw.get("coins", []) or []:
            item = c.get("item", {})
            trending_coins.append({"name": item.get("name"), "symbol": item.get("symbol"),
                                   "rank": item.get("market_cap_rank")})
    pools = []
    if trending_pools_raw:
        pools += normalise_pools(trending_pools_raw, "trending")
    if new_pools_raw:
        seen = {p["address"] for p in pools}
        pools += [p for p in normalise_pools(new_pools_raw, "new") if p["address"] not in seen]

    data = {
        "mode": "live",
        "mode_note": "LIVE — CoinGecko API (Analyst) + CoinGecko Onchain, Solana network.",
        "global": global_data,
        "categories": categories_raw if isinstance(categories_raw, list) else [],
        "trending_categories": trending_categories,
        "trending_coins": trending_coins,
        "pools": pools,
        "errors": errors,
    }
    if not pools and not data["categories"]:
        raise RuntimeError(f"CoinGecko returned no usable data: {errors}")
    return finalise(data)


def finalise(data):
    narratives = narrative_scores(data.get("categories", []),
                                  data.get("trending_categories", []))
    pools = data.get("pools", [])
    for p in pools:  # sample pools arrive pre-normalised; (re)score uniformly
        if "health" not in p:
            score, stage, turnover, buy_ratio = pool_health(p)
            p.update(health=score, stage=stage, turnover=turnover, buy_ratio=buy_ratio)
    pools.sort(key=lambda p: p.get("health", 0), reverse=True)
    stages = {}
    for p in pools:
        stages[p["stage"]] = stages.get(p["stage"], 0) + 1
    data["narratives"] = narratives
    data["pools"] = pools
    data["stages"] = stages
    data["recap"] = build_recap(narratives, pools, data.get("global"))
    data["generated_at"] = datetime.now(timezone.utc).isoformat()
    return data


def overview():
    now = time.time()
    if _cache["payload"] and now - _cache["at"] < CACHE_TTL:
        return _cache["payload"]
    key, _, _ = cg_config()
    if key or os.environ.get("ALLOW_KEYLESS") == "1":
        try:
            payload = load_live()
        except Exception as exc:
            payload = load_sample()
            payload["mode_note"] += f" (Live fetch failed: {exc})"
    else:
        payload = load_sample()
    _cache.update(at=now, payload=payload)
    return payload


# --------------------------------------------------------------------------
# Solana read-only wallet check (public RPC, no signing, no spend)
# --------------------------------------------------------------------------
def solana_rpc(method, params):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(SOLANA_RPC, data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        out = json.loads(resp.read().decode())
    if "error" in out:
        raise RuntimeError(str(out["error"]))
    return out["result"]


TOKEN_PROGRAM = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"


def wallet_check(address):
    if not (32 <= len(address) <= 44) or not address.isalnum():
        raise ValueError("That does not look like a Solana address.")
    balance = solana_rpc("getBalance", [address])
    accounts = solana_rpc("getTokenAccountsByOwner",
                          [address, {"programId": TOKEN_PROGRAM}, {"encoding": "jsonParsed"}])
    mints = []
    for acc in accounts.get("value", []):
        info = acc["account"]["data"]["parsed"]["info"]
        amount = fnum(info["tokenAmount"].get("uiAmount"))
        if amount > 0:
            mints.append({"mint": info["mint"], "amount": amount})
    pool_mints = {p.get("mint"): p for p in overview().get("pools", []) if p.get("mint")}
    overlap = [{"mint": m["mint"], "amount": m["amount"],
                "symbol": pool_mints[m["mint"]].get("symbol"),
                "health": pool_mints[m["mint"]].get("health"),
                "stage": pool_mints[m["mint"]].get("stage")}
               for m in mints if m["mint"] in pool_mints]
    return {"address": address,
            "sol_balance": balance.get("value", 0) / 1e9,
            "token_accounts": len(mints),
            "longtail_overlap": overlap}


# --------------------------------------------------------------------------
# HTTP server
# --------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_json(self, obj, status=200, cors=False):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        if cors:  # Solana Actions / Blinks clients require CORS
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_json({}, cors=True)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)
        try:
            if path == "/api/overview":
                return self.send_json(overview())
            if path == "/api/recap":
                data = overview()
                return self.send_json({"recap": data["recap"], "mode": data["mode"],
                                       "generated_at": data["generated_at"]})
            if path == "/api/wallet":
                address = (qs.get("address") or [""])[0].strip()
                return self.send_json(wallet_check(address))
            if path == "/api/actions/recap":
                # Solana Action (Blink) metadata: read-only, no transaction.
                host = self.headers.get("Host", f"localhost:{PORT}")
                data = overview()
                return self.send_json({
                    "type": "action",
                    "icon": f"http://{host}/static/icon.svg",
                    "title": "Solana Long-Tail Recap",
                    "description": data["recap"][:450],
                    "label": "View live radar",
                    "links": {"actions": [{
                        "type": "external-link",
                        "label": "Open Tailwind radar",
                        "href": f"http://{host}/",
                    }]},
                }, cors=True)
            if path == "/actions.json":
                return self.send_json({"rules": [
                    {"pathPattern": "/api/actions/*", "apiPath": "/api/actions/*"}]},
                    cors=True)
            if path in ("/", "/index.html"):
                return self.serve_file(STATIC / "index.html", "text/html; charset=utf-8")
            if path.startswith("/static/"):
                target = (STATIC / path[len("/static/"):]).resolve()
                if STATIC.resolve() in target.parents and target.is_file():
                    ctype = {"css": "text/css", "js": "text/javascript",
                             "svg": "image/svg+xml"}.get(target.suffix[1:], "text/plain")
                    return self.serve_file(target, ctype)
            return self.send_json({"error": "not found"}, 404)
        except Exception as exc:
            return self.send_json({"error": str(exc)}, 500)

    def serve_file(self, target, ctype):
        body = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    mode = "live" if cg_config()[0] else "sample (no COINGECKO_API_KEY)"
    print(f"Tailwind radar on http://localhost:{PORT}  mode={mode}")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
