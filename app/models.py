"""Modèle de données : référentiel unique des conditions particulières."""
from __future__ import annotations

import enum
from datetime import date, datetime, timezone

from sqlalchemy import (Boolean, Date, DateTime, Enum, Float, ForeignKey, Integer, JSON, String, Text,
                        UniqueConstraint)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Role(str, enum.Enum):
    RM = "RM"                      # Chargé de relation (initie mémo et renouvellement)
    HEAD = "HEAD"                  # Head CIB / CCB (valide)
    DG = "DG"                      # Direction générale (approuve)
    FINANCE = "FINANCE"            # Analyse de rentabilité
    OPS_MAKER = "OPS_MAKER"        # Saisie Flexcube
    OPS_CHECKER = "OPS_CHECKER"    # Vérification Flexcube
    CONTROLE = "CONTROLE"          # Contrôle interne (escalade, rapprochement)
    AUDIT = "AUDIT"                # Lecture seule
    ADMIN = "ADMIN"


class Segment(str, enum.Enum):
    CIB = "CIB"
    CCB = "CCB"


class MemoStatus(str, enum.Enum):
    BROUILLON = "BROUILLON"
    EN_VIGUEUR = "EN_VIGUEUR"
    ECHU = "ECHU"                  # échu sans renouvellement : retour aux conditions générales requis
    RENOUVELE = "RENOUVELE"        # remplacé par un mémo de renouvellement
    ANNULE = "ANNULE"


class ValueType(str, enum.Enum):
    TAUX = "TAUX"                  # pourcentage
    MONTANT = "MONTANT"            # montant forfaitaire (GNF)


class RenewalStatus(str, enum.Enum):
    PROPOSE = "PROPOSE"
    ANALYSE = "ANALYSE"
    VALIDE_HEAD = "VALIDE_HEAD"
    APPROUVE_DG = "APPROUVE_DG"
    MAINTENANCE_SAISIE = "MAINTENANCE_SAISIE"
    CLOTURE = "CLOTURE"
    REJETE = "REJETE"


class ReconStatus(str, enum.Enum):
    CONFORME = "CONFORME"
    CONDITIONS_GENERALES = "CONDITIONS_GENERALES"
    NON_CONFORME = "NON_CONFORME"
    MEMO_EXPIRE = "MEMO_EXPIRE"
    SANS_SUPPORT = "SANS_SUPPORT"
    PRODUIT_INCONNU = "PRODUIT_INCONNU"


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(60), unique=True)
    full_name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(120), default="")
    role: Mapped[Role] = mapped_column(Enum(Role))
    segment: Mapped[Segment | None] = mapped_column(Enum(Segment), nullable=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Product(Base):
    """Catalogue des rubriques tarifaires et de leur correspondance Flexcube."""
    __tablename__ = "products"
    code: Mapped[str] = mapped_column(String(20), primary_key=True)
    label: Mapped[str] = mapped_column(String(120))
    value_type: Mapped[ValueType] = mapped_column(Enum(ValueType))
    general_value: Mapped[float] = mapped_column(Float)          # condition générale de banque
    flexcube_codes: Mapped[str] = mapped_column(String(200), default="")  # UDE / règles, séparés par ','
    unit: Mapped[str] = mapped_column(String(20), default="%")


class Client(Base):
    __tablename__ = "clients"
    id: Mapped[int] = mapped_column(primary_key=True)
    cust_no: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    segment: Mapped[Segment] = mapped_column(Enum(Segment))
    rm_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    is_corporate_tax: Mapped[bool] = mapped_column(Boolean, default=True)  # soumis à l'IS
    rm: Mapped[User | None] = relationship()
    accounts: Mapped[list[Account]] = relationship(back_populates="client", cascade="all, delete-orphan")
    memos: Mapped[list[Memo]] = relationship(back_populates="client", cascade="all, delete-orphan")


class Account(Base):
    __tablename__ = "accounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id"))
    account_no: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    currency: Mapped[str] = mapped_column(String(3), default="GNF")
    client: Mapped[Client] = relationship(back_populates="accounts")


