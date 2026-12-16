"""Étape 84 — la colonne comparative servie comme année
courante (capture d'Omar, COSUMAR 2021) : le tableau de flux
imprimé « 31-déc-21 | 31-déc-20 » (exploitation 2 073,2 |
679,6 ; variation 1 152,0 | (580,7)) était servi en 2021
avec les valeurs 2020. Cause : pdfplumber fusionne les deux
cellules d'années en une (« 31-déc-21 31-déc-20 ») et seule
la première année était lue, liée à la colonne comparative.
Règle : chaque colonne est liée à SON année imprimée, ou le
tableau est rejeté et la lecture en lignes répond — jamais
deviner."""

import sys
import types as _types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

for _name in ("chromadb", "openai", "pytesseract"):
    if _name not in sys.modules:
        _stub = _types.ModuleType(_name)
        _stub.__getattr__ = lambda _attr: object
        sys.modules[_name] = _stub

from extraction.table_analyzer import analyze_table, _years_in_cell
from extraction.financial_extractor import (
    FinancialExtractor, _line_header_years,
)

# Le tableau réel COSUMAR 2021 (p.167), en millions de MAD.
DATA = [
    ["Résultat net de l'ensemble consolidé", "764,0", "811,1"],
    ["Flux net de trésorerie liés aux activités opérationnelles",
     "2 073,2", "679,6"],
    ["Flux net de trésorerie liés aux activités d'investissement",
     "(271,6)", "(484,8)"],
    ["Flux net de trésorerie provenant des activités de financement",
     "(649,5)", "(775,4)"],
    ["Acquisition d'immobilisations corporelles et incorporelles",
     "(268,4)", "(464,9)"],
    ["VARIATION DE LA TRÉSORERIE ET EQUIVALENTS DE TRÉSORERIE",
     "1 152,0", "(580,7)"],
]
HDR = ["(En millions de dirhams)", "31-déc-21", "31-déc-20"]


def _by(rows):
    res = analyze_table(rows, page=84)
    return {(m.normalized_name, m.year): m.parsed.value
            for m in res.metrics}


def _assert_cosumar(got):
    assert got[("operating_cash_flow", 2021)] == 2073.2
    assert got[("operating_cash_flow", 2020)] == 679.6
    assert got[("investing_cash_flow", 2021)] == -271.6
    assert got[("financing_cash_flow", 2021)] == -649.5
    assert got[("capex", 2021)] == -268.4
    assert got[("net_change_in_cash", 2021)] == 1152.0
    assert got[("net_change_in_cash", 2020)] == -580.7


def test_years_in_merged_cell():
    assert _years_in_cell("31-déc-21 31-déc-20") == [2021, 2020]
    assert _years_in_cell("31-déc.-24") == [2024]
    assert _years_in_cell("2023") == [2023]


def test_clean_two_year_columns():
    _assert_cosumar(_by([HDR] + DATA))


def test_merged_header_cell_last_column():
    # La géométrie du bug : cellule fusionnée posée sur la
    # colonne comparative. Avant : 2021 = 679,6 (valeur 2020).
    rows = [["(En millions de dirhams)", "",
             "31-déc-21 31-déc-20"]] + DATA
    _assert_cosumar(_by(rows))


def test_merged_header_cell_middle_column():
    rows = [["(En millions de dirhams)",
             "31-déc-21 31-déc-20", ""]] + DATA
    _assert_cosumar(_by(rows))


def test_header_years_split_over_two_rows_rejected():
    # Une année par ligne d'en-tête : liaison illisible, le
    # tableau est rejeté (la lecture en lignes prendra le
    # relais), pas deviné.
    rows = [["(En millions de dirhams)", "", "31-déc-21"],
            ["", "31-déc-20", ""]] + DATA
    assert _by(rows) == {}


def test_single_year_two_value_columns_rejected():
    rows = [["(En millions de dirhams)", "", "31-déc-21"]] + DATA
    assert _by(rows) == {}


def test_spacer_column_offset_still_works():
    rows = [["(En millions de dirhams)", "31-déc-21",
             "31-déc-20", ""]] + \
        [[r[0], "", r[1], r[2]] for r in DATA]
    _assert_cosumar(_by(rows))


def test_note_and_variation_columns_not_value_columns():
    rows = [
        ["(En millions de dirhams)", "Note", "31-déc-21",
         "31-déc-20", "% variation"],
        ["Chiffre d'affaires", "5", "10 432,9", "9 112,5", "14,5"],
        ["Résultat d'exploitation", "7", "1 294,3", "1 408,1", "-8,1"],
        ["Résultat net", "9", "826,2", "840,7", "-1,7"],
    ]
    got = _by(rows)
    assert got[("revenue", 2021)] == 10432.9
    assert got[("revenue", 2020)] == 9112.5
    assert got[("net_income", 2021)] == 826.2


