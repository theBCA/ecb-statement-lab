"""HTTP API over the serving snapshot (FastAPI). Read-only; every route maps to one Store method.

Run: ecblab serve api  ->  http://127.0.0.1:8000/docs (OpenAPI UI generated from the types below).
"""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from ecblab.serve.store import QueryError, Store

DEFAULT_DB = Path(os.environ.get("ECBLAB_DB", "data/serve/ecblab.duckdb"))


class SqlRequest(BaseModel):
    query: str


def create_app(db: Path | str = DEFAULT_DB) -> FastAPI:
    store = Store(db)
    app = FastAPI(title="ecb-statement-lab", version="1.0",
                  description="ECB statement changes, LLM stance labels and euro rates reactions.")

    @app.exception_handler(QueryError)
    def _bad_input(_, exc: QueryError):  # caller error -> 400 with the reason, not a 500
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    @app.get("/health")
    def health():
        return {"status": "ok", **store.meta()}

    @app.get("/meetings")
    def meetings(president: str | None = None, year_from: int | None = Query(None, ge=1999),
                 year_to: int | None = Query(None, le=2100), limit: int = Query(50, ge=1, le=200)):
        return store.meetings(president, year_from, year_to, limit)

    @app.get("/meetings/{day}")
    def meeting(day: str):
        try:
            return store.meeting(day)
        except QueryError as e:
            raise HTTPException(404 if "no ECB statement" in str(e) else 400, str(e)) from None

    @app.get("/meetings/{day}/changes")
    def changes(day: str, stance: str | None = None, topic: str | None = None,
                limit: int = Query(100, ge=1, le=200)):
        return store.changes(day, stance, topic, limit)

    @app.get("/rank")
    def rank(by: str = "stance_shift", n: int = Query(10, ge=1, le=50), ascending: bool = False):
        return store.rank(by, n, ascending)

    @app.get("/event-study")
    def event_study():
        return store.event_study()

    @app.get("/schema")
    def schema():
        return store.schema()

    @app.post("/sql")
    def sql(req: SqlRequest):
        return store.sql(req.query)

    return app
