from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.api.flights import flight_view
from app.database import get_db
from app.models import Booking, Flight, Seat, User
from app.schemas import BookingCreate, BookingOut, FlightOut
from app.services.reservations import (ReservationConflict, ReservationNotFound,
                                       book_seat, cancel_booking)

router = APIRouter(prefix="/bookings", tags=["bookings"])


def booking_view(db: Session, booking: Booking) -> BookingOut:
    seat = db.get(Seat, booking.seat_id)
    flight = db.get(Flight, seat.flight_id)
    return BookingOut(id=booking.id, flight_id=flight.id, flight_number=flight.flight_number,
                      origin_code=flight.origin.code, destination_code=flight.destination.code,
                      seat_number=seat.seat_number, status=booking.status, booked_at=booking.booked_at)


@router.post("", response_model=BookingOut, status_code=201)
def create_booking(payload: BookingCreate, db: Session = Depends(get_db),
                   user: User = Depends(current_user)):
    try:
        return booking_view(db, book_seat(db, user, payload.flight_id, payload.seat_number))
    except ReservationNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ReservationConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.get("/me", response_model=list[BookingOut])
def my_bookings(db: Session = Depends(get_db), user: User = Depends(current_user)):
    bookings = db.scalars(select(Booking).where(Booking.user_id == user.id)
                          .order_by(Booking.booked_at.desc())).all()
    return [booking_view(db, booking) for booking in bookings]


@router.post("/{booking_id}/cancel", response_model=BookingOut)
def cancel_my_booking(booking_id: int, db: Session = Depends(get_db),
                      user: User = Depends(current_user)):
    try:
        return booking_view(db, cancel_booking(db, user, booking_id))
    except ReservationNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ReservationConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
