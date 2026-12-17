"""Étape 88 — « bfr iam 2022 » servait encore −28 734 MMAD
après l'Étape 87 : passif circulant 42 535, même scope que
l'actif circulant (15 673), sous le total actif (~70k) et
sous le passif hors capitaux propres, identité
capitaux propres + passif non courant + passif circulant
non vérifiable — toutes les gardes passaient.

Contrôles ajoutés, généraux :
- masse circulante contre somme de ses lignes de détail
  du gabarit (masse ≫ détail ou détail > masse = refus) ;
- signaux d'échelle du passif circulant (> chiffre
  d'affaires, > 55 % du total bilan, > 2,5× l'actif
  circulant) : deux signaux sans corroboration du détail
  = refus ; un seul signal ne refuse jamais.
Absence honnête (ou BFR d'exploitation étiqueté) plutôt
qu'un chiffre suspect.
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
import api.ratios as ratios
import api.statement_tables as statement_tables
from db.models import Base, Company, FinancialMetric, Report


@pytest.fixture()
def db88(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    for module in (da, statement_tables):
        monkeypatch.setattr(module, "SessionLocal", Session,
                            raising=False)
    monkeypatch.setattr(ratios.da, "SessionLocal", Session)
    monkeypatch.setattr(da, "_companies_in_question",
                        lambda q: [])
    db = Session()
    company = Company(name="MAROC TELECOM",
                      normalized_name="maroc_telecom",
                      sector="Télécoms")
    db.add(company)
    db.flush()
    report = Report(company_id=company.id, year=2022,
                    chroma_stem="maroc_telecom_2022")
    db.add(report)
    db.commit()
    yield db, company, report
    db.close()


def _metric(company, report, name, value, year=2022,
            unit="MMAD", **kw):
    from extraction.vocabulary import value_to_mad

    kw.setdefault("scope", "consolide")
    kw.setdefault("framework", "ifrs")
    kw.setdefault("confidence", 0.95)
    kw.setdefault("metric_category", "template")
    return FinancialMetric(
        company_id=company.id, report_id=report.id, year=year,
        metric_name=name, normalized_metric_name=name,
        value=value, unit=unit, source_page=30,
        value_mad=value_to_mad(value, unit), **kw)


def _seed(db, company, report, values, **kw):
    for name, value in values.items():
        db.add(_metric(company, report, name, value, **kw))
    db.commit()
    db.expunge_all()


# Forme IAM 2022 telle que servie en direct : même scope,
# passif circulant suspect mais sous toutes les bornes
# Étape 87 (total actif 70 374, capitaux propres 18 702,
# pas de passif non courant lisible).
_IAM = {
    "current_assets": 15673.0, "cash": 1872.0,
    "current_liabilities": 42535.0,
    "total_assets": 70374.0, "equity": 18702.0,
    "revenue": 35723.0,
}


def test_bfr_iam_signaux_echelle_refuse(db88):
    db, company, report = db88
    _seed(db, company, report, _IAM)
    got = ratios.bfr_answer("bfr maroc telecom 2022",
                            "maroc_telecom", 2022)
    assert got is not None
    assert "28 734" not in got[0]
    assert "non calculable" in got[0]


def test_bfr_iam_detail_contredit_masse(db88):
    # Lignes de détail présentes et très inférieures à la
    # masse imprimée : la masse est mal lue. Le BFR
    # d'exploitation étiqueté prend le relais, jamais le
    # −28 734.
    db, company, report = db88
    _seed(db, company, report, {
        **_IAM,
        "inventory": 900.0, "trade_receivables": 5200.0,
        "trade_payables": 6100.0,
        "other_current_liabilities": 3400.0,
        "current_financial_debt": 2800.0,
    })
    got = ratios.bfr_answer("bfr maroc telecom 2022",
                            "maroc_telecom", 2022)
    assert got is not None
    assert "28 734" not in got[0]
    assert "BFR d'exploitation" in got[0]


def test_liquidite_iam_refusee(db88):
    db, company, report = db88
    _seed(db, company, report, _IAM)
    got = ratios.ratio_answer(
        "liquidité générale maroc telecom 2022",
        "maroc_telecom", 2022)
    # Refus déterministe ou absence honnête, jamais 0,37×
    # calculé sur la masse suspecte.
    if got is not None:
        assert "0,37" not in got[0]


def test_un_seul_signal_ne_refuse_pas(db88):
    # Profil BTP/négoce légitime : passif circulant > CA
    # (avances clients) mais part du bilan et rapport à
    # l'actif circulant normaux, détail corroborant.
    db, company, report = db88
    _seed(db, company, report, {
        "current_assets": 9000.0, "cash": 1000.0,
        "current_liabilities": 6500.0,
        "total_assets": 20000.0, "equity": 8000.0,
        "revenue": 5000.0,
        "trade_payables": 3000.0,
        "customer_advances": 2500.0,
        "other_current_liabilities": 800.0,
    })
    got = ratios.bfr_answer("bfr maroc telecom 2022",
                            "maroc_telecom", 2022)
    assert got is not None and "1 500" in got[0]


def test_detail_superieur_masse_refuse(db88):
    # Détail > masse imprimée : masse sous-lue, refus.
    db, company, report = db88
    _seed(db, company, report, {
        "current_assets": 8000.0, "cash": 400.0,
        "current_liabilities": 3000.0,
        "total_assets": 12589.0, "equity": 5885.0,
        "revenue": 10238.0,
        "trade_payables": 4371.5,
        "other_current_liabilities": 900.0,
    })
    got = ratios.bfr_answer("bfr maroc telecom 2022",
                            "maroc_telecom", 2022)
    assert got is not None
    assert "4 600" not in got[0]  # (8000−400)−3000 suspect


def test_actif_circulant_contredit_detail(db88):
    db, company, report = db88
    _seed(db, company, report, {
        "current_assets": 40000.0, "cash": 1000.0,
        "current_liabilities": 6000.0,
        "total_assets": 70374.0, "equity": 18702.0,
        "revenue": 35723.0,
        "inventory": 900.0, "trade_receivables": 5200.0,
        "other_current_assets": 1500.0,
    })
    got = ratios.bfr_answer("bfr maroc telecom 2022",
                            "maroc_telecom", 2022)
    assert got is not None
    assert "33 000" not in got[0]  # (40000−1000)−6000 suspect


def test_masses_coherentes_toujours_servies(db88):
    # Forme COSUMAR 2024 : aucun signal, détail cohérent.
    db, company, report = db88
    _seed(db, company, report, {
        "current_assets": 8118.5, "cash": 383.2,
        "current_liabilities": 5730.2,
        "total_assets": 12589.2, "equity": 5885.6,
        "revenue": 10238.6,
        "inventory": 2974.2, "trade_receivables": 1203.6,
        "other_current_assets": 3557.5,
        "trade_payables": 4371.5,
        "other_current_liabilities": 900.0,
    })
    got = ratios.bfr_answer("bfr maroc telecom 2022",
                            "maroc_telecom", 2022)
    assert got is not None and "2 005,1" in got[0]
