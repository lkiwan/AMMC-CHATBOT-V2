# Ce que ce fichier vérifie : une RÉ-extraction met à jour les états
# structurés déjà en base (bilan, CPC, flux). Avant le correctif,
# persist_result n'écrivait un état que s'il n'existait pas encore —
# la première lecture, même fausse, restait figée pour toujours
# (constaté sur COSUMAR 2021 : flux d'exploitation resté à la
# capacité d'autofinancement, 1 353,9, au lieu de 2 073,2).
# Règle de fusion testée ici : une valeur nouvelle non vide remplace
# l'ancienne ; une valeur vide n'efface jamais ce qui existe.

"""
Unit tests for extraction.extract_financial_data.persist_result —
statement merge-update on re-extraction (SQLite in-memory).
"""
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from db.models import Base, CashFlow, Company, FinancialMetric, Report
from extraction.extract_financial_data import persist_result
from extraction.financial_extractor import (
    ExtractedMetric, ExtractedStatement, ExtractionResult,
)


@pytest.fixture()
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    company = Company(name="COSUMAR", normalized_name="cosumar")
    db.add(company)
    db.flush()
    report = Report(company_id=company.id, year=2021,
                    pdf_filename="annual_report.pdf")
    db.add(report)
    db.commit()
    yield db, report
    db.close()


def _result(fields):
    stmt = ExtractedStatement(
        statement_type="cash_flow", year=2021, unit="MMAD",
        source_page=84, confidence=0.9, fields=fields,
    )
    return ExtractionResult(
        pdf_path="x.pdf", file_hash="h", page_count=93,
        ocr_required=False, ocr_reason="", extraction_status="completed",
        metrics=[], statements={"cash_flow_2021": stmt},
        extraction_quality=0.9,
    )


class TestStatementMerge:
    def test_first_persist_creates(self, session):
        db, report = session
        persist_result(db, report, _result(
            {"operating_cash_flow": 1353.9, "net_change_in_cash": 1152.0}))
        db.commit()
        row = db.query(CashFlow).one()
        assert float(row.operating_cash_flow) == 1353.9

    def test_reextraction_corrects_values(self, session):
        db, report = session
        persist_result(db, report, _result(
            {"operating_cash_flow": 1353.9, "net_change_in_cash": 1152.0}))
        db.commit()
        persist_result(db, report, _result({
            "operating_cash_flow": 2073.2,
            "investing_cash_flow": -271.6,
            "financing_cash_flow": -649.5,
            "capex": -268.4,
            "net_change_in_cash": 1152.0,
        }))
        db.commit()
        row = db.query(CashFlow).one()
        assert float(row.operating_cash_flow) == 2073.2
        assert float(row.investing_cash_flow) == -271.6
        assert float(row.financing_cash_flow) == -649.5
        assert float(row.capex) == -268.4

    def test_empty_value_never_erases(self, session):
        db, report = session
        persist_result(db, report, _result(
            {"operating_cash_flow": 2073.2, "investing_cash_flow": -271.6}))
        db.commit()
        persist_result(db, report, _result(
            {"operating_cash_flow": None, "financing_cash_flow": -649.5}))
        db.commit()
        row = db.query(CashFlow).one()
        assert float(row.operating_cash_flow) == 2073.2
        assert float(row.investing_cash_flow) == -271.6
        assert float(row.financing_cash_flow) == -649.5


class TestLongTextGuard:
    """Un libellé géant (paragraphe collé par pdfplumber) ne doit
    plus tuer le rapport : les textes sont tronqués aux bornes des
    colonnes (300 / 200 / 50) avant insertion. C'était la cause
    unique des 14 derniers rapports en échec (2026-12-03)."""

    def test_oversized_texts_are_truncated(self, session):
        db, report = session
        metric = ExtractedMetric(
            metric_name="X" * 500,
            normalized_name="revenue",
            metric_category="revenue",
            statement_type="income_statement",
            year=2021,
            raw_value="9" * 400,
            value=123.0,
            unit="M" * 80,
            confidence=0.9,
        )
        result = ExtractionResult(
            pdf_path="x.pdf", file_hash="h", page_count=10,
            ocr_required=False, ocr_reason="",
            extraction_status="completed", metrics=[metric],
            statements={}, extraction_quality=0.9,
        )
        persist_result(db, report, result)
        db.commit()
        row = db.query(FinancialMetric).one()
        assert len(row.metric_name) == 300
        assert len(row.raw_value) == 200
        assert len(row.unit) == 50
        assert float(row.value) == 123.0


def _metric_result(value, unit, confidence, year=2021):
    metric = ExtractedMetric(
        metric_name="Résultat net",
        normalized_name="net_income",
        metric_category="profitability",
        statement_type="income_statement",
        year=year,
        raw_value=str(value),
        value=value,
        unit=unit,
        confidence=confidence,
    )
    return ExtractionResult(
        pdf_path="x.pdf", file_hash="h", page_count=10,
        ocr_required=False, ocr_reason="",
        extraction_status="completed", metrics=[metric],
        statements={}, extraction_quality=0.9,
    )


class TestEtape30Replace:
    """Étape 30 : le mode replace (--force) efface l'ancienne
    extraction du rapport ; une ligne « % » stockée est toujours
    remplaçable. Cas réel : CIH, faux résultat net à confiance
    1,00 que la ligne juste (0,85) ne pouvait pas déloger."""

    def test_percent_row_replaced_despite_confidence(self, session):
        db, report = session
        persist_result(db, report, _metric_result(622.007, "%", 1.0))
        db.commit()
        persist_result(db, report, _metric_result(622007.0, None, 0.85))
        db.commit()
        row = db.query(FinancialMetric).one()
        assert float(row.value) == 622007.0
        assert row.unit is None

    def test_replace_deletes_absent_rows(self, session):
        db, report = session
        persist_result(db, report, _metric_result(14070000.0, "%", 1.0, year=2024))
        db.commit()
        assert db.query(FinancialMetric).count() == 1
        # Nouvelle extraction sans cette ligne, en mode replace :
        # la ligne fantôme doit disparaître.
        empty = ExtractionResult(
            pdf_path="x.pdf", file_hash="h", page_count=10,
            ocr_required=False, ocr_reason="",
            extraction_status="completed", metrics=[],
            statements={}, extraction_quality=0.9,
        )
        persist_result(db, report, empty, replace=True)
        db.commit()
        assert db.query(FinancialMetric).count() == 0

    def test_no_replace_keeps_absent_rows(self, session):
        db, report = session
        persist_result(db, report, _metric_result(840.7, "MMAD", 0.95))
        db.commit()
        empty = ExtractionResult(
            pdf_path="x.pdf", file_hash="h", page_count=10,
            ocr_required=False, ocr_reason="",
            extraction_status="completed", metrics=[],
            statements={}, extraction_quality=0.9,
        )
        persist_result(db, report, empty)  # sans replace : fusion prudente
        db.commit()
        assert db.query(FinancialMetric).count() == 1
