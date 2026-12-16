"""Étape 75 — réparation à la source des quatre pathologies
prouvées par la batterie du 16 décembre 2026 (plan « réponse
totale », Phase 1) :

1. Nombres collés : deux colonnes fusionnées stockées puis
   servies (IAM current_assets 2021 = 8 219 028 622 430 KMAD
   à côté de la ligne saine 8 219 028 ; CIH/BMCI idem).
2. Zéros fantômes : equity = 0 / net_income = 0 en
   concurrence avec les vraies lignes, et gagnants.
3. Unités fausses ou absentes : valeurs d'échelle MMAD
   étiquetées KMAD, 22 % de lignes sans unité.
4. Valeurs fausses confiance 1 : CA IAM 2023 = 4 794 MMAD
   (segment/trimestre) servi avant le vrai total ≈ 36 000.

Chaque correctif est général (toutes sociétés, tous
libellés), jamais une rustine sur l'exemple."""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import extraction.financial_extractor as fe
from db.models import Base, Company, FinancialMetric, Report
from extraction.confidence import (
    calculate_confidence, is_plausible_magnitude,
)
from extraction.extract_financial_data import persist_result
from extraction.financial_extractor import (
    ExtractedMetric, ExtractedStatement, ExtractionResult,
    FinancialExtractor, _is_annex_page, _page_unit_declaration,
)
from extraction.normalizer import detect_unit, parse_number
from extraction.table_analyzer import analyze_table
from extraction.vocabulary import normalize_metric_name


# ── 1. Nombres collés ────────────────────────────────────────

class TestGluedNumbers:
    def test_two_values_in_one_cell_rejected(self):
        # Groupes de milliers irréguliers = deux valeurs
        # fusionnées, pas un nombre français imprimé.
        assert parse_number("36 000 34 500") is None
        assert parse_number("1 245,50 987,30") is None
        assert parse_number("1245 678") is None

    def test_legit_formats_preserved(self):
        assert parse_number("10 238,6") == 10238.6
        assert parse_number("8 219 028") == 8219028.0
        assert parse_number("1,245,678.50") == 1245678.5
        assert parse_number("1\u00a0245") == 1245.0  # insécable

    def test_glued_magnitude_implausible_in_mad(self):
        # Le monstre IAM : plausible en valeur brute (< 10^15),
        # impossible une fois l'unité appliquée.
        assert not is_plausible_magnitude(8219028622430.0, "KMAD")
        assert not is_plausible_magnitude(750043620007.0, "KMAD")
        assert not is_plausible_magnitude(8219028622430.0, None)
        # Les vrais plus gros montants du corpus passent :
        # bilan Attijariwafa ≈ 700 milliards de MAD.
        assert is_plausible_magnitude(700000.0, "MMAD")
        assert is_plausible_magnitude(700000000.0, "KMAD")
        assert is_plausible_magnitude(36000.0, "MMAD")

    def test_glued_value_never_confidence_one(self):
        conf = calculate_confidence(
            "current_assets", 2021, 8219028622430.0, "KMAD", True)
        assert conf < 1.0
        assert calculate_confidence(
            "revenue", 2023, 36000.0, "MMAD", True) == 1.0


class _FakePage:
    width, height = 595, 842

    def __init__(self, text, tables):
        self._text, self._tables = text, tables

    def extract_text(self):
        return self._text

    def extract_tables(self, table_settings=None):
        return self._tables


class _FakePdf:
    def __init__(self, pages):
        self.pages = pages

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_extraction_drops_glued_keeps_sane(tmp_path, monkeypatch):
    """Bout en bout : le tableau contient le monstre collé ET
    la ligne saine ; seul le chiffre sain survit, avec
    l'unité déclarée sur la page."""
    text = ("Bilan consolidé\n(en milliers de dirhams)\n"
            "Actif circulant\nCapitaux propres\nTotal actif\n")
    table = [
        ["", "2021", "2020"],
        ["Actif circulant", "8 219 028 622 430", "7 900 000"],
        ["Capitaux propres", "30 000 000", "28 000 000"],
        ["Total actif", "90 000 000", "85 000 000"],
    ]
    # La ligne saine 2021 vient d'une seconde lecture du même
    # état (résumé + détail, le cas IAM réel).
    summary = [
        ["", "2021", "2020"],
        ["Actif circulant", "8 219 028", "7 900 000"],
        ["Capitaux propres", "30 000 000", "28 000 000"],
        ["Total actif", "90 000 000", "85 000 000"],
    ]
    pdf_file = tmp_path / "rapport.pdf"
    pdf_file.write_bytes(b"%PDF-fake")
    monkeypatch.setattr(fe, "needs_ocr", lambda p: (False, ""))
    monkeypatch.setattr(
        fe.pdfplumber, "open",
        lambda p: _FakePdf([_FakePage(text, [table, summary])]))

    result = FinancialExtractor(
        confidence_threshold=0.4).extract(pdf_file)
    by_key = {(m.normalized_name, m.year): m for m in result.metrics}
    assert by_key[("current_assets", 2021)].value == 8219028.0
    assert by_key[("current_assets", 2021)].unit == "KMAD"
    assert all(abs(m.value) < 1e12 for m in result.metrics)


