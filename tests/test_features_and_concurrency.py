import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_db
from app.main import app
from app.models import Airport, Flight, Seat, SeatHold, User
from app.security import hash_password


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_ui_health_airports_and_observability_headers(client):
    home = client.get("/")
    assert home.status_code == 200
    assert "SkyLedger" in home.text

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert health.json()["database"] == "ok"
    assert "X-Request-ID" in health.headers
    assert "X-Process-Time-Ms" in health.headers

    airports = client.get("/airports")
    assert airports.status_code == 200
    assert {a["code"] for a in airports.json()} >= {"JFK", "LAX"}


def test_pnr_fare_snapshot_and_lookup(client, customer_token, admin_token):
    booked = client.post(
        "/bookings",
        json={"flight_id": 1, "seat_number": 1},
        headers=auth(customer_token),
    )
    assert booked.status_code == 201
    data = booked.json()
    pnr = data["booking_reference"]
    assert len(pnr) == 6
    assert data["seat_label"] == "1A"
    assert data["price_paid"] == "199.99"

    # Admin raises ticket price; existing booking must retain its fare snapshot.
    patch_res = client.patch("/admin/flights/1", json={"price": 450}, headers=auth(admin_token))
    assert patch_res.status_code == 200

    lookup = client.get(f"/bookings/ref/{pnr}", headers=auth(customer_token))
    assert lookup.status_code == 200
    assert lookup.json()["price_paid"] == "199.99"

    # Another user cannot view this PNR, but admin can.
    client.post(
        "/auth/register",
        json={"email": "stranger@example.com", "full_name": "Stranger", "password": "GoodPass123"},
    )
    stranger_token = client.post(
        "/auth/login",
        json={"email": "stranger@example.com", "password": "GoodPass123"},
    ).json()["access_token"]
    assert client.get(f"/bookings/ref/{pnr}", headers=auth(stranger_token)).status_code == 404
    assert client.get(f"/bookings/ref/{pnr}", headers=auth(admin_token)).status_code == 200


def test_idempotency_replay_and_payload_mismatch(client, customer_token):
    headers = {**auth(customer_token), "Idempotency-Key": "checkout-retry-001"}
    first = client.post("/bookings", json={"flight_id": 1, "seat_number": 1}, headers=headers)
    assert first.status_code == 201
    assert first.headers.get("X-Idempotent-Replay") is None

    replay = client.post("/bookings", json={"flight_id": 1, "seat_number": 1}, headers=headers)
    assert replay.status_code == 201
    assert replay.headers.get("X-Idempotent-Replay") == "true"
    assert replay.json()["booking_reference"] == first.json()["booking_reference"]
    assert replay.json()["id"] == first.json()["id"]

    # Reusing same key with different seat must be rejected.
    mismatch = client.post("/bookings", json={"flight_id": 1, "seat_number": 2}, headers=headers)
    assert mismatch.status_code == 409
    assert len(client.get("/bookings/me", headers=auth(customer_token)).json()) == 1


def test_seat_hold_lifecycle_and_exclusivity(client, customer_token):
    client.post(
        "/auth/register",
        json={"email": "other@example.com", "full_name": "Other User", "password": "GoodPass123"},
    )
    other_token = client.post(
        "/auth/login",
        json={"email": "other@example.com", "password": "GoodPass123"},
    ).json()["access_token"]

    hold = client.post(
        "/flights/1/holds",
        json={"seat_number": 2, "ttl_seconds": 300},
        headers=auth(customer_token),
    )
    assert hold.status_code == 201
    assert hold.json()["seat_label"] == "1B"

    # Seat map reflects ownership accurately.
    mine = client.get("/flights/1/seat-map", headers=auth(customer_token)).json()
    theirs = client.get("/flights/1/seat-map", headers=auth(other_token)).json()
    assert mine[1]["status"] == "held" and mine[1]["held_by_me"] is True
    assert theirs[1]["status"] == "held" and theirs[1]["held_by_me"] is False
    assert client.get("/flights/1").json()["available_seats"] == 2

    # Other user cannot hold or book the held seat.
    assert (
        client.post("/flights/1/holds", json={"seat_number": 2}, headers=auth(other_token)).status_code
        == 409
    )
    assert (
        client.post("/bookings", json={"flight_id": 1, "seat_number": 2}, headers=auth(other_token)).status_code
        == 409
    )

    # Holder can release and re-acquire, then confirm booking.
    assert client.delete("/flights/1/holds/2", headers=auth(customer_token)).status_code == 204
    assert client.get("/flights/1").json()["available_seats"] == 3

    assert (
        client.post("/flights/1/holds", json={"seat_number": 2}, headers=auth(customer_token)).status_code
        == 201
    )
    confirm = client.post("/bookings", json={"flight_id": 1, "seat_number": 2}, headers=auth(customer_token))
    assert confirm.status_code == 201
    assert client.get("/flights/1/seat-map").json()[1]["status"] == "booked"


