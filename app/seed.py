import argparse
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.database import SessionLocal
from app.models import Airport, Flight, Seat, User
from app.security import hash_password

AIRPORTS = [
    ("JFK", "John F. Kennedy International", "New York", "United States"),
    ("LAX", "Los Angeles International", "Los Angeles", "United States"),
    ("ORD", "O'Hare International", "Chicago", "United States"),
    ("SFO", "San Francisco International", "San Francisco", "United States"),
    ("MIA", "Miami International", "Miami", "United States"),
    ("LHR", "Heathrow Airport", "London", "United Kingdom"),
]

SAMPLE_FLIGHTS = [
    ("DEMO101", "JFK", "LAX", 1, 9, 6, 299.00, 24),
    ("SL204", "JFK", "SFO", 1, 14, 6, 349.50, 24),
    ("SL310", "LAX", "ORD", 2, 11, 4, 219.00, 20),
    ("SL418", "JFK", "LHR", 2, 19, 7, 689.00, 28),
    ("SL509", "ORD", "MIA", 3, 13, 3, 179.00, 20),
]


def seed_data(admin_creds: tuple[str, str] | None = None, with_demo_users: bool = True) -> None:
    with SessionLocal() as db:
        airport_map: dict[str, Airport] = {}
        for code, name, city, country in AIRPORTS:
            airport = db.scalar(select(Airport).where(Airport.code == code))
            if airport is None:
                airport = Airport(code=code, name=name, city=city, country=country)
                db.add(airport)
                db.flush()
            airport_map[code] = airport
        db.commit()

        base_day = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        for flight_number, orig, dest, day_offset, hour, duration_hrs, price, capacity in SAMPLE_FLIGHTS:
            if db.scalar(select(Flight).where(Flight.flight_number == flight_number)) is None:
                departure = (base_day + timedelta(days=day_offset)).replace(hour=hour)
                flight = Flight(
                    flight_number=flight_number,
                    origin_id=airport_map[orig].id,
                    destination_id=airport_map[dest].id,
                    departure_at=departure,
                    arrival_at=departure + timedelta(hours=duration_hrs),
                    price=price,
                    seat_capacity=capacity,
                    status="scheduled",
                )
                flight.seats = [Seat(seat_number=n) for n in range(1, capacity + 1)]
                db.add(flight)

        if with_demo_users:
            if db.scalar(select(User).where(User.email == "demo@skyledger.dev")) is None:
                db.add(
                    User(
                        email="demo@skyledger.dev",
                        full_name="Alex Rivera",
                        password_hash=hash_password("DemoPass123!"),
                        is_admin=False,
                    )
                )
            if db.scalar(select(User).where(User.email == "ops@skyledger.dev")) is None:
                db.add(
                    User(
                        email="ops@skyledger.dev",
                        full_name="Flight Ops Admin",
                        password_hash=hash_password("AdminPass123!"),
                        is_admin=True,
                    )
                )

        if admin_creds:
            email, password = admin_creds
            user = db.scalar(select(User).where(User.email == email.lower()))
            if user is None:
                db.add(
                    User(
                        email=email.lower(),
                        full_name="Airline Administrator",
                        password_hash=hash_password(password),
                        is_admin=True,
                    )
                )
            else:
                user.is_admin = True
                user.password_hash = hash_password(password)

        db.commit()


def main():
    parser = argparse.ArgumentParser(description="Seed demo airports, flights, and optional admin")
    parser.add_argument("--create-admin", nargs=2, metavar=("EMAIL", "PASSWORD"))
    args = parser.parse_args()
    seed_data(admin_creds=tuple(args.create_admin) if args.create_admin else None)
    print("Sample airports, flights, and demo accounts are ready.")
    if args.create_admin:
        print(f"Admin account ready for {args.create_admin[0].lower()}.")


if __name__ == "__main__":
    main()
