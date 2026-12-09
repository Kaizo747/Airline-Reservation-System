# Airline Reservation API

A small portfolio project for flight search and seat reservations. It uses FastAPI, SQLAlchemy 2, PostgreSQL, Pydantic, Alembic, pytest, and Docker Compose.

## Architecture and folders

HTTP endpoints live in `app/api`; request/response validation lives in `app/schemas`; persistence models and database setup live in `app/models.py` and `app/database.py`; `app/services/reservations.py` contains the transactional booking rules. Alembic migrations are under `migrations/`. Tests use an isolated SQLite database for quick local runs, while Compose runs the app against PostgreSQL.

## Data model

- `users`: customer/admin identity, hashed password, role.
- `airports`: unique IATA code and display/location details.
- `flights`: origin/destination airports, UTC schedule, price, capacity, and status.
- `seats`: one row per numbered seat on a flight, unique by `(flight_id, seat_number)`.
- `bookings`: customer, seat, status, and booking time. A PostgreSQL partial unique index permits only one confirmed booking per seat while retaining canceled history.

Flight timestamps are stored with timezone information and the search date is interpreted as a UTC calendar date to keep this student project predictable.

## Booking flow and concurrency

The customer selects a flight and seat number. The service starts a transaction and locks the seat row with `SELECT ... FOR UPDATE`, checks that the flight is bookable and the seat has no confirmed booking, then inserts the booking. Cancellation locks the same seat and changes the booking status in the same transaction. PostgreSQL serializes these operations per seat; the partial unique index is the final guard if two requests race. A second simultaneous attempt receives HTTP 409.

## Run locally

1. Copy `.env.example` to `.env` and set a long random `SECRET_KEY`.
2. Run `docker compose up --build`.
3. Open `http://localhost:8000/docs` for the interactive API.
4. Register a customer at `/auth/register`. Create an admin with the `create-admin` CLI command described below, then use `/admin` endpoints to create flights.

For a local Python environment, install `requirements.txt`, start PostgreSQL, then run `alembic upgrade head` and `uvicorn app.main:app --reload`.

## Seed sample data and create an admin

Run `python -m app.seed` after the migration to add sample airports and a sample flight. The seed command is safe to rerun. Create an admin with `python -m app.seed --create-admin admin@example.com 'ChangeMe123!'`; this is intentionally a local developer command, while public registration always creates customer accounts.

## Tests

Run `pytest`. The suite covers registration/login, flight search, admin access, booking, cancellation, invalid seats, and duplicate booking attempts. SQLite is used for test isolation; the row lock itself is PostgreSQL behavior, and the database uniqueness constraint protects concurrent production requests.

## API outline

- `POST /auth/register`, `POST /auth/login`
- `GET /flights?origin=JFK&destination=LAX&travel_date=2027-06-01`
- `GET /flights/{id}/seats` to see which seat numbers are free
- `POST /bookings`, `GET /bookings/me`, `POST /bookings/{id}/cancel`
- `POST /admin/flights`, `PATCH /admin/flights/{id}`, `POST /admin/flights/{id}/cancel`
- `GET /admin/flights/{id}/bookings`
