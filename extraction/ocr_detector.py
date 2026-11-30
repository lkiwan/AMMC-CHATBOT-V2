"""Le détecteur de PDF « en image » — ceux qu'on ne peut pas lire.

Certains rapports sont des SCANS : chaque page est une photo,
sans texte lisible par la machine. pdfplumber n'y trouve rien —
ni texte, ni tableaux. Plutôt que de produire un rapport vide en
silence, ce fichier DÉTECTE le cas et le signale : le rapport est
marqué « ocr_required » et laissé de côté, honnêtement.

La détection : on échantillonne 5 pages réparties dans le
document, on compte leurs caractères de texte ; en dessous de
50 caractères par page en moyenne, c'est une image, pas du texte.
Un PDF illisible (cassé) est traité de la même façon, avec la
raison écrite."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

import pdfplumber


_MIN_CHARS_PER_PAGE = 50


def needs_ocr(pdf_path: Path, sample_pages: int = 5) -> tuple[bool, str]:
    """Dit si un PDF a besoin d'OCR (reconnaissance de texte sur image).

    pdf_path : le fichier à tester.
    sample_pages : combien de pages échantillonner (5, réparties).
    Rend (True/False, la raison) — la raison est vide si tout va bien."""
    try:
        with pdfplumber.open(pdf_path) as pdf:
            n_pages = len(pdf.pages)
            if n_pages == 0:
                return True, "PDF has no pages"

            # Sample pages evenly
            step = max(1, n_pages // sample_pages)
            pages_to_check = list(range(0, n_pages, step))[:sample_pages]

            total_chars = 0
            for page_idx in pages_to_check:
                text = pdf.pages[page_idx].extract_text() or ""
                total_chars += len(text.replace(" ", "").replace("\n", ""))

            avg_chars = total_chars / len(pages_to_check)

            if avg_chars < _MIN_CHARS_PER_PAGE:
                return True, f"Low text density: avg {avg_chars:.0f} chars/page (threshold {_MIN_CHARS_PER_PAGE})"

        return False, ""

    except Exception as exc:
        return True, f"Could not read PDF: {type(exc).__name__}: {exc}"
