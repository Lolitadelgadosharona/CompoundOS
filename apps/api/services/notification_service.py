"""Sprint 007 Slice C — Notification service V3 (integrity hardened, source wired).

Changes:
- Explicit opt-in: enabled=False by default, Owner must PATCH preferences
- Adapter=None → delivery_status=unavailable (not delivered)
- AppleScript: static script + argv (no string interpolation)
- Dedup: advisory lock + household-scoped fingerprint
- Structured templates: title/body generated from approved templates only
- Health service wired: dispatches notification on degradation
"""

from __future__ import annotations

import hashlib
import os
import smtplib
import ssl
import sys
from datetime import datetime, time, timezone
from email.message import EmailMessage
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import desc
from sqlalchemy import text as sa_text
from sqlalchemy.orm import Session

from apps.api.models import NotificationEvent, NotificationPreferences

ALLOWED_SOURCES = {"guardian", "committee", "automation", "backup", "health", "portfolio"}
ALLOWED_SEVERITIES = {"info", "warning", "critical"}
CRITICAL = "critical"
DEDUP_WINDOW_HOURS = 24

# ── Structured notification templates ──
# Only approved event types with privacy-safe templates.
# title/body are generated from template + context; never free-form from callers.

NOTIFICATION_TEMPLATES: dict[str, dict[str, dict[str, str]]] = {
    "health": {
        "degraded": {
            "title": "CompoundOS Health Degraded",
            "body": "Health check returned {overall}. Check the dashboard for details.",
        },
        "unavailable": {
            "title": "CompoundOS Unavailable",
            "body": "Health check returned {overall}. Critical component failure.",
        },
    },
    "guardian": {
        "threshold_breach": {
            "title": "Guardian Threshold Breach",
            "body": "A Guardian threshold has been exceeded. Review the Guardian dashboard.",
        },
    },
    "backup": {
        "backup_complete": {
            "title": "Backup Complete",
            "body": "Database backup completed successfully.",
        },
        "backup_failed": {
            "title": "Backup Failed",
            "body": "Database backup failed. Review backup logs.",
        },
    },
    "committee": {
        "session_complete": {
            "title": "Committee Session Complete",
            "body": "AI Committee session finished. Review the Committee workspace.",
        },
    },
    "automation": {
        "run_failed": {
            "title": "Automation Run Failed",
            "body": "An automation run has failed. Review automation logs.",
        },
    },
    "portfolio": {
        "concentration": {
            "title": "Portfolio alert",
            "body": "A holding is above your limit. Open Goals in CompoundOS.",
        },
        "drift": {
            "title": "Portfolio alert",
            "body": "Your mix is outside its target range. Open Goals in CompoundOS.",
        },
        "fall": {
            "title": "A holding fell sharply",
            "body": "Something you hold fell 15% or more within a week. Open Goals in CompoundOS.",
        },
        "drawdown": {
            "title": "Portfolio alert",
            "body": "The fall is larger than you said you can accept. Open Goals in CompoundOS.",
        },
        "goal": {
            "title": "Goal alert",
            "body": "You are behind your goal. Open Goals in CompoundOS.",
        },
        "data": {
            "title": "Portfolio data problem",
            "body": "Portfolio data is not up to date. Open Goals in CompoundOS.",
        },
        "opportunity": {
            "title": "New idea to consider",
            "body": "Claude recommends a company from today's scan. Open Ideas in CompoundOS.",
        },
    },
}


