from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Booking, Flight, Seat, User


class ReservationConflict(Exception):
    pass


class ReservationNotFound(Exception):
    pass


def book_seat(db: Session, user: User, flight_id: int, seat_number: int) -> Booking:
    seat = db.scalar(select(Seat).where(Seat.flight_id == flight_id,
                                       Seat.seat_number == seat_number).with_for_update())
    if seat is None:
        raise ReservationNotFound("Seat not found")
    flight = db.get(Flight, flight_id)
    if flight is None or flight.status != "scheduled":
        raise ReservationConflict("Flight is not available for booking")
    if db.scalar(select(Booking.id).where(Booking.seat_id == seat.id,
                                          Booking.status == "confirmed")) is not None:
        raise ReservationConflict("Seat is already booked")
    booking = Booking(user_id=user.id, seat_id=seat.id, status="confirmed")
    db.add(booking)
    try:
        db.commit()
        db.refresh(booking)
        return booking
    except IntegrityError as exc:
        db.rollback()
        raise ReservationConflict("Seat is already booked") from exc


def cancel_booking(db: Session, user: User, booking_id: int) -> Booking:
    booking = db.get(Booking, booking_id)
    if booking is None or booking.user_id != user.id:
        raise ReservationNotFound("Booking not found")
    seat = db.scalar(select(Seat).where(Seat.id == booking.seat_id).with_for_update())
    # A second cancellation can wait on the seat lock after loading the old
    # status. Refresh so the losing request observes the committed cancellation.
    db.refresh(booking)
    if booking.status != "confirmed":
        raise ReservationConflict("Booking is already cancelled")
    booking.status = "cancelled"
    try:
        db.commit()
        db.refresh(booking)
        return booking
    except IntegrityError:
        db.rollback()
        raise
