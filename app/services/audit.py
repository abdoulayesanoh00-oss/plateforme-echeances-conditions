from __future__ import annotations

from sqlalchemy.orm import Session

from ..models import AuditLog


def record(db: Session, user: str, entity: str, entity_id: int | None, action: str, detail: str = "") -> None:
    db.add(AuditLog(user=user, entity=entity, entity_id=entity_id, action=action, detail=detail))
