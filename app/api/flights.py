from datetime import date, datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import aliased
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Airport, Booking, Flight, Seat
from app.schemas import FlightOut, SeatAvailability

router = APIRouter(prefix="/flights", tags=["flights"])


def flight_view(db: Session, flight: Flight) -> FlightOut:
    booked = db.scalar(select(func.count(Booking.id)).join(Seat).where(
        Seat.flight_id == flight.id, Booking.status == "confirmed")) or 0
    return FlightOut(id=flight.id, flight_number=flight.flight_number,
                     origin_code=flight.origin.code, destination_code=flight.destination.code,
                     departure_at=flight.departure_at, arrival_at=flight.arrival_at,
                     price=flight.price, seat_capacity=flight.seat_capacity,
                     available_seats=flight.seat_capacity - booked, status=flight.status)


@router.get("", response_model=list[FlightOut])
def search_flights(origin: str = Query(min_length=3, max_length=3),
                   destination: str = Query(min_length=3, max_length=3),
                   travel_date: date = Query(...), db: Session = Depends(get_db)):
    start = datetime.combine(travel_date, time.min, tzinfo=timezone.utc)
    end = start + timedelta(days=1)
    origin_airport = aliased(Airport)
    destination_airport = aliased(Airport)
    flights = db.scalars(select(Flight).join(origin_airport, Flight.origin_id == origin_airport.id)
        .join(destination_airport, Flight.destination_id == destination_airport.id)
        .where(origin_airport.code == origin.upper(), destination_airport.code == destination.upper(),
               Flight.departure_at >= start, Flight.departure_at < end,
               Flight.status == "scheduled").order_by(Flight.departure_at)).all()
    return [flight_view(db, flight) for flight in flights]


@router.get("/{flight_id}", response_model=FlightOut)
def flight_detail(flight_id: int, db: Session = Depends(get_db)):
    flight = db.get(Flight, flight_id)
    if flight is None:
        raise HTTPException(status_code=404, detail="Flight not found")
    return flight_view(db, flight)


@router.get("/{flight_id}/seats", response_model=list[SeatAvailability])
def seat_availability(flight_id: int, db: Session = Depends(get_db)):
    flight = db.get(Flight, flight_id)
    if flight is None:
        raise HTTPException(status_code=404, detail="Flight not found")
    rows = db.execute(select(Seat.seat_number, Booking.id)
        .outerjoin(Booking, (Booking.seat_id == Seat.id) & (Booking.status == "confirmed"))
        .where(Seat.flight_id == flight_id).order_by(Seat.seat_number)).all()
    return [SeatAvailability(seat_number=number, is_available=booking_id is None)
            for number, booking_id in rows]
