"""Authentification (mots de passe PBKDF2) et contrôle d'accès par rôle."""
from __future__ import annotations

import hashlib
import hmac
import os

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from .database import get_db
from .models import Role, User

ITERATIONS = 240_000


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
    return f"pbkdf2${ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, iterations, salt, digest = stored.split("$")
    except ValueError:
        return False
    candidate = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iterations))
    return hmac.compare_digest(candidate.hex(), digest)


class NotAuthenticated(Exception):
    """Levée quand aucune session valide n'existe ; redirige vers /login."""


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    uid = request.session.get("uid")
    user = db.get(User, uid) if uid else None
    if not user or not user.active:
        raise NotAuthenticated()
    return user


def require(*roles: Role):
    """Dépendance FastAPI : autorise uniquement les rôles listés (ADMIN toujours autorisé)."""

    def checker(user: User = Depends(current_user)) -> User:
        if user.role != Role.ADMIN and user.role not in roles:
            raise HTTPException(status_code=403, detail="Action non autorisée pour votre rôle")
        return user

    return checker


# Rôles habilités à créer ou modifier le référentiel
EDITORS = (Role.RM, Role.HEAD, Role.CONTROLE)
