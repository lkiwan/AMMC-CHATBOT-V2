"""Étape 77 — débogage sur le vrai rapport IAM 2024 (envoyé par
Omar le 16 décembre) : en-têtes « 31-déc.-24 » rejetés, tableau
trimestriel T4 pris pour l'exercice, valeurs décalées d'une
colonne, libellés en colonne 1, lignes de flux en postes de
stock, solde d'ouverture, titres IFRS non reconnus, social
battant le consolidé."""

import sys
import types as _types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

for _name in ("chromadb", "openai", "pytesseract"):
    if _name not in sys.modules:
        _stub = _types.ModuleType(_name)
        _stub.__getattr__ = lambda _attr: object
        sys.modules[_name] = _stub

from extraction.table_analyzer import analyze_table
from extraction.vocabulary import normalize_metric_name
from extraction.financial_extractor import (
    ExtractedMetric, FinancialExtractor, _is_statement_page,
    _line_header_years,
)


def test_short_date_headers():
    table = [
        ["ACTIF (en millions MAD)", "", "Note", "31-déc.-23", "31-déc.-24"],
        ["Total actif", "", "", "65 543", "70 374"],
        ["Stocks", "", "", "445", "323"],
        ["Actifs courants", "", "", "13 871", "15 089"],
    ]
    res = analyze_table(table, page=24)
    got = {(m.normalized_name, m.year): m.parsed.value
           for m in res.metrics}
    assert got[("total_assets", 2024)] == 70374.0
    assert got[("total_assets", 2023)] == 65543.0


def test_quarterly_table_skipped():
    table = [
        ["(IFRS en millions MAD)", "T4 2023", "T4 2024", "Variation"],
        ["Chiffre d'affaires", "4 794", "4 716", "-1,6%"],
        ["Mobile", "2 760", "2 664", "-3,5%"],
        ["Services", "2 647", "2 522", "-4,7%"],
    ]
    res = analyze_table(table, page=11)
    assert res.metrics == []


def test_label_column_detected_and_offset():
    # Bilan IAM : première colonne vide, libellés en colonne 1,
    # valeurs décalées d'une colonne vs l'en-tête.
    table = [
        ["ACTIF (en millions MAD)", "", "", "Note", "", "31-déc.-23", "", "", "31-déc.-24"],
        ["", "Goodwill", "", "3", "", "", "9 230", "", ""],
        ["", "Total actif", "", "", "", "", "65 543", "", ""],
        ["", "Actifs courants", "", "", "", "", "13 871", "", ""],
    ]
    res = analyze_table(table, page=24)
    got = {(m.normalized_name, m.year): m.parsed.value
           for m in res.metrics}
    assert got[("total_assets", 2023)] == 65543.0


def test_flow_and_opening_labels_excluded():
    assert normalize_metric_name(
        "Opérations sur les capitaux propres") is None
    assert normalize_metric_name(
        "Marge brute d'autofinancement") is None
    assert normalize_metric_name(
        "Trésorerie et équivalent de trésorerie début de période"
    ) is None
    assert normalize_metric_name("Capitaux propres") == "equity"


def test_ifrs_statement_titles():
    assert _is_statement_page("ÉTAT DE RÉSULTAT GLOBAL\n(En millions MAD)")
    assert _is_statement_page("TABLEAU DES FLUX DE TRÉSORERIE CONSOLIDÉS")


def test_line_header_three_years():
    years, _ = _line_header_years(
        ["(En millions MAD) Note 31-déc.-22 31-déc.-23 31-déc.-24"])
    assert years == [2022, 2023, 2024]


def test_consolidated_beats_social():
    def metric(value, conf, consolidated):
        return ExtractedMetric(
            metric_name="Chiffre d'affaires",
            normalized_name="revenue",
            metric_category="revenue",
            statement_type="income_statement",
            year=2024, raw_value=str(value), value=value,
            unit="MMAD", confidence=conf,
            from_statement_page=True, consolidated=consolidated)
    ex = FinancialExtractor()
    kept = ex._deduplicate([metric(18391.0, 1.0, False),
                            metric(36699.0, 0.85, True)])
    assert len(kept) == 1 and kept[0].value == 36699.0
