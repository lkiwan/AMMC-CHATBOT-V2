"""Étape 47 — le garde-fou d'incohérence doit aussi surveiller
la branche « unité unique » : Maroc Telecom avait toutes ses
années en KMAD, et un montant 700 fois plus grand que les
autres passait sans avertissement."""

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
from db.models import Base, Company, FinancialMetric, Report

META = {
    "maroc_telecom_2021": {"company": "MAROC TELECOM",
                           "company_normalized": "maroc_telecom",
                           "document_url": "https://example.test/mt.pdf"},
}


@pytest.fixture()
def fake_db(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    db = factory()
    mt = Company(name="MAROC TELECOM", normalized_name="maroc_telecom", sector="Telecom")
    db.add(mt)
    db.flush()
    r = Report(company_id=mt.id, year=2021, chroma_stem="maroc_telecom_2021")
    db.add(r)
    db.flush()
    for year, value in [(2019, 9293.0), (2020, 8419.0),
                        (2021, 5644052.0), (2022, 8013.0)]:
        db.add(FinancialMetric(
            company_id=mt.id, report_id=r.id, year=year,
            metric_name="Résultat net", normalized_metric_name="net_income",
            value=value, unit="KMAD", confidence=0.9, source_page=203))
    db.commit()
    db.close()
    monkeypatch.setattr(da, "SessionLocal", factory)
    monkeypatch.setattr(da, "_pdf_url", lambda stem: META.get(stem, {}).get("document_url", ""))
    return factory


def test_same_unit_outlier_is_flagged(fake_db):
    out = da.metric_answer(
        "Quel est le résultat net de MAROC TELECOM ?", "maroc_telecom", None)
    assert out is not None
    text, _src = out
    assert "⚠" in text
    assert "2021" in text
