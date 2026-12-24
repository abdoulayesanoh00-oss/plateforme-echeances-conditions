from pathlib import Path

from .conftest import login

SAMPLE = Path(__file__).resolve().parent.parent / "samples" / "extraction_flexcube_exemple.csv"


def test_login_required(client):
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login")
    assert client.get("/api/memos").status_code == 401


def test_pages_render(client):
    login(client, "admin")
    for url in ["/", "/memos", "/clients", "/clients/1", "/memos/1", "/renouvellements", "/alertes",
                "/rapprochement", "/retour-cg", "/audit", "/notifications", "/admin", "/memos/new?client_id=1"]:
        r = client.get(url)
        assert r.status_code == 200, url


def test_role_restriction(client):
    login(client, "audit")
    assert client.post("/alertes/executer").status_code == 403
    assert client.get("/admin").status_code == 403


def test_end_to_end_reconciliation_and_exports(client):
    login(client, "controle")
    assert client.post("/alertes/executer", follow_redirects=False).status_code == 303
    r = client.post("/rapprochement", files={"fichier": (SAMPLE.name, SAMPLE.read_bytes(), "text/csv")},
                    follow_redirects=False)
    assert r.status_code == 303
    page = client.get(r.headers["location"])
    assert "SANS_SUPPORT" in page.text and "MEMO_EXPIRE" in page.text
    x = client.get(r.headers["location"] + "/export")
    assert x.headers["content-type"].startswith("application/vnd.openxmlformats")
    assert client.get("/retour-cg/export").status_code == 200
    assert client.get("/memos/export").status_code == 200


def test_memo_creation_with_pdf(client):
    login(client, "rm.cib")
    pdf = b"%PDF-1.4\n%test\n"
    r = client.post("/memos", data={"client_id": 2, "reference": "EGN/CIB/999/2026", "doc_type": "OFFRE",
                                    "approval_date": "2026-12-01", "effective_date": "2027-01-01",
                                    "expiry_date": "2027-12-31", "product_1": "TRF_INT", "value_1": "0,8",
                                    "base_1": "1000000000"},
                    files={"pdf": ("memo.pdf", pdf, "application/pdf")}, follow_redirects=False)
    assert r.status_code == 303
    detail = client.get(r.headers["location"])
    assert "EGN/CIB/999/2026" in detail.text and "ouvrir" in detail.text
    assert client.get(r.headers["location"] + "/pdf").content == pdf


def test_api_with_key(client):
    r = client.get("/api/dashboard", headers={"X-API-Key": "test-key"})
    assert r.status_code == 200 and r.json()["conditions_actives"] == 5
    r = client.post("/api/alertes/executer", headers={"X-API-Key": "test-key"})
    assert r.json()["memos_echus"] == 1
    r = client.get("/api/memos?horizon_days=30", headers={"X-API-Key": "test-key"})
    assert {m["cust_no"] for m in r.json()} >= {"430100001", "430100003"}
