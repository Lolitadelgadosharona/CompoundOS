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
from apps.api.services import growth_screen, portfolio_alerts
from apps.api.services import wealth_goals as svc
from apps.api.services.orchestration_scheduling import validate_timezone
from apps.api.services.overview import overview
from apps.api.services.rebalance import exploration_limit, rebalance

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


class ScreenRequest(BaseModel):
    """Defaults are a starting point the Owner can change, not an investment rule."""

    model_config = ConfigDict(extra="forbid")
    min_revenue_musd: Decimal = Field(default=Decimal(500), ge=10, le=1_000_000)
    min_annual_growth_pct: Decimal = Field(default=Decimal(15), ge=0, le=500)
    min_quarter_growth_pct: Decimal = Field(default=Decimal(10), ge=0, le=500)
    require_profit: bool = True


class PurposeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    purpose: Literal["CORE", "EXPLORATION", "CASH_RESERVE", "RETIREMENT", "OTHER"]


class NotificationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool
    timezone: str = Field(max_length=64)


@router.get("/progress")
def progress(
    tz: str = Query(default="UTC", max_length=64), session: Session = Depends(get_session)
):
    return guarded(portfolio_alerts.overview, session, household(session), tz=tz)


@router.get("/overview")
def overview_view(session: Session = Depends(get_session)):
    """What is held now, for the start page. Read-only."""
    return guarded(overview, session, household(session))


@router.post("/goal", status_code=201)
def goal(body: GoalRequest, session: Session = Depends(get_session)):
    return guarded(svc.set_goal, session, household(session), body.model_dump())


@router.post("/snapshots", status_code=201)
def snapshot(session: Session = Depends(get_session)):
    """Refresh quotes where possible, then record net worth, even if it is incomplete."""
    hid = household(session)
    failures = guarded(svc.refresh_sources, session, hid)
    result = guarded(svc.capture_snapshot, session, hid, failures=failures)
    return {**result, "refresh_failures": failures}


@router.post("/flows", status_code=201)
def flow(body: FlowRequest, session: Session = Depends(get_session)):
    return guarded(svc.record_flow, session, household(session), body.model_dump())


@router.post("/flows/{flow_id}/void")
def void(flow_id: UUID, session: Session = Depends(get_session)):
    return guarded(svc.void_flow, session, household(session), flow_id)


@router.post("/accounts/{account_id}/purpose")
def purpose(account_id: UUID, body: PurposeRequest, session: Session = Depends(get_session)):
    """Which part of the policy mix an account belongs to. Moves no money."""
    return guarded(
        portfolio_alerts.set_purpose, session, household(session), account_id, body.purpose
    )


@router.post("/notifications")
def notifications(body: NotificationRequest, session: Session = Depends(get_session)):
    def save(session):
        validate_timezone(body.timezone)
        return portfolio_alerts.set_notifications(session, body.enabled, body.timezone)

    return guarded(save, session)


@router.post("/notifications/test")
def notification_test(session: Session = Depends(get_session)):
    return guarded(lambda _: portfolio_alerts.send_test(), session)


@router.get("/rebalance")
def rebalance_view(
    band: Decimal = Query(default=Decimal(5), ge=1, le=25),
    session: Session = Depends(get_session),
):
    """Read-only arithmetic on the Owner's targets. Creates no candidate or order."""
    return guarded(rebalance, session, household(session), band)


@router.get("/growth-screen")
def growth_screen_latest(session: Session = Depends(get_session)):
    hid = household(session)
    return {
        "exploration_limit_pct": exploration_limit(session, hid),
        "screen": growth_screen.latest(session, hid),
    }


@router.post("/growth-screen", status_code=201)
def growth_screen_run(body: ScreenRequest, session: Session = Depends(get_session)):
    return guarded(growth_screen.run, session, household(session), body.model_dump())
