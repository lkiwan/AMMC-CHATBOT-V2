"""Étape 46 — la couche « sens » : le signe d'abord, la
tendance ensuite. Le cas d'Omar : −1 % puis −0,5 % = deux
baisses, la seconde est MOINS MAUVAISE, jamais bonne."""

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
import api.interpretation as itp
from db.models import Base, Company, FinancialMetric, Report

META = {
    "cosumar_2022": {"company": "COSUMAR", "company_normalized": "cosumar",
                     "document_url": "https://example.test/c22.pdf"},
}


def _metric(company, report, metric, year, value):
    return FinancialMetric(
        company_id=company.id, report_id=report.id, year=year,
        metric_name=metric, normalized_metric_name=metric,
        value=value, unit="MMAD", confidence=0.95, source_page=88,
    )


@pytest.fixture()
def fake_db(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    db = factory()
    cosumar = Company(name="COSUMAR", normalized_name="cosumar", sector="Agro")
    db.add(cosumar)
    db.flush()
    reps = {}
    for y in (2020, 2021, 2022):
        r = Report(company_id=cosumar.id, year=y, chroma_stem=f"cosumar_{y}")
        db.add(r)
        reps[y] = r
    db.flush()
    db.add_all([
        # Chiffre d'affaires : 10 000 -> 9 900 (-1 %) -> 9 850,5 (-0,5 %)
        _metric(cosumar, reps[2020], "revenue", 2020, 10000.0),
        _metric(cosumar, reps[2021], "revenue", 2021, 9900.0),
        _metric(cosumar, reps[2022], "revenue", 2022, 9850.5),
        # Résultat net : perte -100 -> -50 (se réduit, reste une perte)
        _metric(cosumar, reps[2021], "net_income", 2021, -100.0),
        _metric(cosumar, reps[2022], "net_income", 2022, -50.0),
        # Résultat d'exploitation : +100 -> +114,5 (bon, en hausse)
        _metric(cosumar, reps[2021], "operating_income", 2021, 100.0),
        _metric(cosumar, reps[2022], "operating_income", 2022, 114.5),
    ])
    db.commit()
    db.close()
    monkeypatch.setattr(da, "SessionLocal", factory)
    monkeypatch.setattr(itp, "SessionLocal", factory)
    monkeypatch.setattr(da, "_pdf_url", lambda stem: META.get(stem, {}).get("document_url", ""))
    return factory


def test_omar_case_two_declines(fake_db):
    out = itp.interpretation_answer(
        "Le chiffre d'affaires de COSUMAR en 2022 est-il un bon résultat ?",
        "cosumar", 2022)
    assert out is not None
    text, _src = out
    assert "Moins mauvais, pas bon" in text
    assert "-0,5 %" in text or "-0.5" in text or "−0,5" in text


def test_shrinking_loss_stays_bad(fake_db):
    out = itp.interpretation_answer(
        "Le résultat net de COSUMAR en 2022 est-il un bon résultat ?",
        "cosumar", 2022)
    assert out is not None
    text, _src = out
    assert "reste un mauvais résultat" in text
    assert "Perte réduite" in text


def test_good_result(fake_db):
    out = itp.interpretation_answer(
        "Le résultat d'exploitation de COSUMAR en 2022 est-il un bon résultat ?",
        "cosumar", 2022)
    assert out is not None
    text, _src = out
    assert "Bon résultat" in text


def test_no_eval_marker_no_judgment(fake_db):
    assert itp.interpretation_answer(
        "Quel est le chiffre d'affaires de COSUMAR en 2022 ?",
        "cosumar", 2022) is None


def test_metric_hint_followup(fake_db):
    # « Et en 2022, c'est un bon résultat ? » sans indicateur
    # nommé : l'indicateur hérité (continuité) sert le jugement.
    out = itp.interpretation_answer(
        "Et en 2022, c'est un bon résultat ?", "cosumar", 2022,
        metric_hint="revenue")
    assert out is not None
