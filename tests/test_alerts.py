from datetime import date, timedelta

from sqlalchemy import select

from app.models import Alert, Client, Memo, MemoStatus, Notification
from app.services import alerts


def test_levels():
    assert alerts.current_level(120) is None
    assert alerts.current_level(90) == "J-90"
    assert alerts.current_level(45) == "J-60"
    assert alerts.current_level(30) == "J-30"
    assert alerts.current_level(15) == "ESCALADE"
    assert alerts.current_level(0) == "ESCALADE"
    assert alerts.current_level(-1) == "EXPIRE"


def test_run_is_idempotent_and_expires(db):
    rep = alerts.run(db)
    # 5 mémos de démo : 25 j (J-30), 80 j (J-90), 10 j (ESCALADE), -40 j (EXPIRE), 200 j (rien)
    assert rep.checked == 5
    assert rep.alerts_created == 4
    assert rep.expired == 1
    again = alerts.run(db)
    assert again.alerts_created == 0
    levels = sorted(a.level for a in db.scalars(select(Alert)).all())
    assert levels == ["ESCALADE", "EXPIRE", "J-30", "J-90"]
    delta = db.scalar(select(Client).where(Client.cust_no == "430100004"))
    assert delta.memos[0].status == MemoStatus.ECHU


def test_escalation_reaches_internal_control(db):
    alerts.run(db)
    esc = db.scalar(select(Alert).where(Alert.level == "ESCALADE"))
    assert "controle@banque.local" in esc.recipients
    assert "rm.ccb@banque.local" in esc.recipients
    assert db.scalar(select(Notification).where(Notification.subject.like("[ESCALADE%")))


def test_return_to_general_lists_expired_conditions(db):
    alerts.run(db)
    rows = alerts.return_to_general(db)
    assert {r["product"] for r in rows} == {"GNHD", "CMD2"}
    gnhd = next(r for r in rows if r["product"] == "GNHD")
    assert gnhd["general"] == 0.6 and gnhd["current"] == 0.25


def test_new_level_after_time_passes(db):
    alerts.run(db)
    memo = db.scalar(select(Memo).join(Client).where(Client.cust_no == "430100002"))
    later = date.today() + timedelta(days=memo.days_left(date.today()) - 50)
    rep = alerts.run(db, today=later)
    assert db.scalar(select(Alert).where(Alert.memo_id == memo.id, Alert.level == "J-60"))
    assert rep.alerts_created >= 1
