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
        # Pas de gross_profit en base. Étape 72 : absence
        # honnête déterministe (avant : None → refus du modèle).
        ratio_db()
        out = ratio_answer(
            "Quelle est la marge brute de COSUMAR en 2021 ?",
            "cosumar", 2021,
        )
        assert out is not None
        assert "non calculable" in out[0]

    def test_unknown_scale_abstains(self, ratio_db, monkeypatch):
        Session = ratio_db()
        db = Session()
        row = db.query(FinancialMetric).filter_by(
            normalized_metric_name="net_income").first()
        row.unit = None  # échelle inconnue (Étape 29b)
        db.commit()
        db.close()
        out = ratio_answer(
            "Quelle est la marge nette de COSUMAR en 2021 ?",
            "cosumar", 2021,
        )
        assert out is not None
        assert "non calculable" in out[0]


class TestEtape31SuspectYears:
    """Le garde-fou d'unité des ratios : la batterie du
    4 décembre 2026 a affiché une marge nette de 12 412,9 %
    parce que le CA 2023 de COSUMAR est stocké « KMAD » pour
    une valeur en MMAD. L'année incohérente est écartée, jamais
    affichée."""

    @pytest.fixture()
    def suspect_db(self, monkeypatch):
        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine)
        Session = sessionmaker(bind=engine)
        monkeypatch.setattr(da, "SessionLocal", Session)
        monkeypatch.setattr(da, "_pdf_url", lambda stem: "")
        db = Session()
        co = Company(name="COSUMAR", normalized_name="cosumar")
        db.add(co)
        db.flush()
        rep = Report(company_id=co.id, year=2021, pdf_path="x",
                     chroma_stem="cosumar_2021")
        db.add(rep)
        db.flush()
        rows = [
            (2020, "net_income", 818.0, "MMAD"),
            (2020, "revenue", 8630.2, "MMAD"),
            (2021, "net_income", 840.7, "MMAD"),
            (2021, "revenue", 9112.5, "MMAD"),
            (2022, "net_income", 826.6, "MMAD"),
            (2022, "revenue", 9800.0, "MMAD"),
            # l'année empoisonnée : valeur MMAD, étiquette KMAD
            (2023, "net_income", 1136.9, "MMAD"),
            (2023, "revenue", 9159.0, "KMAD"),
        ]
        for year, name, value, unit in rows:
            db.add(_metric(co, rep, year, name, value, unit))
        db.commit()
        db.close()
        return Session

    def test_all_years_skips_suspect(self, suspect_db):
        out = ratio_answer(
            "Donne-moi la marge nette de COSUMAR", "cosumar", None
        )
        assert out is not None
        text, _ = out
        assert "12 412" not in text
        assert "| 2021 | 9,2 %" in text
        assert "2023" in text and "écartée" in text  # le pied de note

    def test_single_suspect_year_abstains(self, suspect_db):
        # Année suspecte : jamais le ratio absurde — l'absence
        # honnête nomme les années calculables (Étape 72).
        out = ratio_answer(
            "Quelle est la marge nette de COSUMAR en 2023 ?",
            "cosumar", 2023,
        )
        assert out is not None
        assert "non calculable" in out[0]
        assert "2021" in out[0]
        assert ratio_answer(
            "Quelle est la marge nette de COSUMAR en 2021 ?",
            "cosumar", 2021,
        ) is not None


class TestEtape36Comparison:
    def test_compare_two_companies(self, ratio_db, monkeypatch):
        import extraction.build_index as bi
        monkeypatch.setattr(bi, "load_scraper_meta", lambda: {
            "cosumar_2021": {"company": "COSUMAR",
                             "company_normalized": "cosumar",
                             "document_url": ""},
            "cih_bank_2021": {"company": "CIH BANK",
                              "company_normalized": "cih_bank",
                              "document_url": ""},
        })
        Session = ratio_db()
        db = Session()
        cih = Company(name="CIH BANK", normalized_name="cih_bank")
        db.add(cih)
        db.flush()
        rep = Report(company_id=cih.id, year=2021, pdf_path="x",
                     chroma_stem="cih_bank_2021")
        db.add(rep)
        db.flush()
        db.add_all([
            _metric(cih, rep, 2021, "net_income", 500.0, "MMAD"),
            _metric(cih, rep, 2021, "net_banking_income", 5000.0, "MMAD"),
        ])
        db.commit()
        db.close()
        from api.ratios import ratio_comparison_answer
        out = ratio_comparison_answer(
            "Compare la marge nette de COSUMAR et de CIH Bank en 2021",
            2021,
        )
        assert out is not None
        text, _ = out
        assert "9,2 %" in text      # COSUMAR
        assert "10 %" in text       # CIH : 500 / 5 000 (PNB)
        assert "Écart" in text
