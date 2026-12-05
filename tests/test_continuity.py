"""Étape 42 — la continuité de la conversation : un suivi
(« et en 2022 ? », « et son BFR ? ») hérite de la société et
de l'année de la question précédente."""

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
    "cosumar_2021": {
        "company": "COSUMAR", "company_normalized": "cosumar",
        "sector": "Agro", "year": "2021",
    },
    "cih_bank_2021": {
        "company": "CIH Bank", "company_normalized": "cih_bank",
        "sector": "Banques", "year": "2021",
    },
}


def _setup(monkeypatch):
    monkeypatch.setattr(chat, "_scraper_meta", _META)
    monkeypatch.setattr(chat, "_COMPANY_INDEX", None)


HISTORY = [
    {"role": "user", "content": "Quel est le chiffre d'affaires de COSUMAR en 2021 ?"},
    {"role": "assistant", "content": "Le chiffre d'affaires de COSUMAR en 2021 est de 9 112,5 millions de MAD."},
]


def test_history_context_reads_last_user_question(monkeypatch):
    _setup(monkeypatch)
    comp, yr, metric = chat._history_context(HISTORY)
    assert comp == "cosumar"
    assert yr == "2021"
    assert metric == "revenue"


def test_followup_year_written_company_inherited(monkeypatch):
    _setup(monkeypatch)
    comp, yr, _m = chat._effective_context("Et en 2022 ?", None, None, HISTORY)
    assert comp == "cosumar"  # héritée
    assert yr == "2022"       # écrite dans le suivi : elle gagne


def test_followup_company_and_year_inherited(monkeypatch):
    _setup(monkeypatch)
    comp, yr, _m = chat._effective_context("Et son BFR ?", None, None, HISTORY)
    assert comp == "cosumar"
    assert yr == "2021"


def test_new_company_in_followup_wins(monkeypatch):
    _setup(monkeypatch)
    comp, yr, _m = chat._effective_context(
        "Et pour CIH Bank en 2023 ?", None, None, HISTORY)
    assert comp == "cih_bank"
    assert yr == "2023"


def test_sidebar_is_last_resort(monkeypatch):
    _setup(monkeypatch)
    comp, yr, _m = chat._effective_context("Quel est le résultat net ?", "cih_bank", "2024", [])
    assert comp == "cih_bank"
    assert yr == "2024"


def test_no_history_no_context(monkeypatch):
    _setup(monkeypatch)
    assert chat._history_context([]) == (None, None, None)
    assert chat._history_context(None) == (None, None, None)


CHAIN = [
    {"role": "user", "content": "Quel est le chiffre d'affaires de COSUMAR en 2021 ?"},
    {"role": "assistant", "content": "9 112,5 millions de MAD."},
    {"role": "user", "content": "Et en 2022 ?"},
    {"role": "assistant", "content": "…"},
]


def test_chain_company_found_two_messages_back(monkeypatch):
    # Le cas réel du 5 décembre : après « Et en 2022 ? » (année
    # sans société), « Et son résultat net ? » doit retrouver
    # COSUMAR deux messages plus haut — et l'année 2022.
    _setup(monkeypatch)
    comp, yr, _m = chat._effective_context(
        "Et son résultat net ?", None, None, CHAIN)
    assert comp == "cosumar"
    assert yr == "2022"


def test_chain_metric_hint_for_company_switch(monkeypatch):
    # « Et pour CIH ? » après une question sur le résultat net :
    # l'indicateur hérité doit être le résultat net.
    _setup(monkeypatch)
    history = CHAIN + [
        {"role": "user", "content": "Et son résultat net ?"},
        {"role": "assistant", "content": "…"},
    ]
    comp, yr, metric = chat._effective_context(
        "Et pour CIH Bank ?", None, None, history)
    assert comp == "cih_bank"
    assert yr == "2022"
    assert metric == "net_income"
