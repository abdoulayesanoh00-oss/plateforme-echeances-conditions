import os
import tempfile
from pathlib import Path

_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{Path(_tmp) / 'test.db'}"
os.environ["UPLOAD_DIR"] = str(Path(_tmp) / "uploads")
os.environ["ENABLE_SCHEDULER"] = "0"
os.environ["SEED_DEMO"] = "1"
os.environ["API_KEY"] = "test-key"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.database import Base, SessionLocal, engine, init_db  # noqa: E402
from app.seed import seed_demo, seed_reference  # noqa: E402


@pytest.fixture()
def db():
    Base.metadata.drop_all(bind=engine)
    init_db()
    s = SessionLocal()
    seed_reference(s)
    seed_demo(s)
    yield s
    s.close()


@pytest.fixture()
def client(db):
    from app.main import app

    with TestClient(app) as c:
        yield c


def login(c, username, password="Demo2026!"):
    r = c.post("/login", data={"username": username, "password": password}, follow_redirects=False)
    assert r.status_code == 303
    return c
