"""Étape 10 (OCR) — LIRE les pages scannées, celles qui sont des
images sans texte.

La règle du projet, décidée avant de construire :
- le texte NATIF d'abord (pdfplumber) — rapide et fiable ;
- l'OCR seulement pour les pages presque vides de texte
  (moins de 50 caractères natifs : le seuil du projet, le même
  que extraction/ocr_detector.py et count_pdf_images.py) ;
- le texte lu par OCR est MARQUÉ comme tel dans les morceaux
  ("ocr": true) — jamais mélangé en silence au texte natif ;
- si l'OCR n'est pas disponible ou échoue, l'extraction continue
  comme avant : l'OCR est un secours, jamais un point de panne.

Comment ça marche, pour UNE page :
1. PyMuPDF transforme la page en grande image nette (300 DPI) ;
2. Tesseract lit l'image en français et rend le texte.

Le test qui a validé cette approche (2026-12-01) : page 35 de
DARI COUSPATE 2025, tableau des flux de trésorerie —
31 montants sur 31 lus exactement.

Prérequis HORS Python : le programme Tesseract installé sur la
machine, avec les données de langue française (fra.traineddata),
soit dans son dossier tessdata, soit dans data/tessdata/ du
projet (variable TESSDATA_PREFIX pointée automatiquement ici).
Bibliothèques : PyMuPDF, pytesseract, Pillow.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

try:
    import pymupdf as fitz
except ImportError:  # anciennes versions de PyMuPDF
    import fitz
import pytesseract
from PIL import Image

# Le seuil du projet : en dessous de 50 caractères de texte natif,
# la page est considérée comme scannée.
MIN_TEXT_CHARS = 50
DPI = 300

ROOT = Path(__file__).resolve().parent.parent


def _prepare_tesseract() -> bool:
    """Rend Tesseract utilisable, ou dit False s'il est absent.

    Deux choses à retrouver :
    1. le programme tesseract.exe (dans le PATH, ou dans son
       dossier habituel C:\Program Files\Tesseract-OCR\) ;
    2. les données de langue française : si le dossier
       data/tessdata/ du projet contient fra.traineddata et que
       rien n'est déjà réglé, on pointe TESSDATA_PREFIX dessus.
    """
    if not os.environ.get("TESSDATA_PREFIX"):
        local = ROOT / "data" / "tessdata"
        if (local / "fra.traineddata").exists():
            os.environ["TESSDATA_PREFIX"] = str(local)

    if shutil.which("tesseract"):
        return True
    usual = Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe")
    if usual.exists():
        pytesseract.pytesseract.tesseract_cmd = str(usual)
        return True
    return False


class LecteurOcr:
    """Lit les pages scannées d'UN rapport, à la demande.

    L'ouverture du PDF et la vérification de Tesseract ne se font
    qu'à la première page scannée rencontrée : un rapport tout en
    texte natif ne paie aucun coût OCR.
    """

    def __init__(self, pdf_path: Path):
        self._pdf_path = pdf_path
        self._doc: fitz.Document | None = None
        self._ready: bool | None = None

    def text_of_page(self, page_idx: int) -> str:
        """Le texte OCR de la page `page_idx` (1 = première page).
        Rend "" si l'OCR est indisponible ou échoue sur cette page :
        un échec d'OCR ne doit jamais arrêter l'extraction."""
        if self._ready is None:
            self._ready = _prepare_tesseract()
        if not self._ready:
            return ""
        try:
            if self._doc is None:
                self._doc = fitz.open(self._pdf_path)
            page = self._doc[page_idx - 1]
            pix = page.get_pixmap(dpi=DPI)
            img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            return pytesseract.image_to_string(img, lang="fra").strip()
        except Exception:
            return ""

    def close(self) -> None:
        if self._doc is not None:
            self._doc.close()
            self._doc = None
