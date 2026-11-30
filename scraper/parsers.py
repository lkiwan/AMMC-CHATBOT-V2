"""Les fiches du scraper — comment décrire une société et un rapport.

Ce fichier ne télécharge rien. Il définit la FORME des informations
que le scraper manipule, avec des contrôles automatiques, plus les
petites fonctions qui reconnaissent un rapport annuel et une année.

Bibliothèque : pydantic — elle fabrique des « fiches » (BaseModel)
dont les champs sont vérifiés : un champ texte reçoit du texte,
un champ nombre reçoit un nombre, sinon pydantic refuse.
"""
from __future__ import annotations

import re
from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field, field_validator


# ════════════════════════════════════════════════════════════════════════════
# 1. LA FICHE D'UNE SOCIÉTÉ (un émetteur de la liste AMMC)
# ════════════════════════════════════════════════════════════════════════════
class EmitterRecord(BaseModel):
    """Une société de la liste des émetteurs de l'AMMC.

    Chaque société devient une fiche avec : son identifiant, son nom
    (tel quel ET normalisé — voir utils.normalize_company_name), son
    secteur (pareil, les deux formes), l'adresse de sa page AMMC,
    son site web si on le connaît, et la date du scraping.
    """

    company_id: str
    company_name: str
    company_name_original: str
    company_name_normalized: str
    sector: str
    sector_normalized: str
    ammc_url: str
    website: Optional[str] = None
    scraped_at: datetime = Field(default_factory=datetime.utcnow)

    @field_validator("company_name", "company_name_original", mode="before")
    @classmethod
    def strip_name(cls, v: str) -> str:
        """Contrôle automatique à la création de la fiche :
        enlève les espaces au début et à la fin des noms."""
        return v.strip() if v else v

    def to_csv_row(self) -> dict:
        """Transforme la fiche en une ligne du fichier companies.csv."""
        return {
            "company_id": self.company_id,
            "company_name": self.company_name_original,
            "company_name_normalized": self.company_name_normalized,
            "sector": self.sector,
            "sector_normalized": self.sector_normalized,
            "ammc_url": self.ammc_url,
            "website": self.website or "",
            "scraped_at": self.scraped_at.isoformat(),
        }


def extract_node_id(url: str) -> Optional[str]:
    """Trouve le numéro d'une société dans l'adresse de la liste
    des émetteurs. Exemple : « .../liste-des-emetteurs/123 » -> « 123 ».
    Si l'adresse n'a pas ce numéro, rend None (rien)."""
    m = re.search(r"/liste-des-emetteurs/(\d+)", url)
    return m.group(1) if m else None


def extract_company_slug(url: str) -> Optional[str]:
    """Trouve le nom court d'une société dans l'adresse de sa page.
    Exemple : « /fr/espace-emetteurs/attijariwafa-bank »
    -> « attijariwafa-bank ».
    Les adresses qui ne sont pas des sociétés (liste-des-emetteurs,
    etats-financiers…) sont exclues."""
    # Matches /fr/espace-emetteurs/{slug} but not subpaths like etats-financiers
    m = re.match(r".*/espace-emetteurs/([^/]+)$", url)
    if m:
        slug = m.group(1)
        # Exclude known non-company paths
        excluded = {"liste-des-emetteurs", "etats-financiers", "communiques-presse-emetteurs",
                    "documents-information"}
        if slug not in excluded and not slug.isdigit():
            return slug
    return None


# ════════════════════════════════════════════════════════════════════════════
# 2. LA FICHE D'UN RAPPORT
# ════════════════════════════════════════════════════════════════════════════
class DownloadStatus(str, Enum):
    """Où en est le téléchargement d'un rapport — 5 états possibles,
    pas un de plus : en attente, téléchargé, sauté, échoué, PDF invalide."""

    PENDING = "pending"
    DOWNLOADED = "downloaded"
    SKIPPED = "skipped"
    FAILED = "failed"
    INVALID_PDF = "invalid_pdf"


class DocumentType(str, Enum):
    """Le type du document : annuel, semestriel, ou autre."""

    ANNUAL_REPORT = "Rapports annuels"
    SEMESTER_REPORT = "Rapports 1er semestre"
    OTHER = "Autre"


