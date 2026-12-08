# IMPACT Warehouse Management System

**Rule: Factory = Overhaul = Site Warehouse = Separate Account**

## Quick Start

```bash
pip install flask
python app.py
# Open: http://127.0.0.1:5050
```

Or double-click **START.bat**

## Project Structure

```
impact_warehouse/
├── app.py              # Flask routes
├── database.py         # SQLite data layer
├── seed.py             # Sample data (run once)
├── START.bat           # One-click launcher
├── templates/
│   ├── base.html       # Sidebar layout
│   ├── index.html      # Overview + Main Warehouse
│   ├── factory_dashboard.html  # Per-factory dashboard
│   ├── items.html      # Items & stock management
│   ├── reports.html    # Cross-factory cost report
│   └── movement_log.html       # Filterable log
└── impact_warehouse.db # SQLite database (auto-created)
```

## Features

| Feature | Description |
|---|---|
| **Main Warehouse** | One permanent HQ warehouse for receiving stock |
| **Site Warehouses** | Auto-created per factory + overhaul date |
| **Transfer** | Move stock from Main → Site only |
| **Return** | Site stock returns to Main |
| **Consumed** | Record usage at site |
| **Damaged** | Record damage at site |
| **Loss** | Record loss/shrinkage at site |
| **Dashboard** | KPIs + donut chart per factory |
| **Cost Report** | Per-factory + cross-factory with bar chart |
| **Movement Log** | Filterable full history |

## Movement Types

- `TRANSFERRED` – Main → Site Warehouse
- `RETURNED` – Site → Main Warehouse  
- `CONSUMED` – Used during overhaul/work
- `DAMAGED` – Item damaged on site
- `LOSS` – Lost/missing (audit)
