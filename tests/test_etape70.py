"""Étape 70 — un suivi complétable n'est plus intercepté par
la couche conversation.

Le défaut prouvé en direct (6 décembre 2026, captures d'Omar) :
après « Quel est le chiffre d'affaires de CIH Bank en 2021 ? »,
le suivi « 2022 » recevait « Pour l'année 2022, que
voulez-vous savoir ? » et « et CIH ? » recevait « Pouvez-vous
préciser ? » — alors que le contexte calculé par le serveur
contenait déjà la question complète transformée. La couche
conversation jugeait le message SEUL, sans l'historique, et
répondait avant le vrai chemin. Maintenant : si le message
nomme un emplacement (année, société, indicateur) et que
l'historique fournit un cadre (société + indicateur), la
couche laisse passer. Sans cadre, rien ne change."""

import sys
import types as _types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

for _name in ("chromadb", "openai", "pytesseract"):
    if _name not in sys.modules:
        _stub = _types.ModuleType(_name)
        _stub.__getattr__ = lambda _attr: object
        sys.modules[_name] = _stub

import api.chat as chat

_META = {
    "cosumar_2024": {
        "company": "COSUMAR", "company_normalized": "cosumar",
        "sector": "Agro", "year": "2024",
    },
    "cih_bank_2021": {
        "company": "CIH Bank", "company_normalized": "cih_bank",
        "sector": "Banques", "year": "2021",
    },
    "cih_bank_2025": {
        "company": "CIH Bank", "company_normalized": "cih_bank",
        "sector": "Banques", "year": "2025",
    },
}


def _setup(monkeypatch):
    monkeypatch.setattr(chat, "_scraper_meta", _META)
    monkeypatch.setattr(chat, "_COMPANY_INDEX", None)


FRAME_CIH = [
    {"role": "user", "content": "Quel est le chiffre d'affaires de CIH Bank en 2021 ?"},
    {"role": "assistant", "content": "Le chiffre d'affaires de CIH Bank en 2021 est de 458 996."},
]

FRAME_COSUMAR = [
    {"role": "user", "content": "Quel est le chiffre d'affaires de COSUMAR en 2024 ?"},
    {"role": "assistant", "content": "Le chiffre d'affaires de COSUMAR en 2024 est de 10 238,6 millions de MAD."},
]


def test_bare_year_followup_passes(monkeypatch):
    """LE cas d'Omar : « 2022 » après une vraie question part
    dans le vrai chemin (transformation), plus de demande de
    précision."""
    _setup(monkeypatch)
    assert chat._conversation_reply("2022", FRAME_CIH) is None


def test_named_company_followup_passes(monkeypatch):
    _setup(monkeypatch)
    assert chat._conversation_reply("et CIH ?", FRAME_COSUMAR) is None


def test_named_metric_followup_passes(monkeypatch):
    _setup(monkeypatch)
    assert chat._conversation_reply("et le résultat net ?", FRAME_CIH) is None


def test_bare_year_without_frame_still_asks(monkeypatch):
    """Sans conversation à compléter, une année seule reste
    une demande de précision (Étape 33 inchangée)."""
    _setup(monkeypatch)
    reply = chat._conversation_reply("2022")
    assert reply is not None and "que voulez-vous savoir" in reply


def test_named_company_without_frame_still_asks(monkeypatch):
    _setup(monkeypatch)
    reply = chat._conversation_reply("et CIH ?")
    assert reply is not None and "préciser" in reply


def test_greeting_with_frame_stays_local(monkeypatch):
    _setup(monkeypatch)
    assert chat._conversation_reply("bonjour", FRAME_CIH) is not None
    assert chat._conversation_reply("merci", FRAME_CIH) is not None


def test_future_year_guardrail_beats_followup(monkeypatch):
    """Le garde-fou année future passe AVANT le secours des
    suivis : « 2027 » reçoit la vérité sur le corpus, pas une
    transformation."""
    _setup(monkeypatch)
    reply = chat._conversation_reply("2027", FRAME_CIH)
    assert reply is not None and "2025" in reply


def test_definition_request_is_not_a_followup(monkeypatch):
    _setup(monkeypatch)
    assert chat._is_followup("c'est quoi le résultat net ?", FRAME_CIH) is False


def test_followup_consumes_quota_unlike_greeting(monkeypatch):
    """is_local_only voit l'historique : le suivi coûte un
    message (il produit une vraie réponse), la salutation non."""
    _setup(monkeypatch)
    assert chat.is_local_only("et CIH ?", FRAME_COSUMAR) is False
    assert chat.is_local_only("bonjour", FRAME_COSUMAR) is True
    assert chat.is_local_only("et CIH ?") is True  # sans historique : ancien comportement
