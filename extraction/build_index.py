"""La construction de l'index — ranger les morceaux dans ChromaDB.

Ce fichier fait le pont entre l'étape 3 et la recherche :
il prend les morceaux de texte produits par extract.py et les
range dans la collection unique de ChromaDB (« rapports »),
chacun avec ses étiquettes : société, année, secteur, page.

Il est malin sur trois points :
- il ne ré-indexe pas un rapport déjà fait (le registre
  data/reports.json garde la liste de ce qui est indexé) ;
- si les morceaux d'un rapport n'existent pas encore, il lance
  l'extraction lui-même (ensure_chunks) ;
- un rapport qui échoue n'arrête pas les autres : son erreur est
  notée dans data/index_errors.json et le travail continue.

Les métadonnées des rapports (société, année, secteur) viennent
du MANIFESTE du scraper : seuls les rapports « downloaded » ou
« skipped » comptent — un rapport pas téléchargé n'existe pas.

Bibliothèque : chromadb — la base qui range les vecteurs.
Rappel : on ne donne que le texte ; ChromaDB fabrique les
vecteurs (384 nombres) avec son modèle intégré.
"""
import csv
import json
from pathlib import Path

import chromadb

from config import (CHROMA_DIR, CHUNKS_DIR, GLOBAL_COLLECTION, INDEX_ERRORS_JSON,
                    PDFS_DIR, RAW_DIR, REPORTS_JSON, SCRAPER_MANIFEST_CSV,
                    SCRAPER_META_JSON, SCRAPER_REPORTS_DIR)

from .extract import extract, sanitize_stem


# ─── Les petits fichiers de suivi (registre, métadonnées, erreurs) ──────
# Trois fichiers JSON dans data/ : ce qui est indexé (reports.json),
# les métadonnées venues du scraper (scraper_meta.json), et les
# échecs (index_errors.json). Chaque paire load/save lit ou écrit
# l'un d'eux ; fichier absent -> contenu vide, pas d'erreur.

_META_CACHE: dict = {"mtime": None, "data": {}}


def load_scraper_meta() -> dict[str, dict]:
    # Étape 86 : cache par mtime — ce fichier était relu et
    # re-parsé à CHAQUE source citée et chaque détection de
    # société (plusieurs fois par question), sur un serveur
    # 1 CPU. Le mtime invalide le cache si le scraper réécrit.
    try:
        mtime = SCRAPER_META_JSON.stat().st_mtime
    except OSError:
        return {}
    if _META_CACHE["mtime"] != mtime:
        _META_CACHE["data"] = json.loads(
            SCRAPER_META_JSON.read_text(encoding="utf-8"))
        _META_CACHE["mtime"] = mtime
    return _META_CACHE["data"]


def load_registry() -> list[dict]:
    if REPORTS_JSON.exists():
        return json.loads(REPORTS_JSON.read_text(encoding="utf-8"))
    return []


def save_registry(reg: list[dict]) -> None:
    REPORTS_JSON.parent.mkdir(parents=True, exist_ok=True)
    REPORTS_JSON.write_text(
        json.dumps(reg, ensure_ascii=False, indent=1), encoding="utf-8"
    )


def save_scraper_meta(meta: dict[str, dict]) -> None:
    SCRAPER_META_JSON.parent.mkdir(parents=True, exist_ok=True)
    SCRAPER_META_JSON.write_text(
        json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8"
    )


def load_errors() -> list[dict]:
    if INDEX_ERRORS_JSON.exists():
        return json.loads(INDEX_ERRORS_JSON.read_text(encoding="utf-8"))
    return []


def save_errors(errors: list[dict]) -> None:
    INDEX_ERRORS_JSON.parent.mkdir(parents=True, exist_ok=True)
    INDEX_ERRORS_JSON.write_text(
        json.dumps(errors, ensure_ascii=False, indent=1), encoding="utf-8"
    )


def find_pdfs() -> list[Path]:
    """Les PDF déposés directement dans data/pdfs/ (hors scraper)."""
    if not PDFS_DIR.is_dir():
        return []
    return sorted(PDFS_DIR.glob("*.pdf"))


