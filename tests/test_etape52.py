# Ce que ce fichier vérifie : l'Étape 52, née du diagnostic
# du 6 décembre 2026 sur le résultat net d'Attijariwafa.
# 1. L'exclusion des pages d'annexe de transition (bilan
#    d'ouverture, première application d'IFRS) des lectures
#    de secours de l'extracteur : la p.94 du RFA 2023 — le
#    bilan d'ouverture retraité au 31/12/2021 — avait fourni
#    un « résultat net 2023 » de 6 156 766, qui est en fait
#    le résultat net 2021.
# 2. Le garde anti-doublon (api/direct_answers.py) : une
#    valeur exactement identique sur deux années non
#    adjacentes, avec une année du milieu différente, est
#    la signature d'une recopie — si l'année fautive a une
#    candidate différente, elle la remplace (le vrai 2023,
#    9 063 420, gagne) ; les grandeurs constantes (capital
#    social) ne sont jamais touchées.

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
from db.models import Base, Company, FinancialMetric, Report
from extraction.financial_extractor import _is_transition_page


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
def dup_db():
    """La configuration réelle d'Attijariwafa après la
    ré-extraction du 6 décembre 2026 (valeurs en milliers
    de MAD, confiance 0,85 partout) : le 2023 a DEUX lignes
    — la recopie de l'annexe (6 156 766, rapport 2023) et le
    vrai comparatif (9 063 420, rapport 2024) — et le 2021
    est corroboré par deux rapports à la même valeur."""
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    db = factory()
    bank = Company(name="BANQUE DOUBLON", normalized_name="banque_doublon",
                   sector="Banques")
    capital = Company(name="CAPITAL CONSTANT",
                      normalized_name="capital_constant", sector="Divers")
    orphelin = Company(name="SANS ALTERNATIVE",
                       normalized_name="sans_alternative", sector="Divers")
    db.add_all([bank, capital, orphelin])
    db.flush()
    reports = {}
    for year in (2021, 2022, 2023, 2024, 2025):
        r = Report(company_id=bank.id, year=year,
                   chroma_stem=f"banque_doublon_{year}")
        reports[year] = r
    rc = Report(company_id=capital.id, year=2023,
                chroma_stem="capital_constant_2023")
    ro = Report(company_id=orphelin.id, year=2023,
                chroma_stem="sans_alternative_2023")
    db.add_all(list(reports.values()) + [rc, ro])
    db.flush()
    db.add_all([
        # L'échelle de la banque (pour l'arbitrage d'Étape 51).
        _metric(bank, reports[2024], 2024, "total_assets",
                900000.0, "MMAD", 0.95),
        # 2021 : la vraie valeur, corroborée deux fois.
        _metric(bank, reports[2021], 2021, "net_income",
                6156766.0, "KMAD", 0.85, page=97),
        _metric(bank, reports[2022], 2021, "net_income",
                6156766.0, "KMAD", 0.85, page=92),
        # 2022 : une seule lecture.
        _metric(bank, reports[2022], 2022, "net_income",
                7458609.0, "KMAD", 0.85, page=92),
        # 2023 : la recopie de l'annexe (rapport d'origine,
        # elle gagne le choix brut) contre le vrai comparatif.
        _metric(bank, reports[2023], 2023, "net_income",
                6156766.0, "KMAD", 0.85, page=94),
        _metric(bank, reports[2024], 2023, "net_income",
                9063420.0, "KMAD", 0.85, page=95),
        # 2024 : la vraie valeur.
        _metric(bank, reports[2024], 2024, "net_income",
                11682774.0, "KMAD", 0.85, page=95),
        # CAPITAL CONSTANT : un capital social inchangé trois
        # ans de suite — des doublons adjacents, légitimes.
        _metric(capital, rc, 2021, "share_capital",
                1000000.0, "KMAD", 0.90),
        _metric(capital, rc, 2022, "share_capital",
                1000000.0, "KMAD", 0.90),
        _metric(capital, rc, 2023, "share_capital",
                1000000.0, "KMAD", 0.90),
        # SANS ALTERNATIVE : un doublon non adjacent sans
        # aucune candidate différente — on ne peut que
        # signaler, pas remplacer.
        _metric(orphelin, ro, 2021, "net_income", 500.0, "KMAD", 0.85),
        _metric(orphelin, ro, 2022, "net_income", 700.0, "KMAD", 0.85),
        _metric(orphelin, ro, 2023, "net_income", 500.0, "KMAD", 0.85),
    ])
    db.commit()
    yield db, bank, capital, orphelin
    db.close()


class TestGardeAntiDoublon:
    def test_le_vrai_2023_remplace_la_recopie(self, dup_db):
        db, bank, _cap, _orf = dup_db
        best = da._best_rows(db, bank, "net_income")
        assert best[2023].value == 9063420.0
        assert not getattr(best[2023], "_scale_suspect", False)

    def test_le_2021_corroboré_nest_pas_touche(self, dup_db):
        db, bank, _cap, _orf = dup_db
        best = da._best_rows(db, bank, "net_income")
        assert best[2021].value == 6156766.0
        assert not getattr(best[2021], "_scale_suspect", False)
        assert best[2022].value == 7458609.0
        assert best[2024].value == 11682774.0

    def test_capital_constant_jamais_touche(self, dup_db):
        db, _bank, capital, _orf = dup_db
        best = da._best_rows(db, capital, "share_capital")
        for year in (2021, 2022, 2023):
            assert best[year].value == 1000000.0
            assert not getattr(best[year], "_scale_suspect", False)

    def test_doublon_sans_alternative_est_signale(self, dup_db):
        db, _bank, _cap, orphelin = dup_db
        best = da._best_rows(db, orphelin, "net_income")
        # Les valeurs restent (rien de mieux en base) mais
        # les deux années de la paire sont marquées.
        assert best[2021].value == 500.0
        assert best[2023].value == 500.0
        assert getattr(best[2021], "_scale_suspect", False)
        assert getattr(best[2023], "_scale_suspect", False)
        assert not getattr(best[2022], "_scale_suspect", False)


class TestPagesTransition:
    def test_page_ouverture_ifrs_reconnue(self):
        page = ("Attijariwafa bank Rapport Financier 2023 94\n"
                "Effets de la 1ère application d'IFRS17 & IFRS 9\n"
                "• Effets de la première application d'IFRS 17 "
                "et IFRS 9 sur le bilan au 31 décembre 2021 "
                "(en milliers de dirhams)\n"
                "Résultat net de l’exercice 6 156 766")
        assert _is_transition_page(page)

    def test_bilan_douverture_reconnu(self):
        assert _is_transition_page(
            "Bilan d'ouverture au 1er janvier 2022 — états "
            "financiers retraités")

    def test_vrai_etat_non_exclu(self):
        page = ("COMPTE DE RÉSULTAT CONSOLIDÉ\n"
                "(en milliers de dirhams)\n"
                "Résultat net de l'exercice 9 063 420")
        assert not _is_transition_page(page)
