"""Étape 89 — « bfr iam 2022 » servait toujours −28 734
MMAD (liquidité 0,4×) après l'Étape 88.

Lignes réelles consolidées IAM 2022 (SQL serveur) : chiffre
d'affaires 35 731, total actif 65 530, capitaux propres
13 895, actif circulant 15 673, passif circulant 42 535,
trésorerie 1 872, fournisseurs 14 660 MMAD. Les trois
signaux d'échelle sonnent (42 535 > CA, = 65 % du bilan,
= 2,7× l'actif circulant), mais le détail présent en base
dépassait le seuil de corroboration faible (50 % de la
masse : fournisseurs 34 % + autres lignes), ce qui annulait
le refus ; le détail était en outre cherché sans filtre de
scope.

Correctifs généraux : corroboration par paliers (≥ 3
signaux → détail ≥ 80 % de la masse, ≥ 2 lignes dont les
fournisseurs ; 2 signaux → ≥ 50 %), quatrième signal
(passif circulant > 75 % du passif hors capitaux propres ;
IAM : 82 %), ancres/détail dans le périmètre de la masse.
Profils légitimes à passif circulant élevé (BTP avances,
négoce) toujours servis quand leur détail corrobore.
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
def db89(monkeypatch):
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
    yield db, company.id, report.id
    db.close()


def _seed(db, company_id, report_id, values,
          scope="consolide", unit="MMAD"):
    from extraction.vocabulary import value_to_mad

    for name, value in values.items():
        db.add(FinancialMetric(
            company_id=company_id, report_id=report_id,
            year=2022, metric_name=name,
            normalized_metric_name=name, value=value,
            unit=unit, source_page=30,
            value_mad=value_to_mad(value, unit), scope=scope,
            framework="ifrs", confidence=0.95,
            metric_category="template"))
    db.commit()
    db.expunge_all()


# Lignes réelles IAM 2022 consolidées (SQL serveur).
_IAM = {
    "revenue": 35731.0, "total_assets": 65530.0,
    "total_liabilities": 65530.0, "equity": 13895.0,
    "current_assets": 15673.0,
    "current_liabilities": 42535.0, "cash": 1872.0,
    "trade_payables": 14660.0,
}
# Détail supplémentaire plausible : somme 27 660 = 65 % de
# la masse — au-dessus du seuil faible Étape 88 (50 %),
# sous le palier fort Étape 89 (80 %).
_IAM_DETAIL_65 = {
    "other_current_liabilities": 8000.0,
    "current_financial_debt": 5000.0,
}


def test_bfr_iam_exact_detail_faible_refuse(db89):
    db, cid, rid = db89
    _seed(db, cid, rid, {**_IAM, **_IAM_DETAIL_65})
    got = ratios.bfr_answer("bfr maroc telecom 2022",
                            "maroc_telecom", 2022)
    assert got is not None
    assert "28 734" not in got[0]
    assert "non calculable" in got[0]


def test_liquidite_iam_exact_refusee(db89):
    db, cid, rid = db89
    _seed(db, cid, rid, {**_IAM, **_IAM_DETAIL_65})
    got = ratios.ratio_answer(
        "liquidité générale maroc telecom 2022",
        "maroc_telecom", 2022)
    assert got is not None
    assert "0,4×" not in got[0]
    assert "42 535" not in got[0]
    assert "non calculable" in got[0]


def test_bfr_iam_repli_bfre_etiquete(db89):
    # Masse refusée mais postes d'exploitation présents :
    # BFR d'exploitation étiqueté, jamais le −28 734.
    db, cid, rid = db89
    _seed(db, cid, rid, {
        **_IAM, **_IAM_DETAIL_65,
        "inventory": 900.0, "trade_receivables": 5200.0,
    })
    got = ratios.bfr_answer("bfr maroc telecom 2022",
                            "maroc_telecom", 2022)
    assert got is not None
    assert "28 734" not in got[0]
    assert "BFR d'exploitation" in got[0]


def test_detail_social_ne_corroborre_pas_consolide(db89):
    # Le détail qui faisait passer la masse est social :
    # il ne corrobore pas une masse consolidée.
    db, cid, rid = db89
    _seed(db, cid, rid, _IAM)
    _seed(db, cid, rid, _IAM_DETAIL_65, scope="social")
    got = ratios.bfr_answer("bfr maroc telecom 2022",
                            "maroc_telecom", 2022)
    assert got is not None
    assert "28 734" not in got[0]
    assert "non calculable" in got[0]


def test_corroboration_forte_sert(db89):
    # Même forme d'échelle mais détail ≥ 80 % avec
    # fournisseurs : l'état se corrobore lui-même, on sert.
    db, cid, rid = db89
    _seed(db, cid, rid, {
        **_IAM,
        "other_current_liabilities": 12000.0,
        "current_financial_debt": 9000.0,
    })  # détail 35 660 = 84 % de la masse
    got = ratios.bfr_answer("bfr maroc telecom 2022",
                            "maroc_telecom", 2022)
    assert got is not None and "28 734" in got[0]


def test_btp_avances_trois_signaux_detail_fort_servi(db89):
    # BTP légitime : passif circulant > CA, > 55 % du
    # bilan, > 75 % du passif hors capitaux propres
    # (avances clients), mais détail à 92 % de la masse.
    db, cid, rid = db89
    _seed(db, cid, rid, {
        "current_assets": 8000.0, "cash": 500.0,
        "current_liabilities": 9000.0,
        "total_assets": 14000.0, "equity": 3000.0,
        "revenue": 7000.0,
        "trade_payables": 3500.0,
        "customer_advances": 4000.0,
        "other_current_liabilities": 800.0,
    })
    got = ratios.bfr_answer("bfr maroc telecom 2022",
                            "maroc_telecom", 2022)
    assert got is not None and "1 500" in got[0]


def test_negoce_deux_signaux_detail_faible_servi(db89):
    # Négoce : passif circulant > 55 % du bilan et > 75 %
    # du passif hors capitaux propres (fournisseurs
    # dominants), détail à 65 % — palier faible suffit.
    db, cid, rid = db89
    _seed(db, cid, rid, {
        "current_assets": 9000.0, "cash": 300.0,
        "current_liabilities": 8000.0,
        "total_assets": 13000.0, "equity": 2500.0,
        "revenue": 30000.0,
        "trade_payables": 5200.0,
    })
    got = ratios.bfr_answer("bfr maroc telecom 2022",
                            "maroc_telecom", 2022)
    assert got is not None and "700" in got[0]
