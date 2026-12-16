"""Étape 74 — garde de vraisemblance (batterie du 16 décembre :
« marge nette CIH 2024 : 81 868 548,6 % » servi avec confiance).
Un chiffre faux est pire qu'une absence honnête."""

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
from api.ratios import ratio_answer
from db.models import Base, Company, FinancialMetric, Report


def _metric(company, report, year, name, value, unit, conf=0.95):
    return FinancialMetric(
        company_id=company.id, report_id=report.id, year=year,
        metric_name=name, normalized_metric_name=name,
        value=value, unit=unit, confidence=conf, source_page=10,
    )


@pytest.fixture()
def poisoned_db(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    monkeypatch.setattr(da, "SessionLocal", Session)
    monkeypatch.setattr(da, "_pdf_url", lambda stem: "")
    db = Session()
    cih = Company(name="CIH Bank", normalized_name="cih_bank", sector="Banques")
    db.add(cih)
    db.flush()
    report = Report(company_id=cih.id, year=2024, pdf_path="x",
                    chroma_stem="cih_bank_2024")
    db.add(report)
    db.flush()
    db.add_all([
        # Le monstre collé (confiance haute) et la vraie ligne.
        _metric(cih, report, 2024, "net_income", 750043620007.0, "KMAD", 0.99),
        _metric(cih, report, 2024, "net_income", 620007.0, "KMAD", 0.85),
        _metric(cih, report, 2024, "net_banking_income", 916156.0, "KMAD"),
        # Zéro fantôme en concurrence avec la vraie ligne.
        _metric(cih, report, 2024, "equity", 0.0, "KMAD", 0.99),
        _metric(cih, report, 2024, "equity", 8500000.0, "KMAD", 0.85),
    ])
    db.commit()
    db.close()
    return Session


def test_glued_monster_never_served(poisoned_db):
    got = ratio_answer("marge nette cih 2024", "cih_bank", 2024)
    assert got is not None
    text, _ = got
    assert "81 868" not in text
    assert "67,7 %" in text  # 620 007 / 916 156


def test_ghost_zero_never_wins(poisoned_db):
    Session = poisoned_db
    db = Session()
    company = db.query(Company).first()
    best = da._best_rows(db, company, "equity")
    assert best[2024].value == 8500000.0
    db.close()
