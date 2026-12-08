# IMPACT Warehouse Management System (Impact WMS)

**Rule: Factory = Overhaul = Site Warehouse = Separate Account**

## Quick Start

1. Copy `.env.example` to `.env` and set a strong random `SECRET_KEY`:
   ```bash
   cp .env.example .env
   python -c "import secrets; print('SECRET_KEY=' + secrets.token_hex(32))"
   ```
2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Change all default user passwords before production boot (the server refuses to start if any user still uses a default password).
4. Start the server:
   ```bash
   python app.py
   # Open: http://127.0.0.1:5050
   ```

## Ledger Maintenance Scripts

- `python migrate_legacy_ledger.py` — One-time idempotent backfill for legacy single-sided `TRANSFERRED` / `RETURNED` movements (automatically creates a DB backup first).
- `python rebuild_stock.py` — Rebuilds the `stock` cache table from non-void `movements` and prints before/after totals per warehouse.

## Running Tests

```bash
python -m unittest discover -s tests -v
```

## Project Structure

```
impact_warehouse/
├── app.py                        # Flask routes, auth, RBAC, CSRF, rate limit
├── database.py                   # SQLite ledger-first data layer
├── migrate_legacy_ledger.py      # Idempotent legacy ledger backfill
├── rebuild_stock.py              # Manual stock cache rebuilder
├── .env.example                  # Required environment variables template
├── requirements.txt              # Python dependencies
├── tests/                        # Automated unittest suite
└── templates/                    # Arabic RTL Bootstrap 5 UI
```
