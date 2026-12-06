"""Étape 60 — les messages répondus localement ne coûtent pas de quota.

Le prédicat is_local_only (api/chat.py) doit refléter EXACTEMENT la
couche conversation : salutations, aide, identité, accusés et
garde-fous → gratuits ; vraies questions sur les rapports → chemin
normal (quota). Ces tests verrouillent les deux côtés.
"""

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
from api.chat import is_local_only

_META = {
    "cosumar_2024": {
        "company": "COSUMAR", "company_normalized": "cosumar",
        "sector": "Agro", "year": "2024",
    },
    "cosumar_2025": {
        "company": "COSUMAR", "company_normalized": "cosumar",
        "sector": "Agro", "year": "2025",
    },
}


def setup_function():
    chat._scraper_meta = _META


def test_greetings_are_free():
    for message in ("Bonjour", "salut", "Hello!", "bonsoir à tous", "salam"):
        assert is_local_only(message), message


def test_help_and_identity_are_free():
    assert is_local_only("Que peux-tu faire ?")
    assert is_local_only("Qui es-tu ?")
    assert is_local_only("help")


def test_acknowledgements_are_free():
    assert is_local_only("ok")
    assert is_local_only("merci")


def test_guardrail_answers_are_free():
    # Répondu localement par le garde-fou « pas de conseil » :
    # aucun appel au modèle, donc aucun coût de quota.
    assert is_local_only("Should I buy COSUMAR shares?")


def test_real_questions_are_not_free():
    assert not is_local_only("Quel est le résultat net de COSUMAR en 2024 ?")
    assert not is_local_only("Compare le chiffre d'affaires de MANAGEM et COSUMAR")
    assert not is_local_only("Présente-moi Attijariwafa en 2023")


def test_empty_message_is_not_free():
    assert not is_local_only("")
    assert not is_local_only("   ")