# Sent to the Owner in Chinese. The history keeps the English text, which the web app
# shows in either language, so frontend/lib/i18n/zh.json has the same translations.
CHINESE = {
    "CompoundOS Health Degraded": "CompoundOS 部分功能异常",
    "Health check returned {overall}. Check the dashboard for details.": (
        "系统检查结果：{}。请打开“系统状态”页查看。"
    ),
    "CompoundOS Unavailable": "CompoundOS 无法使用",
    "Health check returned {overall}. Critical component failure.": (
        "系统检查结果：{}。关键部分出现故障。"
    ),
    "Guardian Threshold Breach": "风险检查提醒",
    "A Guardian threshold has been exceeded. Review the Guardian dashboard.": (
        "有一项风险检查超过上限，请打开“风险检查”页查看。"
    ),
    "Backup Complete": "备份完成",
    "Database backup completed successfully.": "数据库备份成功。",
    "Backup Failed": "备份失败",
    "Database backup failed. Review backup logs.": (
        "数据库备份失败，请查看备份日志。"
    ),
    "Committee Session Complete": "AI 委员会已完成",
    "AI Committee session finished. Review the Committee workspace.": (
        "AI 委员会讨论已完成，请打开“AI 委员会”页查看。"
    ),
    "Automation Run Failed": "定时任务失败",
    "An automation run has failed. Review automation logs.": (
        "有一项定时任务运行失败，请打开“定时任务”页查看。"
    ),
    "Portfolio alert": "投资组合提醒",
    "A holding is above your limit. Open Goals in CompoundOS.": (
        "有持仓超过你的上限，请打开 CompoundOS 的“目标”页查看。"
    ),
    "Your mix is outside its target range. Open Goals in CompoundOS.": (
        "资产比例偏离目标范围，请打开 CompoundOS 的“目标”页查看。"
    ),
    "The fall is larger than you said you can accept. Open Goals in CompoundOS.": (
        "跌幅超过你能接受的上限，请打开 CompoundOS 的“目标”页查看。"
    ),
    "A holding fell sharply": "有持仓大跌",
    "Something you hold fell 15% or more within a week. Open Goals in CompoundOS.": (
        "你持有的一只股票或基金单日或一周内跌了 15% 以上，请打开 CompoundOS 的“目标”页查看。"
    ),
    "Goal alert": "目标提醒",
    "You are behind your goal. Open Goals in CompoundOS.": (
        "进度落后于目标，请打开 CompoundOS 的“目标”页查看。"
    ),
    "Portfolio data problem": "数据问题",
    "Portfolio data is not up to date. Open Goals in CompoundOS.": (
        "投资组合数据不是最新的，请打开 CompoundOS 的“目标”页查看。"
    ),
    "New idea to consider": "发现新机会",
    "Claude recommends a company from today's scan. Open Ideas in CompoundOS.": (
        "今天的扫描中有 Claude 推荐的公司，请打开 CompoundOS 的“建议”页查看。"
    ),
    "Test: portfolio alerts will look like this.": (
        "测试：投资组合提醒会以这种形式显示。"
    ),
}
HEALTH_WORDS = {"degraded": "部分异常", "unavailable": "不可用"}


def to_chinese(message: str) -> str:
    """Text without a translation is sent as it is, so that no alert is lost."""
    if message in CHINESE:
        return CHINESE[message]
    for word, chinese in HEALTH_WORDS.items():
        template = message.replace(f"returned {word}.", "returned {overall}.")
        if template in CHINESE:
            return CHINESE[template].replace("{}", chinese)
    return message


def dispatch_notification(
    session: Session,
    source: str,
    event_type: str,
    severity: str,
    *,
    household_id: UUID | None = None,
    entity_id: str | None = None,
    context: dict | None = None,
    now: datetime | None = None,
    adapter=None,
) -> NotificationEvent | None:
    """Dispatch a notification from a structured, approved template.

    Callers must use allowlisted (source, event_type) pairs with pre-approved templates.
    Free-form title/body is NOT accepted — privacy contract enforced at dispatch.
    """
    if source not in ALLOWED_SOURCES:
        raise ValueError(f"Invalid source: {source}")
    tmpl = NOTIFICATION_TEMPLATES.get(source, {}).get(event_type)
    if tmpl is None:
        raise ValueError(
            f"No approved template for source={source} event_type={event_type}"
        )
    ctx = context or {}
    title = tmpl["title"].format(**ctx)
    body = tmpl["body"].format(**ctx)
    return notify(
        session, source, event_type, severity, title, body,
        household_id=household_id, entity_id=entity_id, now=now, adapter=adapter,
    )


def compute_fingerprint(
    source: str, event_type: str, severity: str,
    household_id: UUID | None = None,
    entity_id: str | None = None,
) -> str:
    """Household-scoped fingerprint v2.

    Includes household_id to prevent cross-household dedup collision.
    Semantic version v2: adds household_id to the fingerprint input.
    """
    hid = str(household_id) if household_id else ""
    raw = f"v2:{hid}:{source}:{event_type}:{severity}:{entity_id or ''}"
    return hashlib.sha256(raw.encode()).hexdigest()


