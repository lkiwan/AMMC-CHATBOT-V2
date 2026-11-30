"""Le téléchargeur de PDF — télécharger, vérifier, ranger.

C'est le seul fichier du scraper qui écrit des fichiers sur le disque.
Pour chaque rapport, il fait toujours la même chose, dans l'ordre :
vérifier si le fichier existe déjà, télécharger, valider que c'est
un vrai PDF, puis remplir la fiche du rapport.

Bibliothèques : requests (télécharger), PyMuPDF/fitz (ouvrir le PDF
pour compter ses pages et prouver qu'il est lisible).
"""
from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Optional

import fitz  # PyMuPDF
import requests

from .config import PATHS, SCRAPER
from .parsers import DownloadStatus, ReportRecord
from .scrapers import BaseSession
from .utils import sanitize_filename, sha256_file

logger = logging.getLogger(__name__)

# Tout vrai PDF commence par ces 4 caractères : « %PDF »
_PDF_MAGIC = b"%PDF"
# Un rapport fait des mégaoctets ; un fichier de moins de 1 Ko
# est forcément une erreur (une page HTML, un fichier vide…)
_MIN_FILE_SIZE = 1024  # 1 KB minimum


class PDFDownloader:
    """Télécharge et valide les rapports annuels, un par un ou en lot.

    Recommencer le programme ne re-télécharge pas ce qui est déjà
    là et valide : le travail déjà fait est reconnu et sauté.
    """

    def __init__(self, session: BaseSession | None = None) -> None:
        # La session = la connexion réutilisable vers le site
        # (définie dans scrapers.py) ; si on n'en donne pas, on la crée.
        self.session = session or BaseSession()

    # ─── Le travail public : download ───────────────────────────────────

    def download(self, report: ReportRecord, dry_run: bool = False) -> ReportRecord:
        """Télécharge le PDF d'un rapport et met sa fiche à jour.

        Les étapes, dans l'ordre :
        1. Pas d'adresse de document -> échec immédiat.
        2. Le fichier existe déjà et il est valide -> on saute
           (état SKIPPED), pas de téléchargement inutile.
        3. Mode dry_run (« simulation ») -> on annonce ce qu'on
           ferait, mais on ne télécharge rien.
        4. Téléchargement. S'il casse, on efface le fichier partiel
           et la fiche passe en FAILED avec le message d'erreur.
        5. Validation du PDF. S'il n'est pas valide, on l'efface
           et la fiche passe en INVALID_PDF.
        6. Succès : la fiche est remplie (voir _populate_metadata).
        """
        if not report.document_url:
            report.download_status = DownloadStatus.FAILED
            report.error = "No document URL available"
            return report

        dest_path = self._build_path(report)

        # Check if already downloaded and valid
        if dest_path.exists():
            existing_check = self._check_existing(dest_path, report)
            if existing_check:
                return report

        if dry_run:
            logger.info("[DRY-RUN] Would download: %s → %s", report.document_url, dest_path)
            report.download_status = DownloadStatus.PENDING
            report.local_path = str(dest_path)
            report.file_name = dest_path.name
            return report

        # Download
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        logger.info("Downloading %s %s → %s", report.company_name, report.year, dest_path.name)

        try:
            self._download_to_file(report.document_url, dest_path)
        except Exception as e:
            logger.error("Download failed for %s %s: %s", report.company_name, report.year, e)
            report.download_status = DownloadStatus.FAILED
            report.error = str(e)
            # Remove partial file
            if dest_path.exists():
                dest_path.unlink()
            return report

        # Validate
        validation_error = self._validate_pdf(dest_path)
        if validation_error:
            logger.error(
                "PDF validation failed for %s %s: %s",
                report.company_name, report.year, validation_error,
            )
            dest_path.unlink(missing_ok=True)
            report.download_status = DownloadStatus.INVALID_PDF
            report.error = validation_error
            return report

        # Success
        self._populate_metadata(report, dest_path)
        logger.info(
            "Downloaded %s %s (%d pages, %.1f MB)",
            report.company_name, report.year,
            report.pdf_pages, report.file_size / 1_048_576,
        )
        return report

    def download_batch(
        self,
        reports: list[ReportRecord],
        dry_run: bool = False,
    ) -> list[ReportRecord]:
        """Télécharge toute une liste de rapports, l'un après
        l'autre, et rend les fiches mises à jour."""
        for report in reports:
            self.download(report, dry_run=dry_run)
        return reports

    # ─── Les travaux internes (le « _ » = réservé à ce fichier) ─────────

    def _build_path(self, report: ReportRecord) -> Path:
        """Construit l'adresse locale du fichier, toujours la même
        forme : data/reports/SECTEUR/SOCIETE/ANNEE/annual_report.pdf
        Les noms passent par sanitize_filename pour être propres."""
        sector_dir = sanitize_filename(report.sector) if report.sector else "UNKNOWN_SECTOR"
        company_dir = sanitize_filename(report.company_name)
        year_dir = str(report.year)
        return PATHS.reports_dir / sector_dir / company_dir / year_dir / "annual_report.pdf"

    def _check_existing(self, path: Path, report: ReportRecord) -> bool:
        """Si le fichier existe déjà : le valider.
        Valide -> on le garde, état SKIPPED, retour True.
        Invalide -> on l'efface pour re-télécharger, retour False."""
        err = self._validate_pdf(path)
        if err:
            logger.warning("Existing file invalid (%s), re-downloading: %s", err, path)
            path.unlink(missing_ok=True)
            return False

        self._populate_metadata(report, path)
        report.download_status = DownloadStatus.SKIPPED
        logger.info("Already exists and valid: %s %s – SKIP", report.company_name, report.year)
        return True

    def _download_to_file(self, url: str, dest: Path) -> None:
        """Télécharge en flux : le fichier est écrit morceau par
        morceau (65 536 octets), jamais chargé entier en mémoire.
        Deux gardes : si le site répond une page HTML au lieu d'un
        PDF, on refuse ; si le fichier final fait moins de 1 Ko,
        on refuse aussi."""
        resp = self.session.session.get(
            url,
            timeout=SCRAPER.timeout,
            stream=True,
            headers={"Accept": "application/pdf,*/*"},
        )
        resp.raise_for_status()

        content_type = resp.headers.get("Content-Type", "")
        if "html" in content_type and "pdf" not in content_type:
            raise ValueError(f"Expected PDF but got Content-Type: {content_type}")

        with open(dest, "wb") as f:
            for chunk in resp.iter_content(chunk_size=65536):
                if chunk:
                    f.write(chunk)

        if dest.stat().st_size < _MIN_FILE_SIZE:
            raise ValueError(f"Downloaded file too small: {dest.stat().st_size} bytes")

    @staticmethod
    def _validate_pdf(path: Path) -> Optional[str]:
        """Vérifie qu'un fichier est un vrai PDF sain.
        Rend None si tout va bien, sinon le message d'erreur.
        Les contrôles, dans l'ordre : le fichier existe ; il fait
        au moins 1 Ko ; il commence par « %PDF » ; PyMuPDF arrive
        à l'ouvrir ; il a au moins une page."""
        if not path.exists():
            return "File does not exist"

        if path.stat().st_size < _MIN_FILE_SIZE:
            return f"File too small: {path.stat().st_size} bytes"

        # Check PDF magic header
        try:
            with open(path, "rb") as f:
                header = f.read(4)
            if header != _PDF_MAGIC:
                return f"Invalid PDF magic bytes: {header!r}"
        except OSError as e:
            return f"Cannot read file: {e}"

        # Try to open with PyMuPDF
        try:
            doc = fitz.open(str(path))
            pages = len(doc)
            doc.close()
            if pages == 0:
                return "PDF has 0 pages"
        except Exception as e:
            return f"PyMuPDF error: {e}"

        return None

    def _populate_metadata(self, report: ReportRecord, path: Path) -> None:
        """Remplit la fiche du rapport à partir du fichier validé :
        adresse locale, nom, taille, empreinte SHA-256, date,
        état DOWNLOADED, et nombre de pages (via PyMuPDF)."""
        report.local_path = str(path)
        report.file_name = path.name
        report.file_size = path.stat().st_size
        report.sha256 = sha256_file(path)
        report.downloaded_at = datetime.utcnow()
        report.download_status = DownloadStatus.DOWNLOADED

        try:
            doc = fitz.open(str(path))
            report.pdf_pages = len(doc)
            doc.close()
        except Exception:
            pass
