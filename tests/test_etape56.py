# Ce que ce fichier vérifie : l'Étape 56, née de la
# présentation COSUMAR 2021 servie en direct avec
# « Total de l'actif : 0,0 ».
#
# La base ne contient AUCUNE ligne à zéro : pour 2021, deux
# lignes « TOTAL ACTIF » portent le même nombre 12 155,3 —
# l'une libellée « MAD » (confiance 1,00, rapport 2021),
# l'autre « MMAD » (confiance 0,85, rapport 2022). Le nombre
# est en millions ; la première gagne le choix brut
# (confiance), puis l'arbitrage d'échelle de l'Étape 51 la
# laisse passer : son ancre — le total de bilan de l'année,
# choisi au brut — ÉTAIT cette même ligne empoisonnée
# (12 mille MAD), donc les deux candidates paraissaient
# « plausibles ». Convertie pour l'affichage, la ligne
# donnait 12 155,3 ÷ 1 000 000 = « 0,0 ».
#
# Le correctif : l'ancre d'échelle est la MÉDIANE des
# années disponibles de l'indicateur d'ancre — une année
# empoisonnée ne la déplace plus.

import sys
import types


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


def _metric(company, report, year, normalized, value, unit, conf, page=84):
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
def cosumar_db():
    """Une société façon COSUMAR : des totaux de bilan sains
    en MMAD pour 2019, 2020 et 2022 — et pour 2021, la paire
    réelle : 12 155,3 « MAD » (conf 1,00) contre 12 155,3
    MMAD (conf 0,85)."""
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    db = factory()
    comp = Company(name="SUCRERIE TEST", normalized_name="sucrerie_test",
                   sector="Agro alimentaire")
    db.add(comp)
    db.flush()
    reports = {}
    for y in (2019, 2020, 2021, 2022):
        r = Report(company_id=comp.id, year=y,
                   chroma_stem=f"sucrerie_test_{y}")
        db.add(r)
        reports[y] = r
    db.flush()
    db.add_all([
        _metric(comp, reports[2020], 2019, "total_assets", 11200.0, "MMAD", 0.85),
        _metric(comp, reports[2021], 2020, "total_assets", 11800.0, "MMAD", 0.85),
        _metric(comp, reports[2022], 2022, "total_assets", 12400.0, "MMAD", 0.85),
        # La paire 2021, telle que la base réelle la contient.
        _metric(comp, reports[2021], 2021, "total_assets", 12155.3, "MAD", 1.00),
        _metric(comp, reports[2022], 2021, "total_assets", 12155.3, "MMAD", 0.85, page=90),
    ])
    db.commit()
    yield db, comp
    db.close()


class TestAncreMediane:
    def test_la_ligne_mmad_gagne_pour_2021(self, cosumar_db):
        db, comp = cosumar_db
        best = da._best_rows(db, comp, "total_assets")
        row = best[2021]
        # La vraie échelle gagne malgré la confiance moindre.
        # (float() : la colonne est un Numeric, lu en Decimal.)
        assert row.unit == "MMAD"
        assert float(row.value) == 12155.3
        assert not getattr(row, "_scale_suspect", False)

    def test_lancre_est_la_mediane_des_annees(self, cosumar_db):
        db, comp = cosumar_db
        anchor = da._company_scale_mad(db, comp, 2021)
        # Ni 12 155 (la ligne empoisonnée), ni une seule
        # année : la médiane des quatre lectures converties
        # (11,2 / 11,8 / 12,4 milliards et la fausse).
        assert anchor == pytest.approx(1.15e10, rel=0.02)

    def test_les_autres_annees_intactes(self, cosumar_db):
        db, comp = cosumar_db
        best = da._best_rows(db, comp, "total_assets")
        assert best[2019].value == 11200.0
        assert best[2020].value == 11800.0
        assert best[2022].value == 12400.0
