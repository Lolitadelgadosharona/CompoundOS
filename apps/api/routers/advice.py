"""Search, instrument details and Claude reviews. Owner-only; places no orders."""

from decimal import Decimal, InvalidOperation
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from apps.api.database import get_session
from apps.api.routers.launch_v1 import guarded, household
from apps.api.services import advice, instrument_search
from apps.api.services.instrument_resolver import normalize_symbol

router = APIRouter(prefix="/api/advice", tags=["advice"])
Kind = Literal["RECOMMENDATIONS", "INSTRUMENT", "REBALANCE"]


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Kind
    subject: str = Field(default="", max_length=30)


def subject_of(kind, subject):
    try:
        cleaned = guarded(advice.clean_subject, kind, subject)
        if kind == "REBALANCE" and not 1 <= Decimal(cleaned) <= 25:
            raise HTTPException(422, "The allowed distance must be from 1 to 25 points")
        return cleaned
    except InvalidOperation:
        raise HTTPException(422, "The allowed distance must be from 1 to 25 points") from None


@router.get("/search")
def search(q: str = Query(min_length=1, max_length=60)):
    return {"matches": guarded(instrument_search.suggest, q)}


@router.get("/instrument")
def instrument(symbol: str = Query(max_length=30), session: Session = Depends(get_session)):
    return guarded(
        advice.instrument, session, household(session), guarded(normalize_symbol, symbol)
    )


@router.get("/review")
def review(
    kind: Kind,
    subject: str = Query(default="", max_length=30),
    session: Session = Depends(get_session),
):
    return guarded(advice.view, session, household(session), kind, subject_of(kind, subject))


@router.post("/review", status_code=202)
def start(body: ReviewRequest, session: Session = Depends(get_session)):
    """The Owner asks for one review. It costs money, so nothing starts it automatically."""
    return guarded(
        advice.start, session, household(session), body.kind, subject_of(body.kind, body.subject)
    )
