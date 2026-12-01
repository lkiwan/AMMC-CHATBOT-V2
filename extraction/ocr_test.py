"""Étape 10 (OCR) — TESTER petit avant de construire.

Ce script ne change RIEN au projet : il prend UN rapport, choisit
ses pages scannées (celles avec moins de 50 caractères de texte
natif — le seuil du projet), les transforme en images nettes
(300 DPI) et fait lire ces images par Tesseract en français.

Pour chaque page testée, il produit dans data/ocr_test/ :
- l'image de la page (page_N.png) — pour regarder avec tes yeux ;
- le texte lu par l'OCR (page_N.txt) — à comparer à l'image.

Le but du test : vérifier À LA MAIN si les CHIFFRES lus par
l'OCR sont justes. Tant que ce test n'est pas convaincant sur
2 ou 3 rapports, on n'intègre l'OCR nulle part.

Usage :
    python -m extraction.ocr_test "chemin\vers\annual_report.pdf"
    python -m extraction.ocr_test "chemin\vers\annual_report.pdf" --pages 12,13,40

Prérequis : Tesseract installé sur la machine (moteur OCR),
avec les données de langue française.
Bibliothèques : PyMuPDF (rendre les pages en images),
pytesseract (parler à Tesseract), Pillow (les images).
"""
from __future__ import annotations

import argparse
import shutil
from pathlib import Path

import fitz  # PyMuPDF
import pytesseract
from PIL import Image

# Le seuil du projet : en dessous, la page est une image (voir
# extraction/ocr_detector.py et count_pdf_images.py).
MIN_TEXT_CHARS = 50
DPI = 300
OUTPUT_DIR = Path("data/ocr_test")


def _find_tesseract() -> None:
    """Retrouve le moteur Tesseract (PATH, ou son dossier habituel)."""
    if shutil.which("tesseract"):
        return
    usual = Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe")
    if usual.exists():
        pytesseract.pytesseract.tesseract_cmd = str(usual)
        return
    raise SystemExit(
        "Tesseract introuvable. Installe-le (voir l'en-tête du fichier), "
        "avec la langue française."
    )


def scanned_pages(doc: fitz.Document, limit: int = 3) -> list[int]:
    """Les premières pages scannées du rapport (presque pas de texte)."""
    found: list[int] = []
    for i, page in enumerate(doc, start=1):
        if len(page.get_text().strip()) < MIN_TEXT_CHARS:
            found.append(i)
            if len(found) >= limit:
                break
    return found


def ocr_page(doc: fitz.Document, page_no: int, out_dir: Path, stem: str) -> None:
    """Rend une page en image 300 DPI, la fait lire, garde les preuves."""
    page = doc[page_no - 1]
    pix = page.get_pixmap(dpi=DPI)
    img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)

    img_path = out_dir / f"{stem}_page_{page_no}.png"
    img.save(img_path)

    text = pytesseract.image_to_string(img, lang="fra")
    txt_path = out_dir / f"{stem}_page_{page_no}.txt"
    txt_path.write_text(text, encoding="utf-8")

    digits = sum(c.isdigit() for c in text)
    print(f"--- page {page_no} : {len(text)} caractères lus, dont {digits} chiffres")
    print(text[:600].strip())
    print(f"    [preuves : {img_path} et {txt_path}]")


def main() -> None:
    parser = argparse.ArgumentParser(description="Teste l'OCR sur les pages scannées d'un rapport.")
    parser.add_argument("pdf", help="Le chemin du rapport PDF à tester")
    parser.add_argument("--pages", default="",
                        help="Pages précises à tester, séparées par des virgules (sinon : les 3 premières pages scannées)")
    args = parser.parse_args()

    _find_tesseract()
    doc = fitz.open(args.pdf)
    stem = Path(args.pdf).parent.name or Path(args.pdf).stem

    if args.pages:
        pages = [int(p) for p in args.pages.split(",") if p.strip()]
    else:
        pages = scanned_pages(doc)
    if not pages:
        print("Aucune page scannée trouvée dans ce rapport — rien à tester.")
        return

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    print(f"Rapport : {args.pdf} — {doc.page_count} pages, test sur {pages}")
    for p in pages:
        ocr_page(doc, p, OUTPUT_DIR, stem)
    doc.close()
    print()
    print("Compare maintenant chaque page_N.txt à son image page_N.png,")
    print("en vérifiant surtout les montants chiffre par chiffre.")


if __name__ == "__main__":
    main()
