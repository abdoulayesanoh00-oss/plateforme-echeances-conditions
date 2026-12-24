"""Envoi des notifications : SMTP si configuré, sinon journalisation dans la boîte d'envoi."""
from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage

from sqlalchemy.orm import Session

from ..config import settings
from ..models import Notification

log = logging.getLogger("pec.notifier")


def send(db: Session, recipients: list[str], subject: str, body: str) -> Notification:
    recipients = sorted({r for r in recipients if r})
    channel = "LOG"
    if settings.smtp_host and recipients:
        msg = EmailMessage()
        msg["From"] = settings.smtp_from
        msg["To"] = ", ".join(recipients)
        msg["Subject"] = subject
        msg.set_content(body)
        try:
            with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20) as smtp:
                smtp.starttls()
                if settings.smtp_user:
                    smtp.login(settings.smtp_user, settings.smtp_password)
                smtp.send_message(msg)
            channel = "EMAIL"
        except Exception as exc:  # la plateforme ne doit pas s'arrêter si le SMTP est indisponible
            log.error("Échec SMTP (%s) : message conservé dans la boîte d'envoi", exc)
            channel = "ECHEC_SMTP"
    note = Notification(to=", ".join(recipients), subject=subject, body=body, channel=channel)
    db.add(note)
    log.info("[%s] %s -> %s", channel, subject, note.to)
    return note
