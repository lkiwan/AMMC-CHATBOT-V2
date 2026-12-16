"""Étape 83 — réparation de la régression batterie Étape 82
(bonnes réponses 54,3 % → 48,9 %, MANAGEM 95 % → 37 %).

Causes racines, toutes générales :
1. Quarantaine de famille entière : un bilan qui ne boucle
   pas tuait le CPC (CA, RN), une identité RN cassée tuait
   tout le CPC. → ingrédients seulement, formules selon la
   sémantique du cadre (dotations déjà dans les charges,
   minoritaires stock ≠ flux, passif hors CP, scope
   inconnu non jugeable), PNB/RN jamais quarantainés par
   une identité de charges/partage.
2. Glossaire anglais : « What is the net income of COSUMAR
   in 2024? » recevait une définition. → société nommée ou
   année écrite = intention de chiffre, pas de glossaire.
3. Monstre collé sans unité servi (859 162 259 528) :
   borne brute 1e13 → 5e11 dans _sane_rows.
4. Dividende Wafa/BMCI parti en refus LLM : la couche
   reconnue ne rend plus jamais la main au modèle.
5. État absent en table large mais présent en métriques :
   rendu depuis financial_metrics.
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

import api.direct_answers as da
import api.dividends as dividends
import api.statement_tables as statement_tables
from api.glossary import definition_answer
from db.models import Base, Company, FinancialMetric, Report
from extraction.financial_extractor import ExtractedMetric
from extraction.identities import check_identities


def _m(name, value, statement="balance_sheet", year=2024,
       scope="consolide", unit="KMAD"):
    return ExtractedMetric(
        metric_name=name, normalized_name=name,
        metric_category="banking", statement_type=statement,
        year=year, raw_value=str(value), value=value,
        unit=unit, scope=scope, framework="ifrs_banque",
        confidence=0.95,
    )


# ── 1. Quarantaine ingrédients seulement ─────────────────────

def test_bilan_failure_keeps_cpc_and_neighbours():
    metrics = [
        _m("total_assets", 590_000_000),
        _m("total_liabilities", 380_852_248),
        _m("equity", 59_792_421),
        _m("customer_deposits", 380_852_248),
        _m("revenue", 8_859_400, "income_statement"),
        _m("net_income", 6_156_766, "income_statement"),
    ]
    report = check_identities(metrics)
    assert [r.name for r in report.failures] == [
        "actif_egal_passif"]
    by_name = {m.normalized_name: m for m in metrics}
    assert by_name["total_assets"].quarantined
    assert by_name["total_liabilities"].quarantined
    # Voisines et CPC intacts (cas MANAGEM).
    assert not by_name["customer_deposits"].quarantined
    assert not by_name["revenue"].quarantined
    assert not by_name["net_income"].quarantined


def test_pnb_identity_dotations_already_in_charges():
    # Dotations déjà incluses dans les charges générales :
    # PNB − charges = RBE boucle, l'ancienne formule unique
    # cassait de ~8 % et quarantainait le PNB (CIH 2024).
    metrics = [
        _m("net_banking_income", 4_600_000, "income_statement"),
        _m("general_operating_expenses", 2_200_000,
           "income_statement"),
        _m("depreciation_amortization", 200_000,
           "income_statement"),
        _m("gross_operating_income", 2_400_000,
           "income_statement"),
    ]
    report = check_identities(metrics)
    assert report.failures == []
    assert not any(m.quarantined for m in metrics)


def test_pnb_identity_failure_never_quarantines_pnb():
    metrics = [
        _m("net_banking_income", 4_600_000, "income_statement"),
        _m("general_operating_expenses", 1_000_000,
           "income_statement"),
        _m("gross_operating_income", 2_400_000,
           "income_statement"),
    ]
    report = check_identities(metrics)
    assert [r.name for r in report.failures] == [
        "pnb_charges_rbe"]
    by_name = {m.normalized_name: m for m in metrics}
    assert not by_name["net_banking_income"].quarantined
    assert by_name["general_operating_expenses"].quarantined
    assert by_name["gross_operating_income"].quarantined


def test_rn_identity_minorities_stock_not_judged():
    # « Part des minoritaires » au bilan = stock ≫ RN :
    # identité non jugeable, RN intact (cas MANAGEM).
    metrics = [
        _m("net_income", 850_000, "income_statement"),
        _m("net_income_group_share", 820_000,
           "income_statement"),
        _m("minority_interests", 3_000_000, "balance_sheet"),
        _m("revenue", 10_000_000, "income_statement"),
    ]
    report = check_identities(metrics)
    assert report.failures == []
    assert not any(m.quarantined for m in metrics)


def test_unknown_scope_never_quarantined():
    # Scope inconnu = consolidé + social mélangés : échec
    # non attribuable, aucune quarantaine.
    metrics = [
        _m("total_assets", 590_000_000, scope="inconnu"),
        _m("total_liabilities", 200_000_000, scope="inconnu"),
        _m("net_income", 6_000_000, "income_statement",
           scope="inconnu"),
    ]
    report = check_identities(metrics)
    assert report.failures == []
    assert not any(m.quarantined for m in metrics)


def test_liabilities_without_equity_not_judged():
    # Passif hors CP possible, CP absent : ambigu, pas jugé.
    metrics = [
        _m("total_assets", 590_000_000),
        _m("total_liabilities", 500_000_000),
    ]
    report = check_identities(metrics)
    assert report.failures == []
    assert not any(m.quarantined for m in metrics)


# ── 2. Glossaire vs intention de chiffre ─────────────────────

def test_glossary_blocked_by_company_or_year():
    assert definition_answer(
        "What is the net income of COSUMAR in 2024?",
        company_named=True) is None
    assert definition_answer(
        "What is the revenue of MANAGEM in 2024?",
        company_named=True) is None
    # Année écrite seule bloque aussi.
    assert definition_answer(
        "c'est quoi le BFR en 2024 ?") is None
    # Vraies définitions intactes, toutes langues.
    assert definition_answer("c'est quoi le BFR ?") is not None
    assert definition_answer("What is the ROE?") is not None
    assert definition_answer(
        "que signifie marge nette ?") is not None


# ── 3. Monstre collé sans unité ──────────────────────────────

class _Row:
    def __init__(self, value, unit=None, year=2021):
        self.value = value
        self.unit = unit
        self.year = year
        self.value_mad = None


def test_sane_rows_rejects_unit_unknown_glued_monster():
    monster = _Row(859_162_259_528)  # rn managem 2021 servi
    real_kmad = _Row(700_000_000)    # bilan ATW en KMAD
    real_mad = _Row(4_518_000_000, unit="MAD")
    sane = da._sane_rows([monster, real_kmad, real_mad],
                         "net_income")
    assert monster not in sane
    assert real_kmad in sane and real_mad in sane


# ── 4. Dividende : jamais de retour au modèle ────────────────

@pytest.fixture()
def db83(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    monkeypatch.setattr(da, "SessionLocal", Session)
    monkeypatch.setattr(statement_tables, "SessionLocal", Session)
    db = Session()
    company = Company(name="WAFA ASSURANCE",
                      normalized_name="wafa_assurance",
                      sector="Assurances")
    db.add(company)
    db.flush()
    report = Report(company_id=company.id, year=2024,
                    chroma_stem="wafa_assurance_2024")
    db.add(report)
    db.commit()
    yield db, company, report
    db.close()


def test_dividend_exception_becomes_honest_absence(
        db83, monkeypatch):
    def boom(db, company):
        raise RuntimeError("panne simulée")

    monkeypatch.setattr(dividends, "_events", boom)
    monkeypatch.setattr(
        da, "_companies_in_question",
        lambda q: ["wafa_assurance"])
    answer = dividends.dividend_answer(
        "dividende wafa assurance 2024", "wafa_assurance",
        2024)
    assert answer is not None
    assert "non disponible" in answer[0]


def test_dividend_absence_without_events(db83, monkeypatch):
    monkeypatch.setattr(
        da, "_companies_in_question",
        lambda q: ["wafa_assurance"])
    answer = dividends.dividend_answer(
        "dividende wafa assurance 2024", "wafa_assurance",
        2024)
    assert answer is not None
    assert "WAFA ASSURANCE" in answer[0]
    assert "non disponible" in answer[0]


# ── 5. État rendu depuis les métriques ───────────────────────

def test_statement_rendered_from_metrics_when_wide_absent(db83):
    from extraction.vocabulary import value_to_mad

    db, company, report = db83
    for name, value in (
            ("revenue", 11_000_000), ("operating_income", 2_000_000),
            ("net_income", 2_066_504), ("income_tax", 500_000)):
        db.add(FinancialMetric(
            company_id=company.id, report_id=report.id,
            year=2024, metric_name=name,
            normalized_metric_name=name, value=value,
            unit="KMAD", confidence=0.95, source_page=40,
            scope="consolide",
            value_mad=value_to_mad(value, "KMAD")))
    db.commit()
    answer = statement_tables.statement_answer(
        "cpc wafa assurance 2024", "wafa_assurance", 2024)
    assert answer is not None
    assert "Compte de produits et charges" in answer[0]
    assert "Résultat net" in answer[0]
