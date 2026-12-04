"""Étape 25 — garde-fou d'affichage du bilan.

Batterie du 3 décembre 2026, question 3 : le bilan COSUMAR 2021
était servi sans avertissement alors que les lignes affichées se
contredisaient (total du passif 6 736 face à un actif de 12 155,
actif non courant 0,8, trésorerie −1 527,7). Le contrôle
d'équilibre stocké ne voyait rien : il compare le document
source, pas les lignes affichées. Ces tests vérifient que
_render prévient quand les chiffres MONTRÉS sont incohérents,
et se tait quand ils tiennent.
"""
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import api.statement_tables as st
from db.models import BalanceSheet, Base, Company, Report


def _render_bilan(**fields):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    company = Company(name="COSUMAR", normalized_name="cosumar",
                      sector="Agroalimentaire")
    db.add(company)
    db.flush()
    report = Report(company_id=company.id, year=2021,
                    chroma_stem="cosumar_2021")
    db.add(report)
    db.flush()
    statement = BalanceSheet(
        report_id=report.id, company_id=company.id, year=2021,
        unit="MMAD", source_page=84, confidence=1.0, **fields,
    )
    db.add(statement)
    db.flush()
    spec = next(s for s in st._STATEMENTS if s["kind"] == "bilan")
    rows = [
        (label, getattr(statement, attr))
        for attr, label in spec["fields"]
        if getattr(statement, attr, None) is not None
    ]
    text, _sources = st._render(spec, company, report, statement, rows, db)
    db.close()
    return text


def test_coherent_bilan_no_warning():
    text = _render_bilan(
        total_assets=12155.3, non_current_assets=7000.0,
        current_assets=5155.3, cash=2073.2, equity=5411.4,
        total_liabilities=6736.0, balance_check_passed=True,
    )
    assert "⚠" not in text


def test_q3_case_warns_on_components_and_cash():
    # Les valeurs exactes de la batterie : l'identité actif =
    # capitaux propres + passif tient à 0,1 % près (pas
    # d'avertissement dessus), mais les composantes de l'actif
    # sont absurdes et la trésorerie est négative.
    text = _render_bilan(
        total_assets=12155.3, non_current_assets=0.8,
        current_assets=6000.0, cash=-1527.7, equity=5411.4,
        total_liabilities=6736.0, balance_check_passed=True,
    )
    assert "actif courant ne donnent pas" in text
    assert "trésorerie affichée est négative" in text
    assert "ne correspond pas aux capitaux propres" not in text


def test_identity_mismatch_warns():
    text = _render_bilan(
        total_assets=12155.3, non_current_assets=7000.0,
        current_assets=5155.3, cash=2073.2, equity=2000.0,
        total_liabilities=3000.0, balance_check_passed=True,
    )
    assert "ne correspond pas aux capitaux propres" in text


def test_failed_balance_check_still_warns_once():
    text = _render_bilan(
        total_assets=12155.3, equity=2000.0, total_liabilities=3000.0,
        balance_check_passed=False,
    )
    assert "contrôle d'équilibre" in text
    # Pas de doublon : le message d'identité est couvert par
    # l'avertissement du contrôle d'équilibre.
    assert "ne correspond pas aux capitaux propres" not in text
