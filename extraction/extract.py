"""L'extraction du TEXTE — transformer un PDF en morceaux cherchables.

Pour chaque rapport PDF, ce fichier produit deux choses :
1. Un fichier CSV par rapport (dans data/raw/) : les TABLEAUX
   du rapport, ligne par ligne — c'est la matière de l'étape 5
   (les chiffres).
2. Un fichier JSON de MORCEAUX (dans data/chunks/) : le texte de
   chaque page, découpé en morceaux d'environ 300 mots — c'est la
   matière de l'étape 4 (l'index ChromaDB).

Le découpage (chunk_text) suit les deux règles expliquées :
la coupure cherche une fin de phrase dans les 100 derniers mots,
et le morceau suivant recule de 50 mots (CHUNK_OVERLAP).

Bibliothèque : pdfplumber — il ouvre le PDF et sait sortir,
page par page, le texte ET les tableaux séparément.

AJOUT ÉTAPE 10 (OCR) : une page presque sans texte natif
(moins de 50 caractères) est une page SCANNÉE — une image.
Pour celle-là seulement, on demande à l'OCR de la lire
(extraction/ocr.py) et ses morceaux portent la marque
"ocr": true. Les tableaux du CSV restent natifs : les
chiffres structurés ne viennent jamais de l'OCR.
"""
import csv
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import pdfplumber

from config import CHUNKS_DIR, CHUNK_OVERLAP, CHUNK_SIZE, RAW_DIR
from extraction.ocr import MIN_TEXT_CHARS, LecteurOcr

# Un tableau gardé fait au maximum 12 colonnes dans le CSV
MAX_COLS = 12


def sanitize_stem(name: str) -> str:
    """Fabrique le nom propre d'un rapport à partir du nom du fichier.
    Exemple : « Rapport Attijariwafa 2023.pdf » -> « rapport_attijariwafa_2023 ».
    Ce nom sert partout : dossier du CSV, fichier des morceaux, et
    plus tard la citation des sources."""
    stem = Path(name).stem
    return re.sub(r"[^a-z0-9]+", "_", stem.lower()).strip("_") or "rapport"


def sanitize(value: str) -> str:
    """Nettoie un texte de cellule : les espaces multiples et les
    retours à la ligne deviennent une seule espace, les bords sont coupés."""
    value = re.sub(r"\s+", " ", value or "").strip()
    return value


def is_real_table(rows: list[list]) -> bool:
    """Dit si ce que pdfplumber a trouvé est un VRAI tableau, et pas
    un cadre ou une mise en page prise pour un tableau.
    Règle : au moins 3 lignes qui contiennent quelque chose."""
    real = [r for r in rows if any(sanitize(c) for c in r)]
    if len(real) < 3:
        return False
    widths = {sum(1 for c in r if sanitize(c)) for r in real[:6]}
    return len(widths) > 0


def extract_tables(page, page_idx: int) -> list[list[list]]:
    """Sort les tableaux d'une page, cellules nettoyées,
    en ne gardant que les vrais tableaux (is_real_table)."""
    tables = []
    for table in page.extract_tables():
        rows = [[sanitize(c) for c in row] for row in table]
        if is_real_table(rows):
            tables.append(rows)
    return tables


def markdown_table(rows: list[list], page_idx: int, table_idx: int) -> str:
    """Écrit un tableau en texte simple, pour l'ajouter au texte de
    la page : les cellules d'une ligne sont jointes par « | », avec
    un titre qui dit la page et le numéro du tableau.
    Comme ça, les chiffres des tableaux font aussi partie des
    morceaux de texte cherchables."""
    collapsed = []
    for row in rows:
        cells = [c for c in row if c]
        collapsed.append(" | ".join(cells))
    return f"Tableau p.{page_idx} n°{table_idx} :\n" + "\n".join(collapsed)


def chunk_text(text: str, size: int, overlap: int) -> list[str]:
    """LE DÉCOUPAGE — la fonction centrale de l'étape 3.

    Elle coupe un texte en morceaux d'environ `size` mots (300) :
    - la coupure cherche d'abord une FIN DE PHRASE (. ! ? :) dans
      les 100 derniers mots du morceau ; si elle en trouve une,
      elle coupe là (le morceau fait alors un peu moins de 300) ;
    - le morceau suivant COMMENCE `overlap` mots avant la coupure
      (50) : ces mots existent dans les deux morceaux, pour qu'une
      phrase coupée entre deux pages survive entière quelque part.
    """
    words = text.split()
    if not words:
        return []
    chunks: list[str] = []
    start = 0
    while start < len(words):
        end = min(start + size, len(words))
        if end < len(words):
            near = max(start, end - 100)
            cut = -1
            for i in range(end - 1, near - 1, -1):
                if words[i].endswith((".", "!", "?", ":")):
                    cut = i + 1
                    break
            if cut > start:
                end = cut
        chunk = " ".join(words[start:end])
        if chunk:
            chunks.append(chunk)
        if end >= len(words):
            break
        start = max(end - overlap, start + 1)
    return chunks


