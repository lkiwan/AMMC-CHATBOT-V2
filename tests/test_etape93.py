"""Étape 93 — intégrité des signes.

Omar : « aucun nombre négatif/positif par erreur ? » Chaque
champ du registre porte une convention (positif / magnitude /
signe), le serving ne sert jamais une ligne négative interdite,
l'extraction la met en quarantaine sans retourner le signe,
et docs/audit-signes.sql mesure le stock en base.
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

from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import api.direct_answers as da
import api.statement_tables as st
from db.models import Base, Company, FinancialMetric, Report
from extraction.identities import check_signs
from extraction.registry import (
    CAN_BE_NEGATIVE, FIELDS, NEVER_NEGATIVE, SIGN_MAGNITUDE,
    SIGN_POSITIVE, SIGN_SIGNED, STORED_POSITIVE_MAGNITUDE,
    sign_convention_of,
)
from extraction.vocabulary import TEMPLATE_EXPENSE_FIELDS


# ── 1. Classification exhaustive des 151 champs ─────────────

def test_classification_exhaustive_sans_recouvrement():
    assert len(FIELDS) == 151
    assert not (CAN_BE_NEGATIVE & STORED_POSITIVE_MAGNITUDE)
    assert CAN_BE_NEGATIVE <= set(FIELDS)
    assert STORED_POSITIVE_MAGNITUDE <= set(FIELDS)
    for name, f in FIELDS.items():
        assert f.sign_convention in (
            SIGN_POSITIVE, SIGN_MAGNITUDE, SIGN_SIGNED)
        assert f.sign_convention == sign_convention_of(name)
        assert f.structurally_positive == (
            f.sign_convention != SIGN_SIGNED)
        assert (name in NEVER_NEGATIVE) == (
            f.sign_convention != SIGN_SIGNED)


def test_exemples_de_convention():
    for name in ("revenue", "net_banking_income", "total_assets",
                 "total_liabilities", "customer_deposits",
                 "inventory", "trade_receivables", "trade_payables",
                 "share_capital", "cash", "dividend_per_share"):
        assert sign_convention_of(name) == SIGN_POSITIVE, name
    for name in ("personnel_expenses", "cost_of_risk",
                 "cost_of_sales", "interest_expense",
                 "general_operating_expenses"):
        assert sign_convention_of(name) == SIGN_MAGNITUDE, name
    for name in ("net_income", "operating_income",
                 "operating_cash_flow", "equity", "income_tax",
                 "gross_profit", "dividends", "capex"):
        assert sign_convention_of(name) == SIGN_SIGNED, name


def test_magnitude_egale_charges_gabarits():
    # La convention « magnitude » est exactement l'ensemble
    # des charges que l'extraction retourne déjà en positif.
    assert STORED_POSITIVE_MAGNITUDE == TEMPLATE_EXPENSE_FIELDS


def test_serving_relit_le_registre():
    assert da._POSITIVE_METRICS == NEVER_NEGATIVE


# ── 2. Garde serving : jamais servi négatif interdit ─────────

def _row(metric, value, year=2024):
    return SimpleNamespace(
        normalized_metric_name=metric, value=value, year=year,
        unit="MMAD", value_mad=value * 1e6, confidence=0.95,
        scope="consolide", report_id=1, source_page=20)


def test_sane_rows_refuse_negatif_interdit_meme_seul():
    # Avant Étape 93 : seule, la ligne négative était servie.
    assert da._sane_rows([_row("revenue", -500)], "revenue") == []
    assert da._sane_rows(
        [_row("personnel_expenses", -300)],
        "personnel_expenses") == []
    # La sœur positive gagne, la négative disparaît.
    rows = da._sane_rows(
        [_row("revenue", -500), _row("revenue", 10000)], "revenue")
    assert [r.value for r in rows] == [10000]


def test_sane_rows_garde_les_signes_legitimes():
    for metric, value in (("net_income", -200),
                          ("operating_cash_flow", -900),
                          ("equity", -50), ("dividends", -944.9)):
        rows = da._sane_rows([_row(metric, value)], metric)
        assert [r.value for r in rows] == [value], metric


@pytest.fixture()
def db93():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    comp = Company(name="COSUMAR", normalized_name="cosumar",
                   sector="Agro alimentaire")
    db.add(comp)
    db.flush()
    report = Report(company_id=comp.id, year=2024,
                    chroma_stem="cosumar_2024")
    db.add(report)
    db.flush()
    from extraction.vocabulary import value_to_mad
    for metric, value in (
            ("revenue", -10238.6),        # signe impossible
            ("net_income", -850.3),       # perte légitime
            ("personnel_expenses", -1200),  # magnitude violée
            ("total_assets", 12589.2)):
        db.add(FinancialMetric(
            company_id=comp.id, report_id=report.id, year=2024,
            metric_name=metric, normalized_metric_name=metric,
            value=value, unit="MMAD", source_page=20,
            value_mad=value_to_mad(value, "MMAD"),
            scope="consolide", framework="ifrs", confidence=0.95,
            metric_category="template"))
    db.commit()
    yield db, comp
    db.close()


def test_best_rows_absence_honnete_si_seul_negatif(db93):
    db, comp = db93
    assert da._best_rows(db, comp, "revenue") == {}
    assert da._best_rows(db, comp, "personnel_expenses") == {}
    # La perte, elle, est servie : c'est une information.
    assert float(da._best_rows(db, comp, "net_income")[2024].value) == -850.3
    assert float(da._best_rows(db, comp, "total_assets")[2024].value) == 12589.2


def test_table_large_retire_ligne_negative_interdite(db93):
    db, comp = db93
    from db.models import BalanceSheet
    report = db.query(Report).first()
    statement = BalanceSheet(
        report_id=report.id, company_id=comp.id, year=2024,
        unit="MMAD", total_assets=12589.2,
        total_liabilities=12589.2, current_assets=-4000,
        inventory=2974.2, equity=-500, cash=1200)
    db.add(statement)
    db.commit()
    spec = next(s for s in st._STATEMENTS if s["kind"] == "bilan")
    got = st._render_report(spec, comp, report, db)
    assert got is not None
    text = got[0]
    assert "Actif courant" not in text      # négatif interdit retiré
    assert "Capitaux propres" in text       # signé : gardé
    assert "-500" in text or "−500" in text or "- 500" in text


# ── 3. Garde extraction : quarantaine, jamais retourné ───────

def _metric(name, value):
    return SimpleNamespace(
        normalized_name=name, value=value, unit="MMAD",
        quarantined=False, quarantine_reason=None)


def test_check_signs_quarantaine_sans_retourner():
    metrics = [
        _metric("revenue", -100), _metric("revenue", 100),
        _metric("personnel_expenses", -50),
        _metric("net_income", -20), _metric("equity", -5),
        _metric("operating_cash_flow", -70),
    ]
    assert check_signs(metrics) == 2
    assert metrics[0].quarantined
    assert metrics[0].value == -100  # jamais retourné en silence
    assert metrics[0].quarantine_reason.startswith("signe:")
    assert metrics[2].quarantined
    assert not any(m.quarantined for m in metrics[3:])


def test_check_signs_idempotent_raison():
    m = _metric("total_assets", -1)
    m.quarantine_reason = "identité actif_egal_passif"
    assert check_signs([m]) == 1
    assert "identité" in m.quarantine_reason
    assert "signe:" in m.quarantine_reason


# ── 4. Audit SQL présent et synchronisé avec le registre ─────

def test_audit_sql_couvre_les_champs_interdits():
    sql = (Path(__file__).resolve().parents[1]
           / "docs" / "audit-signes.sql").read_text()
    for name in NEVER_NEGATIVE:
        assert f"'{name}'" in sql, name
    assert "retournement de signe" in sql
    assert "capitaux propres negatifs" in sql
