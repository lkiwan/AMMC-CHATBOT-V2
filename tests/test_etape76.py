"""Étape 76 — vérification IAM du 16 décembre : monstres partis,
mais libellé IFRS absent (CA segment 4 716 servi), sous-lignes du
bilan normalisées en postes parents, zéros fantômes stockés."""

import sys
import types as _types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

for _name in ("chromadb", "openai", "pytesseract"):
    if _name not in sys.modules:
        _stub = _types.ModuleType(_name)
        _stub.__getattr__ = lambda _attr: object
        sys.modules[_name] = _stub

from extraction.vocabulary import normalize_metric_name


def test_ifrs_revenue_label():
    assert normalize_metric_name(
        "Produits des activités ordinaires") == "revenue"


def test_sub_lines_are_not_parent_metrics():
    assert normalize_metric_name(
        "Capitaux propres assimilés (B)") is None
    assert normalize_metric_name(
        "Résultat net en instance d’affectation (b)") is None
    assert normalize_metric_name(
        "Moins : actionnaires, Capital souscrit non appelé") is None
    assert normalize_metric_name(
        "Variations des comptes courants débiteurs/créditeurs"
        " financiers") is None


def test_pcg_total_kept():
    # « Capitaux propres et assimilés » = total du passif PCG.
    assert normalize_metric_name(
        "Capitaux propres et assimilés") == "equity"
    assert normalize_metric_name("Capitaux propres") == "equity"
    assert normalize_metric_name("Chiffre d'affaires") == "revenue"
