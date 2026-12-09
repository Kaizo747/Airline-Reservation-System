from fastapi import APIRouter, Depends, Header, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.database import get_db
from app.models import Booking, Flight, Seat, User
from app.schemas import BookingCreate, BookingOut
from app.services.reservations import (
    IdempotencyConflict,
    ReservationConflict,
    ReservationNotFound,
    cancel_booking,
    format_seat_label,
    process_booking,
)

router = APIRouter(prefix="/bookings", tags=["bookings"])


def booking_view(db: Session, booking: Booking) -> BookingOut:
    seat = db.get(Seat, booking.seat_id)
    flight = db.get(Flight, seat.flight_id)
    return BookingOut(
        id=booking.id,
        booking_reference=booking.booking_reference,
        flight_id=flight.id,
        flight_number=flight.flight_number,
        origin_code=flight.origin.code,
        destination_code=flight.destination.code,
        departure_at=flight.departure_at,
        arrival_at=flight.arrival_at,
        seat_number=seat.seat_number,
        seat_label=format_seat_label(seat.seat_number),
        price_paid=booking.price_paid,
        status=booking.status,
        booked_at=booking.booked_at,
        cancelled_at=booking.cancelled_at,
    )


@router.post("", response_model=BookingOut, status_code=201)
def create_booking(
    payload: BookingCreate,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    try:
        booking, replayed = process_booking(
            db, user, payload.flight_id, payload.seat_number, idempotency_key=idempotency_key
        )
        if replayed:
            response.headers["X-Idempotent-Replay"] = "true"
        return booking_view(db, booking)
    except ReservationNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except (ReservationConflict, IdempotencyConflict) as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.get("/me", response_model=list[BookingOut])
def my_bookings(db: Session = Depends(get_db), user: User = Depends(current_user)):
    bookings = db.scalars(
        select(Booking).where(Booking.user_id == user.id).order_by(Booking.booked_at.desc())
    ).all()
    return [booking_view(db, booking) for booking in bookings]


@router.get("/ref/{booking_reference}", response_model=BookingOut)
def get_booking_by_reference(
    booking_reference: str,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    booking = db.scalar(select(Booking).where(Booking.booking_reference == booking_reference.upper()))
    if booking is None or (booking.user_id != user.id and not user.is_admin):
        raise HTTPException(status_code=404, detail="Booking not found")
    return booking_view(db, booking)


@router.post("/{booking_id}/cancel", response_model=BookingOut)
def cancel_my_booking(
    booking_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    try:
        return booking_view(db, cancel_booking(db, user, booking_id))
    except ReservationNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ReservationConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
