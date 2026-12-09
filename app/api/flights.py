from datetime import date, datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session, aliased

from app.api.deps import current_user, optional_user
from app.database import get_db
from app.models import Airport, Booking, Flight, Seat, SeatHold, User
from app.schemas import (
    AirportOut,
    FlightOut,
    SeatAvailability,
    SeatHoldCreate,
    SeatHoldOut,
    SeatMapItem,
)
from app.services.reservations import (
    ReservationConflict,
    ReservationNotFound,
    ensure_utc,
    format_seat_label,
    hold_seat,
    release_hold,
    utcnow,
)

router = APIRouter(tags=["flights"])


def flight_view(db: Session, flight: Flight) -> FlightOut:
    now = utcnow()
    booked = (
        db.scalar(
            select(func.count(Booking.id))
            .join(Seat)
            .where(Seat.flight_id == flight.id, Booking.status == "confirmed")
        )
        or 0
    )
    active_holds = (
        db.scalar(
            select(func.count(SeatHold.id))
            .join(Seat)
            .where(Seat.flight_id == flight.id, SeatHold.expires_at > now)
        )
        or 0
    )
    available = max(0, flight.seat_capacity - booked - active_holds)
    return FlightOut(
        id=flight.id,
        flight_number=flight.flight_number,
        origin_code=flight.origin.code,
        destination_code=flight.destination.code,
        departure_at=flight.departure_at,
        arrival_at=flight.arrival_at,
        price=flight.price,
        seat_capacity=flight.seat_capacity,
        available_seats=available,
        status=flight.status,
    )


@router.get("/airports", response_model=list[AirportOut])
def list_airports(db: Session = Depends(get_db)):
    return db.scalars(select(Airport).order_by(Airport.code)).all()


@router.get("/flights", response_model=list[FlightOut])
def search_flights(
    origin: str | None = Query(default=None, min_length=3, max_length=3),
    destination: str | None = Query(default=None, min_length=3, max_length=3),
    travel_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
):
    origin_airport = aliased(Airport)
    destination_airport = aliased(Airport)
    stmt = (
        select(Flight)
        .join(origin_airport, Flight.origin_id == origin_airport.id)
        .join(destination_airport, Flight.destination_id == destination_airport.id)
        .where(Flight.status == "scheduled")
    )
    if origin:
        stmt = stmt.where(origin_airport.code == origin.upper())
    if destination:
        stmt = stmt.where(destination_airport.code == destination.upper())
    if travel_date is not None:
        start = datetime.combine(travel_date, time.min, tzinfo=timezone.utc)
        end = start + timedelta(days=1)
        stmt = stmt.where(Flight.departure_at >= start, Flight.departure_at < end)
    flights = db.scalars(stmt.order_by(Flight.departure_at)).all()
    return [flight_view(db, flight) for flight in flights]


@router.get("/flights/{flight_id}", response_model=FlightOut)
def flight_detail(flight_id: int, db: Session = Depends(get_db)):
    flight = db.get(Flight, flight_id)
    if flight is None:
        raise HTTPException(status_code=404, detail="Flight not found")
    return flight_view(db, flight)


@router.get("/flights/{flight_id}/seats", response_model=list[SeatAvailability])
def seat_availability(flight_id: int, db: Session = Depends(get_db)):
    flight = db.get(Flight, flight_id)
    if flight is None:
        raise HTTPException(status_code=404, detail="Flight not found")
    now = utcnow()
    rows = db.execute(
        select(Seat.seat_number, Booking.id, SeatHold.expires_at)
        .outerjoin(Booking, (Booking.seat_id == Seat.id) & (Booking.status == "confirmed"))
        .outerjoin(SeatHold, SeatHold.seat_id == Seat.id)
        .where(Seat.flight_id == flight_id)
        .order_by(Seat.seat_number)
    ).all()
    result = []
    for number, booking_id, hold_expires_at in rows:
        is_held = hold_expires_at is not None and ensure_utc(hold_expires_at) > now
        result.append(SeatAvailability(seat_number=number, is_available=(booking_id is None and not is_held)))
    return result


@router.get("/flights/{flight_id}/seat-map", response_model=list[SeatMapItem])
def seat_map(
    flight_id: int,
    db: Session = Depends(get_db),
    user: User | None = Depends(optional_user),
):
    flight = db.get(Flight, flight_id)
    if flight is None:
        raise HTTPException(status_code=404, detail="Flight not found")
    now = utcnow()
    rows = db.execute(
        select(Seat.seat_number, Booking.id, SeatHold.user_id, SeatHold.expires_at)
        .outerjoin(Booking, (Booking.seat_id == Seat.id) & (Booking.status == "confirmed"))
        .outerjoin(SeatHold, SeatHold.seat_id == Seat.id)
        .where(Seat.flight_id == flight_id)
        .order_by(Seat.seat_number)
    ).all()

    items: list[SeatMapItem] = []
    for number, booking_id, hold_user_id, hold_expires_at in rows:
        row_num = (number - 1) // 4 + 1
        col = "ABCD"[(number - 1) % 4]
        label = f"{row_num}{col}"
        if booking_id is not None:
            status = "booked"
            is_available = False
            held_by_me = False
            expires = None
        elif hold_expires_at is not None and ensure_utc(hold_expires_at) > now:
            status = "held"
            is_available = False
            held_by_me = user is not None and hold_user_id == user.id
            expires = ensure_utc(hold_expires_at)
        else:
            status = "available"
            is_available = True
            held_by_me = False
            expires = None

        items.append(
            SeatMapItem(
                seat_number=number,
                seat_label=label,
                row=row_num,
                column=col,
                status=status,
                is_available=is_available,
                held_by_me=held_by_me,
                hold_expires_at=expires,
            )
        )
    return items


@router.post("/flights/{flight_id}/holds", response_model=SeatHoldOut, status_code=201)
def create_seat_hold(
    flight_id: int,
    payload: SeatHoldCreate,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    try:
        hold = hold_seat(db, user, flight_id, payload.seat_number, ttl_seconds=payload.ttl_seconds)
    except ReservationNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ReservationConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return SeatHoldOut(
        flight_id=flight_id,
        seat_number=payload.seat_number,
        seat_label=format_seat_label(payload.seat_number),
        expires_at=ensure_utc(hold.expires_at),
    )


@router.delete("/flights/{flight_id}/holds/{seat_number}", status_code=204)
def delete_seat_hold(
    flight_id: int,
    seat_number: int,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    try:
        release_hold(db, user, flight_id, seat_number)
    except ReservationNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return Response(status_code=204)
