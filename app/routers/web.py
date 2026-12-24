"""Interface web (Jinja2) de la plateforme."""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..config import BASE_DIR, settings
from ..database import get_db
from ..models import utcnow
from ..models import (Account, Alert, AuditLog, Client, Condition, DomiciliationCheck, MaintenanceImport,
                      MaintenanceLine, Memo, MemoStatus, Notification, Product, ReconStatus, RenewalRequest,
                      RenewalStatus, Role, Segment, User, ValueType)
from ..security import EDITORS, current_user, hash_password, require, verify_password
from ..services import alerts, audit, exports, kpis, reconciliation, workflow

router = APIRouter()
templates = Jinja2Templates(directory=str(BASE_DIR / "app" / "templates"))


def fmt_num(v, dec=0):
    if v is None or v == "":
        return "–"
    s = f"{v:,.{dec}f}".replace(",", "\u202f").replace(".", ",")
    return s


def fmt_val(v, unit):
    if v is None:
        return "–"
    return f"{fmt_num(v, 0)} GNF" if unit == "GNF" else f"{v:g} %".replace(".", ",")


templates.env.filters["num"] = fmt_num
templates.env.filters["val"] = fmt_val
templates.env.filters["d"] = lambda d: d.strftime("%d/%m/%Y") if d else "–"
templates.env.globals["Role"] = Role


def flash(request: Request, msg: str, kind: str = "ok") -> None:
    request.session.setdefault("flash", []).append([kind, msg])


def render(request: Request, name: str, user: User | None = None, **ctx) -> HTMLResponse:
    messages = request.session.pop("flash", [])
    return templates.TemplateResponse(request, name, {"user": user, "messages": messages,
                                                      "app_name": settings.app_name, "today": date.today(), **ctx})


def back(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def can_edit(user: User) -> bool:
    return user.role in EDITORS or user.role == Role.ADMIN


# ---------------------------------------------------------------- authentification
@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "/"):
    return render(request, "login.html", next=next)


@router.post("/login")
def login(request: Request, username: str = Form(...), password: str = Form(...), next: str = Form("/"),
          db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.username == username.strip()))
    if not user or not user.active or not verify_password(password, user.password_hash):
        flash(request, "Identifiant ou mot de passe incorrect", "err")
        return back(f"/login?next={next}")
    request.session["uid"] = user.id
    audit.record(db, user.username, "session", user.id, "CONNEXION")
    db.commit()
    return back(next if next.startswith("/") else "/")


@router.get("/logout")
def logout(request: Request):
    request.session.clear()
    return back("/login")


