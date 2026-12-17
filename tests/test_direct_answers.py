# Ce que ce fichier vérifie : les réponses directes du chat
# (api/direct_answers.py) — un chiffre lu dans la base, toutes
# les années quand aucune n'est demandée, et la comparaison de
# deux sociétés. Base SQLite de test, aucune vraie base requise.

import sys
import types

# chromadb et pytesseract ne sont pas installés dans
# l'environnement de test : de faux modules suffisent, rien ne
# s'en sert dans ces tests. Le faux module répond « object » à
# tout attribut (api/chat.py annote chromadb.Collection).
class _Stub(types.ModuleType):
    def __getattr__(self, name):
        return object


for _name in ("chromadb", "pytesseract"):
    sys.modules.setdefault(_name, _Stub(_name))

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import api.direct_answers as da
from db.models import Base, Company, FinancialMetric, Report

META = {
    "cosumar_2021": {
        "company": "COSUMAR",
        "company_normalized": "cosumar",
        "document_url": "https://example.test/cosumar2021.pdf",
    },
    "cosumar_2022": {
        "company": "COSUMAR",
        "company_normalized": "cosumar",
        "document_url": "https://example.test/cosumar2022.pdf",
    },
    "cih_bank_2021": {
        "company": "CIH BANK",
        "company_normalized": "cih_bank",
        "document_url": "https://example.test/cih2021.pdf",
    },
}


def _metric(company, report, year, value, conf=0.95, page=82):
    return FinancialMetric(
        company_id=company.id,
        report_id=report.id,
        year=year,
        metric_name="Chiffre d'affaires",
        normalized_metric_name="revenue",
        value=value,
        unit="MMAD",
        confidence=conf,
        source_page=page,
    )


@pytest.fixture()
def fake_db(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    db = factory()
    cosumar = Company(name="COSUMAR", normalized_name="cosumar", sector="Agro")
    cih = Company(name="CIH BANK", normalized_name="cih_bank", sector="Banques")
    db.add_all([cosumar, cih])
    db.flush()
    r21 = Report(company_id=cosumar.id, year=2021, chroma_stem="cosumar_2021")
    r22 = Report(company_id=cosumar.id, year=2022, chroma_stem="cosumar_2022")
    rcih = Report(company_id=cih.id, year=2021, chroma_stem="cih_bank_2021")
    db.add_all([r21, r22, rcih])
    db.flush()
    db.add_all(
        [
            _metric(cosumar, r21, 2021, 9112.5),
            _metric(cosumar, r21, 2020, 8500.0, page=83),  # comparative
            _metric(cosumar, r22, 2022, 9800.0),
            _metric(cosumar, r22, 2022, 1.0, conf=0.30),  # trop faible : ignorée
            _metric(cih, rcih, 2021, 3000.0),
        ]
    )
    db.commit()
    db.close()
    monkeypatch.setattr(da, "SessionLocal", factory)
    monkeypatch.setattr(
        da, "_pdf_url", lambda stem: META.get(stem, {}).get("document_url", "")
    )
    monkeypatch.setattr(
        "extraction.build_index.load_scraper_meta", lambda: META
    )
    return factory


class TestMetricAnswer:
    def test_single_year(self, fake_db):
        out = da.metric_answer(
            "Quel est le chiffre d'affaires de COSUMAR en 2021 ?", "cosumar", 2021
        )
        assert out is not None
        text, sources = out
        assert "9 112,5" in text and "2021" in text
        assert sources[0]["page"] == 82

    def test_all_years_when_none_selected(self, fake_db):
        out = da.metric_answer(
            "Quel est le chiffre d'affaires de COSUMAR ?", "cosumar", None
        )
        assert out is not None
        text, sources = out
        # 2020 (comparatif), 2021, 2022 — toutes les années, et la
        # ligne à confiance 0,30 n'y est pas.
        assert "8 500" in text and "9 112,5" in text and "9 800" in text
        assert len(sources) == 3

    def test_excluded_questions(self, fake_db):
        assert (
            da.metric_answer(
                "Pourquoi le chiffre d'affaires de COSUMAR baisse en 2021 ?",
                "cosumar",
                2021,
            )
            is None
        )
        assert (
            da.metric_answer("Présente-moi COSUMAR", "cosumar", None) is None
        )

    def test_missing_year_serves_nearest_with_note(self, fake_db):
        # Étape 44 : l'année demandée manque -> l'année la plus
        # proche, annoncée comme telle (jamais en silence).
        out = da.metric_answer(
            "Quel est le chiffre d'affaires de COSUMAR en 2019 ?",
            "cosumar",
            2019,
        )
        assert out is not None
        text, _src = out
        assert "Pas de donnée structurée" in text
        assert "2019" in text
        assert "(2020)" in text  # l'année servie : 2020, la plus proche
        assert "8 500" in text

    def test_no_data_at_all_honest_absence(self, fake_db):
        # Étape 87 : indicateur reconnu + société nommée,
        # aucune ligne — absence honnête déterministe,
        # jamais None (chute dans le refus du modèle,
        # cas « capital cih 2025 »).
        out = da.metric_answer(
            "Quel est le résultat net de COSUMAR en 2021 ?",
            "cosumar",
            2021,
        )
        assert out is not None
        assert "pas de donnée structurée" in out[0]


class TestComparison:
    def test_two_companies(self, fake_db):
        out = da.comparison_answer(
            "Compare le chiffre d'affaires de COSUMAR et de CIH en 2021", 2021
        )
        assert out is not None
        text, sources = out
        assert "9 112,5" in text and "3 000" in text
        assert "6 112,5" in text  # l'écart
        assert len(sources) == 2

    def test_one_company_is_not_a_comparison(self, fake_db):
        assert (
            da.comparison_answer(
                "Quel est le chiffre d'affaires de COSUMAR en 2021 ?", 2021
            )
            is None
        )
