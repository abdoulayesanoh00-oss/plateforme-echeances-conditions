"""Workflow de renouvellement : proposition RM → analyse de rentabilité → validation Head →
approbation DG → saisie Flexcube (maker) → vérification (checker, utilisateur différent) → clôture.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import utcnow
from ..models import (Condition, DomiciliationCheck, Memo, MemoStatus, RenewalRequest, RenewalStatus, Role,
                      User)
from . import audit, notifier

S = RenewalStatus
# transition : (statut de départ, statut d'arrivée, rôles habilités)
TRANSITIONS = {
    "analyser": (S.PROPOSE, S.ANALYSE, {Role.FINANCE, Role.HEAD}),
    "valider": (S.ANALYSE, S.VALIDE_HEAD, {Role.HEAD}),
    "approuver": (S.VALIDE_HEAD, S.APPROUVE_DG, {Role.DG}),
    "saisir": (S.APPROUVE_DG, S.MAINTENANCE_SAISIE, {Role.OPS_MAKER}),
    "verifier": (S.MAINTENANCE_SAISIE, S.CLOTURE, {Role.OPS_CHECKER}),
}
REJECTABLE = {S.PROPOSE, S.ANALYSE, S.VALIDE_HEAD}
REJECT_ROLES = {Role.HEAD, Role.DG, Role.FINANCE}


class WorkflowError(Exception):
    pass


def add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    y, m = d.year + y, m + 1
    for day in (d.day, 30, 29, 28):
        try:
            return date(y, m, day)
        except ValueError:
            continue
    raise ValueError(d)


def propose(db: Session, memo: Memo, user: User, conditions: list[dict], months: int, justification: str) -> RenewalRequest:
    if memo.status not in (MemoStatus.EN_VIGUEUR, MemoStatus.ECHU):
        raise WorkflowError("Seul un mémo en vigueur ou échu peut être renouvelé")
    open_req = db.scalar(select(RenewalRequest).where(
        RenewalRequest.memo_id == memo.id, RenewalRequest.status.notin_([S.CLOTURE, S.REJETE])))
    if open_req:
        raise WorkflowError(f"Un renouvellement est déjà en cours (n° {open_req.id})")
    if not conditions:
        raise WorkflowError("Indiquer au moins une condition proposée")
    req = RenewalRequest(memo_id=memo.id, proposed_conditions=conditions, validity_months=months,
                         justification=justification, proposed_by_id=user.id)
    db.add(req)
    db.flush()
    audit.record(db, user.username, "renouvellement", req.id, "PROPOSITION", f"mémo {memo.reference}")
    db.commit()
    return req


def latest_domiciliation(db: Session, memo_id: int) -> DomiciliationCheck | None:
    return db.scalar(select(DomiciliationCheck).where(DomiciliationCheck.memo_id == memo_id)
                     .order_by(DomiciliationCheck.created_at.desc()))


def transition(db: Session, req: RenewalRequest, action: str, user: User, comment: str = "",
               profitability_note: str = "", today: date | None = None) -> RenewalRequest:
    today = today or date.today()
    memo = req.memo
    if action == "rejeter":
        if req.status not in REJECTABLE or (user.role not in REJECT_ROLES and user.role != Role.ADMIN):
            raise WorkflowError("Rejet impossible à ce stade ou pour ce rôle")
        if not comment.strip():
            raise WorkflowError("Le motif du rejet est obligatoire")
        before, req.status = req.status, S.REJETE
    else:
        if action not in TRANSITIONS:
            raise WorkflowError(f"Action inconnue : {action}")
        start, end, roles = TRANSITIONS[action]
        if req.status != start:
            raise WorkflowError(f"Action « {action} » impossible au statut {req.status.value}")
        if user.role not in roles and user.role != Role.ADMIN:
            raise WorkflowError("Votre rôle ne permet pas cette étape")
        if action == "analyser":
            if not profitability_note.strip():
                raise WorkflowError("L'analyse de rentabilité est obligatoire")
            req.profitability_note = profitability_note
        if action == "valider" and memo.domiciliation_pct is not None:
            check = latest_domiciliation(db, memo.id)
            if check is None:
                raise WorkflowError("Le mémo comporte un engagement de domiciliation : mesurer le taux réel avant validation")
            req.measured_domiciliation = check.ratio
            if check.ratio < memo.domiciliation_pct and not comment.strip():
                raise WorkflowError(f"Domiciliation mesurée {check.ratio:.1f} % < engagement "
                                    f"{memo.domiciliation_pct:g} % : justification de dérogation obligatoire")
        if action == "approuver":
            req.new_memo_id = _create_new_memo(db, req, user, today).id
        if action == "saisir":
            req.maker_id = user.id
        if action == "verifier":
            if req.maker_id == user.id:
                raise WorkflowError("Principe maker-checker : le vérificateur doit être différent de l'agent de saisie")
            new = db.get(Memo, req.new_memo_id)
            new.status = MemoStatus.EN_VIGUEUR
            memo.status = MemoStatus.RENOUVELE
        before, req.status = req.status, end
    req.updated_at = utcnow()
    audit.record(db, user.username, "renouvellement", req.id, f"{before.value}→{req.status.value}", comment)
    _notify(db, req, user)
    db.commit()
    return req


def _create_new_memo(db: Session, req: RenewalRequest, user: User, today: date) -> Memo:
    old = req.memo
    start = max(today, old.expiry_date + timedelta(days=1)) if old.expiry_date >= today else today
    new = Memo(client_id=old.client_id, reference=f"{old.reference}-R{req.id}", doc_type="MEMO",
               approval_date=today, effective_date=start,
               expiry_date=add_months(start, req.validity_months) - timedelta(days=1),
               approvers=f"Validé Head ; approuvé DG ({user.full_name})", status=MemoStatus.BROUILLON,
               domiciliation_pct=old.domiciliation_pct, domiciliation_base=old.domiciliation_base,
               renewal_condition=old.renewal_condition, previous_memo_id=old.id, created_by_id=user.id,
               notes=req.justification)
    db.add(new)
    db.flush()
    for c in req.proposed_conditions:
        base = next((oc.annual_base for oc in old.conditions if oc.product_code == c["product_code"]), 0)
        db.add(Condition(memo_id=new.id, product_code=c["product_code"], approved_value=float(c["value"]),
                         account_no=c.get("account_no") or None, annual_base=base))
    audit.record(db, user.username, "memo", new.id, "CREATION_RENOUVELLEMENT", f"remplace {old.reference}")
    return new


NEXT_ROLE = {S.PROPOSE: Role.FINANCE, S.ANALYSE: Role.HEAD, S.VALIDE_HEAD: Role.DG,
             S.APPROUVE_DG: Role.OPS_MAKER, S.MAINTENANCE_SAISIE: Role.OPS_CHECKER}


def _notify(db: Session, req: RenewalRequest, actor: User) -> None:
    role = NEXT_ROLE.get(req.status)
    client = req.memo.client
    if role:
        users = db.scalars(select(User).where(User.role == role, User.active.is_(True))).all()
        to = [u.email for u in users]
        notifier.send(db, to, f"[Renouvellement n°{req.id}] {client.name} – action requise ({req.status.value})",
                      f"{actor.full_name} a fait passer le renouvellement au statut {req.status.value}.\n"
                      f"Client : {client.name} ({client.cust_no}). Merci de traiter l'étape suivante.")
    elif req.proposed_by and req.proposed_by.email:
        notifier.send(db, [req.proposed_by.email], f"[Renouvellement n°{req.id}] {client.name} – {req.status.value}",
                      f"Le renouvellement est au statut final {req.status.value}.")
