# Ce que ce fichier vérifie : la devinette de société dans le chat
# ne confond plus un MOT COMMUN avec un nom de société. Le cas
# réel : « Quel est le capital de CIH en 2021 ? » partait chez
# ARADEI CAPITAL, parce que le mot « capital » était enregistré
# comme alias d'Aradei. Correctif : « capital »/« holding » sont
# des mots communs exclus, et tout alias partagé par plusieurs
# sociétés est écarté de l'index.
#
# Astuce technique : api.chat importe chromadb et openai, lourds
# et inutiles pour cette logique — on les remplace par des
# coquilles vides avant l'import, le test reste rapide partout.

"""
Unit tests for api.chat — company resolution ambiguity guard.
"""
import sys
import types

class _Stub(types.ModuleType):
    """Coquille : tout attribut demandé existe (annotations…)."""

    def __getattr__(self, name):
        return object


sys.modules.setdefault("chromadb", _Stub("chromadb"))
_openai = _Stub("openai")
_openai.OpenAI = object
sys.modules.setdefault("openai", _openai)

import pytest

from api import chat

FAKE_META = {
    "cih_bank_2021": {"company": "CIH BANK", "company_normalized": "cih_bank"},
    "aradei_capital_2021": {
        "company": "ARADEI CAPITAL",
        "company_normalized": "aradei_capital",
    },
    "cdg_capital_2021": {
        "company": "CDG CAPITAL",
        "company_normalized": "cdg_capital",
    },
    "cosumar_2021": {"company": "COSUMAR", "company_normalized": "cosumar"},
}


@pytest.fixture()
def index(monkeypatch):
    built = chat._build_company_index(FAKE_META)
    monkeypatch.setattr(chat, "_COMPANY_INDEX", built)
    return built


class TestCompanyResolution:
    def test_capital_is_not_an_alias(self, index):
        assert "capital" not in index

    def test_cih_question_resolves_to_cih(self, index):
        assert (
            chat._resolve_company("Quel est le capital de CIH en 2021 ?", None)
            == "cih_bank"
        )

    def test_aradei_question_resolves_via_its_name(self, index):
        assert (
            chat._resolve_company("Quel est le capital d'Aradei en 2021 ?", None)
            == "aradei_capital"
        )

    def test_explicit_company_wins(self, index):
        assert chat._resolve_company("Quel est le capital ?", "cosumar") == "cosumar"