# ── 2. Zéros fantômes ────────────────────────────────────────

def _metric(name, value, unit="KMAD", conf=1.0, statement=False,
            year=2023):
    return ExtractedMetric(
        metric_name=name, normalized_name=name,
        metric_category="assets", statement_type="balance_sheet",
        year=year, raw_value=str(value), value=value, unit=unit,
        source_page=10, confidence=conf,
        from_statement_page=statement)


class TestGhostZeros:
    def test_zero_never_confidence_one(self):
        assert calculate_confidence(
            "equity", 2022, 0.0, "KMAD", True) < 1.0

    def test_dedup_real_beats_ghost_despite_confidence(self):
        ex = FinancialExtractor()
        kept = ex._deduplicate([
            _metric("equity", 0.0, conf=1.0),
            _metric("equity", 8500000.0, conf=0.85),
        ])
        assert [m.value for m in kept] == [8500000.0]

    def test_lone_zero_survives(self):
        ex = FinancialExtractor()
        kept = ex._deduplicate([_metric("equity", 0.0, conf=0.85)])
        assert [m.value for m in kept] == [0.0]


# ── 3. Unités ────────────────────────────────────────────────

class TestUnits:
    def test_abbreviations_complete(self):
        # « MDhs » contient « dhs », « BMMAD » contient
        # « mmad » : l'abréviation complète doit gagner.
        assert detect_unit("(MDhs)") == ("MMAD", 1_000_000.0)
        assert detect_unit("en BMMAD") == ("BMMAD", 1_000_000_000.0)
        assert detect_unit("en milliards de DH")[0] == "BMMAD"

    def test_no_unit_invented_inside_a_word(self):
        assert detect_unit("adhésion au programme")[0] is None
        assert detect_unit("1245MDH") == ("MMAD", 1_000_000.0)

    def test_table_own_unit_beats_page_context(self):
        # Le cas IAM : page « milliers », tableau « millions ».
        rows = [
            ["En millions de dirhams", "", ""],
            ["", "2023", "2022"],
            ["Chiffre d'affaires", "36 000", "34 500"],
            ["Résultat net", "5 613", "5 000"],
            ["Capitaux propres", "30 000", "28 000"],
        ]
        result = analyze_table(rows, page=1, context_unit="KMAD")
        assert result.unit == "MMAD"
        assert all(m.parsed.unit == "MMAD" for m in result.metrics)

    def test_percent_header_never_poisons_amounts(self):
        rows = [
            ["", "2023", "2022", "% variation"],
            ["Résultat net", "620 007", "500 000", "24,0"],
            ["Produit net bancaire", "916 156", "850 000", "7,8"],
            ["Capitaux propres", "8 500 000", "8 000 000", "6,3"],
        ]
        result = analyze_table(rows, page=1, context_unit="KMAD")
        assert result.unit == "KMAD"
        assert all(m.parsed.unit == "KMAD" for m in result.metrics)
        assert all(m.parsed.multiplier == 1000.0
                   for m in result.metrics)

    def test_page_declaration_found_beyond_header(self):
        text = ("Rapport annuel\n" + "texte\n" * 80
                + "Compte de résultat consolidé\n"
                + "(en millions de dirhams)\n")
        assert _page_unit_declaration(text) == ("MMAD", False)

    def test_page_two_scales_is_ambiguous(self):
        text = ("Comptes sociaux (en milliers de dirhams)\n"
                "Comptes consolidés (en millions de dirhams)\n")
        assert _page_unit_declaration(text) == (None, True)

    def test_page_no_declaration(self):
        assert _page_unit_declaration("Bilan\nTotal actif\n") == (
            None, False)


