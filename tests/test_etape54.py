# Ce que ce fichier vérifie : l'Étape 54, née du « −72,8 »
# servi pour le résultat net 2024 de COSUMAR (diagnostic du
# 6 décembre 2026, lignes SQL + PDF officiel à l'appui).
# 1. La porte des annexes couvre enfin la lecture par
#    TABLEAUX : une page d'annexe (ventilation, transition,
#    périmètre partiel) est ignorée entièrement par
#    _process_page — c'est la lecture par grilles, sans
#    aucune porte, qui avait lu le tableau « Résultats
#    sociaux agrégés filiales » (résultat net −72,8) de la
#    p.106 du RFA COSUMAR 2024.
# 2. Le vocabulaire : « ventes » et « sales » ne sont plus
#    des alias du chiffre d'affaires — « Ventes de sucre »
#    (9 428, p.104 du même rapport) n'est pas le chiffre
#    d'affaires de COSUMAR (10 238,6 en consolidé).

import sys
import types


# chromadb et pytesseract ne sont pas installés dans
# l'environnement de test : de faux modules suffisent.
class _Stub(types.ModuleType):
    def __getattr__(self, name):
        return object


for _name in ("chromadb", "pytesseract"):
    sys.modules.setdefault(_name, _Stub(_name))

from extraction.financial_extractor import (
    FinancialExtractor,
    _is_annex_page,
    _is_partial_scope_page,
)
from extraction.vocabulary import normalize_metric_name


_PAGE_FILIALES = (
    "5.4 - Résultats sociaux agrégés filiales\n"
    "(En Mdh)\n"
    "Évolution 2024 2023 Absolu %\n"
    "Chiffre d’affaires 756,3 978,3 -222,0 -22,7\n"
    "Résultat net -72,8 -33,8 -39,0 NS"
)

_PAGE_CPC = (
    "COMPTE DE RÉSULTAT CONSOLIDÉ\n"
    "(en milliers de dirhams)\n"
    "Chiffre d'affaires 10 238,6\n"
    "Résultat net 850,3"
)


class _FakePage:
    """Une fausse page pdfplumber : juste le texte, aucun
    tableau, aucune géométrie."""

    def __init__(self, text):
        self._text = text

    def extract_text(self):
        return self._text

    def extract_tables(self):
        return []

    def extract_words(self, **kwargs):
        return []


def _extractor_spy():
    """Un extracteur dont les deux lectures enregistrent
    leurs appels et ne rendent rien."""
    extractor = FinancialExtractor()
    calls = []
    extractor._metrics_from_tables = (
        lambda *a, **k: calls.append("tables") or [])
    extractor._metrics_from_lines = (
        lambda *a, **k: calls.append("lines") or [])
    return extractor, calls


class TestPerimetrePartiel:
    def test_page_filiales_reconnue(self):
        assert _is_partial_scope_page(_PAGE_FILIALES)
        assert _is_annex_page(_PAGE_FILIALES)

    def test_annexe_regroupe_les_trois_familles(self):
        assert _is_annex_page(
            "4. INFORMATION PAR PÔLE D'ACTIVITÉS\n"
            "COMPTE DE RÉSULTAT par pôle")
        assert _is_annex_page(
            "Effets de la première application d'IFRS 17 "
            "sur le bilan au 31 décembre 2021")
        assert _is_annex_page(_PAGE_FILIALES)

    def test_vrai_etat_non_exclu(self):
        assert not _is_partial_scope_page(_PAGE_CPC)
        assert not _is_annex_page(_PAGE_CPC)


class TestPorteAnnexeSurLesTableaux:
    def test_page_annexe_aucune_lecture(self):
        extractor, calls = _extractor_spy()
        assert extractor._process_page(_FakePage(_PAGE_FILIALES), 106) == []
        # Ni les tableaux, ni les lignes : la page est
        # ignorée ENTIÈREMENT (avant l'Étape 54, les
        # tableaux la lisaient sans aucune porte).
        assert calls == []

    def test_page_etat_lue_normalement(self):
        extractor, calls = _extractor_spy()
        assert extractor._process_page(_FakePage(_PAGE_CPC), 88) == []
        assert "tables" in calls


class TestVocabulaireVentes:
    def test_ventes_de_sucre_nest_pas_le_ca(self):
        assert normalize_metric_name("Ventes de sucre") is None

    def test_ventes_de_marchandises_non_plus(self):
        # Une composante du CPC, pas le total.
        assert normalize_metric_name("Ventes de marchandises") is None

    def test_le_vrai_ca_reste_reconnu(self):
        assert normalize_metric_name("Chiffre d'affaires") == "revenue"
        assert normalize_metric_name(
            "Chiffre d'affaires consolidé") == "revenue"
        assert normalize_metric_name("Total revenue") == "revenue"
