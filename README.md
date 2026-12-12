# Tailwind — Solana Long-Tail Rotation Radar

**Superteam × CoinGecko “Long Tail” hackathon · Analytics track**

Everyone can see *which* Solana long-tail token pumped. Tailwind answers the
two questions traders actually share with each other:

1. **Where is money rotating before attention notices?** Category market-cap
   flow (CoinGecko `/coins/categories`) is cross-checked against search
   attention (`/search/trending`). The disagreement is labelled:
   *money first*, *attention trap*, *confirmed rotation*, or *quiet*.
2. **Which long-tail pools are survivors, and which are exit liquidity?**
   Every Solana trending/new pool gets a 0–100 **health score** (liquidity
   depth, volume/liquidity turnover sweet spot, buy/sell pressure, age) and a
   **survival stage**: `newborn → heating → established`, or `fading`.

One click turns the day into a copy-pasteable recap + PNG share card, and any
Solana wallet can be checked read-only for exposure to the tracked pools.

![Tailwind dashboard](screenshots/dashboard.png)

## Run it (60 seconds, zero dependencies)

Requires Python 3.9+. No packages to install.

```bash
git clone https://github.com/Kingcol-Lau/tailwind-solana-radar.git && cd tailwind-solana-radar
python3 server.py
# open http://localhost:8787
```

Without an API key it runs in **SAMPLE mode** (clearly labelled in the UI) so
judges can evaluate the full product offline. For live data:

```bash
export COINGECKO_API_KEY=<your key>   # Analyst plan key from the hackathon
export COINGECKO_PLAN=analyst         # analyst | pro | demo
python3 server.py
```

The key is read from the environment only, used server-side, and never sent
to the browser. Responses are cached for 120 s (`CACHE_TTL_SECONDS`) to stay
well inside rate limits. See `.env.example`.

## How CoinGecko API is used

| Endpoint | Used for |
|---|---|
| `GET /global` | Total market cap, 24h change, SOL dominance (KPI header + recap) |
| `GET /coins/categories` | Narrative money flow: category market cap, volume, 24h change |
| `GET /search/trending` | Search attention: trending coins + categories |
| `GET /onchain/networks/solana/trending_pools?duration=24h` | Solana long-tail pools: liquidity (`reserve_in_usd`), 24h volume, price change, buys/sells |
| `GET /onchain/networks/solana/new_pools` | Newborn launches (<24h) for the survival-stage view |

Analyst/Pro keys call `pro-api.coingecko.com` with `x-cg-pro-api-key`; demo
keys call `api.coingecko.com` with `x-cg-demo-api-key`. If a live fetch fails,
the app falls back to labelled sample data instead of breaking.

**Original insight layer** (not just a data display): narrative momentum
weighted by category size, attention-vs-flow disagreement signals, pool
health scoring, survival-stage classification, and an auto-generated daily
recap designed to be posted.

## How Solana is used

- **Solana on-chain data is the subject**: all pools are Solana DEX pools
  (Raydium, Orca, Meteora, PumpSwap…) via CoinGecko Onchain with
  `network=solana`.
- **Read-only wallet exposure check**: paste any Solana address; the server
  calls public mainnet RPC (`getBalance`, `getTokenAccountsByOwner`) and
  cross-checks held mints against tracked pools, reporting each holding's
  health score and survival stage. No signing, no transactions, no spend.
- **Solana Action / Blink**: `GET /api/actions/recap` serves Action metadata
  (with CORS + `/actions.json`) so the daily recap can be shared as a Blink
  that links back to the live radar. Read-only; it never requests a signature.

## API

- `GET /api/overview` — full dashboard payload (`mode: live|sample`, narratives, pools, stages, recap)
- `GET /api/recap` — shareable daily recap text
- `GET /api/wallet?address=<solana address>` — read-only exposure check
- `GET /api/actions/recap` — Solana Action metadata

## Project layout

```
server.py          # stdlib-only server: CoinGecko client, scoring, RPC, Actions
static/            # dashboard (vanilla JS/CSS, no build step)
data/sample.json   # labelled sample dataset for keyless evaluation
screenshots/       # dashboard screenshot
```

## Attribution & disclaimer

Data provided by CoinGecko API. On-chain data provided by GeckoTerminal
(CoinGecko Onchain). Analytics only — not financial advice.
