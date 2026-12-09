from fastapi import FastAPI

from app.api import admin, auth, bookings, flights

app = FastAPI(title="Airline Reservation API", version="1.0.0",
              description="A small transactional airline booking portfolio project.")
app.include_router(auth.router)
app.include_router(flights.router)
app.include_router(bookings.router)
app.include_router(admin.router)


@app.get("/health", tags=["system"])
def health():
    return {"status": "ok"}