def test_expired_hold_can_be_claimed_by_another_user(tmp_path):
    db_file = tmp_path / "expired_hold.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(engine)

    def override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        with SessionLocal() as db:
            jfk = Airport(code="JFK", name="JFK", city="NYC", country="USA")
            lax = Airport(code="LAX", name="LAX", city="LA", country="USA")
            u1 = User(email="u1@example.com", full_name="U1", password_hash=hash_password("Pass12345"), is_admin=False)
            u2 = User(email="u2@example.com", full_name="U2", password_hash=hash_password("Pass12345"), is_admin=False)
            db.add_all([jfk, lax, u1, u2])
            db.flush()
            dep = datetime.now(timezone.utc) + timedelta(days=2)
            flight = Flight(
                flight_number="EXP100",
                origin_id=jfk.id,
                destination_id=lax.id,
                departure_at=dep,
                arrival_at=dep + timedelta(hours=5),
                price=150,
                seat_capacity=2,
            )
            flight.seats = [Seat(seat_number=1), Seat(seat_number=2)]
            db.add(flight)
            db.flush()
            # Insert already-expired hold for u1 on seat 1.
            seat1 = db.scalar(select(Seat).where(Seat.flight_id == flight.id, Seat.seat_number == 1))
            db.add(
                SeatHold(
                    user_id=u1.id,
                    seat_id=seat1.id,
                    expires_at=datetime.now(timezone.utc) - timedelta(seconds=10),
                )
            )
            db.commit()

        with TestClient(app) as c:
            u2_token = c.post(
                "/auth/login", json={"email": "u2@example.com", "password": "Pass12345"}
            ).json()["access_token"]
            res = c.post("/bookings", json={"flight_id": 1, "seat_number": 1}, headers=auth(u2_token))
            assert res.status_code == 201
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_admin_analytics_aggregation(client, customer_token, admin_token):
    assert client.get("/admin/analytics", headers=auth(customer_token)).status_code == 403
    client.post("/bookings", json={"flight_id": 1, "seat_number": 1}, headers=auth(customer_token))
    b2 = client.post("/bookings", json={"flight_id": 1, "seat_number": 2}, headers=auth(customer_token)).json()
    client.post(f"/bookings/{b2['id']}/cancel", headers=auth(customer_token))
    client.post("/flights/1/holds", json={"seat_number": 3}, headers=auth(customer_token))

    stats = client.get("/admin/analytics", headers=auth(admin_token))
    assert stats.status_code == 200
    body = stats.json()
    assert body["total_confirmed_bookings"] == 1
    assert body["total_cancelled_bookings"] == 1
    assert body["active_seat_holds"] == 1
    assert body["total_revenue"] == "199.99"


def test_parallel_threads_racing_for_same_seat(tmp_path):
    db_file = tmp_path / "race.db"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False, "timeout": 15},
    )
    SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(engine)

    def override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        with SessionLocal() as db:
            jfk = Airport(code="JFK", name="JFK", city="NYC", country="USA")
            lax = Airport(code="LAX", name="LAX", city="LA", country="USA")
            db.add_all([jfk, lax])
            db.flush()
            dep = datetime.now(timezone.utc) + timedelta(days=3)
            flight = Flight(
                flight_number="RACE1",
                origin_id=jfk.id,
                destination_id=lax.id,
                departure_at=dep,
                arrival_at=dep + timedelta(hours=5),
                price=250,
                seat_capacity=4,
            )
            flight.seats = [Seat(seat_number=n) for n in range(1, 5)]
            db.add(flight)
            for i in range(6):
                db.add(
                    User(
                        email=f"racer{i}@example.com",
                        full_name=f"Racer {i}",
                        password_hash=hash_password("Pass12345"),
                        is_admin=False,
                    )
                )
            db.commit()

        with TestClient(app) as c:
            tokens = [
                c.post("/auth/login", json={"email": f"racer{i}@example.com", "password": "Pass12345"}).json()[
                    "access_token"
                ]
                for i in range(6)
            ]

            barrier = threading.Barrier(6)

            def attempt(tok: str) -> int:
                barrier.wait(timeout=5)
                resp = c.post("/bookings", json={"flight_id": 1, "seat_number": 1}, headers=auth(tok))
                return resp.status_code

            with ThreadPoolExecutor(max_workers=6) as pool:
                statuses = list(pool.map(attempt, tokens))

            assert statuses.count(201) == 1
            assert statuses.count(409) == 5
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
