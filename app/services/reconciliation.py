"""Rapprochement automatique entre le référentiel des mémos et l'extraction des maintenances Flexcube.

Règles reprises de la revue Revenue Assurance :
- seule la maintenance « d'actualité » est retenue : la plus récente date d'effet par compte et rubrique ;
- LBOS_FRSYS / RTGS_COMM exprimés en % sur un compte en devises = virement local USD/EUR ;
  exprimés en montant = frais SYSTAC (LBOS_FRSYS) ou RTGS (RTGS_COMM) ;
- une maintenance égale aux conditions générales n'est pas une exception ;
- une condition différente des conditions générales doit être couverte par un mémo en vigueur.
"""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import date, datetime

from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (Account, Client, Condition, MaintenanceImport, MaintenanceLine, Memo, MemoStatus,
                      Product, ReconStatus, ValueType)

ALIASES = {
    "cust_no": ["cust_no", "cust", "customer_no", "customer", "numero_client"],
    "account_no": ["account_no", "cust_ac_no", "account", "compte", "ac_no"],
    "currency": ["currency", "ccy", "devise"],
    "code": ["code", "ude_id", "rule", "product", "rubrique", "charge_code"],
    "value": ["value", "ude_value", "rate", "amount", "taux", "montant", "valeur"],
    "eff_date": ["eff_date", "ude_eff_dt", "effective_date", "date_effet"],
}
TOLERANCE = 1e-6


@dataclass
class RawRow:
    cust_no: str
    account_no: str
    currency: str
    code: str
    value: float
    eff_date: date | None


def _to_date(v) -> date | None:
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d-%b-%y", "%d-%b-%Y"):
        try:
            return datetime.strptime(str(v).strip(), fmt).date()
        except ValueError:
            continue
    return None


def _to_float(v) -> float:
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace("\u202f", "").replace(" ", "").replace("%", "").replace(",", ".")
    return float(s) if s else 0.0


def _normalise(records: list[dict]) -> list[RawRow]:
    if not records:
        return []
    keys = {k.lower().strip(): k for k in records[0].keys() if k}
    col = {}
    for target, names in ALIASES.items():
        col[target] = next((keys[n] for n in names if n in keys), None)
    missing = [t for t in ("code", "value") if col[t] is None]
    if missing or (col["cust_no"] is None and col["account_no"] is None):
        raise ValueError("Colonnes obligatoires absentes : CODE (UDE_ID/RULE), VALUE et CUST_NO ou ACCOUNT_NO")
    rows = []
    for r in records:
        if not r.get(col["code"]):
            continue
        rows.append(RawRow(
            cust_no=str(r.get(col["cust_no"]) or "").strip().split(".")[0] if col["cust_no"] else "",
            account_no=str(r.get(col["account_no"]) or "").strip().split(".")[0] if col["account_no"] else "",
            currency=str(r.get(col["currency"]) or "").strip().upper() if col["currency"] else "",
            code=str(r.get(col["code"])).strip().upper(),
            value=_to_float(r.get(col["value"])),
            eff_date=_to_date(r.get(col["eff_date"])) if col["eff_date"] else None,
        ))
    return rows


def parse_file(filename: str, content: bytes) -> list[RawRow]:
    if filename.lower().endswith((".xlsx", ".xlsm")):
        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        ws = wb.worksheets[0]
        it = ws.iter_rows(values_only=True)
        header = [str(h) if h is not None else "" for h in next(it)]
        records = [dict(zip(header, row)) for row in it]
    else:
        text = content.decode("utf-8-sig", errors="replace")
        dialect = csv.Sniffer().sniff(text.splitlines()[0], delimiters=",;\t")
        records = list(csv.DictReader(io.StringIO(text), dialect=dialect))
    return _normalise(records)


def map_product(products: list[Product], code: str, value: float, currency: str) -> str | None:
    """Associe un code Flexcube (UDE ou règle de transfert) à une rubrique du catalogue."""
    if code in ("LBOS_FRSYS", "RTGS_COMM"):
        if currency and currency != "GNF" and value <= 5:
            return "TRF_LOC"
        return "SYSTAC" if code == "LBOS_FRSYS" else "RTGS"
    for p in products:
        if code in [c.strip().upper() for c in p.flexcube_codes.split(",") if c.strip()]:
            return p.code
    return None


