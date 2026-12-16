"""Étape 71 — la porte d'entrée directe : info + société +
année, sous toutes ses formes, répond sans le modèle.

Les défauts prouvés en direct le 16 décembre 2026 :
- « résultat net de GOOGLE en 2024 » : 21 secondes de
  recherche libre, refus citant OCP/BALIMA/IMMORENTE.
- « rezultat net cosumar 2024 » : refus faux (850,3 existe).
- « Quelles sont les entreprises du secteur bancaire ? » :
  liste composée par le modèle depuis trois extraits.
- « rapports s'arrêtent à 2026 » : la ligne Taqa suspecte
  déplaçait la frontière du corpus.
- Formes télégraphiques d'Omar (« bfr cih 2022 »,
  « bilan iam 2025 », « rn cosumar 2024 », « ca managem
  2024 ») : refus du modèle ou tableau fabriqué."""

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
from api.statement_tables import detect_statement_kind
from extraction.vocabulary import (
    normalize_metric_name,
    normalize_metric_name_fuzzy,
)

_META = {
    "cosumar_2024": {
        "company": "COSUMAR", "company_normalized": "cosumar",
        "sector": "Agro alimentaire", "year": "2024",
    },
    "cih_bank_2024": {
        "company": "CIH Bank", "company_normalized": "cih_bank",
        "sector": "Banques", "year": "2024",
    },
    "bmci_2024": {
        "company": "BMCI", "company_normalized": "bmci",
        "sector": "Banques", "year": "2024",
    },
    "bmci_2021": {
        "company": "BMCI", "company_normalized": "bmci",
        "sector": "Banques", "year": "2021",
    },
}


def _setup(monkeypatch):
    monkeypatch.setattr(chat, "_scraper_meta", _META)
    monkeypatch.setattr(chat, "_COMPANY_INDEX", None)


# ── Sigles télégraphiques ────────────────────────────────────

def test_terse_sigles_resolve():
    assert normalize_metric_name("ca managem 2024") == "revenue"
    assert normalize_metric_name("rn cosumar 2024") == "net_income"
    # Pas de collision : rnpg reste la part du groupe.
    assert normalize_metric_name("rnpg cosumar 2024") == "net_income_group_share"


def test_ca_sigle_is_whole_word_only():
    # « ca » dans un mot ne vole rien (libellés d'extraction).
    assert normalize_metric_name("Capital social") != "revenue"
    assert normalize_metric_name("Charges de personnel") != "revenue"


# ── Fautes de frappe (questions seulement) ───────────────────

def test_typo_metric_resolves_fuzzy():
    assert normalize_metric_name_fuzzy("rezultat net cosumar 2024") == "net_income"
    assert normalize_metric_name_fuzzy("quel est le chifre d'affaires de cosumar") == "revenue"


def test_fuzzy_does_not_guess_gibberish():
    assert normalize_metric_name_fuzzy("bonjour merci beaucoup") is None
    assert normalize_metric_name_fuzzy("asdf qwer") is None


def test_fuzzy_keeps_exact_first():
    assert normalize_metric_name_fuzzy("résultat net part du groupe") == "net_income_group_share"


# ── États en forme télégraphique ─────────────────────────────

def test_terse_statement_forms():
    assert detect_statement_kind("bilan iam 2025")["kind"] == "bilan"
    assert detect_statement_kind("cpc iam 2025")["kind"] == "cpc"
    assert detect_statement_kind("flux iam 2025")["kind"] == "flux"


def test_long_question_still_needs_marker():
    # Une question longue qui mentionne un état en passant ne
    # reçoit pas le tableau complet sans marqueur de demande.
    q = "que dit le bilan de COSUMAR sur les risques et les engagements du groupe en 2024 ?"
    assert detect_statement_kind(q) is None
    q2 = "donne-moi le bilan de COSUMAR en 2024"
    assert detect_statement_kind(q2)["kind"] == "bilan"


# ── Société inconnue nommée ──────────────────────────────────

def test_unknown_company_answered_from_registry(monkeypatch):
    _setup(monkeypatch)
    got = chat._unknown_company_answer(
        "Quel est le résultat net de GOOGLE en 2024 ?"
    )
    assert got is not None
    text, sources = got
    assert "GOOGLE" in text and "ne fait pas partie" in text
    assert sources == []


def test_known_company_not_flagged(monkeypatch):
    _setup(monkeypatch)
    assert chat._unknown_company_answer(
        "Quel est le résultat net de COSUMAR en 2024 ?"
    ) is None
    # Aucune société nommée : pas de déclenchement.
    assert chat._unknown_company_answer(
        "Quel est le résultat net en 2024 ?"
    ) is None


# ── Liste d'un secteur ───────────────────────────────────────

def test_sector_listing_from_registry(monkeypatch):
    _setup(monkeypatch)
    got = chat._sector_listing_answer(
        "Quelles sont les entreprises du secteur bancaire ?"
    )
    assert got is not None
    text, _sources = got
    assert "Banques" in text
    assert "CIH Bank" in text and "BMCI" in text
    assert "2021–2024" in text  # BMCI : années du registre


def test_thematic_sector_question_not_hijacked(monkeypatch):
    _setup(monkeypatch)
    assert chat._sector_listing_answer("Parle-moi des banques") is None


# ── Frontière du corpus ──────────────────────────────────────

def test_corpus_years_ignores_stray_row():
    meta = {f"r{i}": {"year": "2025"} for i in range(50)}
    meta["taqa_2026"] = {"year": "2026"}
    meta.update({f"s{i}": {"year": "2024"} for i in range(50)})
    assert chat._corpus_years(meta) == ["2024", "2025"]


# ── Étape 72 : ROI + déclencheurs sigles en mot entier ───────

def test_roi_detected():
    from api.ratios import _detect_ratio

    got = _detect_ratio("ROI IAM 2024")
    assert got is not None
    assert got[0].startswith("ROI")


def test_roi_not_triggered_by_croissance():
    from api.ratios import _detect_ratio

    assert _detect_ratio(
        "Quelle est la croissance du chiffre d'affaires de COSUMAR ?"
    ) is None
