"""Étape 79 — reprise de la ré-extraction après interruption.

Omar est occupé et ne peut pas laisser son PC allumé des heures :
sans checkpoint, un arrêt perdait tout (--force refait les 468
depuis zéro ; sans --force, les rapports pas encore refaits sont
« completed » par l'ancienne extraction, donc sautés avec leurs
anciennes erreurs). Le fichier checkpoint note chaque rapport
APRÈS sa persistance ; relancer la même commande reprend là où
ça s'était arrêté."""

import sys
import types as _types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

for _name in ("chromadb", "openai", "pytesseract"):
    if _name not in sys.modules:
        _stub = _types.ModuleType(_name)
        _stub.__getattr__ = lambda _attr: object
        sys.modules[_name] = _stub

from extraction.extract_financial_data import (
    _load_checkpoint, _record_checkpoint,
)


def test_checkpoint_absent_ou_none(tmp_path):
    assert _load_checkpoint(None) == set()
    assert _load_checkpoint(str(tmp_path / "absent.txt")) == set()
    _record_checkpoint(None, 42)  # ne doit pas lever


def test_checkpoint_aller_retour(tmp_path):
    path = str(tmp_path / "checkpoint.txt")
    _record_checkpoint(path, 101)
    _record_checkpoint(path, 102)
    assert _load_checkpoint(path) == {101, 102}
    # Une deuxième session ajoute sans effacer la première.
    _record_checkpoint(path, 103)
    assert _load_checkpoint(path) == {101, 102, 103}


def test_checkpoint_lignes_illisibles_ignorees(tmp_path):
    # Un arrêt brutal peut laisser une ligne partielle : elle est
    # ignorée, le rapport concerné sera simplement refait.
    p = tmp_path / "checkpoint.txt"
    p.write_text("101\n\nabc\n10", encoding="utf-8")
    assert _load_checkpoint(str(p)) == {101}
