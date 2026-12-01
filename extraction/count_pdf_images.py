"""Étape 10 (OCR) — MESURER avant de construire : compter les images.

Cet outil ne fait que compter, rapport par rapport :
- le nombre de pages ;
- le nombre d'images posées dans les pages ;
- le nombre de caractères de VRAI texte par page ;
- les pages « scannées » : beaucoup d'image, presque pas de
  texte (moins de 50 caractères — le même seuil que le
  détecteur OCR de l'étape 5, extraction/ocr_detector.py) ;
- le verdict : TEXTE (rien à faire), MIXTE (quelques pages à
  traiter), SCAN (OCR requis) ou ILLISIBLE (fichier cassé).

Résultat : un tableau à l'écran + un fichier CSV
(data/pdf_images_report.csv) qu'on peut trier et montrer.
C'est avec CES chiffres qu'on décide si l'OCR vaut le coup,
et sur quels rapports — jamais au feeling.

Usage :
    python -m extraction.count_pdf_images              # tout data/reports
    python -m extraction.count_pdf_images chemin/vers/un/rapport.pdf
    python -m extraction.count_pdf_images dossier/     # tous les PDF dedans

Bibliothèque : PyMuPDF (fitz) — déjà celle du projet pour
valider les PDF dans le scraper.
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

import fitz  # PyMuPDF

from config import SCRAPER_REPORTS_DIR

# Le seuil du projet : en dessous de 50 caractères de texte,
# une page est considérée comme une image (voir ocr_detector.py).
MIN_TEXT_CHARS = 50

OUTPUT_CSV = Path("data/pdf_images_report.csv")


def count_pdf(path: Path, base: Path | None = None) -> dict:
    """Compte pages, images et texte d'UN rapport."""
    # Tous les rapports s'appellent annual_report.pdf : l'identité
    # est dans le chemin (SECTEUR/SOCIETE/ANNEE), on le garde donc
    # en entier, relatif au dossier de départ quand c'est possible.
    try:
        chemin = str(path.relative_to(base)) if base else str(path)
    except ValueError:
        chemin = str(path)
    row = {
        "rapport": path.stem,
        "chemin": chemin,
        "pages": 0,
        "images": 0,
        "pages_scannees": 0,
        "pct_scan": 0.0,
        "verdict": "",
    }
    # Un rapport abîmé ne doit jamais arrêter le comptage des
    # autres : toute erreur, à l'ouverture OU pendant la lecture
    # des pages, donne un verdict ILLISIBLE pour ce fichier seul.
    try:
        doc = fitz.open(path)
        scanned = 0
        for page in doc:
            row["pages"] += 1
            row["images"] += len(page.get_images())
            if len(page.get_text().strip()) < MIN_TEXT_CHARS:
                scanned += 1
        doc.close()
    except Exception:
        row["verdict"] = "ILLISIBLE"
        return row

    row["pages_scannees"] = scanned
    if row["pages"]:
        row["pct_scan"] = round(100.0 * scanned / row["pages"], 1)
    if scanned == 0:
        row["verdict"] = "TEXTE"
    elif scanned == row["pages"]:
        row["verdict"] = "SCAN"
    else:
        row["verdict"] = "MIXTE"
    return row


def collect_pdfs(targets: list[str]) -> tuple[list[Path], Path | None]:
    """Les PDF à compter, + le dossier de base pour les chemins relatifs."""
    if not targets:
        return sorted(SCRAPER_REPORTS_DIR.rglob("*.pdf")), SCRAPER_REPORTS_DIR
    pdfs: list[Path] = []
    base: Path | None = None
    for t in targets:
        p = Path(t)
        if p.is_dir():
            base = p
            pdfs.extend(sorted(p.rglob("*.pdf")))
        elif p.suffix.lower() == ".pdf":
            pdfs.append(p)
    return pdfs, base


def main() -> None:
    pdfs, base = collect_pdfs(sys.argv[1:])
    if not pdfs:
        print("Aucun PDF trouvé. Donne un chemin de fichier ou de dossier.")
        return

    rows = [count_pdf(p, base) for p in pdfs]

    print(f"{'chemin':60s} {'pages':>5} {'images':>6} {'scannées':>8} {'%scan':>6}  verdict")
    for r in rows:
        print(f"{r['chemin'][:60]:60s} {r['pages']:>5} {r['images']:>6} "
              f"{r['pages_scannees']:>8} {r['pct_scan']:>5}%  {r['verdict']}")

    total_pages = sum(r["pages"] for r in rows)
    total_scanned = sum(r["pages_scannees"] for r in rows)
    print()
    print(f"TOTAL : {len(rows)} rapport(s), {total_pages} pages, "
          f"{total_scanned} page(s) scannée(s) "
          f"({(100.0 * total_scanned / total_pages if total_pages else 0):.1f} %)")

    OUTPUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT_CSV.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    print(f"Détail écrit dans {OUTPUT_CSV}")


if __name__ == "__main__":
    main()
