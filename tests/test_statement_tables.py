# Ce que ce fichier vérifie : le mode tableau du chat
# (api/statement_tables.py) — la détection des demandes d'états
# complets, et le rendu markdown depuis une base SQLite de test
# qui imite PostgreSQL. Aucune vraie base requise.

"""
Unit tests for api.statement_tables — statement detection + rendering.
"""
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import api.statement_tables as st
from db.models import Base, CashFlow, Company, Report


class TestDetection:
    def test_flux_request(self):
        spec = st.detect_statement_kind(
            "Donne-moi le tableau de flux de trésorerie consolidés de COSUMAR en 2021"
        )
        assert spec is not None and spec["kind"] == "flux"

    def test_bilan_request(self):
        spec = st.detect_statement_kind("Montre-moi le tableau du bilan de COSUMAR")
        assert spec is not None and spec["kind"] == "bilan"

    def test_cpc_request(self):
        spec = st.detect_statement_kind(
            "Affiche le compte de produits et charges de COSUMAR"
        )
        assert spec is not None and spec["kind"] == "cpc"

    def test_plain_figure_question_is_not_a_table(self):
        # Un chiffre seul (« quel est le total… ») ne doit PAS
        # déclencher le mode tableau.
        assert st.detect_statement_kind("Quel est le total de l'actif de COSUMAR en 2021 ?") is None
        assert st.detect_statement_kind("Quel est le résultat net de COSUMAR ?") is None

    def test_statement_without_request_is_not_a_table(self):
        assert st.detect_statement_kind("Le bilan de COSUMAR est équilibré") is None


class TestFormat:
    def test_french_numbers(self):
        assert st._fmt(12155.3) == "12 155,3"
        assert st._fmt(764.0) == "764"
        assert st._fmt(-580.7) == "-580,7"
        assert st._fmt(1234567.89) == "1 234 567,89"


@pytest.fixture()
def fake_db(monkeypatch):
    """Une mini-base en mémoire : COSUMAR + son rapport 2021 + son
    tableau de flux, aux valeurs du vrai rapport (p.84)."""
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    db = factory()
    company = Company(name="COSUMAR", normalized_name="cosumar", sector="Agroalimentaire")
    db.add(company)
    db.flush()
    report = Report(company_id=company.id, year=2021, chroma_stem="cosumar_2021")
    db.add(report)
    db.flush()
    db.add(CashFlow(
        report_id=report.id, company_id=company.id, year=2021, unit="MMAD",
        operating_cash_flow=1915.0, investing_cash_flow=-612.0,
        financing_cash_flow=-151.0, net_change_in_cash=1152.0,
        source_page=84, confidence=1.0,
    ))
    # Un rapport 2024 dont le flux est un reste partiel (1 ligne) :
    # il ne doit jamais être servi comme un tableau.
    report24 = Report(company_id=company.id, year=2024, chroma_stem="cosumar_2024")
    db.add(report24)
    db.flush()
    db.add(CashFlow(
        report_id=report24.id, company_id=company.id, year=2024, unit="MMAD",
        capex=154.1, source_page=105, confidence=0.8,
    ))
    db.commit()
    db.close()
    monkeypatch.setattr(st, "SessionLocal", factory)
    monkeypatch.setattr(
        st, "_pdf_url",
        lambda stem: "https://www.ammc.ma/cosumar_2021.pdf"
        if stem == "cosumar_2021" else "",
    )
    return factory


class TestStatementAnswer:
    def test_cosumar_flux_table(self, fake_db):
        result = st.statement_answer(
            "Donne-moi le tableau de flux de trésorerie consolidés de COSUMAR en 2021",
            "cosumar", "2021",
        )
        assert result is not None
        text, sources = result
        assert "Tableau de flux de trésorerie — COSUMAR (2021)" in text
        assert "millions de MAD" in text
        assert "| Variation de la trésorerie | 1 152 |" in text
        assert sources[0]["page"] == 84
        assert sources[0]["report"] == "cosumar_2021"

    def test_missing_company_falls_through(self, fake_db):
        assert st.statement_answer(
            "Donne-moi le tableau de flux de trésorerie en 2021", None, "2021"
        ) is None

    def test_unknown_company_falls_through(self, fake_db):
        assert st.statement_answer(
            "Donne-moi le tableau de flux de trésorerie de INCONNUE en 2021",
            "inconnue", "2021",
        ) is None

    def test_missing_statement_falls_through(self, fake_db):
        # COSUMAR n'a pas de bilan dans la mini-base. Étape 71 :
        # absence honnête et déterministe (avant : None, et la
        # question tombait dans le refus du modèle).
        result = st.statement_answer(
            "Montre-moi le tableau du bilan de COSUMAR en 2021", "cosumar", "2021"
        )
        assert result is not None
        text, sources = result
        assert "non disponible dans la base structurée" in text
        assert sources == []

    def test_partial_statement_is_not_served(self, fake_db):
        # 2024 n'a qu'une ligne (CAPEX) : pas un tableau. Étape
        # 71 : l'absence nomme les années disponibles (2021).
        result = st.statement_answer(
            "Donne-moi le tableau de flux de trésorerie de COSUMAR en 2024",
            "cosumar", "2024",
        )
        assert result is not None
        text, _ = result
        assert "non disponible" in text
        assert "2021" in text

    def test_no_year_skips_partial_and_serves_latest_full(self, fake_db):
        # Sans année : 2024 (partiel) est sauté, 2021 (complet) servi.
        result = st.statement_answer(
            "Donne-moi le tableau de flux de trésorerie de COSUMAR", "cosumar", None
        )
        assert result is not None
        text, _ = result
        assert "(2021)" in text

    def test_source_url_is_the_pdf_url(self, fake_db):
        result = st.statement_answer(
            "Donne-moi le tableau de flux de trésorerie de COSUMAR en 2021",
            "cosumar", "2021",
        )
        assert result is not None
        _, sources = result
        assert sources[0]["url"] == "https://www.ammc.ma/cosumar_2021.pdf"

    def test_no_year_serves_all_years(self, fake_db):
        # Règle « Tous » : sans année, un tableau PAR année
        # utilisable, de la plus ancienne à la plus récente.
        db = fake_db()
        company = db.query(Company).filter_by(normalized_name="cosumar").one()
        r22 = Report(company_id=company.id, year=2022, chroma_stem="cosumar_2022")
        db.add(r22)
        db.flush()
        db.add(
            CashFlow(
                report_id=r22.id, company_id=company.id, year=2022,
                operating_cash_flow=248.8,
                investing_cash_flow=-249.7, financing_cash_flow=-599.9,
                capex=-282.6, net_change_in_cash=-600.9,
                unit="MMAD", source_page=90, confidence=0.9,
            )
        )
        db.commit()
        db.close()
        result = st.statement_answer(
            "Donne-moi le tableau de flux de trésorerie de COSUMAR", "cosumar", None
        )
        assert result is not None
        text, sources = result
        assert "(2021)" in text and "(2022)" in text
        assert text.index("(2021)") < text.index("(2022)")
        assert len(sources) == 2
