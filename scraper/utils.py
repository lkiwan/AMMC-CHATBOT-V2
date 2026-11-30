"""Utilitaires du scraper AMMC.

Regroupe les petits outils utilisés par tout le module de collecte :
empreintes de fichiers, normalisation des noms, réessais HTTP et journal.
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


# ── Empreintes (déduplication) ──────────────────────────────────────────────
def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ── Normalisation des noms ──────────────────────────────────────────────────
def _strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(c for c in nfkd if not unicodedata.combining(c))


def normalize_company_name(name: str) -> str:
    """
    Normalize a company name for deduplication purposes.
    - Lowercase
    - Remove accents
    - Collapse whitespace/hyphens/underscores
    - Remove common legal suffixes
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
    """Normalize sector name."""
    text = sector.strip()
    text = _strip_accents(text)
    text = text.lower()
    text = re.sub(r"\s+", " ", text).strip()
    return text


def sanitize_filename(name: str) -> str:
    """
    Convert a string to a safe filesystem filename.
    Keeps alphanumerics, spaces (as underscores), and hyphens.
    """
    name = _strip_accents(name.strip())
    name = re.sub(r"[^\w\s\-]", "", name)
    name = re.sub(r"[\s]+", "_", name)
    name = re.sub(r"_+", "_", name)
    return name.strip("_").upper()


# ── Réessais HTTP et politesse ──────────────────────────────────────────────
T = TypeVar("T")

_RETRYABLE = (
    requests.exceptions.ConnectionError,
    requests.exceptions.Timeout,
    requests.exceptions.ChunkedEncodingError,
)


def http_retry(max_attempts: int | None = None) -> Callable:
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
    """Polite delay between requests."""
    time.sleep(SCRAPER.delay)


# ── Journal ─────────────────────────────────────────────────────────────────
def get_logger(name: str, log_dir: Path | None = None) -> logging.Logger:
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
