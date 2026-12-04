"""Étape 28 — les pièges de la batterie du 4 décembre 2026.

1. Comparaison : l'écart était étiqueté avec l'unité de la
   première société — « 218,7 % » en direct, parce que la ligne
   CIH portait l'unité « % ». Les montants sont maintenant
   convertis dans une unité commune ; une unité non monétaire
   rend la comparaison impossible (None, le chat continue).
2. Toutes-les-années : une année dont l'unité stockée rend le
   montant incohérent avec les autres est signalée (COSUMAR
   2023/2024 « milliers » pour des millions).
3. Un refus du modèle ne porte plus de sources (Royal Air Maroc
   décoré de pastilles étrangères).
4. Une question thématique (« Parle-moi des banques ») filtre la
   recherche sur le secteur détecté.
"""
import sys
import types
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker


class _Stub(types.ModuleType):
    def __getattr__(self, name):
        return object


for _name in ("chromadb", "openai", "pytesseract"):
    if _name not in sys.modules:
        sys.modules[_name] = _Stub(_name)

import api.direct_answers as da  # noqa: E402
from api import chat  # noqa: E402
from db.models import Base, Company, FinancialMetric, Report  # noqa: E402

META = {
    "cosumar_2021": {"company": "COSUMAR", "company_normalized": "cosumar",
                     "document_url": "https://example.test/c.pdf"},
    "cih_bank_2021": {"company": "CIH BANK", "company_normalized": "cih_bank",
                      "document_url": "https://example.test/cih.pdf"},
}


def _metric(company, report, year, value, unit, name="revenue"):
    return FinancialMetric(
        company_id=company.id, report_id=report.id, year=year,
        metric_name="Chiffre d'affaires", normalized_metric_name=name,
        value=value, unit=unit, confidence=0.95, source_page=82,
    )


@pytest.fixture()
def unit_db(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    db = factory()
    cosumar = Company(name="COSUMAR", normalized_name="cosumar", sector="Agro")
    cih = Company(name="CIH BANK", normalized_name="cih_bank", sector="Banques")
    db.add_all([cosumar, cih])
    db.flush()
    r1 = Report(company_id=cosumar.id, year=2021, chroma_stem="cosumar_2021")
    r2 = Report(company_id=cih.id, year=2021, chroma_stem="cih_bank_2021")
    db.add_all([r1, r2])
    db.flush()
    db.add_all([
        _metric(cosumar, r1, 2021, 9112.5, "MMAD"),
        _metric(cih, r2, 2021, 3_000_000.0, "KMAD"),  # = 3 000 MMAD
    ])
    db.commit()
    db.close()
    monkeypatch.setattr(da, "SessionLocal", factory)
    monkeypatch.setattr(
        da, "_pdf_url", lambda stem: META.get(stem, {}).get("document_url", "")
    )
    monkeypatch.setattr("extraction.build_index.load_scraper_meta", lambda: META)
    return factory


class TestComparisonUnits:
    def test_mixed_units_converted(self, unit_db):
        out = da.comparison_answer(
            "Compare le chiffre d'affaires de COSUMAR et de CIH en 2021", 2021
        )
        assert out is not None
        text, _sources = out
        assert "9 112,5" in text and "3 000" in text
        assert "6 112,5 millions de MAD" in text
        assert "%" not in text

    def test_percent_unit_not_comparable(self, unit_db, monkeypatch):
        db = unit_db()
        row = db.query(FinancialMetric).filter_by(unit="KMAD").first()
        row.unit = "%"
        db.commit()
        db.close()
        assert da.comparison_answer(
            "Compare le chiffre d'affaires de COSUMAR et de CIH en 2021", 2021
        ) is None

    def test_money_unit_preferred_over_percent(self, unit_db):
        # Une ligne « % » très confiante ne doit pas battre la
        # ligne monétaire du même indicateur (Étape 28b).
        db = unit_db()
        cosumar = db.query(Company).filter_by(normalized_name="cosumar").first()
        report = db.query(Report).filter_by(company_id=cosumar.id).first()
        bad = _metric(cosumar, report, 2021, 5.0, "%")
        bad.confidence = 0.99  # plus confiante, mais unité fausse
        db.add(bad)
        db.commit()
        db.close()
        out = da.metric_answer(
            "Quel est le chiffre d'affaires de COSUMAR en 2021 ?",
            "cosumar", 2021,
        )
        assert out is not None
        text, _sources = out
        assert "9 112,5" in text


class TestAllYearsUnitGuard:
    def test_deviant_year_flagged(self):
        company = SimpleNamespace(name="COSUMAR")
        best = {
            2020: SimpleNamespace(value=8630.2, unit="MMAD"),
            2021: SimpleNamespace(value=9112.5, unit="MMAD"),
            2023: SimpleNamespace(value=9159.0, unit="KMAD"),
            2025: SimpleNamespace(value=10487.1, unit="MMAD"),
        }
        sources = [
            {"year": str(y), "page": 82} for y in sorted(best)
        ]
        text = da._render_all_years(company, "Chiffre d'affaires", best, sources)
        assert "⚠" in text and "2023" in text

    def test_coherent_mixed_units_not_flagged(self):
        company = SimpleNamespace(name="COSUMAR")
        best = {
            2021: SimpleNamespace(value=9112.5, unit="MMAD"),
            2022: SimpleNamespace(value=9_800_000.0, unit="KMAD"),
            2023: SimpleNamespace(value=10_100.0, unit="MMAD"),
        }
        sources = [{"year": str(y), "page": 82} for y in sorted(best)]
        text = da._render_all_years(company, "Chiffre d'affaires", best, sources)
        assert "⚠" not in text


class TestRefusalAndSector:
    def test_is_refusal(self):
        assert chat._is_refusal(
            "Le résultat net de Royal Air Maroc n'est pas mentionné "
            "dans le contexte fourni."
        )
        assert chat._is_refusal(
            "L'information demandée n'est pas présente dans le contexte."
        )
        assert not chat._is_refusal(
            "Le résultat net de COSUMAR en 2021 est de 840,7 millions "
            "de MAD (COSUMAR 2021, p.82)."
        )

    def test_resolve_sector(self, monkeypatch):
        monkeypatch.setattr(chat, "_scraper_meta", {
            "cih_bank_2021": {"company": "CIH Bank",
                              "company_normalized": "cih_bank",
                              "year": "2021", "sector": "Banques"},
            "cosumar_2021": {"company": "COSUMAR",
                             "company_normalized": "cosumar",
                             "year": "2021", "sector": "Agroalimentaire"},
        })
        assert chat._resolve_sector("Parle-moi des banques marocaines", None) == "Banques"
        assert chat._resolve_sector("Parle-moi des banques", "Assurances") == "Assurances"
        assert chat._resolve_sector("Quel est le résultat net ?", None) is None
