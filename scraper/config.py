"""Réglages du scraper AMMC — rien que pour le module de collecte.

Dans l'ancien projet, ces valeurs vivaient dans un fichier YAML séparé.
Ici, tout est dans ce seul fichier Python : plus simple à lire, et les
noms utilisés par le reste du module (SCRAPER, PATHS, ENDPOINTS, REPORTS)
n'ont pas changé.

Certains réglages peuvent être remplacés par le .env de la machine
(SCRAPER_DELAY, SCRAPER_TIMEOUT, SCRAPER_MAX_RETRIES) — sinon, ce sont
les valeurs écrites ici qui servent.
"""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


def _fix_ca_bundle_env() -> None:
    """Nettoie les variables de certificats qui pointent vers des
    fichiers absents (un vieux réglage PostgreSQL, par exemple).
    Sans ça, `requests` refuserait de se connecter en HTTPS ;
    avec ça, il utilise ses certificats normaux."""
    for var in ("CURL_CA_BUNDLE", "REQUESTS_CA_BUNDLE", "SSL_CERT_FILE"):
        value = os.environ.get(var)
        if value and not Path(value).exists():
            del os.environ[var]


_fix_ca_bundle_env()

# La racine du projet = le dossier parent de scraper/
_ROOT = Path(__file__).resolve().parent.parent


class ScraperConfig:
    """Comment le scraper se comporte sur le site de l'AMMC."""

    base_url: str = "https://www.ammc.ma"
    # Pause de politesse entre deux requêtes (voir utils.throttle)
    delay: float = float(os.getenv("SCRAPER_DELAY", "1.5"))
    # Temps max d'attente d'une réponse du site, en secondes
    timeout: int = int(os.getenv("SCRAPER_TIMEOUT", "30"))
    # Nombre d'essais quand un téléchargement casse (voir utils.http_retry)
    max_retries: int = int(os.getenv("SCRAPER_MAX_RETRIES", "3"))
    # Le nom que le scraper donne au site quand il se présente
    user_agent: str = "FinancialIntelligencePlatform/1.0 (research; contact@example.com)"
    # On ne remonte pas plus loin que 5 ans de rapports
    max_years: int = 5


class PathConfig:
    """Où le scraper range ce qu'il télécharge — tout sous data/."""

    root: Path = _ROOT
    data_dir: Path = _ROOT / "data"
    companies_dir: Path = _ROOT / "data" / "companies"
    reports_dir: Path = _ROOT / "data" / "reports"
    manifests_dir: Path = _ROOT / "data" / "manifests"
    logs_dir: Path = _ROOT / "data" / "logs"

    @classmethod
    def ensure_dirs(cls) -> None:
        """Crée les dossiers s'ils n'existent pas encore."""
        for d in (cls.data_dir, cls.companies_dir, cls.reports_dir, cls.manifests_dir, cls.logs_dir):
            d.mkdir(parents=True, exist_ok=True)


class EndpointConfig:
    """Les adresses des pages du site de l'AMMC (à ajouter à base_url)."""

    emitters_list: str = "/fr/espace-emetteurs/liste-des-emetteurs"
    financial_statements: str = "/fr/liste-etats-financiers-emetteurs"
    emitter_base: str = "/fr/espace-emetteurs"
    document_base: str = "/fr/espace-emetteurs/etats-financiers"
    pdf_base: str = "/sites/default/files"


class ReportConfig:
    """Comment reconnaître un rapport ANNUEL parmi tous les documents.

    Le scraper ne veut que les rapports annuels : il garde les
    documents dont le nom contient un mot de la liste `annual_keywords`,
    et il rejette ceux de la liste `exclude_keywords` (semestriels,
    communiqués, ESG…).
    """

    annual_report_type: str = "Rapports annuels"
    # Marqueurs présents dans l'adresse des documents :
    # « -rfa- » = rapport financier annuel, « -rfs- » = semestriel
    annual_slug_marker: str = "-rfa-"
    semester_slug_marker: str = "-rfs-"
    annual_keywords: list[str] = [
        "rapport annuel",
        "rapports annuels",
        "rapport financier annuel",
        "annual report",
        "rfa",
    ]
    exclude_keywords: list[str] = [
        "rapport semestriel",
        "rapport 1er semestre",
        "rapport du premier semestre",
        "communiqué financier",
        "rapport esg",
        "rfs",
    ]


# Les 4 objets que tout le module utilise :
# SCRAPER (comportement), PATHS (dossiers), ENDPOINTS (adresses),
# REPORTS (reconnaître les rapports annuels)
SCRAPER = ScraperConfig()
PATHS = PathConfig()
ENDPOINTS = EndpointConfig()
REPORTS = ReportConfig()