def test_collapsed_rows_merged_header():
    rows = [
        ["(En millions de dirhams) 31-déc-21 31-déc-20"],
        ["Flux net de trésorerie liés aux activités "
         "opérationnelles 2 073,2 679,6"],
        ["Flux net de trésorerie liés aux activités "
         "d'investissement (271,6) (484,8)"],
        ["VARIATION DE LA TRÉSORERIE ET EQUIVALENTS DE "
         "TRÉSORERIE 1 152,0 (580,7)"],
    ]
    got = _by(rows)
    assert got[("operating_cash_flow", 2021)] == 2073.2
    assert got[("operating_cash_flow", 2020)] == 679.6
    assert got[("net_change_in_cash", 2021)] == 1152.0


def test_collapsed_rows_single_year_not_guessed():
    # Deux valeurs imprimées, une seule année liée : les
    # valeurs pêchées seraient les comparatives.
    rows = [
        ["(En millions de dirhams)", "31-déc-21"],
        ["Flux net de trésorerie liés aux activités "
         "opérationnelles 2 073,2 679,6"],
        ["Flux net de trésorerie liés aux activités "
         "d'investissement (271,6) (484,8)"],
        ["VARIATION DE LA TRÉSORERIE ET EQUIVALENTS DE "
         "TRÉSORERIE 1 152,0 (580,7)"],
    ]
    assert _by(rows) == {}


def test_line_header_prefers_two_year_line():
    years, idx = _line_header_years([
        "TABLEAU DE FLUX DE TRÉSORERIE CONSOLIDÉS",
        "Exercice clos le 31 décembre 2020",
        "(En millions de dirhams) 31-déc-21 31-déc-20",
    ])
    assert years == [2021, 2020]
    assert idx == 2


def test_line_reading_cosumar_format():
    text = (
        "TABLEAU DE FLUX DE TRÉSORERIE CONSOLIDÉS\n"
        "(En millions de dirhams) 31-déc-21 31-déc-20\n"
        "Flux net de trésorerie liés aux activités "
        "opérationnelles 2 073,2 679,6\n"
        "Flux net de trésorerie liés aux activités "
        "d'investissement (271,6) (484,8)\n"
        "VARIATION DE LA TRÉSORERIE ET EQUIVALENTS DE "
        "TRÉSORERIE 1 152,0 (580,7)\n"
    )
    out = FinancialExtractor()._metrics_from_lines(
        text, 84, "MMAD", statement_page=True)
    by = {(m.normalized_name, m.year): m.value for m in out}
    assert by[("operating_cash_flow", 2021)] == 2073.2
    assert by[("operating_cash_flow", 2020)] == 679.6
    assert by[("net_change_in_cash", 2021)] == 1152.0


def test_line_single_value_ambiguous_skipped():
    # En-tête à deux colonnes, ligne à un seul nombre :
    # cellule courante ou comparative vide, impossible à
    # trancher — la ligne est sautée.
    text = (
        "(En millions de dirhams) 31-déc-21 31-déc-20\n"
        "Flux net de trésorerie liés aux activités "
        "opérationnelles 679,6\n"
        "Flux net de trésorerie liés aux activités "
        "d'investissement (271,6) (484,8)\n"
        "VARIATION DE LA TRÉSORERIE ET EQUIVALENTS DE "
        "TRÉSORERIE 1 152,0 (580,7)\n"
    )
    out = FinancialExtractor()._metrics_from_lines(
        text, 84, "MMAD", statement_page=True)
    names = {m.normalized_name for m in out}
    assert "operating_cash_flow" not in names
    assert "investing_cash_flow" in names


def test_line_single_column_statement_kept():
    # Une seule année imprimée (paire inventée) : le nombre
    # unique est bien l'année courante.
    text = (
        "(En millions de dirhams) 31-déc-21\n"
        "Flux net de trésorerie liés aux activités "
        "opérationnelles 2 073,2\n"
        "Flux net de trésorerie liés aux activités "
        "d'investissement (271,6)\n"
        "VARIATION DE LA TRÉSORERIE ET EQUIVALENTS DE "
        "TRÉSORERIE 1 152,0\n"
    )
    out = FinancialExtractor()._metrics_from_lines(
        text, 84, "MMAD", statement_page=True)
    by = {(m.normalized_name, m.year): m.value for m in out}
    assert by[("operating_cash_flow", 2021)] == 2073.2
