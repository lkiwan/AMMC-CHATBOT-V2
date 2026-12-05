"""Étape 50 — doubles pages découpées au couloir vide, titre
IFRS du bilan reconnu comme page d'état, et lecture des
LIGNES de texte (le texte de la page est mot pour mot celui
du rapport, sans géométrie de colonnes à deviner).
Cas réel : MANAGEM 2023 — CA 7 507,6 / 9 645,2, total actif
23 242,2 / 19 305,2 (le bilan s'équilibre)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from extraction.financial_extractor import (
    ExtractedMetric, FinancialExtractor, _is_statement_page,
    _line_header_years, _page_views,
)


class FakeSpread:
    """Une feuille A3 : des mots à gauche (x<500) et à droite
    (x>700), un couloir vide au milieu."""

    def __init__(self):
        self.width, self.height = 1190, 842
        self.crops = []

    def extract_words(self):
        words = [{"x0": float(x)} for x in range(0, 500, 40)]
        words += [{"x0": float(x)} for x in range(700, 1180, 40)]
        return words

    def crop(self, box):
        self.crops.append(box)
        half = FakeSpread.__new__(FakeSpread)
        half.width = box[2] - box[0]
        half.height = box[3] - box[1]
        half.crops = []
        return half


class FakeLinePage:
    """Une page d'état sans aucune grille : seul le texte
    existe, aligné ligne par ligne (compte de résultat IFRS
    façon Managem)."""

    width, height = 595, 842

    TEXT = (
        "COMPTE DE RÉSULTAT CONSOLIDÉ Exercice Clos le 31.12.2023\n"
        "(En millions de dirhams) Note 31-déc.-23 31-déc.-22\n"
        "Chiffre d'affaires 5 7 507,6 9 645,2\n"
        "Résultat d'exploitation 2 051,1 3 100,4\n"
        "Résultat net - Part du groupe 514,4 1 614,5\n"
        "Résultat net des entreprises intégrées 636,8 1 594,5\n"
    )

    def extract_text(self):
        return self.TEXT

    def extract_tables(self, table_settings=None):
        return []


def test_spread_split_at_gutter():
    page = FakeSpread()
    views = _page_views(page)
    assert len(views) == 2
    cut = page.crops[0][2]
    assert 500 <= cut <= 700  # dans le couloir vide


def test_normal_page_not_split():
    page = FakeLinePage()
    assert _page_views(page) == [page]


def test_ifrs_balance_sheet_title_is_statement_page():
    assert _is_statement_page(
        "ÉTAT DE LA SITUATION FINANCIÈRE Exercice Clos le 31.12.2023")


def test_header_years_from_dates():
    years, _idx = _line_header_years([
        "COMPTE DE RÉSULTAT CONSOLIDÉ",
        "(En millions de dirhams) Note 31-déc.-23 31-déc.-22",
    ])
    assert years == [2023, 2022]


def test_line_reading_values():
    out = FinancialExtractor()._process_page(FakeLinePage(), 84)
    by = {(m.normalized_name, m.year): m for m in out}
    assert by[("revenue", 2023)].value == 7507.6
    assert by[("revenue", 2022)].value == 9645.2
    assert by[("revenue", 2023)].unit == "MMAD"
    assert by[("net_income_group_share", 2023)].value == 514.4
    assert len(out) >= 3  # la garde densité est passée


def test_dedup_prefers_known_unit_on_tie():
    def mk(unit):
        return ExtractedMetric(
            metric_name="CA", normalized_name="revenue",
            metric_category="revenue", statement_type="income_statement",
            year=2023, raw_value="1", value=1.0, unit=unit,
            confidence=0.85, extraction_method="text_pattern")
    out = FinancialExtractor()._deduplicate([mk(None), mk("MMAD")])
    assert len(out) == 1 and out[0].unit == "MMAD"
