from datetime import timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import admin_user
from app.api.flights import flight_view
from app.database import get_db
from app.models import Airport, Booking, Flight, Seat, SeatHold, User
from app.schemas import (
    AdminAnalyticsOut,
    AirportCreate,
    AirportOut,
    FlightAnalytics,
    FlightCreate,
    FlightOut,
    FlightUpdate,
    PassengerOut,
)
from app.services.reservations import format_seat_label, utcnow

router = APIRouter(prefix="/admin", tags=["admin"])


@router.post("/airports", response_model=AirportOut, status_code=201)
def create_airport(
    payload: AirportCreate,
    db: Session = Depends(get_db),
    _admin: User = Depends(admin_user),
):
    airport = Airport(**payload.model_dump())
    db.add(airport)
    try:
        db.commit()
        db.refresh(airport)
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Airport code already exists")
    return airport


@router.get("/flights", response_model=list[FlightOut])
def list_all_flights(db: Session = Depends(get_db), _admin: User = Depends(admin_user)):
    flights = db.scalars(select(Flight).order_by(Flight.departure_at.asc())).all()
    return [flight_view(db, flight) for flight in flights]


@router.post("/flights", response_model=FlightOut, status_code=201)
def create_flight(
    payload: FlightCreate,
    db: Session = Depends(get_db),
    _admin: User = Depends(admin_user),
):
    origin = db.scalar(select(Airport).where(Airport.code == payload.origin_code))
    destination = db.scalar(select(Airport).where(Airport.code == payload.destination_code))
    if origin is None or destination is None:
        raise HTTPException(status_code=404, detail="Origin or destination airport not found")
    flight = Flight(
        flight_number=payload.flight_number,
        origin_id=origin.id,
        destination_id=destination.id,
        departure_at=payload.departure_at,
        arrival_at=payload.arrival_at,
        price=payload.price,
        seat_capacity=payload.seat_capacity,
        status="scheduled",
    )
    flight.seats = [Seat(seat_number=n) for n in range(1, payload.seat_capacity + 1)]
    db.add(flight)
    db.commit()
    db.refresh(flight)
    return flight_view(db, flight)


@router.patch("/flights/{flight_id}", response_model=FlightOut)
def update_flight(
    flight_id: int,
    payload: FlightUpdate,
    db: Session = Depends(get_db),
    _admin: User = Depends(admin_user),
):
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
        referenced = (
            db.scalar(
                select(func.count(Booking.id))
                .join(Seat)
                .where(Seat.flight_id == flight.id, Seat.seat_number > new_capacity)
            )
            or 0
        )
        if referenced:
            raise HTTPException(status_code=409, detail="Cannot remove seats with booking history")
        db.query(Seat).filter(Seat.flight_id == flight.id, Seat.seat_number > new_capacity).delete(
            synchronize_session=False
        )
    elif new_capacity > flight.seat_capacity:
        flight.seats.extend(Seat(seat_number=n) for n in range(flight.seat_capacity + 1, new_capacity + 1))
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
def cancel_flight(
    flight_id: int,
    db: Session = Depends(get_db),
    _admin: User = Depends(admin_user),
):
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
def flight_bookings(
    flight_id: int,
    db: Session = Depends(get_db),
    _admin: User = Depends(admin_user),
):
    flight = db.get(Flight, flight_id)
    if flight is None:
        raise HTTPException(status_code=404, detail="Flight not found")
    bookings = db.scalars(
        select(Booking).join(Seat).where(Seat.flight_id == flight_id).order_by(Seat.seat_number)
    ).all()
    return [
        PassengerOut(
            id=b.id,
            booking_reference=b.booking_reference,
            flight_id=flight.id,
            flight_number=flight.flight_number,
            origin_code=flight.origin.code,
            destination_code=flight.destination.code,
            departure_at=flight.departure_at,
            arrival_at=flight.arrival_at,
            seat_number=b.seat.seat_number,
            seat_label=format_seat_label(b.seat.seat_number),
            price_paid=b.price_paid,
            status=b.status,
            booked_at=b.booked_at,
            cancelled_at=b.cancelled_at,
            user_id=b.user_id,
            full_name=b.user.full_name,
            email=b.user.email,
        )
        for b in bookings
    ]


@router.get("/analytics", response_model=AdminAnalyticsOut)
def analytics(db: Session = Depends(get_db), _admin: User = Depends(admin_user)):
    now = utcnow()
    flights = db.scalars(select(Flight).order_by(Flight.departure_at.asc())).all()
    flight_items: list[FlightAnalytics] = []
    total_confirmed = 0
    total_cancelled = (
        db.scalar(select(func.count(Booking.id)).where(Booking.status == "cancelled")) or 0
    )
    total_holds = 0
    total_revenue = Decimal("0.00")
    occupancy_sum = 0.0

    for f in flights:
        confirmed = (
            db.scalar(
                select(func.count(Booking.id))
                .join(Seat)
                .where(Seat.flight_id == f.id, Booking.status == "confirmed")
            )
            or 0
        )
        holds = (
            db.scalar(
                select(func.count(SeatHold.id))
                .join(Seat)
                .where(Seat.flight_id == f.id, SeatHold.expires_at > now)
            )
            or 0
        )
        revenue = (
            db.scalar(
                select(func.coalesce(func.sum(Booking.price_paid), 0))
                .join(Seat)
                .where(Seat.flight_id == f.id, Booking.status == "confirmed")
            )
            or Decimal("0.00")
        )
        revenue_dec = Decimal(str(revenue)).quantize(Decimal("0.01"))
        occ = round((confirmed / f.seat_capacity) * 100, 1) if f.seat_capacity else 0.0
        total_confirmed += confirmed
        total_holds += holds
        total_revenue += revenue_dec
        occupancy_sum += occ
        flight_items.append(
            FlightAnalytics(
                flight_id=f.id,
                flight_number=f.flight_number,
                route=f"{f.origin.code} -> {f.destination.code}",
                status=f.status,
                seat_capacity=f.seat_capacity,
                confirmed_bookings=confirmed,
                active_holds=holds,
                occupancy_rate=occ,
                revenue=revenue_dec,
            )
        )

    avg_occ = round(occupancy_sum / len(flights), 1) if flights else 0.0
    scheduled_count = sum(1 for f in flights if f.status == "scheduled")
    return AdminAnalyticsOut(
        total_flights=len(flights),
        scheduled_flights=scheduled_count,
        total_confirmed_bookings=total_confirmed,
        total_cancelled_bookings=total_cancelled,
        active_seat_holds=total_holds,
        total_revenue=total_revenue,
        average_occupancy_rate=avg_occ,
        flights=flight_items,
    )
