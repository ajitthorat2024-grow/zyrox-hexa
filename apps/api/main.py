"""API entry point: `uvicorn apps.api.main:app`."""

from fastapi import FastAPI
from pydantic import BaseModel

from apps.api.stubs import router as stub_router

app = FastAPI(title="ZYROX API", version="0.1.0")
# Stubs must come after any real route, so that a real route wins.


class Health(BaseModel):
    status: str


@app.get("/healthz")
def healthz() -> Health:
    """Liveness only: it does not check the database or other services."""
    return Health(status="ok")


app.include_router(stub_router)