# ---------------------------------------------------------------- tableau de bord
@router.get("/", response_class=HTMLResponse)
def dashboard(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return render(request, "dashboard.html", user, k=kpis.dashboard(db))


# ---------------------------------------------------------------- clients
@router.get("/clients", response_class=HTMLResponse)
def clients(request: Request, q: str = "", user: User = Depends(current_user), db: Session = Depends(get_db)):
    stmt = select(Client).order_by(Client.name)
    if q:
        stmt = stmt.outerjoin(Account).where(or_(Client.name.ilike(f"%{q}%"), Client.cust_no.like(f"%{q}%"),
                                                 Account.account_no.like(f"%{q}%"))).distinct()
    rms = db.scalars(select(User).where(User.role == Role.RM)).all()
    return render(request, "clients.html", user, clients=db.scalars(stmt).all(), q=q, rms=rms, segments=list(Segment))


@router.post("/clients")
def create_client(request: Request, cust_no: str = Form(...), name: str = Form(...), segment: Segment = Form(...),
                  rm_id: int | None = Form(None), user: User = Depends(require(*EDITORS)), db: Session = Depends(get_db)):
    if db.scalar(select(Client).where(Client.cust_no == cust_no.strip())):
        flash(request, f"Le client {cust_no} existe déjà", "err")
        return back("/clients")
    c = Client(cust_no=cust_no.strip(), name=name.strip().upper(), segment=segment, rm_id=rm_id)
    db.add(c)
    db.flush()
    audit.record(db, user.username, "client", c.id, "CREATION", c.name)
    db.commit()
    return back(f"/clients/{c.id}")


@router.get("/clients/{cid}", response_class=HTMLResponse)
def client_detail(cid: int, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    c = db.get(Client, cid) or _404()
    return render(request, "client_detail.html", user, c=c, can_edit=can_edit(user))


@router.post("/clients/{cid}/accounts")
def add_account(cid: int, request: Request, account_no: str = Form(...), currency: str = Form("GNF"),
                user: User = Depends(require(*EDITORS)), db: Session = Depends(get_db)):
    c = db.get(Client, cid) or _404()
    if db.scalar(select(Account).where(Account.account_no == account_no.strip())):
        flash(request, "Ce compte est déjà rattaché à un client", "err")
    else:
        db.add(Account(client_id=c.id, account_no=account_no.strip(), currency=currency.upper()))
        audit.record(db, user.username, "client", c.id, "AJOUT_COMPTE", account_no)
        db.commit()
    return back(f"/clients/{cid}")


# ---------------------------------------------------------------- mémos / échéancier
@router.get("/memos", response_class=HTMLResponse)
def memos(request: Request, status: str = "", segment: str = "", horizon: int = 0,
          user: User = Depends(current_user), db: Session = Depends(get_db)):
    stmt = select(Memo).join(Client).order_by(Memo.expiry_date)
    if status:
        stmt = stmt.where(Memo.status == MemoStatus(status))
    if segment:
        stmt = stmt.where(Client.segment == Segment(segment))
    if horizon:
        stmt = stmt.where(Memo.expiry_date <= date.today() + timedelta(days=horizon))
    return render(request, "memos.html", user, memos=db.scalars(stmt).all(), status=status, segment=segment,
                  horizon=horizon, statuses=list(MemoStatus), segments=list(Segment))


@router.get("/memos/export")
def memos_export(user: User = Depends(current_user), db: Session = Depends(get_db)):
    today = date.today()
    rows = []
    for m in db.scalars(select(Memo).order_by(Memo.expiry_date)).all():
        for c in m.conditions:
            rows.append([m.client.cust_no, m.client.name, m.client.segment.value, m.reference, m.status.value,
                         m.effective_date, m.expiry_date, m.days_left(today), c.product.label, c.account_no or "Tous",
                         c.approved_value, c.product.general_value, c.product.unit, m.domiciliation_pct])
    data = exports.to_xlsx("Echeancier", ["CUST", "Client", "Segment", "Référence", "Statut", "Effet", "Échéance",
                                          "Jours restants", "Rubrique", "Compte", "Accordé", "Cond. générales", "Unité",
                                          "Domiciliation %"], rows)
    return _xlsx(data, "echeancier_conditions_particulieres.xlsx")


@router.get("/memos/new", response_class=HTMLResponse)
def memo_new(request: Request, client_id: int, user: User = Depends(require(*EDITORS)), db: Session = Depends(get_db)):
    c = db.get(Client, client_id) or _404()
    return render(request, "memo_form.html", user, c=c, products=db.scalars(select(Product)).all())


@router.post("/memos")
async def memo_create(request: Request, client_id: int = Form(...), reference: str = Form(...),
                      doc_type: str = Form("MEMO"), approval_date: date = Form(...), effective_date: date = Form(...),
                      expiry_date: date = Form(...), approvers: str = Form(""), domiciliation_pct: str = Form(""),
                      domiciliation_base: str = Form(""), renewal_condition: str = Form(""), notes: str = Form(""),
                      pdf: UploadFile | None = File(None), user: User = Depends(require(*EDITORS)),
                      db: Session = Depends(get_db)):
    if expiry_date <= effective_date:
        flash(request, "La date d'échéance doit être postérieure à la date d'effet", "err")
        return back(f"/memos/new?client_id={client_id}")
    form = await request.form()
    memo = Memo(client_id=client_id, reference=reference.strip(), doc_type=doc_type, approval_date=approval_date,
                effective_date=effective_date, expiry_date=expiry_date, approvers=approvers,
                domiciliation_pct=float(domiciliation_pct.replace(",", ".")) if domiciliation_pct.strip() else None,
                domiciliation_base=domiciliation_base, renewal_condition=renewal_condition, notes=notes,
                created_by_id=user.id, status=MemoStatus.EN_VIGUEUR)
    db.add(memo)
    db.flush()
    for i in range(1, 11):
        code, val = form.get(f"product_{i}"), form.get(f"value_{i}")
        if code and val:
            db.add(Condition(memo_id=memo.id, product_code=code, approved_value=float(str(val).replace(",", ".")),
                             account_no=(form.get(f"account_{i}") or None),
                             annual_base=float(str(form.get(f"base_{i}") or 0).replace(" ", "").replace(",", "."))))
    if pdf and pdf.filename:
        memo.pdf_path = await _save_pdf(pdf)
    audit.record(db, user.username, "memo", memo.id, "CREATION", f"{memo.reference} échéance {memo.expiry_date}")
    db.commit()
    if not memo.pdf_path:
        flash(request, "Mémo créé. Joignez le PDF signé : aucune maintenance ne doit être saisie sans support.", "warn")
    return back(f"/memos/{memo.id}")


@router.get("/memos/{mid}", response_class=HTMLResponse)
def memo_detail(mid: int, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    m = db.get(Memo, mid) or _404()
    renewals = db.scalars(select(RenewalRequest).where(RenewalRequest.memo_id == mid)
                          .order_by(RenewalRequest.created_at.desc())).all()
    checks = db.scalars(select(DomiciliationCheck).where(DomiciliationCheck.memo_id == mid)
                        .order_by(DomiciliationCheck.created_at.desc())).all()
    return render(request, "memo_detail.html", user, m=m, renewals=renewals, checks=checks,
                  products=db.scalars(select(Product)).all(), can_edit=can_edit(user),
                  shortfall=kpis.expired_shortfall(m))


@router.post("/memos/{mid}/conditions")
def add_condition(mid: int, product_code: str = Form(...), approved_value: str = Form(...),
                  account_no: str = Form(""), annual_base: str = Form("0"),
                  user: User = Depends(require(*EDITORS)), db: Session = Depends(get_db)):
    m = db.get(Memo, mid) or _404()
    db.add(Condition(memo_id=m.id, product_code=product_code, approved_value=float(approved_value.replace(",", ".")),
                     account_no=account_no.strip() or None,
                     annual_base=float(annual_base.replace(" ", "").replace(",", ".") or 0)))
    audit.record(db, user.username, "memo", m.id, "AJOUT_CONDITION", f"{product_code}={approved_value}")
    db.commit()
    return back(f"/memos/{mid}")


@router.post("/memos/{mid}/pdf")
async def upload_pdf(mid: int, pdf: UploadFile = File(...), user: User = Depends(require(*EDITORS)),
                     db: Session = Depends(get_db)):
    m = db.get(Memo, mid) or _404()
    m.pdf_path = await _save_pdf(pdf)
    audit.record(db, user.username, "memo", m.id, "PDF_JOINT", pdf.filename or "")
    db.commit()
    return back(f"/memos/{mid}")


@router.get("/memos/{mid}/pdf")
def get_pdf(mid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    m = db.get(Memo, mid) or _404()
    if not m.pdf_path:
        _404()
    return FileResponse(settings.upload_dir / m.pdf_path, media_type="application/pdf",
                        filename=f"{m.reference.replace('/', '-')}.pdf")


@router.post("/memos/{mid}/annuler")
def cancel_memo(mid: int, request: Request, motif: str = Form(...), user: User = Depends(require(Role.HEAD, Role.CONTROLE)),
                db: Session = Depends(get_db)):
    m = db.get(Memo, mid) or _404()
    m.status = MemoStatus.ANNULE
    audit.record(db, user.username, "memo", m.id, "ANNULATION", motif)
    db.commit()
    flash(request, "Mémo annulé : les maintenances associées doivent revenir aux conditions générales.", "warn")
    return back(f"/memos/{mid}")


@router.post("/memos/{mid}/domiciliation")
def add_domiciliation(mid: int, request: Request, period: str = Form(...), turnover: str = Form(...),
                      flows: str = Form(...), user: User = Depends(require(*EDITORS, Role.FINANCE)),
                      db: Session = Depends(get_db)):
    m = db.get(Memo, mid) or _404()
    num = lambda s: float(s.replace("\u202f", "").replace(" ", "").replace(",", "."))
    chk = DomiciliationCheck(memo_id=m.id, period=period, turnover=num(turnover), flows=num(flows),
                             created_by=user.username)
    db.add(chk)
    db.flush()
    chk.memo = m
    audit.record(db, user.username, "memo", m.id, "MESURE_DOMICILIATION", f"{period} : {chk.ratio:.1f} %")
    db.commit()
    if chk.compliant is False:
        flash(request, f"Domiciliation {chk.ratio:.1f} % inférieure à l'engagement de {m.domiciliation_pct:g} %", "warn")
    return back(f"/memos/{mid}")


# ---------------------------------------------------------------- renouvellements
@router.post("/memos/{mid}/renouveler")
async def renew(mid: int, request: Request, months: int = Form(12), justification: str = Form(...),
                user: User = Depends(require(Role.RM, Role.HEAD)), db: Session = Depends(get_db)):
    m = db.get(Memo, mid) or _404()
    form = await request.form()
    conds = []
    for c in m.conditions:
        v = form.get(f"new_{c.id}")
        if v not in (None, ""):
            conds.append({"product_code": c.product_code, "value": float(str(v).replace(",", ".")),
                          "account_no": c.account_no})
    try:
        req = workflow.propose(db, m, user, conds, months, justification)
    except workflow.WorkflowError as e:
        flash(request, str(e), "err")
        return back(f"/memos/{mid}")
    workflow._notify(db, req, user)
    db.commit()
    return back(f"/renouvellements/{req.id}")


@router.get("/renouvellements", response_class=HTMLResponse)
def renewals(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    reqs = db.scalars(select(RenewalRequest).order_by(RenewalRequest.updated_at.desc())).all()
    columns = [s for s in RenewalStatus]
    return render(request, "renewals.html", user, reqs=reqs, columns=columns)


@router.get("/renouvellements/{rid}", response_class=HTMLResponse)
def renewal_detail(rid: int, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    r = db.get(RenewalRequest, rid) or _404()
    logs = db.scalars(select(AuditLog).where(AuditLog.entity == "renouvellement", AuditLog.entity_id == rid)
                      .order_by(AuditLog.at)).all()
    products = {p.code: p for p in db.scalars(select(Product)).all()}
    actions = [a for a, (start, _, roles) in workflow.TRANSITIONS.items()
               if r.status == start and (user.role in roles or user.role == Role.ADMIN)]
    can_reject = r.status in workflow.REJECTABLE and (user.role in workflow.REJECT_ROLES or user.role == Role.ADMIN)
    return render(request, "renewal_detail.html", user, r=r, logs=logs, products=products, actions=actions,
                  can_reject=can_reject, check=workflow.latest_domiciliation(db, r.memo_id),
                  new_memo=db.get(Memo, r.new_memo_id) if r.new_memo_id else None)


@router.post("/renouvellements/{rid}/action")
def renewal_action(rid: int, request: Request, action: str = Form(...), comment: str = Form(""),
                   profitability_note: str = Form(""), user: User = Depends(current_user), db: Session = Depends(get_db)):
    r = db.get(RenewalRequest, rid) or _404()
    try:
        workflow.transition(db, r, action, user, comment, profitability_note)
        flash(request, f"Étape enregistrée : {r.status.value}")
    except workflow.WorkflowError as e:
        db.rollback()
        flash(request, str(e), "err")
    return back(f"/renouvellements/{rid}")


# ---------------------------------------------------------------- alertes
@router.get("/alertes", response_class=HTMLResponse)
def alert_list(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    items = db.scalars(select(Alert).order_by(Alert.created_at.desc()).limit(500)).all()
    return render(request, "alerts.html", user, alerts=items)


@router.post("/alertes/executer")
def run_alerts(request: Request, user: User = Depends(require(Role.CONTROLE, Role.HEAD)), db: Session = Depends(get_db)):
    rep = alerts.run(db, actor=user.username)
    flash(request, f"{rep.checked} mémos contrôlés, {rep.alerts_created} alertes émises, {rep.expired} mémos échus")
    return back("/alertes")


@router.post("/alertes/{aid}/acquitter")
def ack_alert(aid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    a = db.get(Alert, aid) or _404()
    a.acknowledged = True
    audit.record(db, user.username, "alerte", a.id, "ACQUITTEMENT", a.level)
    db.commit()
    return back("/alertes")


# ---------------------------------------------------------------- rapprochement Flexcube
@router.get("/rapprochement", response_class=HTMLResponse)
def recon_page(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    imports = db.scalars(select(MaintenanceImport).order_by(MaintenanceImport.imported_at.desc()).limit(30)).all()
    return render(request, "reconciliation.html", user, imports=imports)


@router.post("/rapprochement")
async def recon_upload(request: Request, fichier: UploadFile = File(...), reference_date: str = Form(""),
                       user: User = Depends(require(Role.CONTROLE, Role.OPS_CHECKER, Role.HEAD)),
                       db: Session = Depends(get_db)):
    content = await fichier.read()
    try:
        rows = reconciliation.parse_file(fichier.filename or "extraction.csv", content)
    except Exception as e:
        flash(request, f"Fichier illisible : {e}", "err")
        return back("/rapprochement")
    ref = date.fromisoformat(reference_date) if reference_date else date.today()
    imp = reconciliation.reconcile(db, rows, ref, fichier.filename or "extraction", user.username)
    audit.record(db, user.username, "rapprochement", imp.id, "IMPORT", f"{len(rows)} lignes – {fichier.filename}")
    db.commit()
    return back(f"/rapprochement/{imp.id}")


@router.get("/rapprochement/{iid}", response_class=HTMLResponse)
def recon_detail(iid: int, request: Request, status: str = "", user: User = Depends(current_user),
                 db: Session = Depends(get_db)):
    imp = db.get(MaintenanceImport, iid) or _404()
    lines = [l for l in imp.lines if not status or l.status.value == status]
    names = {c.cust_no: c.name for c in db.scalars(select(Client)).all()}
    return render(request, "recon_detail.html", user, imp=imp, lines=lines, status=status, names=names,
                  summary=reconciliation.summary(imp), statuses=list(ReconStatus))


@router.get("/rapprochement/{iid}/export")
def recon_export(iid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    imp = db.get(MaintenanceImport, iid) or _404()
    names = {c.cust_no: c.name for c in db.scalars(select(Client)).all()}
    memos = {m.id: m.reference for m in db.scalars(select(Memo)).all()}
    rows = [[l.cust_no, names.get(l.cust_no, ""), l.account_no, l.currency, l.raw_code, l.product_code, l.value,
             l.eff_date, l.expected_value, l.general_value, l.status.value, memos.get(l.memo_id, ""), l.shortfall,
             l.comment] for l in imp.lines]
    data = exports.to_xlsx("Rapprochement", ["CUST", "Client", "Compte", "Devise", "Code Flexcube", "Rubrique",
                                             "Valeur maintenue", "Date d'effet", "Valeur attendue", "Cond. générales",
                                             "Statut", "Mémo", "Manque à gagner annuel", "Commentaire"], rows)
    return _xlsx(data, f"rapprochement_{imp.reference_date}.xlsx")


# ---------------------------------------------------------------- retour aux conditions générales
@router.get("/retour-cg", response_class=HTMLResponse)
def retour_cg(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return render(request, "retour_cg.html", user, rows=alerts.return_to_general(db))


@router.get("/retour-cg/export")
def retour_cg_export(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = [[r["cust_no"], r["client"], r["account_no"], r["product"], r["flexcube"], r["current"], r["general"],
             r["unit"], r["memo"], r["expired_on"]] for r in alerts.return_to_general(db)]
    data = exports.to_xlsx("Retour CG", ["CUST", "Client", "Compte", "Rubrique", "Codes Flexcube", "Valeur actuelle",
                                         "Valeur à maintenir (CG)", "Unité", "Mémo échu", "Échu le"], rows)
    return _xlsx(data, "retour_conditions_generales.xlsx")


# ---------------------------------------------------------------- traçabilité et administration
@router.get("/audit", response_class=HTMLResponse)
def audit_log(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    logs = db.scalars(select(AuditLog).order_by(AuditLog.at.desc()).limit(500)).all()
    return render(request, "audit.html", user, logs=logs)


@router.get("/notifications", response_class=HTMLResponse)
def notifications(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    items = db.scalars(select(Notification).order_by(Notification.created_at.desc()).limit(300)).all()
    return render(request, "notifications.html", user, items=items)


@router.get("/admin", response_class=HTMLResponse)
def admin(request: Request, user: User = Depends(require(Role.ADMIN)), db: Session = Depends(get_db)):
    return render(request, "admin.html", user, users=db.scalars(select(User).order_by(User.username)).all(),
                  products=db.scalars(select(Product)).all(), roles=list(Role), segments=list(Segment))


@router.post("/admin/users")
def admin_user(request: Request, username: str = Form(...), full_name: str = Form(...), email: str = Form(""),
               role: Role = Form(...), segment: str = Form(""), password: str = Form(...),
               user: User = Depends(require(Role.ADMIN)), db: Session = Depends(get_db)):
    if db.scalar(select(User).where(User.username == username)):
        flash(request, "Identifiant déjà utilisé", "err")
    elif len(password) < 10:
        flash(request, "Mot de passe : 10 caractères minimum", "err")
    else:
        db.add(User(username=username, full_name=full_name, email=email, role=role,
                    segment=Segment(segment) if segment else None, password_hash=hash_password(password)))
        audit.record(db, user.username, "utilisateur", None, "CREATION", f"{username} ({role.value})")
        db.commit()
    return back("/admin")


@router.post("/admin/users/{uid}/toggle")
def admin_toggle(uid: int, user: User = Depends(require(Role.ADMIN)), db: Session = Depends(get_db)):
    u = db.get(User, uid) or _404()
    if u.id != user.id:
        u.active = not u.active
        audit.record(db, user.username, "utilisateur", u.id, "ACTIVATION" if u.active else "DESACTIVATION", u.username)
        db.commit()
    return back("/admin")


@router.post("/admin/products/{code}")
def admin_product(code: str, general_value: str = Form(...), flexcube_codes: str = Form(...),
                  user: User = Depends(require(Role.ADMIN)), db: Session = Depends(get_db)):
    p = db.get(Product, code) or _404()
    old = p.general_value
    p.general_value = float(general_value.replace(",", "."))
    p.flexcube_codes = flexcube_codes.upper()
    audit.record(db, user.username, "catalogue", None, "MAJ_CONDITION_GENERALE", f"{code} : {old} → {p.general_value}")
    db.commit()
    return back("/admin")


# ---------------------------------------------------------------- utilitaires
def _404():
    raise HTTPException(status_code=404, detail="Introuvable")


def _xlsx(data: bytes, name: str) -> Response:
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


async def _save_pdf(pdf: UploadFile) -> str:
    content = await pdf.read()
    if not content.startswith(b"%PDF"):
        raise HTTPException(status_code=400, detail="Le support doit être un PDF")
    if len(content) > 20 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="PDF trop volumineux (20 Mo maximum)")
    name = f"{utcnow():%Y%m%d}_{uuid.uuid4().hex}.pdf"
    (settings.upload_dir / name).write_bytes(content)
    return name
