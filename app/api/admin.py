from datetime import timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import admin_user
from app.api.flights import flight_view
from app.database import get_db
from app.models import Airport, Booking, Flight, Seat, User
from app.schemas import (AirportCreate, AirportOut, FlightCreate, FlightOut,
                         FlightUpdate, PassengerOut)

router = APIRouter(prefix="/admin", tags=["admin"])


@router.post("/airports", response_model=AirportOut, status_code=201)
def create_airport(payload: AirportCreate, db: Session = Depends(get_db),
                   _admin: User = Depends(admin_user)):
    airport = Airport(**payload.model_dump())
    db.add(airport)
    try:
        db.commit()
        db.refresh(airport)
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Airport code already exists")
    return airport


@router.post("/flights", response_model=FlightOut, status_code=201)
def create_flight(payload: FlightCreate, db: Session = Depends(get_db),
                  _admin: User = Depends(admin_user)):
    origin = db.scalar(select(Airport).where(Airport.code == payload.origin_code))
    destination = db.scalar(select(Airport).where(Airport.code == payload.destination_code))
    if origin is None or destination is None:
        raise HTTPException(status_code=404, detail="Origin or destination airport not found")
    flight = Flight(flight_number=payload.flight_number, origin_id=origin.id,
                    destination_id=destination.id, departure_at=payload.departure_at,
                    arrival_at=payload.arrival_at, price=payload.price,
                    seat_capacity=payload.seat_capacity, status="scheduled")
    flight.seats = [Seat(seat_number=n) for n in range(1, payload.seat_capacity + 1)]
    db.add(flight)
    db.commit()
    db.refresh(flight)
    return flight_view(db, flight)


@router.patch("/flights/{flight_id}", response_model=FlightOut)
def update_flight(flight_id: int, payload: FlightUpdate, db: Session = Depends(get_db),
                  _admin: User = Depends(admin_user)):
    flight = db.get(Flight, flight_id)
    if flight is None:
        raise HTTPException(status_code=404, detail="Flight not found")
    values = payload.model_dump(exclude_unset=True)
    origin_code = values.pop("origin_code", flight.origin.code)
    destination_code = values.pop("destination_code", flight.destination.code)
    origin = db.scalar(select(Airport).where(Airport.code == origin_code.upper()))
    destination = db.scalar(select(Airport).where(Airport.code == destination_code.upper()))
    if origin is None or destination is None:
        raise HTTPException(status_code=404, detail="Origin or destination airport not found")
    if origin.id == destination.id:
        raise HTTPException(status_code=422, detail="Origin and destination must differ")
    departure = values.get("departure_at", flight.departure_at)
    arrival = values.get("arrival_at", flight.arrival_at)
    for field_name in ("departure_at", "arrival_at"):
        if field_name in values and values[field_name].tzinfo is None:
            raise HTTPException(status_code=422, detail="Flight times must include a timezone")
    # SQLite test databases may return existing timestamps without tzinfo.
    if departure.tzinfo is None:
        departure = departure.replace(tzinfo=timezone.utc)
    if arrival.tzinfo is None:
        arrival = arrival.replace(tzinfo=timezone.utc)
    if arrival <= departure:
        raise HTTPException(status_code=422, detail="Arrival must be after timezone-aware departure")
    new_capacity = values.pop("seat_capacity", flight.seat_capacity)
    if new_capacity < flight.seat_capacity:
        referenced = db.scalar(select(func.count(Booking.id)).join(Seat).where(
            Seat.flight_id == flight.id, Seat.seat_number > new_capacity)) or 0
        if referenced:
            raise HTTPException(status_code=409, detail="Cannot remove seats with booking history")
        db.query(Seat).filter(Seat.flight_id == flight.id,
                              Seat.seat_number > new_capacity).delete(synchronize_session=False)
    elif new_capacity > flight.seat_capacity:
        flight.seats.extend(Seat(seat_number=n) for n in range(flight.seat_capacity + 1,
                                                               new_capacity + 1))
    for key, value in values.items():
        if key == "flight_number":
            flight.flight_number = value
        elif key in {"departure_at", "arrival_at", "price"}:
            setattr(flight, key, value)
    flight.origin, flight.destination = origin, destination
    flight.seat_capacity = new_capacity
    db.commit()
    db.refresh(flight)
    return flight_view(db, flight)


@router.post("/flights/{flight_id}/cancel", response_model=FlightOut)
def cancel_flight(flight_id: int, db: Session = Depends(get_db),
                  _admin: User = Depends(admin_user)):
    flight = db.get(Flight, flight_id)
    if flight is None:
        raise HTTPException(status_code=404, detail="Flight not found")
    if flight.status == "cancelled":
        raise HTTPException(status_code=409, detail="Flight is already cancelled")
    flight.status = "cancelled"
    db.commit()
    db.refresh(flight)
    return flight_view(db, flight)


@router.get("/flights/{flight_id}/bookings", response_model=list[PassengerOut])
def flight_bookings(flight_id: int, db: Session = Depends(get_db),
                    _admin: User = Depends(admin_user)):
    flight = db.get(Flight, flight_id)
    if flight is None:
        raise HTTPException(status_code=404, detail="Flight not found")
    bookings = db.scalars(select(Booking).join(Seat).where(Seat.flight_id == flight_id)
                          .order_by(Seat.seat_number)).all()
    return [PassengerOut(id=b.id, flight_id=flight.id, flight_number=flight.flight_number,
                         origin_code=flight.origin.code, destination_code=flight.destination.code,
                         seat_number=b.seat.seat_number, status=b.status, booked_at=b.booked_at,
                         user_id=b.user_id, full_name=b.user.full_name, email=b.user.email)
            for b in bookings]
