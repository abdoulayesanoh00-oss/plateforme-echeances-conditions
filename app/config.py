"""Configuration de la plateforme, lue depuis les variables d'environnement."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _list(name: str, default: str) -> list[int]:
    return [int(x) for x in os.getenv(name, default).split(",") if x.strip()]


@dataclass(frozen=True)
class Settings:
    app_name: str = os.getenv("APP_NAME", "Plateforme de suivi des échéances – Conditions particulières")
    database_url: str = os.getenv("DATABASE_URL", f"sqlite:///{BASE_DIR / 'data' / 'pec.db'}")
    secret_key: str = os.getenv("SECRET_KEY", "change-me-en-production")
    upload_dir: Path = Path(os.getenv("UPLOAD_DIR", str(BASE_DIR / "uploads")))
    # Paliers d'alerte (jours avant échéance) et palier d'escalade au Contrôle interne
    alert_days: list[int] = field(default_factory=lambda: _list("ALERT_DAYS", "90,60,30"))
    escalation_day: int = int(os.getenv("ESCALATION_DAY", "15"))
    # Notifications e-mail : si SMTP_HOST est vide, les messages sont journalisés uniquement
    smtp_host: str = os.getenv("SMTP_HOST", "")
    smtp_port: int = int(os.getenv("SMTP_PORT", "587"))
    smtp_user: str = os.getenv("SMTP_USER", "")
    smtp_password: str = os.getenv("SMTP_PASSWORD", "")
    smtp_from: str = os.getenv("SMTP_FROM", "echeances@banque.local")
    control_email: str = os.getenv("CONTROL_EMAIL", "controle.interne@banque.local")
    # Heure du traitement quotidien des alertes (UTC)
    daily_job_hour: int = int(os.getenv("DAILY_JOB_HOUR", "6"))
    enable_scheduler: bool = os.getenv("ENABLE_SCHEDULER", "1") == "1"


settings = Settings()
settings.upload_dir.mkdir(parents=True, exist_ok=True)
(BASE_DIR / "data").mkdir(parents=True, exist_ok=True)