def company_dir_from_row(row: dict) -> str:
    """Retrouve le nom du dossier de la société à partir d'une ligne
    du manifeste. Le chemin rangé par le scraper a toujours la forme
    .../SECTEUR/SOCIETE/ANNEE/annual_report.pdf : le nom de la
    société est le 3e élément en partant de la fin.

    Ce détail compte : les rapports trouvés sur le disque sont
    nommés par leur dossier, donc les métadonnées du manifeste
    doivent utiliser EXACTEMENT le même nom, sinon les deux listes
    se décalent et des rapports disparaissent en silence."""
    local_path = (row.get("local_path") or "").strip().replace("/", "\\")
    parts = [p for p in local_path.split("\\") if p]
    if len(parts) >= 4 and parts[-1].lower().endswith(".pdf"):
        return parts[-3]
    return ""


def scraper_meta() -> dict[str, dict]:
    """Construit, depuis le manifeste du scraper, le dictionnaire
    nom-de-rapport -> métadonnées (société, année, secteur, adresses).
    Seules les lignes « downloaded » ou « skipped » sont gardées.
    Le nom du rapport est toujours : société normalisée + année,
    par exemple « attijariwafa_bank_2023 »."""
    if not SCRAPER_MANIFEST_CSV.exists():
        return {}
    meta: dict[str, dict] = {}
    with SCRAPER_MANIFEST_CSV.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            status = (row.get("download_status") or "").strip()
            if status not in ("downloaded", "skipped"):
                continue
            company_raw = (row.get("company_name") or "").strip()
            company_dir = company_dir_from_row(row)
            company_norm = sanitize_stem(company_dir) if company_dir else ""
            if not company_norm:
                company_norm = sanitize_stem(
                    (row.get("company_name_normalized") or "").strip() or company_raw
                )
            year = (row.get("year") or "").strip()
            if not company_norm or not year:
                continue
            stem = f"{company_norm}_{year}"
            meta[stem] = {
                "company": company_raw,
                "company_normalized": company_norm,
                "year": year,
                "sector": (row.get("sector") or "").strip(),
                "report_id": (row.get("report_id") or "").strip(),
                "source_url": (row.get("source_url") or "").strip(),
                "document_url": (row.get("document_url") or "").strip(),
            }
    return meta


def iter_reports() -> list[dict]:
    """Liste les rapports en parcourant le DISQUE (le dossier des
    rapports du scraper), pas seulement le manifeste : ça marche
    même si le manifeste n'est pas à jour. Un rapport valide a
    exactement la forme SECTEUR/SOCIETE/ANNEE/annual_report.pdf ;
    tout autre fichier est ignoré. Chaque rapport reçoit ses
    métadonnées du manifeste quand elles existent."""
    meta_all = scraper_meta()
    reports: list[dict] = []
    if SCRAPER_REPORTS_DIR.is_dir():
        for pdf in sorted(SCRAPER_REPORTS_DIR.rglob("*.pdf")):
            rel = pdf.relative_to(SCRAPER_REPORTS_DIR)
            parts = rel.parts
            if len(parts) != 4:  # {sector}/{company}/{year}/annual_report.pdf
                continue
            sector, company_dir, year, _ = parts
            stem_base = sanitize_stem(company_dir)
            stem = f"{stem_base}_{year}"
            meta = meta_all.get(stem, {})
            if not meta:
                meta = {
                    "company": company_dir,
                    "company_normalized": stem_base,
                    "year": year,
                    "sector": sector,
                    "report_id": "",
                    "source_url": "",
                }
            reports.append(
                {"pdf": pdf, "stem": stem, "meta": meta, "relative": rel}
            )
    return reports


def ensure_chunks(pdf: Path, force: bool, stem: str | None = None) -> dict:
    """Garantit que les morceaux d'un rapport existent.
    Déjà extrait (le JSON des morceaux ET le CSV existent) et pas
    de force -> on relit juste le bilan, sans refaire le travail.
    Sinon, on lance l'extraction (extract.py) maintenant."""
    stem = stem or sanitize_stem(pdf.name)
    chunks_path = CHUNKS_DIR / f"{stem}.json"
    csv_path = RAW_DIR / stem / f"{stem}.csv"
    if not force and chunks_path.exists() and csv_path.exists():
        chunks = json.loads(chunks_path.read_text(encoding="utf-8"))
        return {
            "stem": stem,
            "pdf": pdf.name,
            "pages": len(chunks) and max(c["page"] for c in chunks),
            "csv_rows": sum(1 for _ in csv_path.open(encoding="utf-8")) - 1,
            "chunks": len(chunks),
            "added": None,
        }
    return extract(pdf, stem=stem)


