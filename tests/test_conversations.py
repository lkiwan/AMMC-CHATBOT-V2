# Ce que ce fichier vérifie : l'Étape Conversations côté
# serveur (api/auth.py). Avant : une ligne d'historique par
# échange, aucun fil stocké, et la suppression d'un élément
# n'existait que côté affichage (il réapparaissait au
# rechargement). Maintenant : une conversation = une ligne,
# mise à jour à chaque échange, avec son fil complet ; la
# suppression par élément est réelle et ne touche jamais
# le compte d'un autre.

import sys
import types


# chromadb et pytesseract ne sont pas installés dans
# l'environnement de test : de faux modules suffisent.
class _Stub(types.ModuleType):
    def __getattr__(self, name):
        return object


for _name in ("chromadb", "pytesseract"):
    sys.modules.setdefault(_name, _Stub(_name))

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from api import auth
from db.models import Base, ChatHistory, User


@pytest.fixture()
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    session = factory()
    session.add_all([
        User(id=1, full_name="Omar Test", email="omar@test.ma",
             password_hash="x"),
        User(id=2, full_name="Autre", email="autre@test.ma",
             password_hash="x"),
    ])
    session.commit()
    yield session
    session.close()


def _user(db, uid=1):
    return db.query(User).filter(User.id == uid).first()


class TestConversations:
    def test_meme_conversation_une_seule_ligne(self, db):
        user = _user(db)
        auth.add_history(
            db, user, "Q1 ?", "R1.", "COSUMAR", "2024", [],
            conversation_id="conv-1",
            thread=[{"role": "user", "content": "Q1 ?"},
                    {"role": "assistant", "content": "R1."}])
        db.commit()
        auth.add_history(
            db, user, "Q2 ?", "R2.", "COSUMAR", "2024", [],
            conversation_id="conv-1",
            thread=[{"role": "user", "content": "Q1 ?"},
                    {"role": "assistant", "content": "R1."},
                    {"role": "user", "content": "Q2 ?"},
                    {"role": "assistant", "content": "R2."}])
        db.commit()
        assert db.query(ChatHistory).count() == 1
        items = auth.get_history(db, user)
        assert len(items) == 1
        item = items[0]
        # Le dernier échange fait foi pour la paire affichée…
        assert item["question"] == "Q2 ?"
        assert item["conversationId"] == "conv-1"
        assert item["id"] is not None
        # …et le fil complet est là pour « Continuer ».
        assert [m["content"] for m in item["thread"]] == [
            "Q1 ?", "R1.", "Q2 ?", "R2."]

    def test_sans_identifiant_une_ligne_par_echange(self, db):
        # Anciens clients : comportement d'origine préservé.
        user = _user(db)
        auth.add_history(db, user, "Q1 ?", "R1.")
        auth.add_history(db, user, "Q2 ?", "R2.")
        db.commit()
        items = auth.get_history(db, user)
        assert len(items) == 2
        # Sans fil stocké, la paire seule est synthétisée.
        assert items[0]["thread"][0]["content"] == "Q1 ?"
        assert items[0]["conversationId"] is None

    def test_deux_conversations_distinctes(self, db):
        user = _user(db)
        auth.add_history(db, user, "Q A ?", "R A.", conversation_id="a",
                         thread=[])
        auth.add_history(db, user, "Q B ?", "R B.", conversation_id="b",
                         thread=[])
        db.commit()
        assert db.query(ChatHistory).count() == 2

    def test_suivi_sans_societe_nefface_pas_le_badge(self, db):
        # Un échange de suivi sans société ni année (réponse
        # sans source, aucune sélection) ne doit pas effacer
        # la société déjà connue de la conversation.
        user = _user(db)
        auth.add_history(db, user, "Q1 ?", "R1.", "COSUMAR", "2024", [],
                         conversation_id="conv-9",
                         thread=[{"role": "user", "content": "Q1 ?"}])
        db.commit()
        auth.add_history(db, user, "Et alors ?", "Suite.", None, None, [],
                         conversation_id="conv-9",
                         thread=[{"role": "user", "content": "Q1 ?"}])
        db.commit()
        item = auth.get_history(db, user)[0]
        assert item["companyName"] == "COSUMAR"
        assert item["year"] == "2024"


class TestSuppressionParElement:
    def test_suppression_reelle(self, db):
        user = _user(db)
        auth.add_history(db, user, "Q ?", "R.", conversation_id="c1",
                         thread=[])
        db.commit()
        item_id = auth.get_history(db, user)[0]["id"]
        assert auth.delete_history_item(db, user, item_id) is True
        db.commit()
        assert auth.get_history(db, user) == []

    def test_jamais_le_compte_dun_autre(self, db):
        owner, other = _user(db, 1), _user(db, 2)
        auth.add_history(db, owner, "Q ?", "R.", conversation_id="c1",
                         thread=[])
        db.commit()
        item_id = auth.get_history(db, owner)[0]["id"]
        assert auth.delete_history_item(db, other, item_id) is False
        db.commit()
        assert len(auth.get_history(db, owner)) == 1

    def test_element_inconnu(self, db):
        assert auth.delete_history_item(db, _user(db), 99999) is False
