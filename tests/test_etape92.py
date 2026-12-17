"""Étape 92 — les suivis de conversation (batterie du 17 déc).

« bfr ? » après « rn cosumar 2024 » donnait la définition,
« compare cosumar et managem 2024 » partait au modèle,
« et managem ? » après un jugement et « et cosumar ? » après
une frontière demandaient de préciser, « et en 2023 ? » après
un classement devenait le dividende de CASH PLUS (lu dans
« le plus »). Règle générale : le dernier cadre déterministe
(indicateur, ratio, état, dividende, jugement, classement,
comparaison + société + année) est hérité, le suivi ne change
que la partie nommée.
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
import api.statement_tables as st
from db.models import Base, Company, DividendEvent, FinancialMetric, Report

_COMPANIES = [
    ("COSUMAR", "cosumar", "Agro alimentaire"),
    ("MANAGEM", "managem", "Mines"),
    ("CIH BANK", "cih_bank", "Banques"),
    ("MAROC TELECOM", "maroc_telecom", "Télécommunications"),
    ("ATTIJARIWAFA BANK", "attijariwafa_bank", "Banques"),
    ("LESIEUR CRISTAL", "lesieur_cristal", "Agro alimentaire"),
    ("CASH PLUS", "cash_plus", "Distribution"),
]

# MMAD
_DATA = {
    "cosumar": {
        "revenue": {2023: 10000, 2024: 10238.6},
        "net_income": {2023: 1000, 2024: 850.3},
        "equity": {2023: 5500, 2024: 6000},
        "total_assets": {2023: 12000, 2024: 12589.2},
        "financing_debt": {2024: 3000},
        "cash": {2024: 1200},
        "inventory": {2024: 2974.2},
        "trade_receivables": {2024: 1203.6},
        "trade_payables": {2024: 4371.5},
    },
    "managem": {
        "revenue": {2023: 8000, 2024: 9223},
        "net_income": {2023: 600, 2024: 800},
        "equity": {2023: 8500, 2024: 9000},
        "total_assets": {2023: 19000, 2024: 20000},
        "cash": {2024: 500},
    },
    "cih_bank": {
        "net_banking_income": {2024: 4500},
        "net_income": {2024: 900},
        "equity": {2024: 8000}, "total_assets": {2024: 110000},
    },
    "maroc_telecom": {
        "revenue": {2024: 36699}, "net_income": {2024: 2660},
        "equity": {2024: 18702}, "total_assets": {2024: 70374},
    },
    "attijariwafa_bank": {
        "net_banking_income": {2024: 25000},
        "net_income": {2024: 11682},
        "equity": {2024: 60000}, "total_assets": {2024: 700000},
    },
    "lesieur_cristal": {
        "revenue": {2024: 5000}, "net_income": {2024: 300},
        "equity": {2024: 2500}, "total_assets": {2024: 4000},
    },
    "cash_plus": {
        "revenue": {2024: 2000}, "net_income": {2024: 200},
        "equity": {2024: 1000}, "total_assets": {2024: 3000},
    },
}

_DPS = {
    ("cosumar", 2023): 6.0, ("cosumar", 2024): 6.0,
    ("managem", 2023): 25.0, ("managem", 2024): 30.0,
    ("maroc_telecom", 2023): 4.0, ("maroc_telecom", 2024): 5.0,
    ("attijariwafa_bank", 2023): 12.0,
    ("attijariwafa_bank", 2024): 15.0,
}

_META = {
    f"{norm}_2024": {"company": name, "company_normalized": norm,
                     "sector": sector, "year": "2024"}
    for name, norm, sector in _COMPANIES
}


@pytest.fixture()
def db92(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    monkeypatch.setattr(da, "SessionLocal", Session)
    monkeypatch.setattr(st, "SessionLocal", Session)
    monkeypatch.setattr(chat, "_scraper_meta", _META)
    monkeypatch.setattr(chat, "_COMPANY_INDEX", None)
    db = Session()
    ids = {}
    for name, norm, sector in _COMPANIES:
        comp = Company(name=name, normalized_name=norm,
                       sector=sector)
        db.add(comp)
        db.flush()
        ids[norm] = comp.id
        report = Report(company_id=comp.id, year=2024,
                        chroma_stem=f"{norm}_2024")
        db.add(report)
        db.flush()
        from extraction.vocabulary import value_to_mad

        for metric, years in _DATA.get(norm, {}).items():
            for year, value in years.items():
                db.add(FinancialMetric(
                    company_id=comp.id, report_id=report.id,
                    year=year, metric_name=metric,
                    normalized_metric_name=metric, value=value,
                    unit="MMAD", source_page=20,
                    value_mad=value_to_mad(value, "MMAD"),
                    scope="consolide", framework="ifrs",
                    confidence=0.95, metric_category="template"))
    for (norm, year), dps in _DPS.items():
        db.add(DividendEvent(
            company_id=ids[norm], fiscal_year=year, dps_mad=dps,
            source_kind="ago", confidence=0.95))
    db.commit()
    db.expunge_all()
    yield db
    db.close()


def _ask(question, history=()):
    chunks = list(chat.answer_stream(question, list(history)))
    assert chunks, question
    return chunks[0][0]


def _hist(*questions):
    history = []
    for q in questions:
        history.append({"role": "user", "content": q})
        history.append({"role": "assistant", "content": "réponse"})
    return history


# ── 1. Indicateur seul après un cadre ────────────────────────

def test_bfr_seul_herite_societe_annee(db92):
    text = _ask("bfr ?", _hist("rn cosumar 2024"))
    assert "BFR" in text and "COSUMAR" in text
    assert "2024" in text
    assert "-193,7" in text  # BFRE : 2974,2+1203,6−4371,5
    assert "mesure l'argent immobilisé" not in text


def test_bfr_sans_contexte_reste_definition(db92):
    text = _ask("bfr ?")
    assert "besoin en fonds de roulement" in text


def test_definition_explicite_avec_contexte(db92):
    text = _ask("c'est quoi le BFR ?", _hist("rn cosumar 2024"))
    assert "Formule" in text  # glossaire, pas le chiffre


# ── 2. Comparaison déterministe + suivi année ────────────────

def test_compare_sans_indicateur_carte(db92):
    text = _ask("compare cosumar et managem 2024")
    assert "COSUMAR" in text and "MANAGEM" in text
    assert "Chiffre d'affaires" in text
    assert "Résultat net" in text
    assert "ROE" in text
    assert "Dividende par action" in text
    assert "850,3" in text and "800" in text
    assert "pas un conseil d'investissement" in text


def test_compare_suivi_annee(db92):
    text = _ask("et 2023 ?",
                _hist("compare cosumar et managem 2024"))
    assert "2023" in text
    assert "1 milliard" in text  # RN cosumar 2023
    assert "600" in text  # RN managem 2023


def test_compare_bilan_deux_societes(db92):
    text = _ask("Compare le bilan de MANAGEM et de COSUMAR en 2024")
    assert "Comparaison du bilan 2024" in text
    assert "Total de l'actif" in text
    assert "Capitaux propres" in text
    assert "20 milliards" in text  # managem
    assert "12,59 milliards" in text or "12,6 milliards" in text


# ── 3. Jugement hérité ───────────────────────────────────────

def test_jugement_suivi_societe(db92):
    text = _ask("et managem ?", _hist("wach cosumar mzyana ?"))
    assert "MANAGEM" in text
    assert "les faits" in text
    assert "pas un conseil d'investissement" in text
    assert "Pouvez-vous préciser" not in text


# ── 4. Cadre survivant à la frontière ────────────────────────

def test_frontiere_puis_societe_valide(db92):
    text = _ask("et cosumar ?", _hist("rn microsoft 2024"))
    assert "Résultat net" in text
    assert "COSUMAR" in text and "2024" in text
    assert "850,3" in text


# ── 5. Classement hérité ─────────────────────────────────────

def test_classement_suivi_annee(db92):
    text = _ask("et en 2023 ?",
                _hist("qui paie le plus de dividende ?"))
    assert "classement 2023" in text
    assert "MANAGEM" in text  # DPS 25 en 2023, premier
    assert "CASH PLUS (2023) : non disponible" not in text


def test_plus_ne_resout_pas_cash_plus(db92):
    assert chat._resolve_company(
        "qui paie le plus de dividende ?", None) is None
    assert chat._resolve_company(
        "rn cash plus 2024", None) == "cash_plus"
    assert chat._companies_in(
        "qui paie le plus de dividende ?") == set()


# ── Non-régressions du cadre général ─────────────────────────

def test_suivis_classiques_toujours(db92):
    text = _ask("et 2023 ?", _hist("rn cosumar 2024"))
    assert "000 millions" in text
    text = _ask("et cih ?", _hist("rn cosumar 2024"))
    assert "CIH" in text and "900" in text
    text = _ask("roe", _hist("rn cosumar 2024"))
    assert "ROE" in text and "COSUMAR" in text
