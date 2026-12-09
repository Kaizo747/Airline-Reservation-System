import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Booking, Flight, IdempotencyRecord, Seat, SeatHold, User

PNR_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


class ReservationConflict(Exception):
    pass


class ReservationNotFound(Exception):
    pass


class IdempotencyConflict(Exception):
    pass


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def format_seat_label(seat_number: int) -> str:
    """Convert 1-based seat number to cabin row+column (4-abreast A-D layout)."""
    row = (seat_number - 1) // 4 + 1
    col = "ABCD"[(seat_number - 1) % 4]
    return f"{row}{col}"


def generate_unique_pnr(db: Session) -> str:
    """Generate a collision-free 6-character Passenger Name Record (PNR)."""
    for _ in range(10):
        candidate = "".join(secrets.choice(PNR_ALPHABET) for _ in range(6))
        if db.scalar(select(Booking.id).where(Booking.booking_reference == candidate)) is None:
            return candidate
    raise RuntimeError("Unable to allocate unique booking reference")


def _request_hash(flight_id: int, seat_number: int) -> str:
    return hashlib.sha256(f"{flight_id}:{seat_number}".encode("utf-8")).hexdigest()


def hold_seat(
    db: Session,
    user: User,
    flight_id: int,
    seat_number: int,
    ttl_seconds: int = 300,
) -> SeatHold:
    """Acquire or renew a short-lived checkout lock on a seat."""
    now = utcnow()
    seat = db.scalar(
        select(Seat).where(Seat.flight_id == flight_id, Seat.seat_number == seat_number).with_for_update()
    )
    if seat is None:
        raise ReservationNotFound("Seat not found")
    flight = db.get(Flight, flight_id)
    if flight is None or flight.status != "scheduled":
        raise ReservationConflict("Flight is not available for booking")
    if db.scalar(select(Booking.id).where(Booking.seat_id == seat.id, Booking.status == "confirmed")) is not None:
        raise ReservationConflict("Seat is already booked")

    existing_hold = db.scalar(select(SeatHold).where(SeatHold.seat_id == seat.id))
    expires_at = now + timedelta(seconds=ttl_seconds)

    if existing_hold is not None:
        if ensure_utc(existing_hold.expires_at) > now and existing_hold.user_id != user.id:
            raise ReservationConflict("Seat is currently held by another passenger")
        existing_hold.user_id = user.id
        existing_hold.expires_at = expires_at
        existing_hold.created_at = now
        hold = existing_hold
    else:
        hold = SeatHold(user_id=user.id, seat_id=seat.id, expires_at=expires_at, created_at=now)
        db.add(hold)

    try:
        db.commit()
        db.refresh(hold)
        return hold
    except IntegrityError as exc:
        db.rollback()
        raise ReservationConflict("Seat is currently held by another passenger") from exc


def release_hold(db: Session, user: User, flight_id: int, seat_number: int) -> None:
    """Release an active seat hold owned by the current user."""
    seat = db.scalar(select(Seat).where(Seat.flight_id == flight_id, Seat.seat_number == seat_number))
    if seat is None:
        raise ReservationNotFound("Seat not found")
    hold = db.scalar(select(SeatHold).where(SeatHold.seat_id == seat.id, SeatHold.user_id == user.id))
    if hold is None:
        raise ReservationNotFound("Active seat hold not found")
    db.delete(hold)
    db.commit()


def process_booking(
    db: Session,
    user: User,
    flight_id: int,
    seat_number: int,
    idempotency_key: str | None = None,
) -> tuple[Booking, bool]:
    """Transactionally reserve a seat with optional idempotency replay protection.

    Returns (booking, replayed).
    """
    normalized_key = idempotency_key.strip() if idempotency_key else None
    req_hash = _request_hash(flight_id, seat_number) if normalized_key else None

    if normalized_key:
        existing_record = db.scalar(
            select(IdempotencyRecord).where(
                IdempotencyRecord.user_id == user.id,
                IdempotencyRecord.idempotency_key == normalized_key,
            )
        )
        if existing_record is not None:
            if existing_record.request_hash != req_hash:
                raise IdempotencyConflict("Idempotency-Key cannot be reused for a different seat or flight")
            return existing_record.booking, True

    now = utcnow()
    seat = db.scalar(
        select(Seat).where(Seat.flight_id == flight_id, Seat.seat_number == seat_number).with_for_update()
    )
    if seat is None:
        raise ReservationNotFound("Seat not found")
    flight = db.get(Flight, flight_id)
    if flight is None or flight.status != "scheduled":
        raise ReservationConflict("Flight is not available for booking")
    if db.scalar(select(Booking.id).where(Booking.seat_id == seat.id, Booking.status == "confirmed")) is not None:
        raise ReservationConflict("Seat is already booked")

    hold = db.scalar(select(SeatHold).where(SeatHold.seat_id == seat.id))
    if hold is not None:
        if ensure_utc(hold.expires_at) > now and hold.user_id != user.id:
            raise ReservationConflict("Seat is currently held by another passenger")
        db.delete(hold)

    booking = Booking(
        booking_reference=generate_unique_pnr(db),
        user_id=user.id,
        seat_id=seat.id,
        price_paid=flight.price,
        status="confirmed",
    )
    db.add(booking)

    try:
        db.flush()
        if normalized_key and req_hash is not None:
            db.add(
                IdempotencyRecord(
                    user_id=user.id,
                    idempotency_key=normalized_key,
                    request_hash=req_hash,
                    booking_id=booking.id,
                )
            )
        db.commit()
        db.refresh(booking)
        return booking, False
    except IntegrityError as exc:
        db.rollback()
        if normalized_key and req_hash is not None:
            replay = db.scalar(
                select(IdempotencyRecord).where(
                    IdempotencyRecord.user_id == user.id,
                    IdempotencyRecord.idempotency_key == normalized_key,
                )
            )
            if replay is not None:
                if replay.request_hash != req_hash:
                    raise IdempotencyConflict("Idempotency-Key cannot be reused for a different seat or flight") from exc
                return replay.booking, True
        raise ReservationConflict("Seat is already booked") from exc


def book_seat(db: Session, user: User, flight_id: int, seat_number: int) -> Booking:
    booking, _ = process_booking(db, user, flight_id, seat_number)
    return booking


def cancel_booking(db: Session, user: User, booking_id: int) -> Booking:
    booking = db.get(Booking, booking_id)
    if booking is None or booking.user_id != user.id:
        raise ReservationNotFound("Booking not found")
    db.scalar(select(Seat).where(Seat.id == booking.seat_id).with_for_update())
    # A second cancellation can wait on the seat lock after loading the old
    # status. Refresh so the losing request observes the committed cancellation.
    db.refresh(booking)
    if booking.status != "confirmed":
        raise ReservationConflict("Booking is already cancelled")
    booking.status = "cancelled"
    booking.cancelled_at = utcnow()
    try:
        db.commit()
        db.refresh(booking)
        return booking
    except IntegrityError:
        db.rollback()
        raise