def extract(pdf: Path, stem: str | None = None) -> dict:
    """Le travail complet pour UN rapport :
    1. ouvrir le PDF avec pdfplumber, page par page ;
    2. par page : sortir le texte, sortir les tableaux ;
    3. les lignes des tableaux partent dans les lignes du CSV ;
    4. le texte de la page + ses tableaux en texte sont découpés
       en morceaux, chacun avec son numéro de page ;
    5. écrire le CSV (data/raw/<rapport>/<rapport>.csv) et
       le JSON des morceaux (data/chunks/<rapport>.json).
    Rend un petit bilan : nombre de pages, de lignes, de morceaux."""
    if not pdf.exists():
        raise FileNotFoundError(f"PDF introuvable : {pdf}")

    stem = stem or sanitize_stem(pdf.name)
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    CHUNKS_DIR.mkdir(parents=True, exist_ok=True)
    out_dir = RAW_DIR / stem
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / f"{stem}.csv"
    chunks_path = CHUNKS_DIR / f"{stem}.json"

    print(f"Extraction de : {pdf.name} (rapport « {stem} »)")

    csv_rows = []
    chunks: list[dict] = []
    chunk_id = 0
    # Le lecteur OCR ne s'ouvre qu'à la première page scannée.
    lecteur_ocr: LecteurOcr | None = None
    pages_ocr = 0

    with pdfplumber.open(pdf) as p:
        for page_idx, page in enumerate(p.pages, start=1):
            text = page.extract_text() or ""
            from_ocr = False
            if len(text.strip()) < MIN_TEXT_CHARS:
                # Page scannée : presque aucun texte natif.
                # Secours OCR (étape 10) — s'il ne donne rien,
                # la page reste traitée comme avant.
                if lecteur_ocr is None:
                    lecteur_ocr = LecteurOcr(pdf)
                ocr_text = lecteur_ocr.text_of_page(page_idx)
                if ocr_text:
                    text = ocr_text
                    from_ocr = True
                    pages_ocr += 1
            tables = extract_tables(page, page_idx)

            for t_idx, rows in enumerate(tables, start=1):
                for row_idx, row in enumerate(rows):
                    cells = [c for c in row if c][:MAX_COLS]
                    cells += [""] * (MAX_COLS - len(cells))
                    csv_rows.append([page_idx, t_idx, row_idx] + cells)

            body = text
            for t_idx, rows in enumerate(tables, start=1):
                body += "\n\n" + markdown_table(rows, page_idx, t_idx)

            for piece in chunk_text(body, CHUNK_SIZE, CHUNK_OVERLAP):
                morceau = {
                    "id": chunk_id,
                    "page": page_idx,
                    "report": stem,
                    "text": piece,
                    "source": pdf.name,
                }
                if from_ocr:
                    # La marque de provenance : ce texte vient
                    # d'une image lue par OCR, pas du PDF lui-même.
                    morceau["ocr"] = True
                chunks.append(morceau)
                chunk_id += 1

    if lecteur_ocr is not None:
        lecteur_ocr.close()

    with csv_path.open("w", encoding="utf-8", newline="") as f:
        header = ["page", "tableau", "ligne"] + [f"col{i}" for i in range(1, MAX_COLS + 1)]
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(csv_rows)

    with chunks_path.open("w", encoding="utf-8") as f:
        json.dump(chunks, f, ensure_ascii=False, indent=1)

    print(f"  CSV    -> {csv_path} ({len(csv_rows)} lignes)")
    print(f"  Chunks -> {chunks_path} ({len(chunks)} morceaux)")
    if pages_ocr:
        print(f"  OCR    -> {pages_ocr} page(s) scannée(s) lue(s) par OCR")

    return {
        "stem": stem,
        "pdf": pdf.name,
        "pages": len(pdfplumber.open(pdf).pages),
        "csv_rows": len(csv_rows),
        "chunks": len(chunks),
        "pages_ocr": pages_ocr,
        "added": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


if __name__ == "__main__":
    # Lancement direct : extraire tous les PDF de data/pdfs/
    from config import PDFS_DIR

    pdfs = sorted((PDFS_DIR or Path("data/pdfs")).glob("*.pdf"))
    if not pdfs:
        raise SystemExit("Aucun PDF dans data/pdfs/. De posez-y un rapport puis relancez.")
    for pdf in pdfs:
        extract(pdf)
