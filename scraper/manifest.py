"""Les registres du scraper — les deux fichiers CSV qui suivent tout.

Le scraper tient deux registres, écrits et relus par ce fichier :
- companies.csv : la liste des sociétés (une ligne par société).
- reports_manifest.csv : LE MANIFESTE — une ligne par rapport,
  avec son état (téléchargé, sauté, échoué…).

C'est grâce au manifeste que le programme sait ce qui est déjà
fait : relancer le scraper ne refait pas le travail terminé.
À la fin du fichier : les deux petites fonctions de dossiers
de l'ancien storage/filesystem.py.

Bibliothèque : pandas — pour lire et écrire les tableaux CSV.
"""
from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd

from .config import PATHS
from .parsers import DownloadStatus, ReportRecord
from .utils import sanitize_filename

logger = logging.getLogger(__name__)

_MANIFEST_PATH = PATHS.manifests_dir / "reports_manifest.csv"
_COMPANIES_PATH = PATHS.companies_dir / "companies.csv"

# Les colonnes du manifeste, dans l'ordre — exactement les champs
# de la fiche ReportRecord (voir parsers.to_csv_row).
_MANIFEST_COLS = [
    "report_id", "company_id", "company_name", "company_name_normalized",
    "sector", "year", "document_type", "title", "source_url", "document_url",
    "local_path", "file_name", "file_size", "sha256", "download_status",
    "pdf_pages", "scraped_at", "downloaded_at", "error",
]

# Les colonnes de companies.csv — les champs de EmitterRecord.
_COMPANIES_COLS = [
    "company_id", "company_name", "company_name_normalized",
    "sector", "sector_normalized", "ammc_url", "website", "scraped_at",
]


