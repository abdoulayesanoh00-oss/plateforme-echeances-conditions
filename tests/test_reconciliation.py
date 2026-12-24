from datetime import date
from pathlib import Path

from app.models import ReconStatus
from app.services import alerts, reconciliation

SAMPLE = Path(__file__).resolve().parent.parent / "samples" / "extraction_flexcube_exemple.csv"


def _run(db):
    alerts.run(db)  # fait passer le mémo DELTA (échu) au statut ECHU
    rows = reconciliation.parse_file(SAMPLE.name, SAMPLE.read_bytes())
    return reconciliation.reconcile(db, rows, date.today(), SAMPLE.name, "test")


def test_parse_and_latest_only():
    rows = reconciliation.parse_file(SAMPLE.name, SAMPLE.read_bytes())
    assert len(rows) == 13
    latest = reconciliation.latest_only(rows)
    beta = [r for r in latest if r.account_no == "7300000011"]
    assert len(beta) == 1 and beta[0].value == 0.8


def test_statuses(db):
    imp = _run(db)
    st = {(l.account_no, l.raw_code): l for l in imp.lines}
    assert st[("7300000001", "CSTF")].status == ReconStatus.CONFORME
    assert st[("7300000001", "ODIN")].status == ReconStatus.CONFORME
    loc = st[("7300000002", "LBOS_FRSYS")]
    assert loc.product_code == "TRF_LOC" and loc.status == ReconStatus.NON_CONFORME and loc.expected_value == 0.25
    assert loc.shortfall == round((0.25 - 0.05) / 100 * 10_000_000_000)
    assert st[("7300000011", "CSTF")].status == ReconStatus.CONFORME
    assert st[("7300000021", "CSTF")].status == ReconStatus.CONDITIONS_GENERALES
    assert st[("7300000031", "GNHD")].status == ReconStatus.MEMO_EXPIRE
    assert st[("7300000031", "GNHD")].shortfall == round((0.6 - 0.25) / 100 * 50_000_000_000)
    assert st[("7300000031", "CMD2")].status == ReconStatus.CONDITIONS_GENERALES
    assert st[("7300000041", "LBOS_FRSYS")].product_code == "SYSTAC"
    assert st[("7300000041", "LBOS_FRSYS")].status == ReconStatus.CONFORME
    assert st[("7300000041", "RTGS_COMM")].status == ReconStatus.CONFORME
    assert st[("7300000042", "LBOS_FRSYS")].status == ReconStatus.SANS_SUPPORT
    assert st[("7399999999", "CSTF")].status == ReconStatus.SANS_SUPPORT
    assert st[("7300000001", "XYZ1")].status == ReconStatus.PRODUIT_INCONNU


def test_summary(db):
    s = reconciliation.summary(_run(db))
    assert s["SANS_SUPPORT"]["lines"] == 2
    assert s["CONFORME"]["lines"] == 5
