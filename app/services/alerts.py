"""Moteur d'alertes d'échéance : J-90 / J-60 / J-30, escalade J-15 et expiration.

Le traitement est idempotent : il peut tourner plusieurs fois par jour sans doublon
(contrainte d'unicité mémo + palier).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import Alert, Memo, MemoStatus, Role, User
from . import audit, notifier


@dataclass
class RunReport:
    checked: int = 0
    alerts_created: int = 0
    expired: int = 0


def levels() -> list[tuple[str, int]]:
    """Paliers du moins urgent au plus urgent : (libellé, jours restants maximum)."""
    out = [(f"J-{d}", d) for d in sorted(settings.alert_days, reverse=True)]
    out.append(("ESCALADE", settings.escalation_day))
    return out


def current_level(days_left: int) -> str | None:
    if days_left < 0:
        return "EXPIRE"
    reached = [label for label, limit in levels() if days_left <= limit]
    return reached[-1] if reached else None


def _recipients(db: Session, memo: Memo, level: str) -> list[str]:
    client = memo.client
    to = [client.rm.email] if client.rm and client.rm.email else []
    heads = db.scalars(select(User).where(User.role == Role.HEAD, User.active.is_(True))).all()
    to += [h.email for h in heads if h.segment in (None, client.segment)]
    if level in ("ESCALADE", "EXPIRE"):
        ctrl = db.scalars(select(User).where(User.role == Role.CONTROLE, User.active.is_(True))).all()
        to += [c.email for c in ctrl] + [settings.control_email]
    if level == "EXPIRE":
        ops = db.scalars(select(User).where(User.role.in_([Role.OPS_MAKER, Role.OPS_CHECKER]))).all()
        to += [o.email for o in ops]
    return sorted({t for t in to if t})


def _message(memo: Memo, level: str, days_left: int) -> tuple[str, str]:
    c = memo.client
    lines = "\n".join(
        f"  - {cond.product.label} : {cond.approved_value:g} {cond.product.unit} "
        f"(conditions générales : {cond.product.general_value:g} {cond.product.unit})"
        for cond in memo.conditions
    )
    if level == "EXPIRE":
        subject = f"[ÉCHU] Conditions particulières {c.name} ({c.cust_no}) – retour aux conditions générales"
        action = ("Le mémo est échu sans renouvellement approuvé. Les Opérations doivent remettre les "
                  "maintenances ci-dessous aux conditions générales, sauf mémo de renouvellement approuvé.")
    elif level == "ESCALADE":
        subject = f"[ESCALADE J-{days_left}] {c.name} ({c.cust_no}) – renouvellement non engagé"
        action = "Escalade au Contrôle interne : aucun renouvellement n'est finalisé à moins de 15 jours de l'échéance."
    else:
        subject = f"[{level}] Échéance des conditions particulières {c.name} ({c.cust_no}) le {memo.expiry_date:%d/%m/%Y}"
        action = "Merci d'initier le renouvellement dans la plateforme ou de confirmer le retour aux conditions générales."
    body = (f"Client : {c.name} – CUST {c.cust_no} – segment {c.segment.value}\n"
            f"Support : {memo.doc_type} {memo.reference} approuvé le {memo.approval_date:%d/%m/%Y}\n"
            f"Échéance : {memo.expiry_date:%d/%m/%Y} ({days_left} jours)\n\nConditions :\n{lines}\n\n{action}")
    return subject, body


def run(db: Session, today: date | None = None, actor: str = "système") -> RunReport:
    today = today or date.today()
    report = RunReport()
    memos = db.scalars(select(Memo).where(Memo.status == MemoStatus.EN_VIGUEUR)).all()
    for memo in memos:
        report.checked += 1
        days_left = memo.days_left(today)
        level = current_level(days_left)
        if level is None:
            continue
        exists = db.scalar(select(Alert).where(Alert.memo_id == memo.id, Alert.level == level))
        if level == "EXPIRE":
            memo.status = MemoStatus.ECHU
            report.expired += 1
            audit.record(db, actor, "memo", memo.id, "EXPIRATION", f"Échu le {memo.expiry_date}")
        if exists:
            continue
        to = _recipients(db, memo, level)
        subject, body = _message(memo, level, days_left)
        notifier.send(db, to, subject, body)
        db.add(Alert(memo_id=memo.id, level=level, days_left=days_left, recipients=", ".join(to)))
        report.alerts_created += 1
    db.commit()
    return report


def return_to_general(db: Session) -> list[dict]:
    """Liste des maintenances à remettre aux conditions générales (mémos échus non renouvelés)."""
    rows = []
    for memo in db.scalars(select(Memo).where(Memo.status == MemoStatus.ECHU)).all():
        for cond in memo.conditions:
            accounts = [cond.account_no] if cond.account_no else [a.account_no for a in memo.client.accounts]
            for acc in accounts:
                rows.append({
                    "cust_no": memo.client.cust_no, "client": memo.client.name, "account_no": acc,
                    "product": cond.product.code, "label": cond.product.label,
                    "flexcube": cond.product.flexcube_codes, "current": cond.approved_value,
                    "general": cond.product.general_value, "unit": cond.product.unit,
                    "memo": memo.reference, "expired_on": memo.expiry_date,
                })
    return rows
