"""Étape 26 — les ratios calculés par le programme.

Cas central : la question piège du 4 décembre 2026, « Quelle
est la marge nette de COSUMAR en 2021 ? », refusée à l'époque.
Avec résultat net 840,7 et chiffre d'affaires 9 112,5 (millions
de MAD), la réponse doit être 9,2 %, avec la formule montrée.
Une échelle inconnue (unité absente, Étape 29b) fait s'abstenir.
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
from api.ratios import ratio_answer
from db.models import Base, Company, FinancialMetric, Report


def _metric(company, report, year, name, value, unit):
    return FinancialMetric(
        company_id=company.id, report_id=report.id, year=year,
        metric_name=name, normalized_metric_name=name,
        value=value, unit=unit, confidence=0.95, source_page=82,
    )


@pytest.fixture()
def ratio_db(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    monkeypatch.setattr(da, "SessionLocal", Session)
    monkeypatch.setattr(da, "_pdf_url", lambda stem: "")

    def build():
        db = Session()
        cosumar = Company(name="COSUMAR", normalized_name="cosumar")
        db.add(cosumar)
        db.flush()
        report = Report(
            company_id=cosumar.id, year=2021, pdf_path="x",
            chroma_stem="cosumar_2021",
        )
        db.add(report)
        db.flush()
        db.add_all([
            _metric(cosumar, report, 2021, "net_income", 840.7, "MMAD"),
            _metric(cosumar, report, 2021, "revenue", 9112.5, "MMAD"),
            _metric(cosumar, report, 2021, "equity", 5411.4, "MMAD"),
            _metric(cosumar, report, 2021, "total_assets", 12155.3, "MMAD"),
        ])
        db.commit()
        db.close()
        return Session

    return build


class TestRatios:
    def test_marge_nette(self, ratio_db):
        ratio_db()
        out = ratio_answer(
            "Quelle est la marge nette de COSUMAR en 2021 ?",
            "cosumar", 2021,
        )
        assert out is not None
        text, sources = out
        assert "9,2 %" in text
        assert "840,7 ÷ 9 112,5" in text
        assert len(sources) >= 1

    def test_roe(self, ratio_db):
        ratio_db()
        out = ratio_answer(
            "Quel est le ROE de COSUMAR en 2021 ?", "cosumar", 2021
        )
        assert out is not None
        text, _ = out
        assert "15,5 %" in text  # 840,7 / 5 411,4

    def test_all_years(self, ratio_db):
        ratio_db()
        out = ratio_answer(
            "Donne-moi la marge nette de COSUMAR", "cosumar", None
        )
        assert out is not None
        text, _ = out
        assert "| 2021 | 9,2 %" in text

    def test_not_a_ratio_question(self, ratio_db):
        ratio_db()
        assert ratio_answer(
            "Quel est le résultat net de COSUMAR en 2021 ?",
            "cosumar", 2021,
        ) is None

    def test_missing_operand_abstains(self, ratio_db):
        ratio_db()
        assert ratio_answer(
            "Quelle est la marge brute de COSUMAR en 2021 ?",
            "cosumar", 2021,
        ) is None  # pas de gross_profit en base

    def test_unknown_scale_abstains(self, ratio_db, monkeypatch):
        Session = ratio_db()
        db = Session()
        row = db.query(FinancialMetric).filter_by(
            normalized_metric_name="net_income").first()
        row.unit = None  # échelle inconnue (Étape 29b)
        db.commit()
        db.close()
        assert ratio_answer(
            "Quelle est la marge nette de COSUMAR en 2021 ?",
            "cosumar", 2021,
        ) is None
