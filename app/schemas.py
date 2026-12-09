from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator


class UserCreate(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=8, max_length=128)

    @field_validator("full_name")
    @classmethod
    def nonblank_name(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("Full name cannot be blank")
        return value


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    email: EmailStr
    full_name: str
    is_admin: bool


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


class AirportCreate(BaseModel):
    code: str = Field(min_length=3, max_length=3, pattern=r"^[A-Za-z]{3}$")
    name: str = Field(min_length=1, max_length=120)
    city: str = Field(min_length=1, max_length=100)
    country: str = Field(min_length=1, max_length=100)

    @field_validator("code")
    @classmethod
    def uppercase_code(cls, value):
        return value.upper()


class AirportOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    code: str
    name: str
    city: str
    country: str


class FlightCreate(BaseModel):
    flight_number: str = Field(min_length=2, max_length=12)
    origin_code: str = Field(min_length=3, max_length=3)
    destination_code: str = Field(min_length=3, max_length=3)
    departure_at: datetime
    arrival_at: datetime
    price: Decimal = Field(ge=0, max_digits=10, decimal_places=2)
    seat_capacity: int = Field(gt=0, le=500)

    @field_validator("origin_code", "destination_code")
    @classmethod
    def uppercase_codes(cls, value):
        return value.upper()

    @model_validator(mode="after")
    def valid_route_and_schedule(self):
        if self.origin_code == self.destination_code:
            raise ValueError("Origin and destination must differ")
        if self.departure_at.tzinfo is None or self.arrival_at.tzinfo is None:
            raise ValueError("Flight times must include a timezone")
        if self.arrival_at <= self.departure_at:
            raise ValueError("Arrival must be after departure")
        return self


class FlightUpdate(BaseModel):
    flight_number: str | None = Field(default=None, min_length=2, max_length=12)
    origin_code: str | None = Field(default=None, min_length=3, max_length=3)
    destination_code: str | None = Field(default=None, min_length=3, max_length=3)
    departure_at: datetime | None = None
    arrival_at: datetime | None = None
    price: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)
    seat_capacity: int | None = Field(default=None, gt=0, le=500)

    @model_validator(mode="after")
    def reject_null_updates(self):
        if any(getattr(self, name) is None for name in self.model_fields_set):
            raise ValueError("Flight update fields cannot be null")
        return self


class FlightOut(BaseModel):
    id: int
    flight_number: str
    origin_code: str
    destination_code: str
    departure_at: datetime
    arrival_at: datetime
    price: Decimal
    seat_capacity: int
    available_seats: int
    status: str


class SeatAvailability(BaseModel):
    seat_number: int
    is_available: bool


class SeatMapItem(BaseModel):
    seat_number: int
    seat_label: str
    row: int
    column: str
    status: Literal["available", "held", "booked"]
    is_available: bool
    held_by_me: bool = False
    hold_expires_at: datetime | None = None


class SeatHoldCreate(BaseModel):
    seat_number: int = Field(gt=0)
    ttl_seconds: int = Field(default=300, ge=30, le=900)


class SeatHoldOut(BaseModel):
    flight_id: int
    seat_number: int
    seat_label: str
    expires_at: datetime


class BookingCreate(BaseModel):
    flight_id: int = Field(gt=0)
    seat_number: int = Field(gt=0)


class BookingOut(BaseModel):
    id: int
    booking_reference: str
    flight_id: int
    flight_number: str
    origin_code: str
    destination_code: str
    departure_at: datetime
    arrival_at: datetime
    seat_number: int
    seat_label: str
    price_paid: Decimal
    status: str
    booked_at: datetime
    cancelled_at: datetime | None = None


class PassengerOut(BookingOut):
    user_id: int
    full_name: str
    email: EmailStr


class FlightAnalytics(BaseModel):
    flight_id: int
    flight_number: str
    route: str
    status: str
    seat_capacity: int
    confirmed_bookings: int
    active_holds: int
    occupancy_rate: float
    revenue: Decimal


class AdminAnalyticsOut(BaseModel):
    total_flights: int
    scheduled_flights: int
    total_confirmed_bookings: int
    total_cancelled_bookings: int
    active_seat_holds: int
    total_revenue: Decimal
    average_occupancy_rate: float
    flights: list[FlightAnalytics]
