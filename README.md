# IMPACT Warehouse Management System (Impact WMS)

**Rule: Factory = Overhaul = Site Warehouse = Separate Account**

## Quick Start

1. Copy `.env.example` to `.env` and set a strong random `SECRET_KEY` (required at boot):
   ```bash
   cp .env.example .env
   python -c "import secrets; print('SECRET_KEY=' + secrets.token_hex(32))"
   ```
   Optional environment variables in `.env`:
   - `IMPACT_DB_PATH` — Custom SQLite database path (defaults to `./impact_warehouse.db`).
   - `TRUSTED_PROXIES` — Comma-separated proxy IPs allowed to supply `X-Forwarded-For` / `X-Real-IP` (defaults to `127.0.0.1,::1`).
   - `PORT` — Local server port (defaults to `5050`).

2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```

3. Start the server:
   ```bash
   python app.py
   # Open: http://127.0.0.1:5050/login
   ```
   On a fresh database, seeded accounts have `must_change_password=1` and are forced to change their password on first login. If any account has a default password with `must_change_password=0`, the server refuses to boot.

## Password Recovery (CLI)

To reset or recover any user's password from the terminal (for example if locked out or blocked at boot):

```bash
python set_password.py <username>
# or non-interactive:
python set_password.py admin "YourNewStrongPassword!"
```

## Ledger Maintenance Scripts

1. **One-time legacy backfill** (creates an automatic `.bak` copy first, idempotent):
   ```bash
   python migrate_legacy_ledger.py
   ```
2. **Manual stock cache rebuild** (refuses to run if unlinked legacy transfers/returns exist; prints before/after balances per warehouse):
   ```bash
   python rebuild_stock.py
   ```

## Daily Automated Backup (SQLite `.backup` API)

Run manually at any time (creates a safe online backup in `backups/` and retains the last 14 copies):

```bash
python backup.py
```

To run daily at 02:00 AM via `cron` (Linux / PythonAnywhere Scheduled Tasks):

```cron
0 2 * * * cd /path/to/impact_sestym && /usr/bin/python3 backup.py >> /path/to/impact_sestym/backups/cron.log 2>&1
```

## Running Tests

Tests use an isolated temporary SQLite database automatically and require no `.env` file. Run from the project root:

```bash
# Linux / macOS
SECRET_KEY=test-secret-key-at-least-16-chars python -m unittest discover -s tests -v

# Windows PowerShell
$env:SECRET_KEY="test-secret-key-at-least-16-chars"; python -m unittest discover -s tests -v
```

## Project Structure

```
impact_warehouse/
├── app.py                        # Flask routes, auth, RBAC, CSRF, DB-backed rate limit
├── database.py                   # SQLite ledger-first data layer & reconciliation reports
├── set_password.py               # CLI password reset / recovery utility
├── migrate_legacy_ledger.py      # Idempotent legacy ledger backfill with auto backup
├── rebuild_stock.py              # Manual stock cache rebuilder (with unlinked-row guard)
├── .env.example                  # Required environment variables template
├── requirements.txt              # Python dependencies
├── tests/                        # Automated unittest suite
└── templates/                    # Arabic RTL Bootstrap 5 UI
```
