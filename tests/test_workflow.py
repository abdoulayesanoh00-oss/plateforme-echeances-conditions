from datetime import date

import pytest
from sqlalchemy import select

from app.models import Client, DomiciliationCheck, Memo, MemoStatus, RenewalStatus, User
from app.services import workflow


def u(db, name):
    return db.scalar(select(User).where(User.username == name))


def memo_of(db, cust):
    return db.scalar(select(Memo).join(Client).where(Client.cust_no == cust))


def test_full_renewal_with_maker_checker(db):
    memo = memo_of(db, "430100002")  # pas d'engagement de domiciliation
    req = workflow.propose(db, memo, u(db, "rm.cib"), [{"product_code": "TRF_INT", "value": 0.8}], 12, "Client stratégique")
    with pytest.raises(workflow.WorkflowError):
        workflow.transition(db, req, "valider", u(db, "head.cib"))  # étape sautée
    with pytest.raises(workflow.WorkflowError):
        workflow.transition(db, req, "analyser", u(db, "finance"))  # analyse vide
    workflow.transition(db, req, "analyser", u(db, "finance"), profitability_note="PNB > coût")
    with pytest.raises(workflow.WorkflowError):
        workflow.transition(db, req, "approuver", u(db, "rm.cib"))
    workflow.transition(db, req, "valider", u(db, "head.cib"))
    workflow.transition(db, req, "approuver", u(db, "dg"))
    new = db.get(Memo, req.new_memo_id)
    assert new.status == MemoStatus.BROUILLON and new.effective_date > memo.expiry_date
    workflow.transition(db, req, "saisir", u(db, "ops.maker"))
    admin = u(db, "admin")
    req.maker_id = admin.id
    with pytest.raises(workflow.WorkflowError):  # même personne que la saisie
        workflow.transition(db, req, "verifier", admin)
    req.maker_id = u(db, "ops.maker").id
    workflow.transition(db, req, "verifier", u(db, "ops.checker"))
    assert req.status == RenewalStatus.CLOTURE
    assert new.status == MemoStatus.EN_VIGUEUR and memo.status == MemoStatus.RENOUVELE
    assert new.conditions[0].approved_value == 0.8


def test_domiciliation_gate(db):
    memo = memo_of(db, "430100001")  # engagement 60 %
    req = workflow.propose(db, memo, u(db, "rm.cib"), [{"product_code": "TRF_INT", "value": 0.3}], 12, "x")
    workflow.transition(db, req, "analyser", u(db, "finance"), profitability_note="ok")
    with pytest.raises(workflow.WorkflowError, match="mesurer"):
        workflow.transition(db, req, "valider", u(db, "head.cib"))
    db.add(DomiciliationCheck(memo_id=memo.id, period="2025", turnover=1000, flows=400, created_by="t"))
    db.commit()
    with pytest.raises(workflow.WorkflowError, match="dérogation"):
        workflow.transition(db, req, "valider", u(db, "head.cib"))
    workflow.transition(db, req, "valider", u(db, "head.cib"), comment="Dérogation : plan de rapatriement des flux")
    assert req.measured_domiciliation == pytest.approx(40.0)


def test_single_open_request_and_reject(db):
    memo = memo_of(db, "430100005")
    req = workflow.propose(db, memo, u(db, "rm.ccb"), [{"product_code": "TRF_INT", "value": 0.75}], 12, "x")
    with pytest.raises(workflow.WorkflowError, match="déjà en cours"):
        workflow.propose(db, memo, u(db, "rm.ccb"), [{"product_code": "TRF_INT", "value": 0.75}], 12, "x")
    with pytest.raises(workflow.WorkflowError, match="motif"):
        workflow.transition(db, req, "rejeter", u(db, "head.ccb"))
    workflow.transition(db, req, "rejeter", u(db, "head.ccb"), comment="Volumes insuffisants")
    assert req.status == RenewalStatus.REJETE


def test_add_months():
    assert workflow.add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert workflow.add_months(date(2026, 11, 15), 12) == date(2027, 11, 15)