def latest_only(rows: list[RawRow]) -> list[RawRow]:
    """Maintenance d'actualité : la plus récente date d'effet par compte (ou client) et code."""
    best: dict[tuple, RawRow] = {}
    for r in rows:
        key = (r.account_no or r.cust_no, r.code)
        cur = best.get(key)
        if cur is None or (r.eff_date or date.min) >= (cur.eff_date or date.min):
            best[key] = r
    return list(best.values())


def _shortfall(product: Product, applied: float, cond: Condition | None) -> tuple[float, str]:
    base = cond.annual_base if cond else 0
    diff = product.general_value - applied
    if not base:
        return 0.0, "assiette annuelle non renseignée : manque à gagner non chiffré"
    amount = diff / 100 * base if product.value_type == ValueType.TAUX else diff * base
    return round(amount, 0), ""


def reconcile(db: Session, rows: list[RawRow], today: date, filename: str, user: str) -> MaintenanceImport:
    products = db.scalars(select(Product)).all()
    by_code = {p.code: p for p in products}
    imp = MaintenanceImport(filename=filename, imported_by=user, reference_date=today)
    db.add(imp)
    accounts = {a.account_no: a for a in db.scalars(select(Account)).all()}
    clients = {c.cust_no: c for c in db.scalars(select(Client)).all()}

    for r in latest_only(rows):
        client = clients.get(r.cust_no) or (accounts[r.account_no].client if r.account_no in accounts else None)
        if not r.currency and r.account_no in accounts:
            r.currency = accounts[r.account_no].currency
        code = map_product(products, r.code, r.value, r.currency)
        line = MaintenanceLine(cust_no=r.cust_no or (client.cust_no if client else ""), account_no=r.account_no,
                               currency=r.currency, raw_code=r.code, product_code=code, value=r.value,
                               eff_date=r.eff_date, status=ReconStatus.PRODUIT_INCONNU)
        imp.lines.append(line)
        if code is None:
            line.comment = "Code Flexcube absent du catalogue des rubriques"
            continue
        product = by_code[code]
        line.general_value = product.general_value
        if abs(r.value - product.general_value) <= TOLERANCE:
            line.status = ReconStatus.CONDITIONS_GENERALES
            continue
        candidates: list[tuple[Memo, Condition]] = []
        if client:
            for memo in client.memos:
                for cond in memo.conditions:
                    if cond.product_code == code and (not cond.account_no or cond.account_no == r.account_no):
                        candidates.append((memo, cond))
        in_force = [mc for mc in candidates if mc[0].in_force(today)]
        if in_force:
            memo, cond = max(in_force, key=lambda mc: mc[0].effective_date)
            line.memo_id, line.expected_value = memo.id, cond.approved_value
            if abs(r.value - cond.approved_value) <= TOLERANCE:
                line.status = ReconStatus.CONFORME
            else:
                line.status = ReconStatus.NON_CONFORME
                gap = (cond.approved_value - r.value)
                base = cond.annual_base
                line.shortfall = round((gap / 100 * base) if product.value_type == ValueType.TAUX else gap * base, 0)
                line.comment = (f"Maintenu {r.value:g} {product.unit} au lieu de {cond.approved_value:g} "
                                f"{product.unit} approuvé ({memo.reference})")
        elif candidates:
            memo, cond = max(candidates, key=lambda mc: mc[0].expiry_date)
            line.status = ReconStatus.MEMO_EXPIRE
            line.memo_id, line.expected_value = memo.id, product.general_value
            line.shortfall, note = _shortfall(product, r.value, cond)
            line.comment = f"Mémo {memo.reference} échu le {memo.expiry_date:%d/%m/%Y}. {note}".strip()
        else:
            line.status = ReconStatus.SANS_SUPPORT
            line.expected_value = product.general_value
            line.comment = "Aucun mémo au référentiel pour cette rubrique : retour aux conditions générales"
    db.commit()
    return imp


def summary(imp: MaintenanceImport) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for line in imp.lines:
        s = out.setdefault(line.status.value, {"lines": 0, "clients": set(), "shortfall": 0.0})
        s["lines"] += 1
        s["clients"].add(line.cust_no or line.account_no)
        s["shortfall"] += line.shortfall or 0
    return {k: {"lines": v["lines"], "clients": len(v["clients"]), "shortfall": v["shortfall"]} for k, v in out.items()}


