"""Étape 87 — tests Omar : « bfr iam 2022 », « capital cih 2025 ».

- « capital » télégraphique = capital social déterministe ;
  audit des mots courants (dettes, ventes, effectif, cours,
  nombre d'actions…) : reconnu + société = déterministe ou
  absence honnête, jamais le LLM.
- BFR/liquidité : ingrédients même scope, masses tenant
  dans le bilan, voies dérivée et BFR d'exploitation.
- Bilan gabarit : un seul scope, lignes incohérentes
  retirées (totaux contradictoires, dérisoires, enfant >
  parent, financement permanent < capitaux propres).
- Enum « dividend » (même famille que « template » Étape 86).
- Pertes batterie Étape 86 : bfr cosumar (voie exploitation),
  dividende lesieur (enum), cpc fenie (absence cohérente).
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
import api.ratios as ratios
import api.statement_tables as statement_tables
from db.models import (
    Base, Company, FinancialMetric, IncomeStatement,
    MetricCategory, Report, SharesOutstanding, StatementType,
)
from extraction.vocabulary import (
    _CATEGORY_MAP, _STATEMENT_MAP,
    normalize_metric_name_fuzzy as normalize_q,
)


@pytest.fixture()
def db87(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    for module in (da, statement_tables, dividends):
        monkeypatch.setattr(module, "SessionLocal", Session,
                            raising=False)
    monkeypatch.setattr(ratios.da, "SessionLocal", Session)
    monkeypatch.setattr(da, "_companies_in_question",
                        lambda q: [])
    db = Session()
    company = Company(name="COSUMAR", normalized_name="cosumar",
                      sector="Agroalimentaire")
    db.add(company)
    db.flush()
    report = Report(company_id=company.id, year=2024,
                    chroma_stem="cosumar_2024")
    db.add(report)
    db.commit()
    yield db, company, report
    db.close()


def _metric(company, report, name, value, year=2024,
            unit="MMAD", **kw):
    from extraction.vocabulary import value_to_mad

    kw.setdefault("scope", "consolide")
    kw.setdefault("framework", "pcg")
    kw.setdefault("confidence", 0.95)
    kw.setdefault("metric_category", "template")
    return FinancialMetric(
        company_id=company.id, report_id=report.id, year=year,
        metric_name=name, normalized_metric_name=name,
        value=value, unit=unit, source_page=30,
        value_mad=value_to_mad(value, unit), **kw)


# ── 1. Mots télégraphiques ───────────────────────────────────

def test_capital_et_audit_mots_courants():
    assert normalize_q("capital cih 2025") == "share_capital"
    assert normalize_q("capital social cih 2025") == "share_capital"
    # Désambiguïsation : fonds/capitaux propres = equity.
    assert normalize_q("fonds propres cih 2025") == "equity"
    assert normalize_q("capitaux propres cih 2025") == "equity"
    assert normalize_q("tresorerie cosumar 2024") == "cash"
    assert normalize_q("dettes cosumar 2024") == "debt"
    assert normalize_q("dettes fournisseurs cosumar 2024") \
        == "trade_payables"
    assert normalize_q("creances cosumar 2024") == "receivables"
    assert normalize_q("stocks cosumar 2024") == "inventory"
    assert normalize_q("provisions cosumar 2024") \
        == "bank_provisions"
    assert normalize_q("ventes cosumar 2024") == "revenue"
    assert normalize_q("clients cosumar 2024") \
        == "trade_receivables"
    assert normalize_q("fournisseurs cosumar 2024") \
        == "trade_payables"


def test_capital_deterministe_ou_absence(db87):
    db, company, report = db87
    # Sans donnée : absence honnête, pas None (LLM).
    got = da.metric_answer("capital cosumar 2024", "cosumar",
                           2024)
    assert got is not None and "pas de donnée" in got[0]
    db.add(_metric(company, report, "share_capital", 943.0))
    db.commit()
    db.expunge_all()
    got = da.metric_answer("capital cosumar 2024", "cosumar",
                           2024)
    assert got is not None and "943" in got[0]
    assert "Capital social" in got[0]


def test_concepts_effectif_cours_actions(db87):
    db, company, report = db87
    got = da.metric_answer("effectif cosumar 2024", "cosumar",
                           2024)
    assert got is not None and "non disponible" in got[0]
    got = da.metric_answer("cours de l'action cosumar 2024",
                           "cosumar", 2024)
    assert got is not None and "marché" in got[0]
    # Nombre d'actions : en base, servi.
    db.add(SharesOutstanding(
        company_id=company.id, year=2024,
        shares_end=94_270_000, nominal_mad=10.0))
    db.commit()
    db.expunge_all()
    got = da.metric_answer("nombre d'actions cosumar 2024",
                           "cosumar", 2024)
    assert got is not None and "94 270 000" in got[0]


# ── 2. BFR / liquidité cohérents ─────────────────────────────

def _seed_bilan(db, company, report, values, **kw):
    for name, value in values.items():
        db.add(_metric(company, report, name, value, **kw))
    db.commit()


def test_bfr_scope_melange_refuse(db87):
    db, company, report = db87
    # Cas IAM : actif circulant consolidé, passif circulant
    # social énorme — mélange refusé, absence honnête.
    _seed_bilan(db, company, report, {
        "current_assets": 15673.0, "cash": 1872.0,
        "total_assets": 70374.0, "equity": 18702.0,
    })
    db.add(_metric(company, report, "current_liabilities",
                   42535.0, scope="social"))
    db.commit()
    got = ratios.bfr_answer("bfr cosumar 2024", "cosumar",
                            2024)
    assert got is not None
    assert "non calculable" in got[0]
    assert "28 734" not in got[0]


def test_bfr_passif_circulant_superieur_total_refuse(db87):
    db, company, report = db87
    _seed_bilan(db, company, report, {
        "current_assets": 8000.0, "cash": 400.0,
        "current_liabilities": 42535.0,
        "total_assets": 12589.0,
        "total_liabilities": 12589.0, "equity": 5885.0,
    })
    got = ratios.bfr_answer("bfr cosumar 2024", "cosumar",
                            2024)
    assert got is not None and "non calculable" in got[0]


def test_bfr_masses_coherentes_et_voie_exploitation(db87):
    db, company, report = db87
    _seed_bilan(db, company, report, {
        "current_assets": 8118.5, "cash": 383.2,
        "current_liabilities": 5730.2,
        "total_assets": 12589.2,
    })
    got = ratios.bfr_answer("bfr cosumar 2024", "cosumar",
                            2024)
    assert got is not None and "2 005,1" in got[0]


def test_bfr_cosumar_sans_masses_voie_exploitation(db87):
    # Perte batterie Étape 86 : masses absentes, postes
    # gabarit présents -> BFR d'exploitation étiqueté.
    db, company, report = db87
    _seed_bilan(db, company, report, {
        "inventory": 2974.2, "trade_receivables": 1203.6,
        "trade_payables": 4371.5, "total_assets": 12589.2,
    })
    got = ratios.bfr_answer("bfr cosumar 2024", "cosumar",
                            2024)
    assert got is not None
    assert "BFR d'exploitation" in got[0]
    assert "-193,7" in got[0]


def test_liquidite_incoherente_refusee(db87):
    db, company, report = db87
    _seed_bilan(db, company, report, {
        "current_assets": 8000.0,
        "current_liabilities": 42535.0,
        "total_assets": 12589.0,
    })
    got = ratios.ratio_answer(
        "liquidité générale cosumar 2024", "cosumar", 2024)
    assert got is not None and "non calculable" in got[0]


# ── 3. Bilan gabarit : scope unique + cohérence ──────────────

def test_bilan_scope_unique_et_lignes_incoherentes(db87):
    db, company, report = db87
    _seed_bilan(db, company, report, {
        "tangible_fixed_assets": 3912.6, "inventory": 2974.2,
        "trade_receivables": 1203.6, "cash": 383.2,
        "current_assets": 8118.5, "total_assets": 12589.2,
        "equity": 5885.6, "current_liabilities": 5730.2,
        "trade_payables": 4371.5,
        # Total passif = dettes seules (autre sémantique) :
        # retiré plutôt que contradictoire.
        "total_liabilities": 6703.6,
        # Dérisoire mal lu : retiré.
        "financing_debt": 1.0,
    })
    # Ligne sociale qui ne doit pas se mélanger.
    db.add(_metric(company, report, "permanent_financing",
                   16743.0, scope="social"))
    db.commit()
    got = statement_tables.statement_answer(
        "bilan cosumar 2024", "cosumar", 2024)
    assert got is not None
    assert "12 589,2" in got[0]
    assert "6 703,6" not in got[0]
    assert "Financement permanent" not in got[0]
    assert "Dettes de financement" not in got[0]


def test_bilan_enfant_superieur_parent_retire(db87):
    db, company, report = db87
    _seed_bilan(db, company, report, {
        "tangible_fixed_assets": 3912.6, "inventory": 2974.2,
        "trade_receivables": 1203.6, "cash": 383.2,
        "current_assets": 8118.5, "total_assets": 12589.2,
        "equity": 5885.6, "current_liabilities": 5730.2,
        # Enfant > parent imprimé : retiré.
        "trade_payables": 9000.0,
    })
    got = statement_tables.statement_answer(
        "bilan cosumar 2024", "cosumar", 2024)
    assert got is not None
    assert "9 000" not in got[0]


# ── 4. Pertes batterie Étape 86 ──────────────────────────────

def test_enum_dividend_et_audit_enums():
    assert MetricCategory("dividend") is MetricCategory.DIVIDEND
    # Toute valeur écrite par le vocabulaire doit exister
    # dans les enums de lecture (familles template/dividend).
    for value in set(_CATEGORY_MAP.values()):
        MetricCategory(value)
    for value in set(_STATEMENT_MAP.values()):
        StatementType(value)


def test_dividende_sans_evenement_lit_les_lignes(db87):
    # Cas Lesieur : pas d'événement daté, total versé en
    # lignes (catégorie « dividend ») — lisible, servi.
    db, company, report = db87
    row = _metric(company, report, "dividends", -1.0,
                  metric_category="dividend")
    db.add(row)
    db.commit()
    db.expunge_all()
    got = dividends.dividend_answer(
        "dividende cosumar 2024", "cosumar", 2024)
    assert got is not None
    assert "Dividendes versés" in got[0]


def test_cpc_absence_sans_annee_disponible_fantome(db87):
    # Cas FENIE : table large présente mais colonne
    # comparative recopiée (garde Étape 85) — l'absence ne
    # doit pas annoncer l'année comme disponible.
    db, company, report = db87
    prev = Report(company_id=company.id, year=2023,
                  chroma_stem="cosumar_2023")
    db.add(prev)
    db.flush()
    values = dict(revenue=707.0, operating_income=24.0,
                  finance_result=-4.0, profit_before_tax=19.0,
                  net_income=14.0, unit="MMAD")
    db.add(IncomeStatement(report_id=prev.id,
                           company_id=company.id, year=2023,
                           **values))
    db.add(IncomeStatement(report_id=report.id,
                           company_id=company.id, year=2024,
                           **values))
    db.commit()
    db.expunge_all()
    got = statement_tables.statement_answer(
        "cpc cosumar 2024", "cosumar", 2024)
    assert got is not None
    assert "non disponible" in got[0]
    assert "Années disponibles : 2024" not in got[0]
