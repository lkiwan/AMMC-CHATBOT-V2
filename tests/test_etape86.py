"""Étape 86 — correctifs batterie Étape 85 (57,5 % -> 41,8 %).

- Cause racine bilan/CPC/dettes/délai : les champs de gabarit
  sont écrits avec metric_category='template', absent de
  l'enum MetricCategory -> LookupError à la lecture, avalée
  par chaque couche, chute dans le LLM.
- État/indicateur/ratio reconnu + société nommée : absence
  honnête déterministe même si la base casse, jamais le LLM.
- Comparaison : libellé propre (pas le metric_name collé),
  montant dérisoire devant l'échelle = comparaison refusée
  honnêtement, value_mad incohérent recalculé.
- Rendu gabarit en requêtes groupées (N+1 supprimé).
- cost_of_sales : variantes de libellé + cadre au plus de
  marqueurs (un CPC IFRS ne bascule plus en PCG).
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
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

import api.direct_answers as da
import api.ratios as ratios
import api.statement_tables as statement_tables
from db.models import (
    Base, Company, FinancialMetric, MetricCategory, Report,
)
from extraction.financial_extractor import (
    _IFRS_IND_ALLOWED_FIELDS, _is_ifrs_ind_statement_page,
    _page_marker_hits, _PCG_PAGE_MARKERS, _IFRS_IND_PAGE_MARKERS,
)
from extraction.vocabulary import normalize_metric_name


@pytest.fixture()
def db86(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    monkeypatch.setattr(da, "SessionLocal", Session)
    monkeypatch.setattr(statement_tables, "SessionLocal", Session)
    monkeypatch.setattr(ratios.da, "SessionLocal", Session)
    db = Session()
    company = Company(name="COSUMAR", normalized_name="cosumar",
                      sector="Agroalimentaire")
    db.add(company)
    db.flush()
    report = Report(company_id=company.id, year=2024,
                    chroma_stem="cosumar_2024")
    db.add(report)
    db.commit()
    yield db, company, report, engine
    db.close()


def _metric(company, report, name, value, year=2024, unit="MMAD",
            **kw):
    from extraction.vocabulary import value_to_mad

    kw.setdefault("scope", "consolide")
    kw.setdefault("framework", "pcg")
    kw.setdefault("confidence", 0.95)
    # Comme l'extraction Étape 85 : catégorie « template ».
    kw.setdefault("metric_category", "template")
    return FinancialMetric(
        company_id=company.id, report_id=report.id, year=year,
        metric_name=name, normalized_metric_name=name,
        value=value, unit=unit, source_page=30,
        value_mad=value_to_mad(value, unit), **kw,
    )


def test_enum_template_lisible():
    assert MetricCategory("template") is MetricCategory.TEMPLATE


def test_bilan_template_sans_lookuperror(db86):
    db, company, report, _engine = db86
    values = {
        "tangible_fixed_assets": 5000.0, "inventory": 1000.0,
        "trade_receivables": 2000.0, "cash": 500.0,
        "total_assets": 10000.0, "permanent_financing": 7000.0,
        "equity": 4000.0, "financing_debt": 2000.0,
        "current_liabilities": 2500.0, "trade_payables": 900.0,
        "total_liabilities": 10000.0,
    }
    for name, value in values.items():
        db.add(_metric(company, report, name, value))
    db.commit()
    db.expunge_all()
    got = statement_tables.statement_answer(
        "bilan cosumar 2024", "cosumar", 2024)
    assert got is not None
    assert "gabarit PCG" in got[0]
    assert "Dettes fournisseurs" in got[0]


def test_dettes_fournisseurs_et_delai_clients(db86):
    db, company, report, _engine = db86
    db.add(_metric(company, report, "trade_payables", 900.0))
    db.add(_metric(company, report, "trade_receivables", 2000.0))
    db.add(_metric(company, report, "revenue", 10000.0))
    db.commit()
    db.expunge_all()
    got = da.metric_answer("dettes fournisseurs cosumar 2024",
                           "cosumar", 2024)
    assert got is not None and "900" in got[0]
    got = ratios.ratio_answer("délai clients cosumar 2024",
                              "cosumar", 2024)
    assert got is not None and "73 jours" in got[0]


def test_reconnu_mais_base_cassee_absence_honnete(db86,
                                                  monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("base cassée")

    monkeypatch.setattr(statement_tables, "_build_answer", boom)
    got = statement_tables.statement_answer(
        "bilan cosumar 2024", "cosumar", 2024)
    assert got is not None and "non disponible" in got[0]

    monkeypatch.setattr(da, "_build", boom)
    got = da.metric_answer("dettes fournisseurs cosumar 2024",
                           "cosumar", 2024)
    assert got is not None and "non disponible" in got[0]


def test_rendu_gabarit_requetes_groupees(db86):
    db, company, report, engine = db86
    values = {
        "tangible_fixed_assets": 5000.0, "inventory": 1000.0,
        "trade_receivables": 2000.0, "cash": 500.0,
        "total_assets": 10000.0, "permanent_financing": 7000.0,
        "equity": 4000.0, "financing_debt": 2000.0,
        "current_liabilities": 2500.0, "trade_payables": 900.0,
        "total_liabilities": 10000.0,
    }
    for name, value in values.items():
        db.add(_metric(company, report, name, value))
    db.commit()
    db.expunge_all()
    count = {"n": 0}

    @event.listens_for(engine, "before_cursor_execute")
    def _count(conn, cursor, statement, parameters, context,
               executemany):
        count["n"] += 1

    got = statement_tables.statement_answer(
        "bilan cosumar 2024", "cosumar", 2024)
    assert got is not None
    # Avant Étape 86 : des centaines (un _best_rows par champ
    # + une requête rapport par ligne candidate).
    assert count["n"] <= 12, count["n"]


def _seed_comparison(db, monkeypatch):
    companies = {}
    for name, norm, rn_value, rn_unit, glued in (
        ("BMCI", "bmci", 902.0, "KMAD",
         "RÉSULTAT NET 326 070 171 026 Résultat hors groupe"),
        ("CIH Bank", "cih_bank", 90163.0, "KMAD", "Résultat net"),
    ):
        comp = Company(name=name, normalized_name=norm,
                       sector="Banque")
        db.add(comp)
        db.flush()
        rep = Report(company_id=comp.id, year=2024,
                     chroma_stem=f"{norm}_2024")
        db.add(rep)
        db.flush()
        db.add(_metric(comp, rep, "total_assets", 70000000.0,
                       unit="KMAD"))
        row = _metric(comp, rep, "net_income", rn_value,
                      unit=rn_unit)
        row.metric_name = glued
        db.add(row)
        companies[norm] = comp
    db.commit()
    monkeypatch.setattr(
        da, "_companies_in_question",
        lambda q: ["bmci", "cih_bank"])


def test_comparaison_derisoire_refusee_honnetement(db86,
                                                   monkeypatch):
    db, _c, _r, _e = db86
    _seed_comparison(db, monkeypatch)
    got = da.comparison_answer(
        "Compare le résultat net de CIH Bank et de BMCI en 2024",
        2024)
    assert got is not None
    assert "non servable" in got[0]
    assert "326 070" not in got[0]


def test_comparaison_libelle_propre(db86, monkeypatch):
    db, _c, _r, _e = db86
    _seed_comparison(db, monkeypatch)
    # Échelles plausibles : on corrige les unités stockées.
    for row in db.query(FinancialMetric).filter(
            FinancialMetric.normalized_metric_name
            == "net_income").all():
        row.unit = "MMAD"
        row.value_mad = float(row.value) * 1_000_000
    db.commit()
    got = da.comparison_answer(
        "Compare le résultat net de CIH Bank et de BMCI en 2024",
        2024)
    assert got is not None
    assert got[0].startswith("### Résultat net (2024)")
    assert "326 070" not in got[0]


def test_value_mad_incoherent_recalcule():
    row = types_row = _types.SimpleNamespace(
        value=902.0, unit="KMAD", value_mad=902.0)
    # 902 KMAD = 902 000 MAD, pas 902.
    assert da.row_mad(row) == 902_000.0
    ok = _types.SimpleNamespace(
        value=902.0, unit="KMAD", value_mad=902_000.0)
    assert da.row_mad(ok) == 902_000.0


def test_cost_of_sales_variantes_et_cadre():
    for label in ("Coût des ventes", "Coût des produits vendus",
                  "Coût de revient des produits vendus",
                  "Cost of goods sold"):
        assert normalize_metric_name(
            label, allowed=_IFRS_IND_ALLOWED_FIELDS,
        ) == "cost_of_sales", label
    page = (
        "COMPTE DE RESULTAT CONSOLIDE\n"
        "Chiffre d'affaires 10 238,6\n"
        "Coût des produits vendus (7 000)\n"
        "Marge brute 3 238,6\n"
        "Charges commerciales (500)\n"
        "Frais généraux et administratifs (700)\n"
        "Charges d'exploitation (1 200)\n"
        "Résultat courant 2 000\n"
        "Résultat opérationnel courant 2 000\n"
    )
    assert _is_ifrs_ind_statement_page(page)
    assert _page_marker_hits(page, _IFRS_IND_PAGE_MARKERS) \
        >= _page_marker_hits(page, _PCG_PAGE_MARKERS)
