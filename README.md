# SkyLedger — Airline Reservation & Ops Platform

A transactional airline reservation system built with **FastAPI**, **SQLAlchemy 2.0**, **PostgreSQL**, **Alembic**, and **Docker Compose**, paired with an interactive web console for live cabin seat maps, TTL checkout holds, digital PNR boarding passes, concurrency stress-testing, and fleet analytics.

---

## Key Engineering Highlights

- **Zero Double-Booking Under Concurrency**: Combines pessimistic row-level locking (`SELECT ... FOR UPDATE` on `seats`) with a database-enforced partial unique index (`uq_confirmed_booking_per_seat` where `status = 'confirmed'`) so cancelled seats remain auditable while simultaneous seat races serialize cleanly (`1 × 201 Created`, `N-1 × 409 Conflict`).
- **TTL Checkout Seat Holds**: `POST /flights/{id}/holds` acquires a time-bounded checkout lock (`seat_holds`) with automatic atomic eviction once `expires_at` passes.
- **Idempotent Booking API**: Supports client-supplied `Idempotency-Key` headers backed by SHA-256 request payload hashing (`idempotency_records`) inside the same transaction—returning `X-Idempotent-Replay: true` on safe network retries and `409 Conflict` on mismatched payload reuse.
- **PNR Generation & Fare Snapshots**: Issues unique 6-character Passenger Name Records (`booking_reference`) and captures `price_paid` at booking time so downstream admin fare adjustments never alter historical receipts.
- **Observability & Telemetry**: HTTP middleware injects `X-Request-ID` and `X-Process-Time-Ms` response headers, emits structured JSON request logs, and exposes a database-verified `/health` check and `/admin/analytics` load-factor aggregation endpoint.
- **Interactive Web Console (`/`)**: Zero-build-step frontend served directly by FastAPI featuring a 2×2 cabin seat map, live hold countdown timer, SVG boarding pass modal, one-click demo accounts, an Admin Ops dashboard, and a browser-based **Concurrency Lab** to trigger 5× parallel booking races live.

---

## Architecture

```mermaid
flowchart LR
    Client["Web UI / API Client"] -->|JWT + Idempotency-Key| MW["Observability Middleware (X-Request-ID, Timing, JSON Logs)"]
    MW --> API["FastAPI Routers (auth, flights, bookings, admin)"]
    API --> Service["Reservation Service (Row Locks, TTL Holds, PNR, Idempotency)"]
    Service --> DB[("PostgreSQL 16 (Partial Unique Index & Row Locks)")]
```

### Booking & Seat-Lock Flow

```mermaid
sequenceDiagram
    participant U as Customer
    participant API as FastAPI
    participant DB as PostgreSQL
    U->>API: POST /flights/{id}/holds (seat_number)
    API->>DB: SELECT seat FOR UPDATE + upsert seat_holds (TTL 5m)
    DB-->>API: Hold acquired
    U->>API: POST /bookings (Idempotency-Key)
    API->>DB: Check idempotency_records -> Lock seat FOR UPDATE
    DB-->>API: Insert bookings (PNR + price_paid) + delete hold + save idempotency key
    API-->>U: 201 Created + Boarding Pass PNR
```

---

## Project Structure

```text
├── app/
│   ├── api/                 # FastAPI routers (auth, flights, bookings, admin, deps)
│   ├── services/            # Transactional reservation, hold, PNR & idempotency logic
│   ├── static/              # Interactive Web Console (HTML/CSS/JS)
│   ├── config.py            # Pydantic settings
│   ├── database.py          # SQLAlchemy 2 engine & session management
│   ├── main.py              # App entrypoint, middleware, /health & UI mount
│   ├── models.py            # ORM models & constraints
│   ├── schemas.py           # Pydantic v2 request/response contracts
│   ├── security.py          # JWT & bcrypt helpers
│   └── seed.py              # Idempotent sample airports, flights & demo users
├── migrations/              # Alembic schema migrations
├── tests/                   # API, feature, and multi-threaded concurrency tests
├── .github/workflows/ci.yml # GitHub Actions CI pipeline
├── docker-compose.yml       # PostgreSQL 16 + FastAPI service
└── Dockerfile
```

---

## Quick Start

### Option 1: Docker Compose (PostgreSQL 16 + FastAPI)

1. Copy `.env.example` to `.env` and set a strong `SECRET_KEY`.
2. Start the stack:
   ```bash
   docker compose up --build
   ```
3. Open:
   - **Web Console**: `http://localhost:8000/` (includes 1-click Demo Customer & Demo Admin sign-in)
   - **Swagger / OpenAPI Docs**: `http://localhost:8000/docs`

### Option 2: Local Python Environment

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt

alembic upgrade head
python -m app.seed
uvicorn app.main:app --reload
```

To provision a custom admin account:

```bash
python -m app.seed --create-admin admin@example.com "ChangeMe123!"
```

---

## API Reference

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/` | Interactive Web Console |
| `GET` | `/health` | Service & DB connectivity probe |
| `POST` | `/auth/register`, `/auth/login`, `/auth/me` | Customer registration & JWT authentication |
| `GET` | `/airports` | List supported IATA airports |
| `GET` | `/flights` | Search scheduled flights (`origin`, `destination`, `travel_date`) |
| `GET` | `/flights/{id}/seats`, `/flights/{id}/seat-map` | Live seat availability & cabin layout |
| `POST` / `DELETE` | `/flights/{id}/holds` | Acquire or release a 5-minute TTL seat hold |
| `POST` | `/bookings` | Confirm reservation (supports `Idempotency-Key` header) |
| `GET` | `/bookings/me`, `/bookings/ref/{pnr}` | List personal trips or look up by 6-char PNR |
| `POST` | `/bookings/{id}/cancel` | Cancel booking and release seat atomically |
| `GET` | `/admin/analytics` | Fleet revenue, load factor, and hold metrics (Admin) |
| `POST` / `PATCH` | `/admin/flights`, `/admin/flights/{id}/cancel` | Manage flight schedules & capacity (Admin) |
| `GET` | `/admin/flights/{id}/bookings` | View flight passenger manifest (Admin) |

---

## Running Tests

```bash
pytest -v
```

The test suite (`tests/test_api.py` and `tests/test_features_and_concurrency.py`) covers:
- Registration, JWT authentication, and RBAC enforcement
- Flight search, admin schedule management, and cancellation rules
- PNR generation, fare snapshot immutability, and authorization-scoped PNR lookup
- `Idempotency-Key` replay behavior and payload-mismatch conflict rejection (`409`)
- Seat hold exclusivity, manual release, and expired-hold eviction
- Multi-threaded concurrent booking race condition (`ThreadPoolExecutor` + `Barrier`) verifying exactly 1 winner (`201`) and `N-1` conflicts (`409`)
