"""Utilitaires du scraper AMMC — la boîte à outils du module de collecte.

Chaque fonction est expliquée simplement, avec un exemple, pour pouvoir
relire ce fichier et tout se rappeler sans aide.
"""
from __future__ import annotations

import hashlib
import logging
import re
import sys
import time
import unicodedata
from pathlib import Path
from typing import Callable, TypeVar

import requests
from tenacity import (
    RetryError,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from .config import SCRAPER


# ════════════════════════════════════════════════════════════════════════════
# 1. LES EMPREINTES — identifier un fichier par un code unique
#    Bibliothèques : hashlib (calcule le code), pathlib (les chemins)
# ════════════════════════════════════════════════════════════════════════════
def sha256_file(path: Path) -> str:
    """Empreinte digitale d'un fichier.

    Comment ça travaille : le fichier est lu petit morceau par petit
    morceau (65 536 octets) — jamais tout d'un coup, pour ne pas remplir
    la mémoire avec un gros PDF — et hashlib calcule le code au fur et
    à mesure.

    À retenir : même fichier = même code. Un seul caractère différent
    dans le fichier = un code complètement différent.
    Sert à repérer les doublons sans ouvrir les fichiers.
    """
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    """Même empreinte, mais pour des données déjà en mémoire."""
    return hashlib.sha256(data).hexdigest()


# ════════════════════════════════════════════════════════════════════════════
# 2. LA NORMALISATION — mettre tous les noms sous la même forme
#    Bibliothèques : unicodedata (les accents), re (chercher-remplacer)
#    Pourquoi : pour un humain, « Attijariwafa Bank » et
#    « ATTIJARIWAFA-BANK SA » sont la même société ; pour un ordinateur,
#    ce sont deux textes différents. La normalisation les rend identiques.
# ════════════════════════════════════════════════════════════════════════════
def _strip_accents(text: str) -> str:
    """Enlève les accents. Exemple : « Société » -> « Societe ».

    Comment ça travaille : unicodedata sépare chaque lettre de son
    accent (é = e + ´), puis on jette l'accent et on garde la lettre.
    Le « _ » devant le nom = fonction privée, utilisée seulement ici.
    """
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(c for c in nfkd if not unicodedata.combining(c))


def normalize_company_name(name: str) -> str:
    """Met un nom de société sous une forme unique.

    La chaîne de travail, dans l'ordre :
    1. enlever les accents, 2. tout en minuscules,
    3. remplacer - _ . par des espaces,
    4. effacer les mots qui n'identifient pas (SA, Groupe, Bank, Maroc…),
    5. nettoyer les espaces en trop.

    Exemple : « ATTIJARIWAFA-BANK SA » -> « attijariwafa »
              « Attijariwafa Bank »    -> « attijariwafa »   (le même !)
    """
    text = name.strip()
    text = _strip_accents(text)
    text = text.lower()
    # Replace hyphens, underscores, dots with spaces
    text = re.sub(r"[-_.]", " ", text)
    # Remove legal suffixes
    legal = r"\b(sa|sarl|sca|spa|sas|snc|sci|group|groupe|holding|bank|banque|maroc|morocco)\b"
    text = re.sub(legal, "", text)
    # Collapse whitespace
    text = re.sub(r"\s+", " ", text).strip()
    return text


def normalize_sector(sector: str) -> str:
    """Même idée pour les secteurs : accents enlevés, minuscules,
    espaces nettoyés. Plus simple : un secteur n'a pas de suffixe
    comme SA ou Groupe à effacer."""
    text = sector.strip()
    text = _strip_accents(text)
    text = text.lower()
    text = re.sub(r"\s+", " ", text).strip()
    return text


def sanitize_filename(name: str) -> str:
    """Fabrique un nom de fichier propre et sûr.

    Enlève les accents, supprime les caractères interdits dans un nom
    de fichier, remplace les espaces par _ , met tout en majuscules.
    Exemple : « Banque Populaire 2023 » -> « BANQUE_POPULAIRE_2023 »
    """
    name = _strip_accents(name.strip())
    name = re.sub(r"[^\w\s\-]", "", name)
    name = re.sub(r"[\s]+", "_", name)
    name = re.sub(r"_+", "_", name)
    return name.strip("_").upper()


# ════════════════════════════════════════════════════════════════════════════
# 3. LES RÉESSAIS — si le téléchargement casse, on réessaie tout seul
#    Bibliothèques : tenacity (les réessais), requests (les erreurs
#    de connexion), time (la pause)
# ════════════════════════════════════════════════════════════════════════════
T = TypeVar("T")

# Les seules erreurs qui méritent un nouvel essai : la connexion.
# (Une page qui n'existe pas ne réapparaîtra pas en réessayant.)
_RETRYABLE = (
    requests.exceptions.ConnectionError,
    requests.exceptions.Timeout,
    requests.exceptions.ChunkedEncodingError,
)


def http_retry(max_attempts: int | None = None) -> Callable:
    """Décorateur de réessai : on le pose sur une fonction qui
    télécharge, et tenacity la relance automatiquement si elle échoue.

    Comment ça travaille : entre chaque essai, l'attente grandit
    (un peu, puis plus, jusqu'à 30 secondes max) — comme rappeler
    quelqu'un qui ne répond pas, en espaçant les appels.
    Le nombre d'essais vient du réglage SCRAPER.max_retries.
    """
    attempts = max_attempts or SCRAPER.max_retries

    def decorator(func: Callable[..., T]) -> Callable[..., T]:
        return retry(
            retry=retry_if_exception_type(_RETRYABLE),
            stop=stop_after_attempt(attempts),
            wait=wait_exponential(multiplier=1, min=2, max=30),
            reraise=True,
        )(func)

    return decorator


def throttle() -> None:
    """La pause de politesse : le programme dort SCRAPER.delay
    secondes entre deux requêtes, pour ne pas bombarder le site
    de l'AMMC de demandes d'un coup."""
    time.sleep(SCRAPER.delay)


# ════════════════════════════════════════════════════════════════════════════
# 4. LE JOURNAL — le carnet où le programme écrit tout ce qu'il fait
#    Bibliothèques : logging (les journaux), sys (l'écran), pathlib
# ════════════════════════════════════════════════════════════════════════════
def get_logger(name: str, log_dir: Path | None = None) -> logging.Logger:
    """Crée le journal d'un module.

    Comment ça travaille :
    - Si le journal existe déjà, on le rend tel quel (sinon chaque
      ligne serait écrite en double).
    - Il écrit à deux endroits : sur l'écran, les messages importants
      (niveau INFO) ; dans le fichier scraper.log si un dossier est
      donné, tout le détail (niveau DEBUG).
    """
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger

    logger.setLevel(logging.DEBUG)
    fmt = logging.Formatter(
        "%(asctime)s %(levelname)-8s [%(name)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    # Console handler
    ch = logging.StreamHandler(sys.stdout)
    ch.setLevel(logging.INFO)
    ch.setFormatter(fmt)
    logger.addHandler(ch)

    # File handler
    if log_dir:
        log_dir.mkdir(parents=True, exist_ok=True)
        fh = logging.FileHandler(log_dir / "scraper.log", encoding="utf-8")
        fh.setLevel(logging.DEBUG)
        fh.setFormatter(fmt)
        logger.addHandler(fh)

    return logger