def is_within_dedup_window(session: Session, fingerprint: str, now: datetime) -> bool:
    from datetime import timedelta
    cutoff = now - timedelta(hours=DEDUP_WINDOW_HOURS)
    row = session.query(NotificationEvent).filter(
        NotificationEvent.fingerprint == fingerprint,
        NotificationEvent.delivered_at >= cutoff,
        NotificationEvent.delivery_status == "delivered",
    ).first()
    return row is not None


def get_preferences(session: Session) -> NotificationPreferences:
    prefs = session.query(NotificationPreferences).first()
    if not prefs:
        prefs = NotificationPreferences(
            id=uuid4(),
            quiet_hours_start=time(22, 0),
            quiet_hours_end=time(8, 0),
            timezone="UTC",
            enabled=False,
            enabled_sources=[],
            enabled_severities=["critical"],
        )
        session.add(prefs)
        session.commit()
    return prefs


def is_quiet_hours(prefs: NotificationPreferences, now: datetime) -> bool:
    try:
        tz = ZoneInfo(prefs.timezone)
    except (ZoneInfoNotFoundError, KeyError):
        tz = timezone.utc
    local = now.astimezone(tz).time()
    start = prefs.quiet_hours_start
    end = prefs.quiet_hours_end
    if start < end:
        return start <= local < end
    else:
        return local >= start or local < end


def notify(
    session: Session,
    source: str,
    event_type: str,
    severity: str,
    title: str,
    body: str,
    *,
    household_id: UUID | None = None,
    entity_id: str | None = None,
    now: datetime | None = None,
    adapter=None,
) -> NotificationEvent:
    if now is None:
        now = datetime.now(timezone.utc)
    if source not in ALLOWED_SOURCES:
        raise ValueError(f"Invalid source: {source}")
    if severity not in ALLOWED_SEVERITIES:
        raise ValueError(f"Invalid severity: {severity}")

    prefs = get_preferences(session)

    # Explicit opt-in check
    if not prefs.enabled:
        ne = NotificationEvent(
            id=uuid4(), source=source, event_type=event_type,
            severity=severity, fingerprint="", title=title, body=body,
            delivery_status="suppressed", suppressed_reason="disabled",
            occurred_at=now,
        )
        session.add(ne)
        session.commit()
        return ne

    # Source/severity allowlist
    enabled_sources: list[str] = prefs.enabled_sources or []
    enabled_severities: list[str] = prefs.enabled_severities or []
    if enabled_sources and source not in enabled_sources:
        ne = NotificationEvent(
            id=uuid4(), source=source, event_type=event_type,
            severity=severity, fingerprint="", title=title, body=body,
            delivery_status="suppressed", suppressed_reason="source_disabled",
            occurred_at=now,
        )
        session.add(ne)
        session.commit()
        return ne
    if enabled_severities and severity not in enabled_severities:
        ne = NotificationEvent(
            id=uuid4(), source=source, event_type=event_type,
            severity=severity, fingerprint="", title=title, body=body,
            delivery_status="suppressed", suppressed_reason="severity_disabled",
            occurred_at=now,
        )
        session.add(ne)
        session.commit()
        return ne

    fp = compute_fingerprint(source, event_type, severity, household_id, entity_id)

    # Dedup with advisory lock
    try:
        session.execute(sa_text("SELECT pg_advisory_xact_lock(42)"))
    except Exception:
        pass

    if is_within_dedup_window(session, fp, now):
        existing = session.query(NotificationEvent).filter(
            NotificationEvent.fingerprint == fp,
            NotificationEvent.delivery_status == "delivered",
        ).order_by(desc(NotificationEvent.delivered_at)).first()
        if existing and _severity_rank(severity) <= _severity_rank(existing.severity):
            ne = NotificationEvent(
                id=uuid4(), source=source, event_type=event_type,
                severity=severity, fingerprint=fp, title=title, body=body,
                delivery_status="suppressed", suppressed_reason="dedup",
                occurred_at=now,
            )
            session.add(ne)
            session.commit()
            return ne

    # Quiet hours
    in_quiet = is_quiet_hours(prefs, now)
    if in_quiet and severity != CRITICAL:
        ne = NotificationEvent(
            id=uuid4(), source=source, event_type=event_type,
            severity=severity, fingerprint=fp, title=title, body=body,
            delivery_status="suppressed", suppressed_reason="quiet_hours",
            occurred_at=now,
        )
        session.add(ne)
        session.commit()
        return ne

    # Deliver
    delivery_status = "pending"
    delivered_at = None
    if adapter:
        try:
            adapter.send(title, body)
            delivery_status = "delivered"
            delivered_at = now
        except Exception:
            delivery_status = "failed"
    else:
        delivery_status = "unavailable"
        delivered_at = None

    ne = NotificationEvent(
        id=uuid4(), source=source, event_type=event_type,
        severity=severity, fingerprint=fp, title=title, body=body,
        delivery_status=delivery_status, delivered_at=delivered_at,
        occurred_at=now,
    )
    session.add(ne)
    session.commit()
    return ne