class Memo(Base):
    """Mémo, offre ou ADI approuvé : support unique d'une condition particulière."""
    __tablename__ = "memos"
    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id"))
    reference: Mapped[str] = mapped_column(String(80))
    doc_type: Mapped[str] = mapped_column(String(20), default="MEMO")  # MEMO / OFFRE / ADI
    approval_date: Mapped[date] = mapped_column(Date)
    effective_date: Mapped[date] = mapped_column(Date)
    expiry_date: Mapped[date] = mapped_column(Date, index=True)
    approvers: Mapped[str] = mapped_column(String(300), default="")
    status: Mapped[MemoStatus] = mapped_column(Enum(MemoStatus), default=MemoStatus.EN_VIGUEUR)
    pdf_path: Mapped[str | None] = mapped_column(String(300), nullable=True)
    domiciliation_pct: Mapped[float | None] = mapped_column(Float, nullable=True)  # en %, ex. 60
    domiciliation_base: Mapped[str] = mapped_column(String(120), default="")      # ex. CA annuel
    renewal_condition: Mapped[str] = mapped_column(Text, default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    previous_memo_id: Mapped[int | None] = mapped_column(ForeignKey("memos.id"), nullable=True)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    client: Mapped[Client] = relationship(back_populates="memos")
    conditions: Mapped[list[Condition]] = relationship(back_populates="memo", cascade="all, delete-orphan")
    alerts: Mapped[list[Alert]] = relationship(back_populates="memo", cascade="all, delete-orphan")

    def days_left(self, today: date) -> int:
        return (self.expiry_date - today).days

    def in_force(self, today: date) -> bool:
        return self.status == MemoStatus.EN_VIGUEUR and self.effective_date <= today <= self.expiry_date


class Condition(Base):
    __tablename__ = "conditions"
    id: Mapped[int] = mapped_column(primary_key=True)
    memo_id: Mapped[int] = mapped_column(ForeignKey("memos.id"))
    product_code: Mapped[str] = mapped_column(ForeignKey("products.code"))
    approved_value: Mapped[float] = mapped_column(Float)
    account_no: Mapped[str | None] = mapped_column(String(20), nullable=True)  # vide = tous les comptes
    annual_base: Mapped[float] = mapped_column(Float, default=0)  # assiette annuelle (GNF) ou nb d'opérations
    memo: Mapped[Memo] = relationship(back_populates="conditions")
    product: Mapped[Product] = relationship()


class Alert(Base):
    __tablename__ = "alerts"
    __table_args__ = (UniqueConstraint("memo_id", "level", name="uq_alert_level"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    memo_id: Mapped[int] = mapped_column(ForeignKey("memos.id"))
    level: Mapped[str] = mapped_column(String(20))   # J-90, J-60, J-30, ESCALADE, EXPIRE
    days_left: Mapped[int] = mapped_column(Integer)
    recipients: Mapped[str] = mapped_column(String(400))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    acknowledged: Mapped[bool] = mapped_column(Boolean, default=False)
    memo: Mapped[Memo] = relationship(back_populates="alerts")


class Notification(Base):
    """Boîte d'envoi : trace de tous les messages émis (e-mail ou journal)."""
    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(primary_key=True)
    to: Mapped[str] = mapped_column(String(400))
    subject: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text)
    channel: Mapped[str] = mapped_column(String(20), default="LOG")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class RenewalRequest(Base):
    __tablename__ = "renewals"
    id: Mapped[int] = mapped_column(primary_key=True)
    memo_id: Mapped[int] = mapped_column(ForeignKey("memos.id"))
    status: Mapped[RenewalStatus] = mapped_column(Enum(RenewalStatus), default=RenewalStatus.PROPOSE)
    proposed_conditions: Mapped[list] = mapped_column(JSON, default=list)  # [{product_code, value, account_no}]
    validity_months: Mapped[int] = mapped_column(Integer, default=12)
    justification: Mapped[str] = mapped_column(Text, default="")
    profitability_note: Mapped[str] = mapped_column(Text, default="")
    measured_domiciliation: Mapped[float | None] = mapped_column(Float, nullable=True)
    proposed_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    maker_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    new_memo_id: Mapped[int | None] = mapped_column(ForeignKey("memos.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    memo: Mapped[Memo] = relationship(foreign_keys=[memo_id])
    proposed_by: Mapped[User] = relationship(foreign_keys=[proposed_by_id])


class AuditLog(Base):
    """Piste d'audit inaltérable des actions (création, transitions, imports)."""
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    user: Mapped[str] = mapped_column(String(60))
    entity: Mapped[str] = mapped_column(String(40))
    entity_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    action: Mapped[str] = mapped_column(String(60))
    detail: Mapped[str] = mapped_column(Text, default="")


class MaintenanceImport(Base):
    __tablename__ = "maintenance_imports"
    id: Mapped[int] = mapped_column(primary_key=True)
    filename: Mapped[str] = mapped_column(String(200))
    imported_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    imported_by: Mapped[str] = mapped_column(String(60))
    reference_date: Mapped[date] = mapped_column(Date)
    lines: Mapped[list[MaintenanceLine]] = relationship(back_populates="import_", cascade="all, delete-orphan")


class MaintenanceLine(Base):
    __tablename__ = "maintenance_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    import_id: Mapped[int] = mapped_column(ForeignKey("maintenance_imports.id"))
    cust_no: Mapped[str] = mapped_column(String(20), default="")
    account_no: Mapped[str] = mapped_column(String(20), default="")
    currency: Mapped[str] = mapped_column(String(3), default="")
    raw_code: Mapped[str] = mapped_column(String(40))
    product_code: Mapped[str | None] = mapped_column(String(20), nullable=True)
    value: Mapped[float] = mapped_column(Float)
    eff_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[ReconStatus] = mapped_column(Enum(ReconStatus))
    memo_id: Mapped[int | None] = mapped_column(ForeignKey("memos.id"), nullable=True)
    expected_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    general_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    shortfall: Mapped[float] = mapped_column(Float, default=0)  # manque à gagner annuel estimé
    comment: Mapped[str] = mapped_column(Text, default="")
    import_: Mapped[MaintenanceImport] = relationship(back_populates="lines")


class DomiciliationCheck(Base):
    __tablename__ = "domiciliation_checks"
    id: Mapped[int] = mapped_column(primary_key=True)
    memo_id: Mapped[int] = mapped_column(ForeignKey("memos.id"))
    period: Mapped[str] = mapped_column(String(20))          # ex. 2025
    turnover: Mapped[float] = mapped_column(Float)           # CA (états financiers)
    flows: Mapped[float] = mapped_column(Float)              # encaissements commerciaux confiés
    created_by: Mapped[str] = mapped_column(String(60))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    memo: Mapped[Memo] = relationship()

    @property
    def ratio(self) -> float:
        """Taux de domiciliation en %."""
        return 100 * self.flows / self.turnover if self.turnover else 0.0

    @property
    def compliant(self) -> bool | None:
        if self.memo.domiciliation_pct is None:
            return None
        return self.ratio >= self.memo.domiciliation_pct
