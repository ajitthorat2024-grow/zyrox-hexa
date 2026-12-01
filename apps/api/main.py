"""API entry point: `uvicorn apps.api.main:app`."""

from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI(title="ZYROX API", version="0.1.0")


class Health(BaseModel):
    status: str


@app.get("/healthz")
def healthz() -> Health:
    """Liveness only: it does not check the database or other services."""
    return Health(status="ok")