class ManifestManager:
    """Le gardien des deux registres : il les lit, il les écrit,
    il répond aux questions (« ce rapport est-il déjà fait ? »)."""

    def __init__(self) -> None:
        PATHS.manifests_dir.mkdir(parents=True, exist_ok=True)
        PATHS.companies_dir.mkdir(parents=True, exist_ok=True)
        self._manifest_path = _MANIFEST_PATH
        self._companies_path = _COMPANIES_PATH

    # ─── Les sociétés ───────────────────────────────────────────────────

    def save_companies(self, records: list) -> None:
        """Écrit la liste des sociétés dans companies.csv
        (le fichier est réécrit en entier à chaque fois)."""
        rows = [r.to_csv_row() for r in records]
        df = pd.DataFrame(rows, columns=_COMPANIES_COLS)
        df.to_csv(self._companies_path, index=False, encoding="utf-8-sig")
        logger.info("Saved %d companies to %s", len(rows), self._companies_path)

    def load_companies(self) -> pd.DataFrame:
        """Relit companies.csv. Fichier absent -> tableau vide
        avec les bonnes colonnes, pas d'erreur."""
        if not self._companies_path.exists():
            return pd.DataFrame(columns=_COMPANIES_COLS)
        return pd.read_csv(self._companies_path, dtype=str, encoding="utf-8-sig")

    # ─── Le manifeste des rapports ──────────────────────────────────────

    def load_manifest(self) -> pd.DataFrame:
        """Relit le manifeste. Fichier absent -> tableau vide."""
        if not self._manifest_path.exists():
            return pd.DataFrame(columns=_MANIFEST_COLS)
        return pd.read_csv(self._manifest_path, dtype=str, encoding="utf-8-sig")

    def is_already_downloaded(self, report_id: str) -> bool:
        """Ce rapport est-il DÉJÀ fait ? Deux preuves demandées :
        1. le manifeste dit « downloaded » ou « skipped » ;
        2. le fichier existe encore sur le disque ET il passe
           la validation PDF.
        Si le fichier a disparu ou s'est abîmé entre-temps, la
        réponse est NON (et le fichier abîmé est effacé) : il
        faudra re-télécharger. Le manifeste seul ne suffit pas."""
        from .downloader import PDFDownloader

        df = self.load_manifest()
        if df.empty:
            return False

        # Accept both "downloaded" and "skipped" as evidence of prior success
        done_statuses = {DownloadStatus.DOWNLOADED.value, DownloadStatus.SKIPPED.value}
        mask = (df["report_id"] == report_id) & df["download_status"].isin(done_statuses)
        if not mask.any():
            return False

        # Also verify the physical file still exists and is valid
        row = df[mask].iloc[0]
        local_path = row.get("local_path", "")
        if local_path and Path(local_path).exists():
            err = PDFDownloader._validate_pdf(Path(local_path))
            if err is None:
                return True  # File is valid
            # File exists but is corrupt - re-download
            Path(local_path).unlink(missing_ok=True)
            return False

        # Path not recorded or file missing - need to re-download
        return False

    def upsert_report(self, report: ReportRecord) -> None:
        """Ajoute un rapport au manifeste — ou met à jour sa ligne
        s'il y est déjà (« upsert » = update + insert). C'est comme
        ça que l'état d'un rapport suit son téléchargement."""
        df = self.load_manifest()
        # Ensure all values are strings for consistent dtype handling
        row = {k: str(v) if v is not None else "" for k, v in report.to_csv_row().items()}

        if not df.empty and report.report_id in df["report_id"].values:
            idx = df.index[df["report_id"] == report.report_id][0]
            for col, val in row.items():
                if col in df.columns:
                    df.at[idx, col] = val
        else:
            new_row = pd.DataFrame([row])
            df = pd.concat([df, new_row], ignore_index=True)

        df.to_csv(self._manifest_path, index=False, encoding="utf-8-sig")

    def upsert_reports(self, reports: list[ReportRecord]) -> None:
        """Le même travail pour toute une liste d'un coup :
        les anciennes lignes de ces rapports sont retirées,
        les nouvelles sont ajoutées, le fichier est réécrit."""
        df = self.load_manifest()
        rows = [r.to_csv_row() for r in reports]
        new_df = pd.DataFrame(rows, columns=_MANIFEST_COLS)

        if df.empty:
            df = new_df
        else:
            # Drop existing rows that will be updated
            ids_to_update = {r.report_id for r in reports}
            df = df[~df["report_id"].isin(ids_to_update)]
            df = pd.concat([df, new_df], ignore_index=True)

        df.to_csv(self._manifest_path, index=False, encoding="utf-8-sig")
        logger.info("Manifest updated: %d total records", len(df))

    def summary(self) -> dict:
        """Le bilan du manifeste, en chiffres : combien de rapports
        au total, et combien dans chaque état (téléchargés, sautés,
        échoués, invalides, en attente). C'est le résumé que le
        programme affiche à la fin d'un run."""
        df = self.load_manifest()
        if df.empty:
            return {"total": 0}
        counts = df["download_status"].value_counts().to_dict()
        return {
            "total": len(df),
            "downloaded": counts.get(DownloadStatus.DOWNLOADED.value, 0),
            "skipped": counts.get(DownloadStatus.SKIPPED.value, 0),
            "failed": counts.get(DownloadStatus.FAILED.value, 0),
            "invalid_pdf": counts.get(DownloadStatus.INVALID_PDF.value, 0),
            "pending": counts.get(DownloadStatus.PENDING.value, 0),
        }


# ════════════════════════════════════════════════════════════════════════════
# LES DOSSIERS SUR LE DISQUE (ancien storage/filesystem.py)
# ════════════════════════════════════════════════════════════════════════════
def ensure_project_dirs() -> None:
    """Crée tous les dossiers du projet s'ils manquent
    (délègue à PATHS.ensure_dirs, voir config.py)."""
    PATHS.ensure_dirs()


def company_reports_dir(sector: str, company_name: str) -> Path:
    """Rend le dossier des rapports d'une société —
    data/reports/SECTEUR/SOCIETE — en le créant s'il n'existe pas.
    Les noms passent par sanitize_filename pour rester propres."""
    sector_dir = sanitize_filename(sector) if sector else "UNKNOWN_SECTOR"
    company_dir = sanitize_filename(company_name)
    path = PATHS.reports_dir / sector_dir / company_dir
    path.mkdir(parents=True, exist_ok=True)
    return path
