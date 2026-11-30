"""La connexion à PostgreSQL — le moteur et les sessions.

Deux objets sortent de ce fichier :
- engine : la connexion permanente à la base, réglée avec un
  « pool » : 5 connexions gardées prêtes, jusqu'à 10 de plus en
  débordement, et pool_pre_ping (chaque connexion est testée
  avant usage — une connexion morte pendant la nuit est remplacée
  au lieu de faire échouer la première requête du matin).
- SessionLocal : l'usine à sessions. Une session = un temps de
  travail avec la base : on lit, on écrit, puis on valide
  (commit) ou on annule tout (rollback).

get_db() est la façon propre d'utiliser une session : il la
ferme toujours, valide si tout s'est bien passé, et annule tout
si une erreur survient — rien ne reste à moitié écrit.

L'adresse de la base vient de config.py (DATABASE_URL, donc du
.env de la machine) — aucun mot de passe n'est écrit ici.
"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Generator

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from config import DATABASE_URL

engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True,
    pool_size=5,
    max_overflow=10,
    echo=False,
)

SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)


@contextmanager
def get_db() -> Generator[Session, None, None]:
    """Donne une session et la referme toujours proprement :
    commit à la fin si tout va bien, rollback si une erreur survient."""
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def check_connection() -> bool:
    """La base répond-elle ? (une mini-requête « SELECT 1 »)"""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


def check_schema() -> bool:
    """Les tables existent-elles ? (les migrations ont-elles été
    appliquées ?) On le prouve en lisant une ligne de companies."""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1 FROM companies LIMIT 1"))
        return True
    except Exception:
        return False
