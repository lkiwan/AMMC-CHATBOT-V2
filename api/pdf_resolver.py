"""Résolveur d'adresse PDF — de la page AMMC au vrai fichier.

LE PIÈGE que ce module corrige : le registre des rapports garde
l'adresse de la PAGE du document sur le site de l'AMMC (par exemple
« .../espace-emetteurs/etats-financiers/cosumar-rfa-2021 »), pas
l'adresse du fichier PDF. Le fichier est accroché DANS la page, sous
le libellé « Pièce jointe » (par exemple
« /sites/default/files/Cosumar_RFA_2021.pdf »).

Si on sert la page en la déclarant « application/pdf », le navigateur
affiche un cadre vide — c'est le bug corrigé par l'Étape 57. Ici, on
lit la page et on y cherche le lien du fichier, avec les mêmes
3 stratégies que le scraper (scraper/scrapers.py, _extract_pdf_link) :

1. un lien dont l'adresse finit par « .pdf » ;
2. un lien vers « /sites/default/files/ » (le dossier des fichiers) ;
3. le premier lien après un texte « Pièce jointe » / « Fichier ».

Fonctions pures (texte en entrée, adresse en sortie) : testables sans
réseau, sans base, sans navigateur.

Étape 58 — le même module porte les deux aides du CACHE disque des
fichiers : la clé d'un document (empreinte de son adresse de page) et
l'éviction des plus vieux fichiers quand le cache dépasse son plafond.
"""

import hashlib
import re
from pathlib import Path
from urllib.parse import urljoin

_HREF_RE = re.compile(r"""href\s*=\s*["']([^"']+)["']""", re.I)
_ATTACHMENT_RE = re.compile(r"pi.ce\s+jointe|attachment|fichier", re.I)


def is_pdf_file_url(url: str) -> bool:
    """Vrai si l'adresse vise directement un fichier PDF.

    On regarde le chemin, sans les paramètres (« ?... ») : il doit se
    terminer par « .pdf ». Une adresse de page AMMC ne passe pas.
    """
    path = (url or "").split("?")[0].split("#")[0]
    return path.lower().endswith(".pdf")


def _clean(href: str) -> str:
    """Les adresses HTML échappent « & » en « &amp; » : on remet le
    caractère normal, sinon l'adresse résolue serait fausse."""
    return href.replace("&amp;", "&").strip()


def extract_pdf_file_url(html: str, page_url: str) -> str | None:
    """Cherche l'adresse du fichier PDF dans le HTML d'une page AMMC.

    Renvoie l'adresse ABSOLUE du fichier, ou None si la page n'en
    contient aucun. Les adresses relatives (« /sites/... ») sont
    complétées avec l'adresse de la page (urljoin).
    """
    if not html:
        return None
    hrefs = [_clean(m.group(1)) for m in _HREF_RE.finditer(html)]

    # Stratégie 1 : un lien qui finit par « .pdf ».
    for href in hrefs:
        if is_pdf_file_url(href):
            return urljoin(page_url, href)

    # Stratégie 2 : un lien vers le dossier des fichiers du site.
    for href in hrefs:
        if "/sites/default/files/" in href.lower():
            return urljoin(page_url, href)

    # Stratégie 3 : le premier lien après « Pièce jointe » / « Fichier ».
    label = _ATTACHMENT_RE.search(html)
    if label:
        nxt = _HREF_RE.search(html, label.end())
        if nxt:
            return urljoin(page_url, _clean(nxt.group(1)))

    return None


def cache_key_for(page_url: str) -> str:
    """Empreinte stable d'une adresse de page : le nom du fichier cache.

    Deux pages différentes donnent deux clés différentes ; la même page
    donne toujours la même clé, donc le même fichier sur le disque.
    """
    return hashlib.sha256((page_url or "").encode("utf-8")).hexdigest()


def evict_cache_to_cap(cache_dir: Path, cap_bytes: int, keep: Path | None = None) -> None:
    """Fait rentrer le cache sous son plafond, plus vieux d'abord.

    On supprime les fichiers « .pdf » du plus ancien au plus récent
    (date de modification) jusqu'à passer sous le plafond. Le fichier
    « keep » (celui qu'on vient d'écrire) n'est jamais supprimé.
    """
    try:
        files = [p for p in cache_dir.glob("*.pdf") if p.is_file()]
    except OSError:
        return
    total = 0
    for path in files:
        try:
            total += path.stat().st_size
        except OSError:
            pass
    if total <= cap_bytes:
        return
    files.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0.0)
    for path in files:
        if total <= cap_bytes:
            break
        if keep is not None and path == keep:
            continue
        try:
            size = path.stat().st_size
            path.unlink()
            total -= size
        except OSError:
            pass