# ── 4. Segment / trimestre / par action ──────────────────────

class TestSubScopeLabels:
    def test_qualified_labels_are_not_totals(self):
        assert normalize_metric_name(
            "Chiffre d'affaires par segment") is None
        assert normalize_metric_name(
            "Chiffre d'affaires trimestriel") is None
        assert normalize_metric_name(
            "Résultat net semestriel") is None
        # Le BPA n'est pas le résultat net : depuis l'Étape
        # 82 il a sa propre grandeur, jamais net_income.
        assert normalize_metric_name(
            "Résultat net par action") == "earnings_per_share"
        assert normalize_metric_name(
            "Croissance du chiffre d'affaires") is None

    def test_real_totals_preserved(self):
        assert normalize_metric_name(
            "Chiffre d'affaires consolidé") == "revenue"
        assert normalize_metric_name(
            "Résultat net part du groupe") == "net_income_group_share"
        assert normalize_metric_name(
            "Variation de la trésorerie") == "net_change_in_cash"

    def test_segment_annex_page_excluded(self):
        assert _is_annex_page(
            "4. Information par segment\nChiffre d'affaires 4 794")

    def test_dedup_statement_page_wins_tie(self):
        # Segment lu d'abord à 1,00, total du CPC ensuite à
        # 1,00 : avant, le premier lu gardait la place.
        ex = FinancialExtractor()
        kept = ex._deduplicate([
            _metric("revenue", 4794.0, unit="MMAD", conf=1.0),
            _metric("revenue", 36000.0, unit="MMAD", conf=1.0,
                    statement=True),
        ])
        assert [m.value for m in kept] == [36000.0]


# ── Persistance : la dernière porte ──────────────────────────

@pytest.fixture()
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    company = Company(name="IAM", normalized_name="iam")
    db.add(company)
    db.flush()
    report = Report(company_id=company.id, year=2023,
                    pdf_filename="rapport.pdf")
    db.add(report)
    db.commit()
    yield db, report
    db.close()


def _result(metrics=(), statements=None):
    return ExtractionResult(
        pdf_path="x.pdf", file_hash="h", page_count=10,
        ocr_required=False, ocr_reason="",
        extraction_status="completed", metrics=list(metrics),
        statements=statements or {}, extraction_quality=0.9)


class TestPersistGuards:
    def test_glued_metric_never_stored(self, session):
        db, report = session
        persist_result(db, report, _result([
            _metric("current_assets", 8219028622430.0, conf=0.99)]))
        db.commit()
        assert db.query(FinancialMetric).count() == 0

    def test_ghost_zero_never_overwrites_real(self, session):
        db, report = session
        persist_result(db, report, _result([
            _metric("equity", 8500000.0, conf=0.85)]))
        db.commit()
        persist_result(db, report, _result([
            _metric("equity", 0.0, conf=1.0)]))
        db.commit()
        row = db.query(FinancialMetric).one()
        assert float(row.value) == 8500000.0

    def test_real_replaces_stored_ghost_despite_confidence(
            self, session):
        db, report = session
        persist_result(db, report, _result([
            _metric("equity", 0.0, conf=1.0)]))
        db.commit()
        persist_result(db, report, _result([
            _metric("equity", 8500000.0, conf=0.85)]))
        db.commit()
        row = db.query(FinancialMetric).one()
        assert float(row.value) == 8500000.0

    def test_statement_zero_never_erases(self, session):
        db, report = session
        stmt = ExtractedStatement(
            statement_type="balance_sheet", year=2023, unit="KMAD",
            source_page=10, confidence=0.9,
            fields={"equity": 8500000.0, "total_assets": 90000000.0})
        persist_result(db, report, _result(
            statements={"balance_sheet_2023": stmt}))
        db.commit()
        stmt2 = ExtractedStatement(
            statement_type="balance_sheet", year=2023, unit="KMAD",
            source_page=10, confidence=0.9,
            fields={"equity": 0.0, "total_assets": 91000000.0})
        persist_result(db, report, _result(
            statements={"balance_sheet_2023": stmt2}))
        db.commit()
        from db.models import BalanceSheet
        row = db.query(BalanceSheet).one()
        assert float(row.equity) == 8500000.0
        assert float(row.total_assets) == 91000000.0
