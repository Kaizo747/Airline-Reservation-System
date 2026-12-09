import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models import Airport, Flight, Seat, User
from app.security import hash_password


@pytest.fixture()
def client():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    TestingSession = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(engine)

    def override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestingSession() as db:
        jfk = Airport(code="JFK", name="John F Kennedy", city="New York", country="USA")
        lax = Airport(code="LAX", name="Los Angeles International", city="Los Angeles", country="USA")
        admin = User(email="admin@example.com", full_name="Admin",
                     password_hash=hash_password("AdminPass123"), is_admin=True)
        db.add_all([jfk, lax, admin])
        db.flush()
        from datetime import datetime, timedelta, timezone
        departure = datetime.now(timezone.utc) + timedelta(days=4)
        flight = Flight(flight_number="AB123", origin_id=jfk.id, destination_id=lax.id,
                        departure_at=departure, arrival_at=departure + timedelta(hours=5),
                        price=199.99, seat_capacity=3)
        flight.seats = [Seat(seat_number=n) for n in range(1, 4)]
        db.add(flight)
        db.commit()
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture()
def customer_token(client):
    response = client.post("/auth/register", json={"email": "customer@example.com",
        "full_name": "Customer One", "password": "GoodPass123"})
    assert response.status_code == 201
    response = client.post("/auth/login", json={"email": "customer@example.com",
        "password": "GoodPass123"})
    return response.json()["access_token"]


@pytest.fixture()
def admin_token(client):
    response = client.post("/auth/login", json={"email": "admin@example.com",
        "password": "AdminPass123"})
    return response.json()["access_token"]
