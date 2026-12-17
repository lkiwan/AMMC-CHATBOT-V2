# Étape 91 : compte illimité sans être admin, identifiant sans @.
#
# Omar veut un compte pour son encadrant : identifiant
# « pr.bouhadi » (pas d'e-mail), mot de passe court, questions
# sans limite quotidienne — créé à la main en base, jamais par
# l'inscription publique (qui garde ses validations). Ce fichier
# vérifie : l'illimité ne rencontre jamais QuotaExceeded, le
# compte normal garde ses 5 messages, et la connexion accepte
# un identifiant sans @ inséré directement en base.

import sys
import types


class _Stub(types.ModuleType):
    def __getattr__(self, name):
        return object


for _name in ("chromadb", "pytesseract"):
    sys.modules.setdefault(_name, _Stub(_name))

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from api import auth
from db.models import Base, User


@pytest.fixture()
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    session.add_all([
        # Inséré directement, comme le fera le SQL serveur :
        # identifiant sans @, mot de passe de 4 caractères,
        # illimité — l'inscription publique refuserait les trois.
        User(id=1, full_name="Pr. Bouhadi", email="pr.bouhadi",
             password_hash=auth.hash_password("2026"),
             quota_unlimited=True),
        User(id=2, full_name="Normal User", email="normal@test.ma",
             password_hash=auth.hash_password("password123")),
    ])
    session.commit()
    yield session
    session.close()


def _user(db, uid):
    return db.query(User).filter(User.id == uid).first()


class TestQuotaIllimite:
    def test_illimite_jamais_bloque(self, db):
        user = _user(db, 1)
        for _ in range(50):
            assert auth.consume_message(db, user) == \
                auth.UNLIMITED_QUOTA_LEFT
        assert auth.quota_left(db, user) == auth.UNLIMITED_QUOTA_LEFT

    def test_normal_toujours_cinq(self, db):
        user = _user(db, 2)
        assert auth.quota_left(db, user) == 5
        for expected in (4, 3, 2, 1, 0):
            assert auth.consume_message(db, user) == expected
        with pytest.raises(auth.QuotaExceeded):
            auth.consume_message(db, user)
        assert auth.quota_left(db, user) == 0

    def test_payloads_exposent_le_flag(self, db):
        assert auth.public_user(_user(db, 1))["quota_unlimited"] is True
        assert auth.public_user(_user(db, 2))["quota_unlimited"] is False
        rows = {u["email"]: u for u in auth.admin_users(db)["users"]}
        assert rows["pr.bouhadi"]["quota_unlimited"] is True
        assert rows["pr.bouhadi"]["quota_left_today"] == \
            auth.UNLIMITED_QUOTA_LEFT
        assert rows["normal@test.ma"]["quota_unlimited"] is False
        assert rows["normal@test.ma"]["quota_left_today"] == 5


class TestIdentifiantSansArobase:
    def test_connexion_identifiant(self, db):
        user = auth.login(db, "pr.bouhadi", "2026")
        assert user.id == 1
        assert user.token  # jeton de session neuf

    def test_connexion_casse_et_espaces(self, db):
        user = auth.login(db, "  Pr.Bouhadi ", "2026")
        assert user.id == 1

    def test_mauvais_mot_de_passe_refuse(self, db):
        with pytest.raises(auth.AuthError):
            auth.login(db, "pr.bouhadi", "2027")

    def test_inscription_publique_inchangee(self, db):
        # Le contournement est réservé à l'insertion manuelle :
        # signup refuse toujours identifiant sans @ et mot de
        # passe court.
        with pytest.raises(auth.AuthError):
            auth.signup(db, "Pr. Bouhadi", "pr.bouhadi2", "2026")