def build_index(force: bool = False) -> int:
    """LE TRAVAIL COMPLET — indexer tous les rapports nouveaux.

    1. Ouvrir (ou créer) la collection « rapports » de ChromaDB.
       Avec force : l'ancienne collection est supprimée, tout
       est reconstruit.
    2. Rassembler les sources : les rapports du dossier scraper,
       plus les PDF déposés à la main dans data/pdfs/.
    3. Pour chaque rapport PAS déjà au registre : garantir ses
       morceaux, puis les ranger dans ChromaDB par paquets de 64
       (upsert : ajouter ou mettre à jour), avec leurs étiquettes.
    4. Noter le rapport au registre ; les échecs vont dans le
       fichier d'erreurs, sans arrêter les autres.
    Rend le nombre de rapports nouvellement indexés."""
    PDFS_DIR.mkdir(parents=True, exist_ok=True)
    client = chromadb.PersistentClient(path=str(CHROMA_DIR))
    if force:
        try:
            client.delete_collection(GLOBAL_COLLECTION)
            print("Ancien index global supprime.")
        except Exception:
            pass
    collection = client.get_or_create_collection(GLOBAL_COLLECTION)

    save_scraper_meta(scraper_meta())

    reg = load_registry()
    known = {r["stem"] for r in reg}
    added = 0

    sources: list[tuple[str, Path, dict]] = []
    for r in iter_reports():
        sources.append((r["stem"], r["pdf"], r["meta"]))
    for pdf in find_pdfs():
        stem = sanitize_stem(pdf.name)
        if any(s == stem for s, _, _ in sources):
            continue
        sources.append((stem, pdf, scraper_meta().get(stem, {})))

    errors: list[dict] = []

    for stem, pdf, meta in sources:
        if stem in known and not force:
            continue
        try:
            info = ensure_chunks(pdf, force, stem=stem)
            chunks = json.loads((CHUNKS_DIR / f"{stem}.json").read_text(encoding="utf-8"))
        except Exception as exc:
            errors.append({"stem": stem, "pdf": str(pdf), "error": f"{type(exc).__name__}: {exc}"})
            print(f"ECHEC  : {stem} ({type(exc).__name__}: {exc})")
            continue

        # Chaque morceau reçoit un identifiant unique :
        # nom du rapport + « :: » + son numéro dans le rapport
        ids = [f"{stem}::{c['id']}" for c in chunks]
        docs = [c["text"] for c in chunks]
        metas = [
            {
                "report":             stem,
                "page":               c["page"],
                "source":             pdf.name,
                "company":            meta.get("company", stem),
                "company_normalized": meta.get("company_normalized", stem),
                "year":               meta.get("year", ""),
                "sector":             meta.get("sector", ""),
            }
            for c in chunks
        ]
        for i in range(0, len(ids), 64):
            collection.upsert(
                ids=ids[i : i + 64], documents=docs[i : i + 64], metadatas=metas[i : i + 64]
            )

        reg = [r for r in reg if r["stem"] != stem]
        reg.append({**info, "indexed": True})
        known.add(stem)
        added += 1
        print(f"Indexe : {stem} ({len(chunks)} chunks)")
        if added % 5 == 0:
            save_registry(reg)

    save_registry(reg)
    save_errors(errors)
    save_scraper_meta(scraper_meta())
    if added == 0:
        print(f"Rien a reindexer ({collection.count()} chunks au total).")
    else:
        print(f"Index global : {collection.count()} chunks -> {CHROMA_DIR}")
    if errors:
        print(f"{len(errors)} rapport(s) en echec -> {INDEX_ERRORS_JSON}")
        for e in errors:
            print(f"  - {e['stem']}: {e['error']}")
    return added


if __name__ == "__main__":
    # Lancement : python -m extraction.build_index [--force]
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    build_index(force=args.force)
