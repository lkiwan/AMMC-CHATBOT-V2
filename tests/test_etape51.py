# Ce que ce fichier vérifie : l'Étape 51, née de la
# vérification en direct du 6 décembre 2026.
# 1. L'arbitrage d'échelle (api/direct_answers.py) : le
#    « 599 MAD » servi pour le résultat net 2024
#    d'Attijariwafa ne doit plus gagner contre la vraie
#    ligne (11 682 774 KMAD) malgré sa confiance de 1,00.
# 2. L'exclusion des pages de ventilation (par pôle, par
#    secteur) des lectures de secours de l'extracteur.
# 3. Les marqueurs « croissance » de la couche
#    d'interprétation : la question COSUMAR qui ne
#    déclenchait rien doit maintenant la réveiller.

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
from extraction.financial_extractor import _is_breakdown_page


def _metric(company, report, year, normalized, value, unit, conf, page=95):
    return FinancialMetric(
        company_id=company.id,
        report_id=report.id,
        year=year,
        metric_name=normalized,
        normalized_metric_name=normalized,
        value=value,
        unit=unit,
        confidence=conf,
        source_page=page,
    )


@pytest.fixture()
def bank_db():
    """Une banque façon Attijariwafa : le vrai résultat net
    2024 (KMAD, confiance 0,85, lu en comparatif dans le
    rapport 2025) contre la ligne de ventilation par pôle
    (599 MAD, confiance 1,00, rapport 2024)."""
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    db = factory()
    bank = Company(name="BANQUE TEST", normalized_name="banque_test",
                   sector="Banques")
    solo = Company(name="SOLO TEST", normalized_name="solo_test",
                   sector="Banques")
    noanchor = Company(name="SANS ANCRE", normalized_name="sans_ancre",
                       sector="Divers")
    db.add_all([bank, solo, noanchor])
    db.flush()
    r24 = Report(company_id=bank.id, year=2024, chroma_stem="banque_test_2024")
    r25 = Report(company_id=bank.id, year=2025, chroma_stem="banque_test_2025")
    rs = Report(company_id=solo.id, year=2024, chroma_stem="solo_test_2024")
    rn = Report(company_id=noanchor.id, year=2024, chroma_stem="sans_ancre_2024")
    rn2 = Report(company_id=noanchor.id, year=2025, chroma_stem="sans_ancre_2025")
    db.add_all([r24, r25, rs, rn, rn2])
    db.flush()
    db.add_all([
        # L'échelle de la banque : 726 500 millions de MAD.
        _metric(bank, r24, 2024, "total_assets", 726500.0, "MMAD", 0.95),
        # La poison : ventilation par pôle, tronquée, conf 1,00.
        _metric(bank, r24, 2024, "net_income", 599.0, "MAD", 1.00, page=108),
        # La vraie : compte de résultat, en milliers, conf 0,85.
        _metric(bank, r25, 2024, "net_income", 11682774.0, "KMAD", 0.85),
        # SOLO : un petit résultat, seul candidat — intouchable.
        _metric(solo, rs, 2024, "total_assets", 900000.0, "MMAD", 0.95),
        _metric(solo, rs, 2024, "net_income", 500.0, "KMAD", 0.90),
        # SANS ANCRE : deux candidates incompatibles, aucune
        # échelle connue pour trancher.
        _metric(noanchor, rn, 2024, "net_income", 100.0, "MAD", 1.00),
        _metric(noanchor, rn2, 2024, "net_income", 50000.0, "MMAD", 0.80),
    ])
    db.commit()
    yield db, bank, solo, noanchor
    db.close()


class TestArbitrageEchelle:
    def test_la_vraie_ligne_gagne_contre_la_ventilation(self, bank_db):
        db, bank, _solo, _na = bank_db
        best = da._best_rows(db, bank, "net_income")
        assert best[2024].value == 11682774.0
        assert best[2024].unit == "KMAD"
        assert not getattr(best[2024], "_scale_suspect", False)

    def test_ligne_seule_jamais_touchee(self, bank_db):
        db, _bank, solo, _na = bank_db
        best = da._best_rows(db, solo, "net_income")
        assert best[2024].value == 500.0
        assert not getattr(best[2024], "_scale_suspect", False)

    def test_divergence_sans_ancre_marque_suspect(self, bank_db):
        db, _bank, _solo, noanchor = bank_db
        best = da._best_rows(db, noanchor, "net_income")
        row = best[2024]
        # Le choix brut reste (confiance 1,00) mais il est
        # marqué, et le rendu porte le ⚠.
        assert row.value == 100.0
        assert getattr(row, "_scale_suspect", False)
        text = da._render_single(noanchor, row, {"page": 108})
        assert "⚠" in text


class TestPagesVentilation:
    def test_page_par_pole_reconnue(self):
        page = ("Attijariwafa bank Rapport Financier 2024 108\n"
                "4. INFORMATION PAR PÔLE D'ACTIVITÉS\n"
                "COMPTE DE RÉSULTAT Eliminations TOTAL\n"
                "Résultat net 5 406 599 855 229 11 682 774")
        assert _is_breakdown_page(page)

    def test_page_sectorielle_reconnue(self):
        assert _is_breakdown_page(
            "Informations sectorielles — ventilation par secteur "
            "d'activité des principaux postes")

    def test_vrai_etat_non_exclu(self):
        page = ("COMPTE DE RÉSULTAT CONSOLIDÉ\n"
                "(en milliers de dirhams)\n"
                "Résultat net de l'exercice 11 682 774")
        assert not _is_breakdown_page(page)


class TestMarqueursCroissance:
    def test_question_croissance_cas_reel(self):
        folded = interp._fold(
            "Le chiffre d'affaires de COSUMAR en 2022 est-il "
            "en bonne croissance ?")
        assert any(m in folded for m in interp._EVAL_MARKERS)

    def test_question_evolution(self):
        folded = interp._fold(
            "Comment a évolué le résultat net de COSUMAR ?")
        assert any(m in folded for m in interp._EVAL_MARKERS)

    def test_question_chiffre_simple_inchangee(self):
        folded = interp._fold(
            "Quel est le chiffre d'affaires de COSUMAR en 2022 ?")
        assert not any(m in folded for m in interp._EVAL_MARKERS)
