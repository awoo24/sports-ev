# EV Bot

Personal +EV sports betting detection system. Ingests odds from multiple sportsbooks, uses Pinnacle as sharp anchor to compute true probabilities, and alerts on +EV opportunities via Telegram.

**This is a detection + alerting system. All bet placement is manual.**

## Architecture

```
Odds Provider (The Odds API → OpticOdds later)
        ↓
  Ingestion Service (Python asyncio)
        ↓
   Postgres (TimescaleDB)  ←→  Redis (pub/sub)
        ↓
  Detector Service (+EV, arb, promo)
        ↓
  Alerter (Telegram bot)
        ↓
  Bet Logger API (FastAPI)
        ↓
  Dashboard (Streamlit)
```

## Stack

- Python 3.12, asyncio, Pydantic v2
- Postgres 16 + TimescaleDB
- Redis 7
- Docker Compose orchestration
- Telegram bot for alerts
- Streamlit dashboard (MVP)

## Services

| Service | Purpose | Port |
|---|---|---|
| postgres | Primary data store with time-series odds history | 5432 |
| redis | Pub/sub for odds updates, opportunity queue | 6379 |
| ingestion | Polls odds provider, writes to DB, publishes updates | - |
| detector | Consumes odds updates, detects +EV opportunities | - |
| alerter | Routes opportunities to Telegram | - |
| api | Bet logger, CLV tracker, stats endpoints | 8000 |
| dashboard | Streamlit UI for P&L, CLV, opportunity history | 8501 |

## Getting Started

### Prerequisites

- Docker Desktop with WSL2 backend
- Python 3.12+ (for local dev tools only — all services run in containers)
- The Odds API key: https://the-odds-api.com (free tier for dev)
- Telegram bot token from @BotFather
- Your Telegram chat ID

### First-Time Setup

```bash
cp .env.example .env
# Edit .env with your API keys and Telegram info

docker compose up -d postgres redis
# Wait ~10 seconds for DB init

docker compose up -d ingestion
docker compose logs -f ingestion
# Verify odds data is flowing
```

### Verify Week 1

After running for 5 minutes:

```bash
docker compose exec postgres psql -U evbot -d evbot -c "SELECT COUNT(*) FROM odds_snapshots;"
# Should show thousands of rows
```

## Project Layout

```
ev-bot/
├── docker-compose.yml
├── .env.example
├── README.md
├── db/migrations/001_initial.sql
├── shared/                  # shared Python models/config
├── ingestion/               # Week 1 ✅
├── detector/                # Week 2
├── alerter/                 # Week 2
├── api/                     # Week 2-3
├── dashboard/               # Week 3
└── scripts/
```

## Week-by-Week Build

- **Week 1**: Postgres schema, ingestion service, odds flowing into DB ← CURRENT
- **Week 2**: Detector (+EV, arb), Telegram alerter, bet logger API
- **Week 3**: CLV tracker, Streamlit dashboard, simulation mode
- **Week 4**: Promo scanner, book limit tracker, polish + docs

## Operational Notes

- This runs 24/7 on local hardware. Keep PC awake (Windows: disable sleep, allow wake for Docker).
- All odds history is retained in TimescaleDB — useful for backtesting detectors later.
- Don't commit `.env`. Don't commit anything with your real API keys or Telegram tokens.
- All bets are manual. No automated placement. Ever.

## Philosophy

- **CLV is truth, P&L is noise.** Track closing line value relentlessly.
- **Bet every qualifying alert.** Cherry-picking destroys the sample.
- **Trust the math after 500+ bets.** Not before.
- **Promos are often bigger than model EV.** Don't ignore boosts.