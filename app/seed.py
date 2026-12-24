"""Catalogue des rubriques, comptes utilisateurs et données de démonstration (fictives)."""
from __future__ import annotations

import os
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Account, Client, Condition, Memo, MemoStatus, Product, Role, Segment, User, ValueType
from .security import hash_password

# Conditions générales de banque (barème de référence – à ajuster au barème en vigueur)
PRODUCTS = [
    ("TRF_INT", "Commission de transfert international", ValueType.TAUX, 1.0, "CSTF,CSTO,DXST,DXSO_COMM,DXSO_COMCH", "%"),
    ("TRF_LOC", "Commission virement local USD/EUR", ValueType.TAUX, 0.7, "LBOS_FRSYS,RTGS_COMM", "%"),
    ("SYSTAC", "Frais virement SYSTAC (< 1 Md GNF)", ValueType.MONTANT, 50000, "LBOS_FRSYS", "GNF"),
    ("RTGS", "Frais virement RTGS (> 1 Md GNF)", ValueType.MONTANT, 100000, "RTGS_COMM", "GNF"),
    ("CMD2", "Commission de mouvement", ValueType.TAUX, 0.03, "CMD2", "%"),
    ("GNHD", "Commission sur plus haut débit", ValueType.TAUX, 0.6, "GNHD", "%"),
    ("ODIN", "Intérêts débiteurs (découvert GNF)", ValueType.TAUX, 28.0, "ODIN", "%"),
    ("GNGS", "Frais de tenue de compte GNF", ValueType.MONTANT, 110000, "GNGS", "GNF"),
    ("CAIN", "Rémunération créditrice", ValueType.TAUX, 0.0, "CAIN", "%"),
]

USERS = [
    ("admin", "Administrateur plateforme", Role.ADMIN, None),
    ("rm.cib", "Chargé de relation CIB", Role.RM, Segment.CIB),
    ("rm.ccb", "Chargé de relation CCB", Role.RM, Segment.CCB),
    ("head.cib", "Head CIB", Role.HEAD, Segment.CIB),
    ("head.ccb", "Head CCB", Role.HEAD, Segment.CCB),
    ("finance", "Contrôleur de gestion", Role.FINANCE, None),
    ("dg", "Directeur général", Role.DG, None),
    ("ops.maker", "Opérations – saisie", Role.OPS_MAKER, None),
    ("ops.checker", "Opérations – vérification", Role.OPS_CHECKER, None),
    ("controle", "Contrôle interne", Role.CONTROLE, None),
    ("audit", "Audit interne (lecture)", Role.AUDIT, None),
]


def seed_reference(db: Session) -> None:
    for code, label, vt, gv, fx, unit in PRODUCTS:
        if not db.get(Product, code):
            db.add(Product(code=code, label=label, value_type=vt, general_value=gv, flexcube_codes=fx, unit=unit))
    default_pwd = os.getenv("DEFAULT_PASSWORD", "Demo2026!")
    for username, name, role, seg in USERS:
        if not db.scalar(select(User).where(User.username == username)):
            db.add(User(username=username, full_name=name, role=role, segment=seg,
                        email=f"{username}@banque.local", password_hash=hash_password(default_pwd)))
    db.commit()


def seed_demo(db: Session, today: date | None = None) -> None:
    """Jeu de données fictif couvrant les cas types : échéances proches, mémo échu, domiciliation."""
    if db.scalar(select(Client)):
        return
    today = today or date.today()
    rm_cib = db.scalar(select(User).where(User.username == "rm.cib"))
    rm_ccb = db.scalar(select(User).where(User.username == "rm.ccb"))
    data = [
        # cust, nom, segment, rm, comptes, échéance (jours), conditions, domiciliation %
        ("430100001", "ALPHA ÉNERGIE SA", Segment.CIB, rm_cib, [("7300000001", "GNF"), ("7300000002", "USD")], 25,
         [("TRF_INT", 0.3, 40_000_000_000), ("TRF_LOC", 0.25, 10_000_000_000), ("ODIN", 11, 20_000_000_000)], 60),
        ("430100002", "BÊTA MINES SARL", Segment.CIB, rm_cib, [("7300000011", "USD")], 80,
         [("TRF_INT", 0.8, 25_000_000_000), ("TRF_LOC", 0.3, 5_000_000_000)], None),
        ("430100003", "GAMMA DISTRIBUTION", Segment.CCB, rm_ccb, [("7300000021", "GNF"), ("7300000022", "USD")], 10,
         [("TRF_INT", 0.7, 15_000_000_000)], 80),
        ("430100004", "DELTA BOISSONS SA", Segment.CIB, rm_cib, [("7300000031", "GNF")], -40,
         [("GNHD", 0.25, 50_000_000_000), ("CMD2", 0.01, 300_000_000_000)], None),
        ("430100005", "EPSILON PHARMA", Segment.CCB, rm_ccb, [("7300000041", "GNF"), ("7300000042", "EUR")], 200,
         [("TRF_INT", 0.75, 8_000_000_000), ("SYSTAC", 35000, 120), ("RTGS", 75000, 60)], None),
    ]
    for cust, name, seg, rm, accounts, days, conds, dom in data:
        client = Client(cust_no=cust, name=name, segment=seg, rm=rm)
        client.accounts = [Account(account_no=a, currency=c) for a, c in accounts]
        expiry = today + timedelta(days=days)
        memo = Memo(reference=f"EGN/{seg.value}/{cust[-3:]}/{expiry.year - 1}", doc_type="OFFRE" if seg == Segment.CIB else "MEMO",
                    approval_date=expiry - timedelta(days=380), effective_date=expiry - timedelta(days=364),
                    expiry_date=expiry, approvers="RM ; Head ; DG",
                    status=MemoStatus.EN_VIGUEUR, domiciliation_pct=dom,
                    domiciliation_base="chiffre d'affaires annuel" if dom else "",
                    renewal_condition=(f"Renouvellement sous réserve de domicilier au moins {dom} % du CA" if dom else ""))
        memo.conditions = [Condition(product_code=p, approved_value=v, annual_base=b) for p, v, b in conds]
        client.memos = [memo]
        db.add(client)
    db.commit()