class ReportRecord(BaseModel):
    """Un rapport financier, décrit complètement.

    En plus de la société et de l'année, la fiche suit le rapport
    dans sa vie : l'adresse de sa page, l'adresse directe du PDF,
    où il est rangé sur le disque, sa taille, son empreinte SHA-256
    (voir utils.sha256_file), son état de téléchargement, son nombre
    de pages, et le message d'erreur si quelque chose a cassé.
    """

    report_id: str = ""
    company_id: str
    company_name: str
    company_name_normalized: str
    sector: str
    year: int
    document_type: DocumentType = DocumentType.ANNUAL_REPORT
    title: str = ""
    source_url: str  # The document page URL (/fr/espace-emetteurs/etats-financiers/...)
    document_url: str = ""  # Direct PDF URL
    local_path: str = ""
    file_name: str = ""
    file_size: int = 0
    sha256: str = ""
    download_status: DownloadStatus = DownloadStatus.PENDING
    pdf_pages: int = 0
    scraped_at: datetime = Field(default_factory=datetime.utcnow)
    downloaded_at: Optional[datetime] = None
    error: str = ""

    def to_csv_row(self) -> dict:
        """Transforme la fiche en une ligne du manifeste
        (reports_manifest.csv) — c'est LA ligne dont on a parlé :
        entreprise, année, secteur, adresses, état."""
        return {
            "report_id": self.report_id,
            "company_id": self.company_id,
            "company_name": self.company_name,
            "company_name_normalized": self.company_name_normalized,
            "sector": self.sector,
            "year": self.year,
            "document_type": self.document_type.value,
            "title": self.title,
            "source_url": self.source_url,
            "document_url": self.document_url,
            "local_path": self.local_path,
            "file_name": self.file_name,
            "file_size": self.file_size,
            "sha256": self.sha256,
            "download_status": self.download_status.value,
            "pdf_pages": self.pdf_pages,
            "scraped_at": self.scraped_at.isoformat(),
            "downloaded_at": self.downloaded_at.isoformat() if self.downloaded_at else "",
            "error": self.error,
        }


# ════════════════════════════════════════════════════════════════════════════
# 3. RECONNAÎTRE UN RAPPORT ANNUEL ET UNE ANNÉE
# ════════════════════════════════════════════════════════════════════════════
# Les mots qui disent « c'est un rapport annuel »
_ANNUAL_KEYWORDS = [
    r"rapport\s+annuel",
    r"rapports\s+annuels",
    r"rapport\s+financier\s+annuel",
    r"annual\s+report",
    r"-rfa-",
    r"\brfa\b",
]

# Les mots qui disent « ce n'est PAS un annuel » — vérifiés EN PREMIER
_EXCLUDE_KEYWORDS = [
    r"semestriel",
    r"semestre",
    r"1er\s+semestre",
    r"premier\s+semestre",
    r"-rfs-",
    r"\brfs\b",
    r"communiqu",
    r"rapport\s+esg",
    r"rapport\s+de\s+gestion",
    r"états\s+financiers\s+semestriels",
]


def is_annual_report(text: str) -> bool:
    """Dit si un texte (titre ou adresse) désigne un rapport annuel.

    L'ordre compte : d'abord les exclusions — si un mot de la liste
    « pas annuel » apparaît, réponse NON tout de suite. Ensuite les
    mots annuels — si l'un d'eux apparaît, réponse OUI. Sinon NON.
    """
    lower = text.lower()
    for pattern in _EXCLUDE_KEYWORDS:
        if re.search(pattern, lower):
            return False
    for pattern in _ANNUAL_KEYWORDS:
        if re.search(pattern, lower):
            return True
    return False


def extract_year_from_url(url: str) -> Optional[int]:
    """Trouve une année (201x ou 202x) dans une adresse.
    Exemple : « .../rapport-2023-rfa... » -> 2023. Sinon None."""
    m = re.search(r"\b(20[12]\d)\b", url)
    return int(m.group(1)) if m else None


def extract_year_from_text(text: str) -> Optional[int]:
    """Même recherche d'année, mais dans un texte libre."""
    m = re.search(r"\b(20[12]\d)\b", text)
    return int(m.group(1)) if m else None


def make_report_id(company_id: str, year: int) -> str:
    """Fabrique l'identifiant d'un rapport : société + année.
    Exemple : make_report_id("attijariwafa", 2023)
    -> « attijariwafa_2023 »."""
    return f"{company_id}_{year}"
