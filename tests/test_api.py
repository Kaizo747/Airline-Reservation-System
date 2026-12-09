from datetime import datetime, timedelta, timezone


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_register_login_and_reject_duplicate_email(client):
    payload = {"email": "new@example.com", "full_name": "New Customer", "password": "GoodPass123"}
    assert client.post("/auth/register", json=payload).status_code == 201
    assert client.post("/auth/register", json=payload).status_code == 409
    assert client.post("/auth/login", json={"email": payload["email"], "password": payload["password"]}).status_code == 200
    assert client.post("/auth/login", json={"email": payload["email"], "password": "wrong"}).status_code == 401


def test_search_returns_price_schedule_and_availability(client):
    day = (datetime.now(timezone.utc) + timedelta(days=4)).date().isoformat()
    response = client.get("/flights", params={"origin": "JFK", "destination": "LAX", "travel_date": day})
    assert response.status_code == 200
    flight = response.json()[0]
    assert flight["flight_number"] == "AB123"
    assert flight["available_seats"] == 3
    assert flight["price"] == "199.99"


def test_book_list_cancel_and_rebook(client, customer_token):
    headers = auth(customer_token)
    body = {"flight_id": 1, "seat_number": 1}
    booked = client.post("/bookings", json=body, headers=headers)
    assert booked.status_code == 201
    booking_id = booked.json()["id"]
    assert client.get("/bookings/me", headers=headers).json()[0]["seat_number"] == 1
    assert client.get("/flights/1").json()["available_seats"] == 2
    seats = client.get("/flights/1/seats").json()
    assert seats[0] == {"seat_number": 1, "is_available": False}
    assert client.post(f"/bookings/{booking_id}/cancel", headers=headers).json()["status"] == "cancelled"
    assert client.get("/flights/1").json()["available_seats"] == 3
    assert client.post("/bookings", json=body, headers=headers).status_code == 201


def test_customer_cannot_cancel_another_users_booking(client, customer_token):
    booking = client.post("/bookings", json={"flight_id": 1, "seat_number": 1},
                          headers=auth(customer_token)).json()
    other = client.post("/auth/register", json={"email": "other@example.com",
        "full_name": "Other Customer", "password": "GoodPass123"}).json()
    token = client.post("/auth/login", json={"email": other["email"],
        "password": "GoodPass123"}).json()["access_token"]
    assert client.post(f"/bookings/{booking['id']}/cancel", headers=auth(token)).status_code == 404
    assert client.post(f"/bookings/{booking['id']}/cancel",
                       headers=auth(customer_token)).status_code == 200
    assert client.post(f"/bookings/{booking['id']}/cancel",
                       headers=auth(customer_token)).status_code == 409


def test_duplicate_seat_booking_is_rejected(client, customer_token):
    headers = auth(customer_token)
    body = {"flight_id": 1, "seat_number": 2}
    assert client.post("/bookings", json=body, headers=headers).status_code == 201
    duplicate = client.post("/bookings", json=body, headers=headers)
    assert duplicate.status_code == 409
    assert "already booked" in duplicate.json()["detail"]


def test_two_customers_cannot_book_the_same_seat(client, customer_token):
    client.post("/auth/register", json={"email": "second@example.com",
        "full_name": "Second Customer", "password": "GoodPass123"})
    token = client.post("/auth/login", json={"email": "second@example.com",
        "password": "GoodPass123"}).json()["access_token"]
    request = {"flight_id": 1, "seat_number": 2}
    first = client.post("/bookings", json=request, headers=auth(customer_token))
    second = client.post("/bookings", json=request, headers=auth(token))
    assert first.status_code == 201
    assert second.status_code == 409


def test_invalid_seat_flight_and_unauthenticated_cases(client, customer_token):
    headers = auth(customer_token)
    assert client.post("/bookings", json={"flight_id": 1, "seat_number": 99}, headers=headers).status_code == 404
    assert client.post("/bookings", json={"flight_id": 999, "seat_number": 1}, headers=headers).status_code == 404
    assert client.post("/bookings", json={"flight_id": 1, "seat_number": 1}).status_code == 401


def test_admin_flight_management_and_passenger_list(client, customer_token, admin_token):
    body = {"flight_id": 1, "seat_number": 3}
    assert client.post("/bookings", json=body, headers=auth(customer_token)).status_code == 201
    assert client.get("/admin/flights/1/bookings", headers=auth(customer_token)).status_code == 403
    passengers = client.get("/admin/flights/1/bookings", headers=auth(admin_token))
    assert passengers.status_code == 200
    assert passengers.json()[0]["email"] == "customer@example.com"
    update = client.patch("/admin/flights/1", json={"seat_capacity": 4, "price": 250}, headers=auth(admin_token))
    assert update.status_code == 200
    assert update.json()["available_seats"] == 3
    cancelled = client.post("/admin/flights/1/cancel", headers=auth(admin_token))
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert client.post("/bookings", json={"flight_id": 1, "seat_number": 1},
                       headers=auth(customer_token)).status_code == 409
