# Ce que ce fichier vérifie : l'Étape 55 — le double verdict
# des marges dans la couche d'interprétation.
# Avant : « la marge nette de X est-elle bonne ? » recevait le
# pourcentage sec de la couche des ratios. Maintenant la
# couche « sens » répond en deux moitiés DITES SÉPARÉMENT :
# le NIVEAU (signe d'abord, puis position par rapport à la
# médiane du secteur — au moins 3 pairs) et la TENDANCE (la
# variation en POINTS, avec la discipline du signe : une
# marge qui remonte en restant négative s'améliore mais
# reste une perte).

import sys
import types


# chromadb et pytesseract ne sont pas installés dans
# l'environnement de test : de faux modules suffisent.
class _Stub(types.ModuleType):
    def __getattr__(self, name):
        return object


for _name in ("chromadb", "pytesseract"):
    sys.modules.setdefault(_name, _Stub(_name))

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import api.direct_answers as da
import api.interpretation as interp
from db.models import Base, Company, FinancialMetric, Report


def _metric(company, report, year, normalized, value):
    return FinancialMetric(
        company_id=company.id,
        report_id=report.id,
        year=year,
        metric_name=normalized,
        normalized_metric_name=normalized,
        value=value,
        unit="MMAD",
        confidence=0.9,
        source_page=90,
    )


@pytest.fixture()
def margin_db(monkeypatch):
    """SUCRE TEST : marge nette 9,9 % (2023) -> 8,3 % (2024).
    Trois pairs du même secteur à 5 %, 6,1 % et 7 % en 2024
    (médiane 6,1 %) : le niveau de SUCRE est donc ÉLEVÉ pour
    son secteur, mais sa tendance est en RECUL.
    PERTE TEST : marge −5 % -> −2 % (négative en
    amélioration). SOLO TEST : une seule année (abstention)."""
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    db = factory()
    sucre = Company(name="SUCRE TEST", normalized_name="sucre_test",
                    sector="Agro alimentaire")
    perte = Company(name="PERTE TEST", normalized_name="perte_test",
                    sector="Agro alimentaire")
    solo = Company(name="SOLO TEST", normalized_name="solo_test",
                   sector="Agro alimentaire")
    pairs = [
        Company(name=f"PAIR {n}", normalized_name=f"pair_{n}",
                sector="Agro alimentaire")
        for n in ("un", "deux", "trois")
    ]
    db.add_all([sucre, perte, solo] + pairs)
    db.flush()
    reports = {}
    for co in [sucre, perte, solo] + pairs:
        r = Report(company_id=co.id, year=2024,
                   chroma_stem=f"{co.normalized_name}_2024")
        reports[co.normalized_name] = r
    db.add_all(list(reports.values()))
    db.flush()

    def add(co, year, ni, rev=10000.0):
        r = reports[co.normalized_name]
        db.add_all([
            _metric(co, r, year, "net_income", ni),
            _metric(co, r, year, "revenue", rev),
        ])

    add(sucre, 2023, 990.0)
    add(sucre, 2024, 830.0)
    add(perte, 2023, -500.0)
    add(perte, 2024, -200.0)
    add(solo, 2024, 800.0)
    for co, ni in zip(pairs, (500.0, 610.0, 700.0)):
        add(co, 2024, ni)
    db.commit()
    db.close()
    monkeypatch.setattr(interp, "SessionLocal", factory)
    monkeypatch.setattr(
        interp, "_sector_peers",
        lambda _norm: ("Agro alimentaire",
                       ["pair_un", "pair_deux", "pair_trois"]))
    monkeypatch.setattr(da, "_companies_in_question", lambda _q: [])
    return factory


class TestDoubleVerdict:
    def test_niveau_eleve_mais_tendance_en_recul(self, margin_db):
        result = interp.interpretation_answer(
            "La marge nette de SUCRE TEST en 2024 est-elle bonne ?",
            "sucre_test", "2024")
        assert result is not None
        text, _sources = result
        assert "8,3 %" in text and "9,9 %" in text
        assert "Repère secteur" in text and "6,1 %" in text
        # Les deux moitiés, dites séparément :
        assert "niveau élevé pour son secteur" in text
        assert "tendance en recul de 1,6 points" in text

    def test_marge_negative_en_amelioration(self, margin_db):
        result = interp.interpretation_answer(
            "La marge nette de PERTE TEST en 2024 est-elle "
            "un bon résultat ?", "perte_test", "2024")
        assert result is not None
        text, _sources = result
        assert "niveau négatif" in text
        assert "en amélioration de 3 points" in text
        assert "reste négative" in text

    def test_sans_marqueur_evaluation_abstention(self, margin_db):
        # Une question de chiffre reste une question de
        # chiffre : la couche des ratios répondra.
        assert interp.interpretation_answer(
            "Quelle est la marge nette de SUCRE TEST en 2024 ?",
            "sucre_test", "2024") is None

    def test_une_seule_annee_abstention(self, margin_db):
        assert interp.interpretation_answer(
            "La marge nette de SOLO TEST en 2024 est-elle "
            "bonne ?", "solo_test", "2024") is None


class TestDetectionEtVerdicts:
    def test_detection_restrictive_aux_marges(self):
        assert interp._detect_margin(
            "La marge nette de X est-elle bonne ?") is not None
        assert interp._detect_margin(
            "La marge d'exploitation de X ?") is not None
        # Le ROE est un ratio, pas une marge : hors Étape 55.
        assert interp._detect_margin("Le ROE de X ?") is None
        assert interp._detect_margin(
            "Quel est le résultat net de X ?") is None

    def test_niveau_signe_dabord(self):
        bench = ("Agro alimentaire", 0.061, 3)
        assert interp._margin_level(-0.02, bench).startswith("négatif")
        assert interp._margin_level(0.083, bench) == "élevé pour son secteur"
        assert interp._margin_level(0.03, bench) == "faible pour son secteur"
        assert interp._margin_level(0.062, bench) == "dans la norme de son secteur"
        assert interp._margin_level(0.05, None).startswith("positif")

    def test_tendance_en_points(self):
        assert interp._margin_trend(0.083, 0.099) == "en recul de 1,6 points"
        assert "reste négative" in interp._margin_trend(-0.02, -0.05)
        assert "retour positif" in interp._margin_trend(0.01, -0.02)
        assert interp._margin_trend(0.05, 0.0505).startswith("stable")
