# B3

Telegram bot that monitors a Bybit account: auto-detects held coins, alerts on
4h price moves past a threshold, and answers `/balance`, `/prices`, `/status`,
and 7d-change on demand — all with matplotlib charts.

This branch is the lean deployment target: no test suite, no dev
dependencies, meant to run on a resource-constrained machine. Development and
the full test suite live on the `tests-archive` branch.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --no-cache-dir -r requirements.txt
cp .env.example .env   # fill in TG_BOT_TOKEN, TG_CHAT_ID, BYBIT_API_KEY, BYBIT_API_SECRET
```

`--no-cache-dir` avoids keeping pip's download cache around on disk —
worth it on a small disk/weak machine.

## Run

```bash
python main.py
```

## Development / tests

Switch to `tests-archive` for the full pytest suite and dev tooling
(`pytest`, `pytest-asyncio`, fixtures). Keep new feature work on that branch
and only bring finished, tested changes back here.

```bash
git checkout tests-archive
pip install -r requirements.txt pytest pytest-asyncio
pytest -q
```