def list_events(session: Session, limit: int = 50, offset: int = 0) -> list[NotificationEvent]:
    return (
        session.query(NotificationEvent)
        .order_by(desc(NotificationEvent.occurred_at))
        .offset(offset).limit(limit).all()
    )


def acknowledge(session: Session, event_id: UUID) -> None:
    ne = session.query(NotificationEvent).filter_by(id=event_id).first()
    if ne:
        ne.acknowledged_at = datetime.now(timezone.utc)
        session.commit()


def update_preferences(
    session: Session,
    quiet_hours_start: time | None = None,
    quiet_hours_end: time | None = None,
    tz: str | None = None,
    enabled: bool | None = None,
    enabled_sources: list[str] | None = None,
    enabled_severities: list[str] | None = None,
) -> NotificationPreferences:
    prefs = get_preferences(session)
    if quiet_hours_start is not None:
        prefs.quiet_hours_start = quiet_hours_start
    if quiet_hours_end is not None:
        prefs.quiet_hours_end = quiet_hours_end
    if tz is not None:
        prefs.timezone = tz
    if enabled is not None:
        prefs.enabled = enabled
    if enabled_sources is not None:
        prefs.enabled_sources = enabled_sources
    if enabled_severities is not None:
        prefs.enabled_severities = enabled_severities
    prefs.updated_at = datetime.now(timezone.utc)
    session.commit()
    return prefs


def _severity_rank(s: str) -> int:
    return {"info": 0, "warning": 1, "critical": 2}.get(s, 0)


# ═══════════════════════════════════════════════════════════════════════════
# macOS adapter — static script, argv-based (no string interpolation)
# ═══════════════════════════════════════════════════════════════════════════

_STATIC_SCRIPT = """
on run argv
    set theTitle to item 1 of argv
    set theBody to item 2 of argv
    display notification theBody with title theTitle
end run
"""


def send_macos_notification(title: str, body: str) -> None:
    import subprocess
    safe_title = title[:100]
    safe_body = body[:200]
    subprocess.run(
        ["osascript", "-e", _STATIC_SCRIPT, safe_title, safe_body],
        capture_output=True, timeout=10, check=True,
    )


# ═══════════════════════════════════════════════════════════════════════════
# Delivery channel — email when configured (servers), otherwise macOS
# ═══════════════════════════════════════════════════════════════════════════


def delivery_channel() -> str | None:
    if os.getenv("COMPOUNDOS_SMTP_HOST") and os.getenv("COMPOUNDOS_ALERT_EMAIL"):
        return "email"
    return "mac" if sys.platform == "darwin" else None


def send_email(title: str, body: str) -> None:
    """Send an approved template to the Owner. Always encrypted, always certificate-checked."""
    recipient = os.environ["COMPOUNDOS_ALERT_EMAIL"]
    host = os.environ["COMPOUNDOS_SMTP_HOST"]
    port = int(os.getenv("COMPOUNDOS_SMTP_PORT") or 587)
    user = os.getenv("COMPOUNDOS_SMTP_USER", "")
    message = EmailMessage()
    message["Subject"] = title[:100]
    message["From"] = user if "@" in user else recipient
    message["To"] = recipient
    message.set_content(body[:200])
    context = ssl.create_default_context()
    if port == 465:
        server = smtplib.SMTP_SSL(host, port, timeout=20, context=context)
    else:
        server = smtplib.SMTP(host, port, timeout=20)
    with server:
        if port != 465:
            server.starttls(context=context)
        if user:
            server.login(user, os.getenv("COMPOUNDOS_SMTP_PASSWORD", ""))
        server.send_message(message)


class ChannelAdapter:
    def send(self, title: str, body: str) -> None:
        send = send_email if delivery_channel() == "email" else send_macos_notification
        send(to_chinese(title), to_chinese(body))


def channel_adapter() -> ChannelAdapter | None:
    return ChannelAdapter() if delivery_channel() else None
