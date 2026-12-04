"""Étape 29b — échelle inconnue = pas de comparaison, affichage
honnête. Cas réel : CIH 2021, résultat net 622 007 lu dans le
tableau sectoriel (en milliers, unité non imprimée sur la page).
Avant : l'unité absente était traitée comme du MAD, donc
comparable à n'importe quoi. Maintenant : _to_mad rend None,
la comparaison s'abstient, et l'affichage dit « non précisée ».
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
from db.models import Base, Company, FinancialMetric, Report


@pytest.fixture()
def unitless_db(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    monkeypatch.setattr(da, "SessionLocal", Session)

    def build():
        db = Session()
        cosumar = Company(name="COSUMAR", normalized_name="cosumar")
        cih = Company(name="CIH Bank", normalized_name="cih_bank")
        db.add_all([cosumar, cih])
        db.flush()
        r1 = Report(
            company_id=cosumar.id, year=2021, pdf_path="x",
            chroma_stem="cosumar_2021",
        )
        r2 = Report(
            company_id=cih.id, year=2021, pdf_path="y",
            chroma_stem="cih_bank_2021",
        )
        db.add_all([r1, r2])
        db.flush()
        db.add_all([
            FinancialMetric(
                company_id=cosumar.id, report_id=r1.id, year=2021,
                metric_name="Résultat net",
                normalized_metric_name="net_income",
                value=840.7, unit="MMAD", confidence=0.95,
                source_page=82,
            ),
            FinancialMetric(
                company_id=cih.id, report_id=r2.id, year=2021,
                metric_name="Résultat net",
                normalized_metric_name="net_income",
                value=622007, unit=None, confidence=0.85,
                source_page=28,
            ),
        ])
        db.commit()
        return Session

    return build


class TestUnknownScale:
    def test_to_mad_unitless_is_none(self):
        assert da._to_mad(622007, None) is None
        assert da._to_mad(622007, "") is None
        assert da._to_mad(840.7, "MMAD") == 840_700_000.0

    def test_comparison_abstains(self, unitless_db):
        unitless_db()
        assert da.comparison_answer(
            "Compare le résultat net de COSUMAR et de CIH Bank en 2021",
            2021,
        ) is None

    def test_single_answer_says_unit_unknown(self, unitless_db):
        unitless_db()
        out = da.metric_answer(
            "Quel est le résultat net de CIH Bank en 2021 ?",
            "cih_bank", 2021,
        )
        assert out is not None
        text, _sources = out
        assert "622 007" in text
        assert "unité non précisée" in text
