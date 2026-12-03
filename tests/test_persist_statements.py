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

from db.models import Base, CashFlow, Company, Report
from extraction.extract_financial_data import persist_result
from extraction.financial_extractor import ExtractedStatement, ExtractionResult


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
