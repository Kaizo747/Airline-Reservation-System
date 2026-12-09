import argparse
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.database import SessionLocal
from app.models import Airport, Flight, Seat, User
from app.security import hash_password


def main():
    parser = argparse.ArgumentParser(description="Seed demo airports and create a local admin")
    parser.add_argument("--create-admin", nargs=2, metavar=("EMAIL", "PASSWORD"))
    args = parser.parse_args()
    with SessionLocal() as db:
        for code, name, city, country in [
            ("JFK", "John F. Kennedy International", "New York", "United States"),
            ("LAX", "Los Angeles International", "Los Angeles", "United States"),
            ("ORD", "O'Hare International", "Chicago", "United States"),
        ]:
            if db.scalar(select(Airport).where(Airport.code == code)) is None:
                db.add(Airport(code=code, name=name, city=city, country=country))
        db.commit()
        jfk = db.scalar(select(Airport).where(Airport.code == "JFK"))
        lax = db.scalar(select(Airport).where(Airport.code == "LAX"))
        if db.scalar(select(Flight).where(Flight.flight_number == "DEMO101")) is None:
            departure = datetime.now(timezone.utc) + timedelta(days=7)
            flight = Flight(flight_number="DEMO101", origin_id=jfk.id, destination_id=lax.id,
                            departure_at=departure, arrival_at=departure + timedelta(hours=6),
                            price=299.00, seat_capacity=20)
            flight.seats = [Seat(seat_number=n) for n in range(1, 21)]
            db.add(flight)
        if args.create_admin:
            email, password = args.create_admin
            user = db.scalar(select(User).where(User.email == email.lower()))
            if user is None:
                db.add(User(email=email.lower(), full_name="Airline Administrator",
                            password_hash=hash_password(password), is_admin=True))
            else:
                user.is_admin = True
                user.password_hash = hash_password(password)
        db.commit()
        print("Sample airports and flight are ready.")
        if args.create_admin:
            print(f"Admin account ready for {args.create_admin[0].lower()}.")


if __name__ == "__main__":
    main()
