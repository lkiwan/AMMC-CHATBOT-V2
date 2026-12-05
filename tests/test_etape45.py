"""Étape 45 — repli « texte » gardé : une page d'état sans
grille exploitable (stratégie lignes = 0 indicateur) est
relue par alignement des mots ; une page de commentaire ne
l'est jamais (faux chiffres du rapport d'activité)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from extraction.financial_extractor import FinancialExtractor, _is_statement_page

GOOD_TABLE = [
    ["", "", "", "31-déc-22", "31-déc-21"],
    ["Chiffre d'affaires", "", "", "10 432,9", "9 112,5"],
    ["Résultat d'exploitation", "", "", "1 294,3", "1 408,1"],
    ["Résultat net", "", "", "826,2", "840,7"],
]

MANGLED_TABLE = [["COMPTES CONSOLIDÉS"], ["174 Rapport Financier Annuel"]]


class FakePage:
    """extract_tables() sans réglages = la grille illisible ;
    avec la stratégie texte = le vrai tableau."""

    def __init__(self, text, text_table, width=595, height=842):
        self._text = text
        self._text_table = text_table
        self.width = width
        self.height = height

    def extract_text(self):
        return self._text

    def extract_tables(self, table_settings=None):
        if table_settings is None:
            return [MANGLED_TABLE]
        return [self._text_table]


class TestStatementPageGate:
    def test_titles_detected(self):
        assert _is_statement_page("COMPTE DE RÉSULTAT CONSOLIDÉ (En millions de dirhams)")
        assert _is_statement_page("COMPTE DE PRODUITS ET CHARGES")
        assert _is_statement_page("BILAN CONSOLIDÉ au 31 décembre")

    def test_prose_is_not_a_statement(self):
        assert not _is_statement_page(
            "Les investissements consolidés s'élèvent à 282,6 Mdh "
            "et se détaillent ainsi : activité de raffinage…")
        assert not _is_statement_page("")


class TestTextFallback:
    def test_fallback_reads_the_statement_page(self):
        page = FakePage(
            "COMPTE DE RÉSULTAT CONSOLIDÉ (En millions de dirhams)",
            GOOD_TABLE)
        out = FinancialExtractor()._process_page(page, 88)
        rev = {(m.year): m.value for m in out if m.normalized_name == "revenue"}
        assert rev[2022] == 10432.9
        assert rev[2021] == 9112.5
        assert all(m.extraction_method == "text_pattern" for m in out)

    def test_no_fallback_on_prose_page(self):
        page = FakePage(
            "Les investissements consolidés se détaillent ainsi",
            GOOD_TABLE)
        out = FinancialExtractor()._process_page(page, 73)
        assert out == []


class TestSpreadContainment:
    def test_no_fallback_on_spread_page(self):
        # Étape 48 : une double page A3 (Managem) ne doit pas
        # passer par le repli texte — ses colonnes mélangées
        # fabriquent de faux chiffres.
        page = FakePage(
            "COMPTE DE RÉSULTAT CONSOLIDÉ (En millions de dirhams)",
            GOOD_TABLE, width=1190, height=842)
        out = FinancialExtractor()._process_page(page, 84)
        assert out == []
