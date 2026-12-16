"""Étape 41 — le BFR calculé par le programme, et « bfr »
reconnu comme un terme financier (pas du charabia)."""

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
from api.conversation import conversation_answer
from api.ratios import bfr_answer
from db.models import Base, Company, FinancialMetric, Report


def _metric(company, report, year, name, value, unit):
    return FinancialMetric(
        company_id=company.id, report_id=report.id, year=year,
        metric_name=name, normalized_metric_name=name,
        value=value, unit=unit, confidence=0.95, source_page=84,
    )


@pytest.fixture()
def bfr_db(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    monkeypatch.setattr(da, "SessionLocal", Session)
    monkeypatch.setattr(da, "_pdf_url", lambda stem: "")
    db = Session()
    cosumar = Company(name="COSUMAR", normalized_name="cosumar")
    db.add(cosumar)
    db.flush()
    report = Report(company_id=cosumar.id, year=2021, pdf_path="x",
                    chroma_stem="cosumar_2021")
    db.add(report)
    db.flush()
    db.add_all([
        _metric(cosumar, report, 2021, "current_assets", 6000.0, "MMAD"),
        _metric(cosumar, report, 2021, "cash", 1152.0, "MMAD"),
        _metric(cosumar, report, 2021, "current_liabilities", 3000.0, "MMAD"),
    ])
    db.commit()
    db.close()


def test_bfr_computed(bfr_db):
    # (6 000 − 1 152) − 3 000 = 1 848 millions de MAD.
    got = bfr_answer("Quel est le BFR de COSUMAR en 2021 ?", "cosumar", 2021)
    assert got is not None
    text, sources = got
    assert "1 848" in text
    assert "fonds de roulement" in text
    assert sources


def test_bfr_long_form_detected(bfr_db):
    got = bfr_answer(
        "Quel est le besoin en fonds de roulement de COSUMAR en 2021 ?",
        "cosumar", 2021)
    assert got is not None


def test_bfr_missing_component_abstains(bfr_db):
    # Étape 71 : composante absente pour l'année demandée →
    # absence honnête et déterministe (avant : None, et la
    # question tombait dans le refus du modèle). Les années
    # calculables sont nommées.
    got = bfr_answer("Quel est le BFR de COSUMAR en 2019 ?", "cosumar", 2019)
    assert got is not None
    text, sources = got
    assert "non calculable" in text
    assert "2021" in text
    assert sources == []
    # Une question qui ne parle pas du BFR ne déclenche rien.
    assert bfr_answer(
        "Quel est le résultat net de COSUMAR en 2021 ?",
        "cosumar", 2021) is None


def test_bfr_word_is_not_gibberish():
    answer = conversation_answer("bfr")
    assert answer is not None
    assert "fonds de roulement" in answer
    assert "pas compris" not in answer


def test_real_gibberish_still_caught():
    answer = conversation_answer("asdf")
    assert answer is not None
    assert "pas compris" in answer
