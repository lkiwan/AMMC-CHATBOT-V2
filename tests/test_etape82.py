"""Étape 82 — Phase 1 (gabarit banque IFRS) + Phase 2
(dividendes datés, actions, BPA) du plan gabarits.

- Registre : 61 champs banque/BPA en plus des 31 d'origine,
  gabarit banque_ifrs de 61 lignes en ordre d'impression.
- Matching contraint : dans un état bancaire, les libellés
  ne mappent que dans le gabarit (provisions ≠ PCG, pas de
  chiffre d'affaires bancaire) ; hors banque, inchangé.
- Identités de contrôle + quarantaine : un état qui ne
  boucle pas est stocké mais jamais servi en déterministe.
- Ratios bancaires, BPA, payout : calculés par le programme.
- Dividendes : événement daté, exercice d'origine explicite
  (versé en N = exercice N-1).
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
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

import api.chat as chat
import api.direct_answers as da
import api.dividends as dividends
import api.ratios as ratios
import api.statement_tables as statement_tables
from db.models import (
    Base, Company, DividendEvent, FinancialMetric, Report,
    SharesOutstanding,
)
from extraction.dividends_shares import (
    extract_dividends_from_text, extract_shares_from_text,
)
from extraction.financial_extractor import (
    ExtractedMetric, ExtractionResult, FinancialExtractor,
)
from extraction.identities import check_identities
from extraction.registry import BANK_TEMPLATE, FIELDS, TEMPLATES
from extraction.table_analyzer import analyze_table
from extraction.vocabulary import (
    BANK_METRIC_ALIASES, normalize_metric_name,
    normalize_metric_name_fuzzy,
)

_META = {
    "attijariwafa_bank_2024": {
        "company": "ATTIJARIWAFA BANK",
        "company_normalized": "attijariwafa_bank",
        "sector": "Banques", "year": "2024",
    },
    "bmci_2024": {
        "company": "BMCI", "company_normalized": "bmci",
        "sector": "Banques", "year": "2024",
    },
    "cih_bank_2024": {
        "company": "CIH BANK", "company_normalized": "cih_bank",
        "sector": "Banques", "year": "2024",
    },
}


def _setup_meta(monkeypatch):
    monkeypatch.setattr(chat, "_scraper_meta", _META)
    monkeypatch.setattr(chat, "_COMPANY_INDEX", None)


@pytest.fixture()
def db82(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    monkeypatch.setattr(da, "SessionLocal", Session)
    monkeypatch.setattr(statement_tables, "SessionLocal", Session)
    db = Session()
    company = Company(name="ATTIJARIWAFA BANK",
                      normalized_name="attijariwafa_bank",
                      sector="Banques")
    db.add(company)
    db.flush()
    report = Report(company_id=company.id, year=2024,
                    chroma_stem="attijariwafa_bank_2024")
    db.add(report)
    db.commit()
    yield db, company, report
    db.close()


def _metric(company, report, name, value, year=2024, unit="KMAD",
            **kw):
    from extraction.vocabulary import value_to_mad

    return FinancialMetric(
        company_id=company.id, report_id=report.id, year=year,
        metric_name=name, normalized_metric_name=name,
        value=value, unit=unit, confidence=0.95, source_page=30,
        scope="consolide", framework="ifrs_banque",
        value_mad=value_to_mad(value, unit), **kw,
    )


# ── 1. Registre ──────────────────────────────────────────────

def test_registry_bank_fields_complete():
    # Étape 85 : 92 + 59 champs PCG/IFRS industriel.
    assert len(FIELDS) == 151
    assert len(BANK_METRIC_ALIASES) == 61
    assert len(BANK_TEMPLATE) == 61
    assert TEMPLATES["banque_ifrs"] == BANK_TEMPLATE
    for name in BANK_TEMPLATE:
        assert name in FIELDS, name
    for name, field in FIELDS.items():
        if name in BANK_METRIC_ALIASES:
            assert field.label_fr and field.label_fr != name
            assert field.aliases_extract
            assert field.aliases_question, name
            # Étape 85 : un champ banque réutilisé par
            # PCG/IFRS porte aussi ces cadres.
            assert "ifrs_banque" in field.frameworks
            if field.kind == "dont":
                assert field.parent_field in FIELDS, name
    # Les lignes clés du gabarit sont là.
    for name in ("customer_deposits", "customer_loans",
                 "cost_of_risk", "gross_operating_income",
                 "bank_provisions", "subordinated_debt",
                 "earnings_per_share"):
        assert name in FIELDS
    # Pas de chiffre d'affaires dans le gabarit banque.
    assert "revenue" not in BANK_TEMPLATE


# ── 2. Matching contraint ────────────────────────────────────

def test_constrained_matching_homonyms():
    bank = set(BANK_TEMPLATE) | set(BANK_METRIC_ALIASES)
    # Hors banque : inchangé (aucun de ces libellés ne mappe).
    assert normalize_metric_name("Dettes envers la clientèle") is None
    assert normalize_metric_name("Provisions") is None
    # Dans un état bancaire : mapping gabarit.
    assert normalize_metric_name(
        "Dettes envers la clientèle", allowed=bank
    ) == "customer_deposits"
    assert normalize_metric_name(
        "Provisions", allowed=bank) == "bank_provisions"
    assert normalize_metric_name(
        "Créances sur la clientèle", allowed=bank
    ) == "customer_loans"
    # Une banque n'a pas de chiffre d'affaires.
    assert normalize_metric_name(
        "Chiffre d'affaires", allowed=bank) is None
    # Le BPA imprimé est sa propre grandeur, jamais le RN.
    assert normalize_metric_name(
        "Résultat net par action") == "earnings_per_share"


def test_bank_table_screenshot_values():
    """Passif style ATW 2021 (capture d'Omar, KMAD) : les
    lignes mappent dans le gabarit, les [dont] suivent leur
    parent, le signe des charges est normalisé."""
    table = [
        ["PASSIF", "2021", "2020"],
        ["Dettes envers la clientèle", "380 852 248", "350 000 000"],
        ["Provisions", "3 101 498", "2 900 000"],
        ["Dettes subordonnées", "17 772 731", "16 000 000"],
        ["Capitaux propres", "59 792 421", "55 000 000"],
        ["Réserves consolidées", "37 074 545", "34 000 000"],
        ["Part du Groupe", "31 938 248", "29 000 000"],
        ["Part des minoritaires", "5 136 298", "5 000 000"],
        ["Résultat net", "6 156 766", "5 000 000"],
        ["Part du Groupe", "5 144 461", "4 200 000"],
        ["Total du passif", "590 000 000", "540 000 000"],
    ]
    bank = set(BANK_TEMPLATE) | set(BANK_METRIC_ALIASES) | {
        "share_capital", "dividend_per_share"}
    cells = analyze_table(table, 30, allowed_fields=bank).metrics
    by_name = {}
    for cell in cells:
        if cell.year == 2021:
            by_name[cell.normalized_name] = cell
    assert by_name["customer_deposits"].parsed.value == 380852248
    assert by_name["bank_provisions"].parsed.value == 3101498
    assert by_name["equity"].parsed.value == 59792421
    assert by_name["net_income"].parsed.value == 6156766
    assert by_name["net_income_group_share"].parsed.value == 5144461
    assert by_name["consolidated_reserves_group"].parsed.value == 31938248
    assert by_name["consolidated_reserves_group"].parent_field == (
        "consolidated_reserves")
    assert by_name["consolidated_reserves_minority"].parsed.value == 5136298

    cpc = [
        ["COMPTE DE RESULTAT", "2021"],
        ["Produit net bancaire", "24 000 000"],
        ["Charges générales d'exploitation", "-11 000 000"],
        ["Dotations aux amortissements", "-1 000 000"],
        ["Résultat brut d'exploitation", "12 000 000"],
        ["Coût du risque", "-3 000 000"],
        ["Résultat d'exploitation", "9 000 000"],
    ]
    cells = analyze_table(cpc, 31, allowed_fields=bank).metrics
    by_name = {c.normalized_name: c for c in cells}
    # Charges imprimées en négatif : stockées en magnitude.
    assert by_name["general_operating_expenses"].parsed.value == 11000000
    assert by_name["cost_of_risk"].parsed.value == 3000000
    assert by_name["gross_operating_income"].parsed.value == 12000000


# ── 3. Identités + quarantaine ───────────────────────────────

def _extracted(name, value, statement="balance_sheet", year=2021):
    return ExtractedMetric(
        metric_name=name, normalized_name=name,
        metric_category="banking", statement_type=statement,
        year=year, raw_value=str(value), value=value,
        unit="KMAD", scope="consolide", framework="ifrs_banque",
    )


def test_identities_pass_and_fail():
    good = [
        _extracted("total_assets", 590_000_000),
        _extracted("total_liabilities", 590_000_000),
        _extracted("net_income", 6_156_766, "income_statement"),
        _extracted("net_income_group_share", 5_144_461,
                   "income_statement"),
        _extracted("minority_interests", 1_012_305,
                   "income_statement"),
        _extracted("net_banking_income", 24_000_000,
                   "income_statement"),
        _extracted("general_operating_expenses", 11_000_000,
                   "income_statement"),
        _extracted("depreciation_amortization", 1_000_000,
                   "income_statement"),
        _extracted("gross_operating_income", 12_000_000,
                   "income_statement"),
        _extracted("cost_of_risk", 3_000_000, "income_statement"),
        _extracted("operating_income", 9_000_000,
                   "income_statement"),
    ]
    report = check_identities(good)
    assert report.failures == []
    counts = report.counts()
    assert counts["actif_egal_passif"]["passed"] == 1
    assert counts["rn_rnpg_minoritaires"]["passed"] == 1
    assert not any(m.quarantined for m in good)

    broken = [
        _extracted("total_assets", 590_000_000),
        _extracted("total_liabilities", 380_852_248),
        _extracted("equity", 59_792_421),
        _extracted("customer_deposits", 380_852_248),
        _extracted("net_income", 6_156_766, "income_statement"),
    ]
    report = check_identities(broken)
    assert [r.name for r in report.failures] == [
        "actif_egal_passif"]
    # Étape 83 : seuls les ingrédients de l'identité sont
    # quarantainés — les dépôts (ligne voisine) et le CPC
    # restent servables.
    assert broken[0].quarantined and broken[1].quarantined
    assert not broken[3].quarantined
    assert not broken[4].quarantined
    assert "actif_egal_passif" in broken[0].quarantine_reason


def test_quarantine_never_served(db82):
    db, company, report = db82
    db.add(_metric(company, report, "customer_deposits",
                   380_852_248, quarantined=True,
                   quarantine_reason="actif_egal_passif"))
    db.commit()
    assert da._best_rows(db, company, "customer_deposits") == {}
    answer = da.metric_answer(
        "dépôts atw 2024", "attijariwafa_bank", 2024)
    assert answer is not None
    assert "pas de donnée structurée" in answer[0]


# ── 4. Ratios bancaires + BPA + payout ───────────────────────

def _seed_bank(db, company, report):
    rows = [
        ("net_banking_income", 24_000_000),
        ("general_operating_expenses", 11_000_000),
        ("depreciation_amortization", 1_000_000),
        ("cost_of_risk", 3_000_000),
        ("customer_loans", 300_000_000),
        ("customer_deposits", 380_852_248),
        ("total_liabilities", 590_000_000),
        ("net_income", 6_156_766),
        ("net_income_group_share", 5_144_461),
    ]
    for name, value in rows:
        db.add(_metric(company, report, name, value))
    db.commit()


def test_bank_ratios(db82):
    db, company, report = db82
    _seed_bank(db, company, report)
    answer = ratios.ratio_answer(
        "coefficient d'exploitation atw 2024",
        "attijariwafa_bank", 2024)
    assert answer and "50%" in answer[0].replace(" ", "")
    answer = ratios.ratio_answer(
        "coût du risque / pnb atw 2024",
        "attijariwafa_bank", 2024)
    assert answer and "12,5 %" in answer[0]
    answer = ratios.ratio_answer(
        "coût du risque en points de base atw 2024",
        "attijariwafa_bank", 2024)
    assert answer and "100 pb" in answer[0]
    answer = ratios.ratio_answer(
        "crédits dépôts atw 2024", "attijariwafa_bank", 2024)
    assert answer and "78,8 %" in answer[0]
    answer = ratios.ratio_answer(
        "dépôts sur total passif atw 2024",
        "attijariwafa_bank", 2024)
    assert answer and "64,5 %" in answer[0]
    # Ingrédient manquant : absence honnête, pas de chute LLM.
    answer = ratios.ratio_answer(
        "coefficient d'exploitation atw 2019",
        "attijariwafa_bank", 2019)
    assert answer and "non calculable" in answer[0]


def test_bpa_and_payout(db82):
    db, company, report = db82
    _seed_bank(db, company, report)
    db.add(SharesOutstanding(
        company_id=company.id, year=2024,
        shares_end=215_000_000, nominal_mad=10,
        report_id=report.id, confidence=0.9))
    db.add(DividendEvent(
        company_id=company.id, fiscal_year=2024, dps_mad=15,
        total_mad=3_225_000_000, source_kind="ago",
        source_page=40, report_id=report.id, confidence=0.9))
    db.commit()
    answer = ratios.ratio_answer(
        "bpa atw 2024", "attijariwafa_bank", 2024)
    # 5 144 461 KMAD ÷ 215 000 000 actions ≈ 23,93 MAD.
    assert answer and "23,93" in answer[0]
    answer = ratios.ratio_answer(
        "taux de distribution atw 2024",
        "attijariwafa_bank", 2024)
    # 3 225 000 000 ÷ 5 144 461 000 ≈ 62,7 %.
    assert answer and "62,7 %" in answer[0]
    answer = ratios.ratio_answer(
        "bpa atw 2019", "attijariwafa_bank", 2019)
    assert answer and "non calculable" in answer[0]


# ── 5. Dividendes : extraction + attribution ─────────────────

def test_dividend_extraction_fiscal_attribution():
    ago = (
        "L'assemblée générale décide d'affecter le résultat de "
        "l'exercice 2024 et de distribuer un dividende de "
        "15 dirhams par action. La mise en paiement interviendra "
        "le 15 juillet 2025."
    )
    events = extract_dividends_from_text(ago, 40)
    assert len(events) == 1
    assert events[0].dps_mad == 15
    assert events[0].fiscal_year == 2024
    assert events[0].source_kind == "ago"
    assert events[0].payment_date.isoformat() == "2025-07-15"

    flux = "Dividendes versés : 3 225 millions de dirhams."
    events = extract_dividends_from_text(flux, 55)
    assert events and events[0].paid_in_report_year
    assert events[0].total_mad == 3_225_000_000

    extractor = FinancialExtractor()
    metrics = [_extracted("dividends", -3_225_000,
                          "cash_flow", year=2025)]
    collected = extractor._collect_dividend_events(metrics)
    # Versé en 2025 = exercice 2024.
    assert collected[0].fiscal_year == 2024
    assert collected[0].source_kind == "flux"


def test_dividend_serving_events_first(db82):
    db, company, report = db82
    db.add(DividendEvent(
        company_id=company.id, fiscal_year=2024, dps_mad=15,
        total_mad=3_225_000_000, source_kind="ago",
        source_page=40, report_id=report.id, confidence=0.9))
    db.commit()
    answer = dividends.dividend_answer(
        "dividende atw 2024", "attijariwafa_bank", 2024)
    assert answer
    assert "15 MAD par action" in answer[0]
    assert "exercice 2024" in answer[0]
    answer = dividends.dividend_answer(
        "dividende atw 2019", "attijariwafa_bank", 2019)
    assert answer and "2024" in answer[0]


def test_shares_extraction():
    text = (
        "Le capital social est composé de 215 000 000 actions "
        "de 10 dirhams de valeur nominale chacune."
    )
    shares = extract_shares_from_text(text, 12)
    assert shares.shares_end == 215_000_000
    assert shares.nominal_mad == 10


# ── 6. Serving télégraphique + gabarit ───────────────────────

def test_terse_bank_fields(db82, monkeypatch):
    db, company, report = db82
    _seed_bank(db, company, report)
    assert normalize_metric_name_fuzzy(
        "dépôts atw 2024") == "customer_deposits"
    assert normalize_metric_name_fuzzy(
        "coût du risque bmci 2024") == "cost_of_risk"
    assert normalize_metric_name_fuzzy(
        "crédits cih 2024") == "customer_loans"
    answer = da.metric_answer(
        "dépôts atw 2024", "attijariwafa_bank", 2024)
    assert answer and "380 852 248" in answer[0]
    _setup_meta(monkeypatch)
    assert chat._terse_unknown_company("dépôts atw 2024") is None
    assert chat._terse_unknown_company(
        "coût du risque bmci 2024") is None
    assert chat._terse_unknown_company("rn tesla 2024") == "tesla"


def test_bank_statement_template_rendering(db82):
    db, company, report = db82
    _seed_bank(db, company, report)
    db.add(_metric(company, report, "total_assets", 590_000_000))
    db.add(_metric(company, report, "equity", 59_792_421))
    db.add(_metric(company, report, "bank_provisions", 3_101_498))
    db.add(_metric(company, report, "interbank_debt", 42_430_887))
    db.add(_metric(company, report, "subordinated_debt", 17_772_731))
    db.commit()
    answer = statement_tables.statement_answer(
        "bilan atw 2024", "attijariwafa_bank", 2024)
    assert answer
    text = answer[0]
    assert "Dettes envers la clientèle" in text
    assert "Provisions" in text
    # Ordre du gabarit : dépôts avant provisions.
    assert text.index("Dettes envers") < text.index("Provisions")


# ── 7. Persistance + migration ───────────────────────────────

def test_persist_events_shares_quarantine(db82):
    from extraction.dividends_shares import (
        ExtractedDividend, ExtractedShares,
    )
    from extraction.extract_financial_data import persist_result

    db, company, report = db82
    metric = _extracted("customer_deposits", 380_852_248,
                        year=2024)
    metric.quarantined = True
    metric.quarantine_reason = "actif_egal_passif"
    metric.parent_field = None
    result = ExtractionResult(
        pdf_path="x.pdf", file_hash="h", page_count=1,
        ocr_required=False, ocr_reason="",
        extraction_status="completed",
        metrics=[metric],
        statements={},
        dividend_events=[
            ExtractedDividend(
                fiscal_year=None, dps_mad=15.0, total_mad=None,
                payment_date=None, detachment_date=None,
                source_kind="ago", source_page=40,
                confidence=0.9, paid_in_report_year=False),
            ExtractedDividend(
                fiscal_year=None, dps_mad=None,
                total_mad=3_000_000_000.0, payment_date=None,
                detachment_date=None, source_kind="variations_cp",
                source_page=55, confidence=0.85,
                paid_in_report_year=True),
        ],
        shares=ExtractedShares(
            shares_end=215_000_000, shares_weighted_avg=None,
            treasury_shares=None, nominal_mad=10.0,
            source_page=12, confidence=0.9),
    )
    persist_result(db, report, result, replace=True)
    db.commit()
    row = db.query(FinancialMetric).one()
    assert row.quarantined and row.framework == "ifrs_banque"
    events = {
        e.source_kind: e for e in db.query(DividendEvent).all()}
    # Proposition AGO du rapport 2024 = exercice 2024 ;
    # versement pendant 2024 = exercice 2023.
    assert events["ago"].fiscal_year == 2024
    assert events["variations_cp"].fiscal_year == 2023
    shares = db.query(SharesOutstanding).one()
    assert shares.shares_end == 215_000_000
    assert shares.year == 2024


def test_migration_006_shape(db82):
    db, _company, _report = db82
    inspector = inspect(db.bind)
    tables = set(inspector.get_table_names())
    assert "dividend_events" in tables
    assert "shares_outstanding" in tables
    columns = {
        c["name"] for c in inspector.get_columns("financial_metrics")}
    assert {"quarantined", "quarantine_reason"} <= columns
