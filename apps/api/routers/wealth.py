"""Owner-only wealth goal and net worth tracking routes. No trades or recommendations."""

from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from apps.api.database import get_session
from apps.api.routers.launch_v1 import guarded, household
from apps.api.services import wealth_goals as svc
from apps.api.services.launch_investment import refresh_data

router = APIRouter(prefix="/api/wealth", tags=["wealth-goals"])


class GoalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_amount: Decimal = Field(gt=0, max_digits=20, decimal_places=2)
    currency: str = Field(pattern="^[A-Z]{3}$")
    target_date: date
    monthly_contribution: Decimal = Field(ge=0, max_digits=20, decimal_places=2)
    planning_return_pct: Decimal = Field(ge=0, le=30, decimal_places=2)
    max_drawdown_pct: Decimal = Field(gt=0, le=100, decimal_places=2)


class FlowRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    direction: Literal["DEPOSIT", "WITHDRAWAL"]
    amount: Decimal = Field(gt=0, max_digits=20, decimal_places=2)
    currency: str = Field(pattern="^[A-Z]{3}$")
    occurred_at: AwareDatetime
    note: str = Field(default="", max_length=500)


@router.get("/progress")
def progress(
    tz: str = Query(default="UTC", max_length=64), session: Session = Depends(get_session)
):
    return guarded(svc.progress, session, household(session), tz=tz)


@router.post("/goal", status_code=201)
def goal(body: GoalRequest, session: Session = Depends(get_session)):
    return guarded(svc.set_goal, session, household(session), body.model_dump())


@router.post("/snapshots", status_code=201)
def snapshot(session: Session = Depends(get_session)):
    """Refresh quotes where possible, then record net worth, even if it is incomplete."""
    hid = household(session)
    failures = guarded(refresh_data, session, hid)["failures"]
    result = guarded(svc.capture_snapshot, session, hid, failures=failures)
    return {**result, "refresh_failures": failures}


@router.post("/flows", status_code=201)
def flow(body: FlowRequest, session: Session = Depends(get_session)):
    return guarded(svc.record_flow, session, household(session), body.model_dump())


@router.post("/flows/{flow_id}/void")
def void(flow_id: UUID, session: Session = Depends(get_session)):
    return guarded(svc.void_flow, session, household(session), flow_id)
