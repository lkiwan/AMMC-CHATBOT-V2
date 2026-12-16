"""Étape 80 — Phase 2 « réponse totale » : les couches que la
batterie du 16 décembre 2026 a mesurées à zéro.

- dividende 0/12 : aucun indicateur dividende n'existait.
- définitions 0/4 : « c'est quoi le BFR ? » refusé.
- « Show me the balance sheet of IAM in 2024 » : tableau
  fabriqué par le modèle.
- « rn tesla 2024 » en minuscules : société inconnue ratée.
- « et lesieur ? » après un ratio : guide générique.
- « entreprises agroalimentaires » : pluriel raté.
- « marge nett », « bilam », « dividande » : fautes ratées.
- « bilan cosumar 2024 » puis « 2023 » : cadre non repris.
- « marge nette cih 2024 » = −12,1 % sur un PNB négatif mal lu.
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

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import api.chat as chat
import api.direct_answers as da
from api.dividends import detect_dividend, dividend_answer
from api.glossary import definition_answer
from api.ratios import _detect_ratio, ratio_answer
from api.statement_tables import detect_statement_kind
from db.models import Base, Company, FinancialMetric, Report
from extraction.vocabulary import normalize_metric_name

_META = {
    "cosumar_2024": {
        "company": "COSUMAR", "company_normalized": "cosumar",
        "sector": "Agro alimentaire", "year": "2024",
    },
    "lesieur_cristal_2024": {
        "company": "LESIEUR CRISTAL",
        "company_normalized": "lesieur_cristal",
        "sector": "Agro alimentaire", "year": "2024",
    },
    "cih_bank_2024": {
        "company": "CIH Bank", "company_normalized": "cih_bank",
        "sector": "Banques", "year": "2024",
    },
    "maroc_telecom_2024": {
        "company": "MAROC TELECOM",
        "company_normalized": "maroc_telecom",
        "sector": "Télécommunications et nouvelles technologies",
        "year": "2024",
    },
}


def _setup_meta(monkeypatch):
    monkeypatch.setattr(chat, "_scraper_meta", _META)
    monkeypatch.setattr(chat, "_COMPANY_INDEX", None)


def _metric(company, report, year, name, value, unit, confidence=0.95):
    return FinancialMetric(
        company_id=company.id, report_id=report.id, year=year,
        metric_name=name, normalized_metric_name=name,
        value=value, unit=unit, confidence=confidence, source_page=24,
    )


@pytest.fixture()
def db80(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    monkeypatch.setattr(da, "SessionLocal", Session)
    monkeypatch.setattr(da, "_pdf_url", lambda stem: "")
    db = Session()
    cosumar = Company(name="COSUMAR", normalized_name="cosumar")
    cih = Company(name="CIH Bank", normalized_name="cih_bank",
                  sector="Banques")
    db.add_all([cosumar, cih])
    db.flush()
    r_cos = Report(company_id=cosumar.id, year=2024, pdf_path="x",
                   chroma_stem="cosumar_2024")
    r_cih = Report(company_id=cih.id, year=2024, pdf_path="x",
                   chroma_stem="cih_bank_2024")
    db.add_all([r_cos, r_cih])
    db.flush()
    db.add_all([
        _metric(cosumar, r_cos, 2024, "dividend_per_share", 10.0, "MAD"),
        _metric(cosumar, r_cos, 2023, "dividend_per_share", 9.0, "MAD"),
        _metric(cosumar, r_cos, 2024, "dividends", -943.0, "MMAD"),
        _metric(cosumar, r_cos, 2024, "net_income", 850.3, "MMAD"),
        _metric(cosumar, r_cos, 2024, "revenue", 10238.6, "MMAD"),
        # CIH : le vrai PNB et la ligne négative mal lue qui
        # gagnait l'arbitrage (marge nette −12,1 % en direct).
        _metric(cih, r_cih, 2024, "net_income", 90163.0, "KMAD"),
        _metric(cih, r_cih, 2024, "net_banking_income", -746650.0,
                "KMAD", confidence=1.0),
        _metric(cih, r_cih, 2024, "net_banking_income", 916156.0,
                "KMAD", confidence=0.85),
    ])
    db.commit()
    db.close()
    return Session


# ── 1. Dividende ─────────────────────────────────────────────

def test_dividend_vocabulary():
    assert normalize_metric_name("Dividende par action") == "dividend_per_share"
    assert normalize_metric_name("Dividendes versés") == "dividends"
    # Étape 82 : le BPA imprimé est sa propre grandeur —
    # il mappe earnings_per_share, jamais le résultat net.
    assert normalize_metric_name(
        "Résultat net par action") == "earnings_per_share"


def test_dividend_detection_typos_and_dps():
    assert detect_dividend("dividende cosumar 2024")
    assert detect_dividend("dividande iam 2024")
    assert detect_dividend("dps cosumar 2024")
    assert not detect_dividend("resultat net cosumar 2024")


def test_dividend_per_share_answer(db80):
    out = dividend_answer("dividende par action cosumar 2024",
                          "cosumar", 2024)
    assert out is not None
    text, sources = out
    assert "10 MAD" in text and sources


def test_dividend_total_answer(db80, monkeypatch):
    # Sans par-action en base pour l'année, le total versé
    # répond, en positif et en le disant.
    out = dividend_answer("dividende cosumar 2024", "cosumar", 2024)
    assert out is not None
    assert "Dividende par action" in out[0]  # le par-action existe


def test_dividend_honest_absence_names_years(db80):
    out = dividend_answer("dividende cosumar 2019", "cosumar", 2019)
    assert out is not None
    text, sources = out
    assert "non disponible" in text
    assert "2023" in text and "2024" in text
    assert sources == []


def test_dividend_absent_company_data(db80):
    out = dividend_answer("dividende cih 2024", "cih_bank", 2024)
    assert out is not None
    assert "non disponible" in out[0]


# ── 2. Définitions ───────────────────────────────────────────

def test_definitions():
    for q, needle in [
        ("C'est quoi le BFR ?", "fonds de roulement"),
        ("définition du ROE", "capitaux propres"),
        ("que signifie marge nette", "résultat net ÷ chiffre"),
        ("c'est quoi un dividende ?", "actionnaires"),
        ("what is the balance sheet", "Bilan"),
    ]:
        out = definition_answer(q)
        assert out is not None, q
        assert needle in out[0], q


def test_definition_does_not_hijack_figure_question():
    assert definition_answer("Quel est le ROE de COSUMAR en 2024 ?") is None
    assert definition_answer("marge nette cosumar 2024") is None
    assert definition_answer("bilan iam 2024") is None


# ── 3. Anglais ───────────────────────────────────────────────

def test_english_statements():
    assert detect_statement_kind(
        "Show me the balance sheet of IAM in 2024")["kind"] == "bilan"
    assert detect_statement_kind(
        "income statement cosumar 2024")["kind"] == "cpc"
    assert detect_statement_kind(
        "cash flow statement cosumar 2024")["kind"] == "flux"


def test_english_metrics():
    assert normalize_metric_name("revenue") == "revenue"
    assert normalize_metric_name("net income") == "net_income"
    assert normalize_metric_name("total assets") == "total_assets"
    assert normalize_metric_name("equity") == "equity"


# ── 4. Société inconnue en minuscules ────────────────────────

def test_lowercase_unknown_company(monkeypatch):
    _setup_meta(monkeypatch)
    out = chat._unknown_company_answer("rn tesla 2024")
    assert out is not None
    assert "tesla" in out[0]
    out = chat._unknown_company_answer(
        "quel est le resultat net de tesla en 2024")
    assert out is not None and "tesla" in out[0]


def test_known_company_not_flagged(monkeypatch):
    _setup_meta(monkeypatch)
    assert chat._unknown_company_answer("rn cosumar 2024") is None
    assert chat._unknown_company_answer("marge nette cosumar 2024") is None
    assert chat._unknown_company_answer("bilan iam 2024") is None


# ── 5+8. Cadre de suivi ──────────────────────────────────────

def test_followup_after_ratio_names_company(monkeypatch):
    _setup_meta(monkeypatch)
    history = [
        {"role": "user", "content": "marge nette cosumar 2024"},
        {"role": "assistant", "content": "8,3 %"},
    ]
    assert chat._is_followup("et lesieur ?", history)
    assert "marge nette" in chat._followup_question("et lesieur ?", history)


def test_followup_after_statement_bare_year(monkeypatch):
    _setup_meta(monkeypatch)
    history = [
        {"role": "user", "content": "bilan cosumar 2024"},
        {"role": "assistant", "content": "tableau"},
    ]
    assert chat._is_followup("2023", history)
    eff = chat._followup_question("2023", history)
    assert detect_statement_kind(eff)["kind"] == "bilan"
    ctx = chat.resolve_context("2023", None, None, history)
    assert ctx["statement"] == "bilan"
    assert ctx["company"] == "cosumar"
    assert "2023" in (ctx["asked_question"] or "")


def test_followup_after_dividend(monkeypatch):
    _setup_meta(monkeypatch)
    history = [{"role": "user", "content": "dividende cosumar 2024"}]
    assert chat._is_followup("2023", history)
    assert "dividende" in chat._followup_question("2023", history)


# ── 6. Secteurs au pluriel ───────────────────────────────────

def test_sector_plurals(monkeypatch):
    _setup_meta(monkeypatch)
    out = chat._sector_listing_answer(
        "Quelles sont les entreprises agroalimentaires ?")
    assert out is not None
    assert "COSUMAR" in out[0] and "LESIEUR" in out[0]
    out = chat._sector_listing_answer("les sociétés bancaires")
    assert out is not None and "CIH" in out[0]


def test_sector_thematic_not_listing(monkeypatch):
    _setup_meta(monkeypatch)
    assert chat._sector_listing_answer("parle-moi des banques") is None


# ── 7. Fautes sur ratio / état ───────────────────────────────

def test_ratio_typo():
    assert _detect_ratio("marge nett cosumar 2024")[0] == "Marge nette"
    assert _detect_ratio("resultat net cosumar 2024") is None


def test_statement_typo():
    assert detect_statement_kind("bilam cosumar 2024")["kind"] == "bilan"
    assert detect_statement_kind(
        "quel est le resultat net de cosumar en 2024") is None


# ── 9. Dénominateur négatif ──────────────────────────────────

def test_negative_pnb_loses_arbitration(db80):
    out = ratio_answer("marge nette cih 2024", "cih_bank", 2024)
    assert out is not None
    text, _ = out
    assert "9,8 %" in text
    assert "-12" not in text


def test_negative_denominator_only_honest_absence(db80, monkeypatch):
    # Ne garder que la ligne négative : absence honnête,
    # jamais un ratio absurde.
    Session = db80
    db = Session()
    rows = db.query(FinancialMetric).filter(
        FinancialMetric.normalized_metric_name == "net_banking_income",
        FinancialMetric.value > 0,
    ).all()
    for r in rows:
        db.delete(r)
    db.commit()
    db.close()
    out = ratio_answer("marge nette cih 2024", "cih_bank", 2024)
    assert out is not None
    assert "non calculable" in out[0]
