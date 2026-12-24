"""Indicateurs du tableau de bord."""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (Alert, Client, MaintenanceImport, Memo, MemoStatus, RenewalRequest, RenewalStatus,
                      ReconStatus, ValueType)
from . import reconciliation


def expired_shortfall(memo: Memo) -> float:
    """Manque à gagner annuel estimé si un mémo échu reste appliqué (conditions générales − conditions accordées)."""
    total = 0.0
    for c in memo.conditions:
        diff = c.product.general_value - c.approved_value
        total += diff / 100 * c.annual_base if c.product.value_type == ValueType.TAUX else diff * c.annual_base
    return total


def dashboard(db: Session, today: date | None = None) -> dict:
    today = today or date.today()
    memos = db.scalars(select(Memo)).all()
    active = [m for m in memos if m.status == MemoStatus.EN_VIGUEUR]
    upcoming = sorted([m for m in active if 0 <= m.days_left(today) <= 90], key=lambda m: m.expiry_date)
    expired = [m for m in memos if m.status == MemoStatus.ECHU]
    open_renewals = db.scalar(select(func.count(RenewalRequest.id)).where(
        RenewalRequest.status.notin_([RenewalStatus.CLOTURE, RenewalStatus.REJETE]))) or 0
    last_import = db.scalar(select(MaintenanceImport).order_by(MaintenanceImport.imported_at.desc()))
    recon = reconciliation.summary(last_import) if last_import else {}
    exceptions = sum(v["lines"] for k, v in recon.items()
                     if k in (ReconStatus.NON_CONFORME.value, ReconStatus.MEMO_EXPIRE.value, ReconStatus.SANS_SUPPORT.value))
    renewed_on_time = sum(1 for m in memos if m.status == MemoStatus.RENOUVELE)
    due = renewed_on_time + len(expired)
    by_segment = {}
    for seg, n in db.execute(select(Client.segment, func.count(Memo.id)).join(Memo).where(
            Memo.status == MemoStatus.EN_VIGUEUR).group_by(Client.segment)):
        by_segment[seg.value] = n
    buckets = {"0-15 j": 0, "16-30 j": 0, "31-60 j": 0, "61-90 j": 0}
    for m in upcoming:
        d = m.days_left(today)
        key = "0-15 j" if d <= 15 else "16-30 j" if d <= 30 else "31-60 j" if d <= 60 else "61-90 j"
        buckets[key] += 1
    return {
        "today": today,
        "active": len(active),
        "upcoming": upcoming,
        "upcoming_count": len(upcoming),
        "expired": expired,
        "expired_rows": [(m, expired_shortfall(m)) for m in expired],
        "expired_shortfall": sum(expired_shortfall(m) for m in expired),
        "open_renewals": open_renewals,
        "open_alerts": db.scalar(select(func.count(Alert.id)).where(Alert.acknowledged.is_(False))) or 0,
        "last_import": last_import,
        "recon": recon,
        "exceptions": exceptions,
        "recon_shortfall": sum(v["shortfall"] for v in recon.values()),
        "renewal_rate": (renewed_on_time / due) if due else None,
        "by_segment": by_segment,
        "buckets": buckets,
        "week_ahead": [m for m in upcoming if m.expiry_date <= today + timedelta(days=7)],
    }
