"""Étape 69 — le contexte effectif : la sélection coupe
l'héritage d'une autre société, et le serveur expose le couple
réellement traité (avec la question complète régénérée pour les
suivis sans info).

Le cas vécu (6 décembre 2026) : Wafa Assurance · 2025
sélectionnée, question « Chiffre d'affaires », et la réponse
partait chez CIH Bank en 2024 — l'ancienne société du fil
gagnait sur la sélection parce que la priorité était
écrit > historique > sélection. Elle devient :
écrit > sélection > historique."""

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
    "cih_bank_2024": {
        "company": "CIH Bank", "company_normalized": "cih_bank",
        "sector": "Banques", "year": "2024",
    },
    "wafa_assurance_2025": {
        "company": "Wafa Assurance", "company_normalized": "wafa_assurance",
        "sector": "Assurances", "year": "2025",
    },
    "attijariwafa_bank_2024": {
        "company": "ATTIJARIWAFA BANK", "company_normalized": "attijariwafa_bank",
        "sector": "Banques", "year": "2024",
    },
}


def _setup(monkeypatch):
    monkeypatch.setattr(chat, "_scraper_meta", _META)
    monkeypatch.setattr(chat, "_COMPANY_INDEX", None)


HISTORY_CIH = [
    {"role": "user", "content": "Quel est le chiffre d'affaires de CIH Bank en 2024 ?"},
    {"role": "assistant", "content": "Le chiffre d'affaires de CIH Bank en 2024 est de 916 156 milliers de MAD."},
]

HISTORY_COSUMAR = [
    {"role": "user", "content": "Quel est le chiffre d'affaires de COSUMAR en 2024 ?"},
    {"role": "assistant", "content": "Le chiffre d'affaires de COSUMAR en 2024 est de 10 238,6 millions de MAD."},
]


def test_selection_cuts_history_company(monkeypatch):
    """LE bug : sélection Wafa 2025 + fil CIH → Wafa 2025 gagne."""
    _setup(monkeypatch)
    comp, yr, _ = chat._effective_context(
        "Chiffre d'affaires", "wafa_assurance", "2025", HISTORY_CIH
    )
    assert comp == "wafa_assurance"
    assert yr == "2025"


def test_written_company_beats_selection(monkeypatch):
    _setup(monkeypatch)
    comp, yr, _ = chat._effective_context(
        "Quel est le résultat net de CIH en 2023 ?", "cosumar", "2021", []
    )
    assert comp == "cih_bank"
    assert yr == "2023"


def test_named_company_keeps_last_question_year(monkeypatch):
    """« et CIH ? » : on change la société, l'année de la dernière
    question reste — même si la sélection dit 2025."""
    _setup(monkeypatch)
    comp, yr, _ = chat._effective_context(
        "et CIH ?", "cosumar", "2025", HISTORY_COSUMAR
    )
    assert comp == "cih_bank"
    assert yr == "2024"


def test_no_selection_keeps_history_continuity(monkeypatch):
    _setup(monkeypatch)
    comp, yr, _ = chat._effective_context(
        "et son résultat net ?", None, None, HISTORY_COSUMAR
    )
    assert comp == "cosumar"
    assert yr == "2024"
    comp, yr, _ = chat._effective_context(
        "et en 2022 ?", None, None, HISTORY_COSUMAR
    )
    assert comp == "cosumar"
    assert yr == "2022"


def test_resolve_context_regenerates_followup_question(monkeypatch):
    _setup(monkeypatch)
    ctx = chat.resolve_context("et CIH ?", "cosumar", "2025", HISTORY_COSUMAR)
    assert ctx["company"] == "cih_bank"
    assert ctx["company_name"] == "CIH Bank"
    assert ctx["year"] == "2024"
    assert ctx["metric"] == "revenue"
    assert ctx["kind"] == "direct"
    assert (
        ctx["asked_question"]
        == "Quel est le chiffre d'affaires de CIH Bank en 2024 ?"
    )


def test_resolve_context_complete_question_keeps_raw(monkeypatch):
    _setup(monkeypatch)
    ctx = chat.resolve_context(
        "Quel est le résultat net de COSUMAR en 2021 ?", None, None, []
    )
    assert ctx["company"] == "cosumar"
    assert ctx["asked_question"] is None


def test_resolve_context_detects_comparison(monkeypatch):
    _setup(monkeypatch)
    ctx = chat.resolve_context(
        "Compare le résultat net de COSUMAR et de CIH en 2024",
        None, None, [],
    )
    assert ctx["kind"] == "comparison"


def test_resolve_context_bug_scenario(monkeypatch):
    """Le contexte exposé pour le cas vécu : Wafa, 2025, et la
    question complète régénérée pour le rangement par couple."""
    _setup(monkeypatch)
    ctx = chat.resolve_context(
        "Chiffre d'affaires", "wafa_assurance", "2025", HISTORY_CIH
    )
    assert ctx["company"] == "wafa_assurance"
    assert ctx["company_name"] == "Wafa Assurance"
    assert ctx["year"] == "2025"
    assert (
        ctx["asked_question"]
        == "Quel est le chiffre d'affaires de Wafa Assurance en 2025 ?"
    )


def test_written_metric_beats_inherited_metric(monkeypatch):
    """« et le résultat net ? » : l'indicateur ÉCRIT remplace
    l'hérité — dans le contexte exposé ET dans la question
    régénérée. (Raté par la première version, attrapé par la
    vérification sur les données réelles des 102 sociétés.)"""
    _setup(monkeypatch)
    ctx = chat.resolve_context("et le résultat net ?", None, None, HISTORY_COSUMAR)
    assert ctx["metric"] == "net_income"
    assert ctx["company"] == "cosumar"
    assert ctx["year"] == "2024"
    assert ctx["asked_question"] == "Quel est le résultat net de COSUMAR en 2024 ?"


def test_known_sigle_atw_resolves(monkeypatch):
    """« et ATW ? » : le sigle usuel d'Attijariwafa, absent du
    nom affiché, résout quand même la société."""
    _setup(monkeypatch)
    ctx = chat.resolve_context("et ATW ?", "cosumar", "2025", HISTORY_COSUMAR)
    assert ctx["company"] == "attijariwafa_bank"
    assert ctx["year"] == "2024"
