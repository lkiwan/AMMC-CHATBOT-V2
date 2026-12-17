"""Le chef d'orchestre des chiffres — extraire les indicateurs
d'un rapport PDF, proprement et avec preuves.

Il assemble tous les fichiers précédents, dans l'ordre :
1. Empreinte SHA-256 du fichier (savoir exactement ce qu'on a lu).
2. Détecteur OCR : PDF en image -> on s'arrête, statut ocr_required.
3. Page par page (pdfplumber) : l'unité de la page est lue dans
   son en-tête, chaque tableau passe dans table_analyzer.
4. Chaque valeur reçoit sa note (confidence.calculate_confidence) ;
   SOUS LE SEUIL, elle est écartée — c'est ici que le seuil
   s'applique pour de vrai. Le seuil vient de config.py
   (EXTRACTION_CONFIDENCE_THRESHOLD = 0,4) via le script qui lance
   l'extraction ; la classe seule, sans réglage, prendrait 0,3.
5. Dédoublonnage : si le même indicateur apparaît deux fois
   (résumé + état détaillé), on garde la meilleure note.
6. Les indicateurs sont regroupés en états (résultat / bilan /
   flux, par année) et chaque état passe au validateur comptable ;
   ses avertissements sont gardés dans le résultat.
7. Note de qualité du rapport entier : confiance moyenne des
   chiffres (60 %) + couverture — combien d'indicateurs distincts,
   10 = plein (40 %).

Le résultat (ExtractionResult) dit tout : le statut (completed,
partial, failed, ocr_required), les indicateurs avec valeur,
unité, PAGE source et note, les états, les erreurs, la durée.
Une page qui casse n'arrête pas le rapport : son erreur est notée
et le travail continue sur les autres pages."""
from __future__ import annotations

import hashlib
import logging
import re
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import pdfplumber

from .confidence import calculate_confidence, is_plausible_magnitude
from .normalizer import detect_unit, parse_number, parse_value_with_unit
from .ocr_detector import needs_ocr
from .dividends_shares import (
    ExtractedDividend, ExtractedShares,
    extract_dividends_from_text, extract_shares_from_text,
)
from .identities import IdentityReport, check_identities, check_signs
from .registry import (
    BANK_TEMPLATE, IFRS_IND_TEMPLATE, NEVER_NEGATIVE,
    PCG_TEMPLATE,
)
from .table_analyzer import MetricCell, analyze_table, remap_dont_line
from .validator import (
    validate_balance_sheet, validate_income_statement,
    validate_year,
)
from .vocabulary import (
    BANK_METRIC_ALIASES, IFRS_IND_METRIC_ALIASES, METRIC_ALIASES,
    PCG_METRIC_ALIASES, TEMPLATE_EXPENSE_FIELDS, _fold,
    classify_metric, normalize_metric_name, value_to_mad,
)

logger = logging.getLogger(__name__)


# ── Result types ──────────────────────────────────────────────────────────────

@dataclass
class ExtractedMetric:
    metric_name: str
    normalized_name: str
    metric_category: str
    statement_type: str
    year: int
    raw_value: str
    value: Optional[float]
    unit: Optional[str]
    currency: str = "MAD"
    source_page: Optional[int] = None
    source_section: Optional[str] = None
    source_text: Optional[str] = None
    confidence: float = 0.5
    extraction_method: str = "table"
    validation_warning: Optional[str] = None
    # Étape 75 : la valeur vient-elle d'une page d'ÉTAT
    # financier (titre bilan / CPC / flux) ? Sert au
    # dédoublonnage : à confiance égale, le total du vrai
    # état bat un chiffre de rapport d'activité (segment,
    # trimestre) lu plus tôt dans le rapport. Non persisté :
    # le choix se fait avant l'écriture en base.
    from_statement_page: bool = False
    # Étape 77 : la métrique vient-elle de la section
    # « comptes consolidés » du rapport ? Au dédoublonnage,
    # le consolidé bat le social (CA IAM 2024 : 36 699
    # consolidé contre 18 391 social, tous deux propres).
    consolidated: bool = False
    # Étape 81 (Phase 0 gabarits) : le scope PERSISTÉ.
    # 'consolide' | 'social' | 'inconnu' — inconnu quand la
    # page précède tout titre de section (avant, le booléen
    # ci-dessus confondait « social » et « pas encore vu »).
    # framework : cadre comptable détecté ('ifrs', 'pcec',
    # 'assurance') ou None ; la distinction banque/industriel
    # viendra avec les gabarits.
    scope: str = "inconnu"
    framework: Optional[str] = None
    # Étape 82 : ligne [dont] -> champ parent ; quarantaine
    # par identité de contrôle (extraction/identities.py).
    parent_field: Optional[str] = None
    quarantined: bool = False
    quarantine_reason: Optional[str] = None


@dataclass
class ExtractedStatement:
    statement_type: str    # income_statement | balance_sheet | cash_flow
    year: int
    unit: Optional[str]
    currency: str = "MAD"
    source_page: Optional[int] = None
    confidence: float = 0.5
    fields: dict[str, Optional[float]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


@dataclass
class ExtractionResult:
    pdf_path: str
    file_hash: str
    page_count: int
    ocr_required: bool
    ocr_reason: str
    extraction_status: str    # completed | partial | failed | ocr_required
    metrics: list[ExtractedMetric] = field(default_factory=list)
    statements: dict[str, ExtractedStatement] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    duration_seconds: float = 0.0
    extraction_quality: float = 0.0
    # Étape 82 (Phases 1-2) : événements dividende, nombre
    # d'actions, rapport d'identités de contrôle.
    dividend_events: list = field(default_factory=list)
    shares: Optional[ExtractedShares] = None
    identity_report: Optional[IdentityReport] = None

    @property
    def n_metrics(self) -> int:
        return len(self.metrics)

    @property
    def years_covered(self) -> list[int]:
        return sorted({m.year for m in self.metrics}, reverse=True)


# ── Extractor ─────────────────────────────────────────────────────────────────

# Étape 45 : titres qui signalent une page d'ÉTAT financier
# (bilan, compte de résultat, flux). Le repli « texte » ne sert
# que sur ces pages : sur une page de commentaire (rapport
# d'activité), la lecture par alignement attache des nombres
# du texte à des libellés voisins — cas réel COSUMAR 2022
# p.73 : un faux « chiffre d'affaires » de 9 037 (des tonnes
# de production) battait le vrai 10 432,9 du compte de
# résultat. Titres en texte PLIÉ (sans accents, minuscules).
_STATEMENT_PAGE_MARKERS = (
    "compte de resultat",
    "compte de produits et charges",
    "tableau de flux",
    "tableau des flux",
    "bilan consolide",
    "bilan social",
    "etat de synthese",
    "etats de synthese",
    "etat de la situation financiere",
    "situation financiere",
    # Étape 77 : les titres IFRS (Maroc Telecom) — sans eux,
    # les états consolidés n'étaient pas des « pages d'état »
    # et le compte social gagnait l'arbitrage à confiance
    # égale (CA social 18 391 servi au lieu de 36 699).
    "etat de resultat",
    "etat des flux",
    "etat de la situation",
    "resultat global",
)


def _is_statement_page(page_text: str) -> bool:
    """La page porte-t-elle le titre d'un état financier ?
    « bilan » seul est trop vague (on le trouve dans le texte
    courant) : on exige les formes composées ci-dessus, ou le
    mot « bilan » dans les 300 premiers caractères (l'en-tête
    de la page)."""
    if not page_text:
        return False
    folded = _fold(page_text)
    if any(marker in folded for marker in _STATEMENT_PAGE_MARKERS):
        return True
    return "bilan" in _fold(page_text[:300])


# Étape 51 : les pages de VENTILATION (par pôle, par secteur…)
# décomposent les mêmes indicateurs par activité — elles ne
# sont JAMAIS la source d'un total. Cas réel (Attijariwafa
# RFA 2024, p.108) : la section « 4. INFORMATION PAR PÔLE
# D'ACTIVITÉS » y imprime un « COMPTE DE RÉSULTAT » par pôle ;
# la lecture de secours y a pris la première colonne (le pôle
# Banque au Maroc, tronquée à « 599 ») pour le résultat net
# de la banque — un faux chiffre servi ensuite avec une
# confiance de 1,00. La porte des titres d'états laissait
# passer la page (« compte de resultat » y figure) : on
# exclut donc explicitement les pages de ventilation des
# lectures de secours. Le total existe toujours dans le vrai
# état du même rapport ; s'abstenir ici ne perd rien.
_BREAKDOWN_PAGE_MARKERS = (
    "information par pole",
    "informations par pole",
    "par pole d activite",
    "information sectorielle",
    "informations sectorielles",
    "par secteur d activite",
    "ventilation par pole",
    "ventilation par secteur",
    # Étape 75 : les mêmes ventilations sous leurs autres
    # noms IFRS — « information par segment » est la forme
    # la plus courante dans les annexes consolidées.
    "information par segment",
    "informations par segment",
    "par segment d activite",
    "segments operationnels",
    "secteurs operationnels",
    "information par zone geographique",
    "ventilation du chiffre d affaires",
    "repartition du chiffre d affaires",
)


def _is_breakdown_page(page_text: str) -> bool:
    """La page ventile-t-elle les chiffres par pôle ou par
    secteur ? (voir le commentaire ci-dessus)"""
    if not page_text:
        return False
    folded = _fold(page_text)
    return any(marker in folded for marker in _BREAKDOWN_PAGE_MARKERS)


# Étape 52 : les pages d'ANNEXE DE TRANSITION (première
# application d'IFRS 17 / IFRS 9, bilan d'ouverture retraité)
# présentent les états d'une AUTRE date — typiquement le
# bilan d'ouverture au 31 décembre de l'année N-2 — avec les
# mêmes libellés que les vrais états. Cas réel (Attijariwafa
# RFA 2023, p.94) : « Effets de la 1ère application d'IFRS
# 17 & IFRS 9 sur le bilan au 31 décembre 2021 » — ses
# capitaux propres portent « Résultat net de l'exercice
# 6 156 766 », le résultat net **2021**. La porte « bilan »
# laissait passer la page et le lecteur de lignes, faute
# d'année d'état sur la page, tamponnait la ligne avec
# l'année du rapport (2023, lue dans le titre courant) : la
# plateforme servait ensuite le RN 2021 comme RN 2023, et à
# confiance égale la préférence « rapport d'origine » le
# faisait battre le vrai comparatif (9 063 420, rapport
# 2024). Même remède que la ventilation (Étape 51) : ces
# pages sont exclues des lectures de secours — les vrais
# états de l'année existent ailleurs dans le même rapport.
_TRANSITION_PAGE_MARKERS = (
    "premiere application",
    "1ere application",
    "bilan d ouverture",
    "etat d ouverture",
    "situation d ouverture",
    "situation financiere d ouverture",
)


def _is_transition_page(page_text: str) -> bool:
    """La page est-elle une annexe de transition (bilan
    d'ouverture, première application d'une norme) ? (voir
    le commentaire ci-dessus)"""
    if not page_text:
        return False
    folded = _fold(page_text)
    return any(marker in folded for marker in _TRANSITION_PAGE_MARKERS)


# Étape 54 : les pages de PÉRIMÈTRE PARTIEL présentent les
# chiffres d'un SOUS-ENSEMBLE de la société — les filiales
# agrégées, une activité, un périmètre social partiel — avec
# les mêmes libellés que les états du groupe. Cas réel
# (COSUMAR RFA 2024, p.106, moitié gauche d'une double
# page) : « 5.4 - Résultats sociaux agrégés filiales » —
# chiffre d'affaires 756,3 et « Résultat net −72,8 » (la
# perte des filiales) ; la moitié droite de la même feuille
# porte les comptes consolidés (résultat net 850,3). La
# ligne des filiales a été lue par la lecture par TABLEAUX
# — qui n'avait aucune porte de page — puis a gagné le rang
# à confiance égale grâce à la préférence « rapport
# d'origine » : la plateforme servait −72,8 comme le
# résultat net de COSUMAR.
_PARTIAL_SCOPE_PAGE_MARKERS = (
    "agreges filiales",
    "resultats sociaux agreges",
    "resultats des filiales",
    "comptes agreges des filiales",
)


def _is_partial_scope_page(page_text: str) -> bool:
    """La page présente-t-elle un périmètre partiel (les
    filiales agrégées…) plutôt que la société elle-même ?
    (voir le commentaire ci-dessus)"""
    if not page_text:
        return False
    folded = _fold(page_text)
    return any(marker in folded for marker in _PARTIAL_SCOPE_PAGE_MARKERS)


def _is_annex_page(page_text: str) -> bool:
    """Étape 54 — la page est-elle une ANNEXE, au sens large :
    ventilation par pôle/secteur (Étape 51), transition
    (Étape 52) ou périmètre partiel (ci-dessus) ? Ces pages
    ne portent jamais les états de la société elle-même :
    leurs totaux vivent dans les vrais états du même
    rapport. Depuis l'Étape 54, _process_page les ignore
    ENTIÈREMENT — lecture par tableaux comprise, car c'est
    elle qui a lu les deux poisons COSUMAR 2024 alors que
    les exclusions ne fermaient que les lectures de
    secours."""
    return (
        _is_breakdown_page(page_text)
        or _is_transition_page(page_text)
        or _is_partial_scope_page(page_text)
    )


# Étape 75 : déclaration d'unité d'une page, sous ses formes
# explicites seulement (« en millions de dirhams », « (en
# MDH) »…). Texte PLIÉ (sans accents, ponctuation en espaces).
_UNIT_DECLARATION_RE = re.compile(
    r"\ben (milliers|millions|milliards) de (?:dirhams|mad|dh)\b"
    r"|\ben (kdh|mdh|kmad|mmad|bmmad)\b"
)
_DECLARATION_UNITS = {
    "milliers": "KMAD", "millions": "MMAD", "milliards": "BMMAD",
    "kdh": "KMAD", "mdh": "MMAD", "kmad": "KMAD",
    "mmad": "MMAD", "bmmad": "BMMAD",
}


def _page_unit_declaration(page_text: str) -> tuple[Optional[str], bool]:
    """L'unité DÉCLARÉE sur la page, cherchée dans tout son
    texte — pas seulement ses 300 premiers caractères, où le
    titre et l'unité de l'état ne tiennent pas toujours
    (22 % des lignes en base n'ont aucune unité). Rend
    (unité, ambigu) : si la page déclare DEUX échelles
    (comptes sociaux en milliers et consolidés en millions
    sur la même feuille), on ne devine pas — ambigu=True et
    chaque tableau devra porter sa propre unité."""
    found = set()
    for line in (page_text or "").split("\n"):
        for m in _UNIT_DECLARATION_RE.finditer(_fold(line)):
            found.add(_DECLARATION_UNITS[m.group(1) or m.group(2)])
    if len(found) == 1:
        return found.pop(), False
    return None, len(found) > 1


def _is_spread_page(page) -> bool:
    """Étape 48 : la page est-elle une DOUBLE PAGE (deux pages
    A4 côte à côte dans une seule page PDF, format A3
    paysage) ? Sur ces pages, la lecture par alignement
    mélange les colonnes des deux pages : cas réel MANAGEM
    2023 — le « chiffre d'affaires » servi (312,3) était en
    fait la valeur 2022 des « Participations dans les
    entreprises associées » du bilan d'en face, le vrai CA
    (7 507,6) étant sur la même feuille. Le repli texte est
    donc interdit sur ces pages (la lecture par halves —
    découper la feuille en deux — est le chantier dédié qui
    récupérera ces états proprement). Signature : largeur
    >= 1000 pt et rapport largeur/hauteur d'une feuille A3
    paysage (~1,41)."""
    try:
        w = float(getattr(page, "width", 0) or 0)
        h = float(getattr(page, "height", 0) or 0)
    except (TypeError, ValueError):
        return False
    if w < 1000 or h <= 0:
        return False
    return 1.35 < (w / h) < 1.48


def _page_views(page) -> list:
    """Étape 50 : les vues à lire pour une page. Une page
    normale = elle-même. Une DOUBLE PAGE (Étape 48) = ses
    deux moitiés, découpées au couloir vide entre les deux
    pages (le plus large ruban sans mots dans le tiers
    central ; à défaut, la moitié exacte). Chaque moitié
    redevient une page A4 normale et passe par la lecture
    habituelle — c'est ainsi que les états de Managem,
    imprimés en doubles pages, redeviennent lisibles sans
    mélanger leurs colonnes. Le numéro de page cité reste
    celui de la feuille. Si la découpe échoue, la feuille
    entière est rendue (la garde de l'Étape 48 s'y
    applique toujours)."""
    if not _is_spread_page(page):
        return [page]
    try:
        width = float(page.width)
        height = float(page.height)
        words = page.extract_words() or []
        bands = {}
        for w in words:
            try:
                bands[int(float(w["x0"]) // 20) * 20] = True
            except (KeyError, TypeError, ValueError):
                continue
        best = None  # (largeur du couloir, centre)
        run_start = None
        for b in range(0, int(width), 20):
            if b not in bands:
                if run_start is None:
                    run_start = b
            else:
                if run_start is not None:
                    center = (run_start + b) / 2
                    if width / 3 <= center <= 2 * width / 3:
                        span = b - run_start
                        if best is None or span > best[0]:
                            best = (span, center)
                    run_start = None
        cut = best[1] if best else width / 2
        return [page.crop((0, 0, cut, height)),
                page.crop((cut, 0, width, height))]
    except Exception:
        return [page]


_LINE_NUM_RE = re.compile(
    r"\(?-?\d{1,3}(?:[ .]\d{3})+(?:,\d+)?\)?"
    r"|\(?-?\d+,\d+\)?"
    r"|\(?-?\d+\)?"
)
_LINE_DATE_RE = re.compile(
    r"(\d{1,2})[-.\s](?:\d{1,2}|[a-zûé]{3,9}\.?)[-.\s](\d{2}|\d{4})\b"
)
_LINE_YEAR_RE = re.compile(r"\b(20\d{2})\b")


def _split_merged_values(token: str, n: int) -> list[str] | None:
    """Étape 85 — deux colonnes d'entiers groupés par espaces
    fusionnées en un seul nombre par la regex (« Stocks
    1 000 000 900 000 » en KMAD, typique des bilans PCG
    sociaux sans décimales). On ne sépare que si la
    partition en n nombres groupés est UNIQUE : chaque
    nombre = premier groupe 1-3 chiffres sans zéro de tête,
    groupes suivants exactement 3 chiffres. Ambigu
    (« 100 200 300 400 ») = None, ligne sautée comme avant
    — jamais un découpage deviné."""
    if n < 2 or any(c in token for c in "(),-"):
        return None
    groups = re.split(r"[ .]", token.strip())
    if len(groups) < n or not all(g.isdigit() for g in groups):
        return None
    partitions: list[list[str]] = []

    def walk(start: int, parts: list[str]) -> None:
        if len(partitions) > 1:
            return
        if len(parts) == n:
            if start == len(groups):
                partitions.append(list(parts))
            return
        remaining = n - len(parts)
        for end in range(start + 1, len(groups) - remaining + 2):
            chunk = groups[start:end]
            if len(chunk[0]) > 3:
                continue
            if len(chunk) > 1 and chunk[0].startswith("0"):
                continue
            if len(chunk) == 1 and len(chunk[0]) > 1 \
                    and chunk[0].startswith("0"):
                continue
            if any(len(g) != 3 for g in chunk[1:]):
                continue
            walk(end, parts + [" ".join(chunk)])

    walk(0, [])
    return partitions[0] if len(partitions) == 1 else None


def _years_on_line(line):
    """Les années-colonnes écrites sur UNE ligne, dans
    l'ordre imprimé (« 31-déc-21 31-déc-20 » -> [2021,
    2020]), sans doublon."""
    dates = []
    for m in _LINE_DATE_RE.finditer(line or ""):
        yy = int(m.group(2))
        dates.append(yy if yy > 100 else 2000 + yy)
    bare = [int(y) for y in _LINE_YEAR_RE.findall(line or "")]
    # Étape 84 : une seule date courte (« 31-déc-21 ») est
    # une vraie année-colonne ; l'ancien repli « années nues »
    # l'écrasait par une liste vide et l'état à une colonne
    # n'était jamais lu en lignes.
    years = dates if len(dates) >= len(bare) else bare
    years = [y for y in years if 1980 <= y <= 2030]
    return list(dict.fromkeys(years))


def _line_header_years(lines):
    """Étape 50 : les années-colonnes d'un état lu en lignes,
    depuis son en-tête. Rend ([année N, année N-1], n° de la
    ligne d'en-tête) ou (None, -1). Une seule année trouvée
    donne [année, année - 1] : les états impriment presque
    toujours l'année et sa précédente côte à côte.
    Étape 84 : une ligne à DEUX années ou plus (le vrai
    en-tête de colonnes) bat une ligne antérieure à une
    seule année (le titre « exercice clos le 31 décembre
    2020 » d'une page comparative inventait la paire
    [2020, 2019] et décalait toutes les valeurs)."""
    single = None
    for idx, line in enumerate(lines[:12]):
        deduped = _years_on_line(line)
        # Étape 77 : jusqu'à trois années — les états IFRS
        # impriment N-2, N-1, N côte à côte (Maroc Telecom) ;
        # plafonné à deux, chaque ligne (note + 3 valeurs)
        # était rejetée et la lecture en lignes rendait zéro.
        if len(deduped) >= 2:
            return deduped[:3], idx
        if len(deduped) == 1 and single is None:
            single = ([deduped[0], deduped[0] - 1], idx)
    return single if single is not None else (None, -1)


# Étape 82 : marqueurs d'une section d'états BANCAIRES.
# Deux marqueurs au moins : un seul (« provisions ») ne dit
# rien, la combinaison PNB + dépôts/coût du risque est la
# signature du CPC/bilan bancaire IFRS.
_BANK_PAGE_MARKERS = (
    "produit net bancaire",
    "dettes envers la clientele",
    "creances sur la clientele",
    "cout du risque",
    "resultat brut d exploitation",
    "passifs financiers a la juste valeur",
    "actifs financiers a la juste valeur",
    "dettes envers les etablissements de credit",
    "charges generales d exploitation",
)

# Champs autorisés dans une section banque : le gabarit +
# toutes les lignes banque du registre + capital/DPS.
# « revenue » en est ABSENT à dessein : une banque n'a pas
# de chiffre d'affaires, c'est le PNB (faute professionnelle
# de le mapper, rapport expert).
_BANK_ALLOWED_FIELDS = frozenset(
    set(BANK_TEMPLATE) | set(BANK_METRIC_ALIASES)
    | {"share_capital", "dividend_per_share"}
)


def _is_bank_statement_page(page_text: str) -> bool:
    folded = _fold(page_text or "")
    hits = sum(1 for marker in _BANK_PAGE_MARKERS
               if marker in folded)
    return hits >= 2


# Étape 85 : marqueurs d'états PCG social (masses CGNC) et
# IFRS industriel (courant/non courant, CPC par fonction).
# Deux marqueurs au moins, comme la banque : un seul mot
# (« stocks ») ne dit pas le cadre, la combinaison le dit.
_PCG_PAGE_MARKERS = (
    "actif immobilise",
    "actif circulant",
    "financement permanent",
    "passif circulant",
    "tresorerie actif",
    "tresorerie passif",
    "immobilisations en non valeurs",
    "capitaux propres assimiles",
    "ventes de marchandises",
    "achats revendus de marchandises",
    "excedent brut d exploitation",
    "produits d exploitation",
    "charges d exploitation",
    "resultat courant",
)
_IFRS_IND_PAGE_MARKERS = (
    "actifs non courants",
    "actifs courants",
    "passifs non courants",
    "passifs courants",
    "cout des ventes",
    "cout des produits vendus",
    "charges commerciales",
    "frais generaux et administratifs",
    "resultat operationnel courant",
    "cout de l endettement financier",
    "produits des activites ordinaires",
    "droits d utilisation",
    "dettes locatives",
    "autres elements du resultat global",
)

# Champs autorisés par gabarit : le gabarit + ses alias +
# les champs communs, MOINS le PNB (une société industrielle
# n'a pas de produit net bancaire, comme une banque n'a pas
# de chiffre d'affaires).
_COMMON_FIELDS = frozenset(METRIC_ALIASES) - {"net_banking_income"}
_PCG_ALLOWED_FIELDS = frozenset(
    set(PCG_TEMPLATE) | set(PCG_METRIC_ALIASES) | _COMMON_FIELDS
)
_IFRS_IND_ALLOWED_FIELDS = frozenset(
    set(IFRS_IND_TEMPLATE) | set(IFRS_IND_METRIC_ALIASES)
    | _COMMON_FIELDS
)


def _page_marker_hits(page_text: str, markers) -> int:
    folded = _fold(page_text or "")
    return sum(1 for marker in markers if marker in folded)


def _is_pcg_statement_page(page_text: str) -> bool:
    return _page_marker_hits(page_text, _PCG_PAGE_MARKERS) >= 2


def _is_ifrs_ind_statement_page(page_text: str) -> bool:
    return _page_marker_hits(
        page_text, _IFRS_IND_PAGE_MARKERS) >= 2


class FinancialExtractor:
    """Extrait les données financières structurées d'un rapport PDF.
    confidence_threshold : le seuil de rejet (voir l'en-tête).
    debug : si vrai, journalise les chiffres écartés par le seuil."""

    def __init__(
        self,
        confidence_threshold: float = 0.3,
        debug: bool = False,
    ) -> None:
        # Étape 81 : scope tri-état — None tant qu'aucun
        # titre de section n'a été vu (« inconnu » persisté),
        # puis 'consolide' / 'social'. framework : cadre
        # détecté dans les en-têtes, None si inconnu.
        self._scope: str | None = None
        self._framework: str | None = None
        self._dividend_events: list = []
        self._shares_candidates: list = []
        self.confidence_threshold = confidence_threshold
        self.debug = debug

    def extract(self, pdf_path: Path) -> ExtractionResult:
        """Lance l'extraction complète d'un PDF.
        Rend toujours un ExtractionResult, même en cas d'échec —
        l'échec est décrit dedans, jamais une exception perdue."""
        start = time.time()
        path_str = str(pdf_path)

        file_hash = self._hash_file(pdf_path)
        if not pdf_path.exists():
            return ExtractionResult(
                pdf_path=path_str,
                file_hash="",
                page_count=0,
                ocr_required=False,
                ocr_reason="File not found",
                extraction_status="failed",
                errors=["File not found"],
            )

        # OCR detection
        ocr_req, ocr_reason = needs_ocr(pdf_path)
        if ocr_req:
            logger.warning("OCR required for %s: %s", pdf_path.name, ocr_reason)
            return ExtractionResult(
                pdf_path=path_str,
                file_hash=file_hash,
                page_count=0,
                ocr_required=True,
                ocr_reason=ocr_reason,
                extraction_status="ocr_required",
            )

        metrics: list[ExtractedMetric] = []
        errors: list[str] = []
        page_count = 0

        try:
            with pdfplumber.open(pdf_path) as pdf:
                page_count = len(pdf.pages)
                logger.info("Extracting %s (%d pages)", pdf_path.name, page_count)

                # Étape 77 : périmètre courant du rapport — les
                # sections « comptes consolidés » puis « comptes
                # sociaux » se suivent ; la page d'état elle-même
                # ne dit pas toujours son périmètre (état de
                # résultat IAM p.25), la section le dit.
                self._scope = None
                self._framework = None
                self._dividend_events = []
                self._shares_candidates = []
                for page_idx, page in enumerate(pdf.pages, start=1):
                    try:
                        for view in _page_views(page):
                            page_metrics = self._process_page(
                                view, page_idx)
                            for m in page_metrics:
                                m.scope = self._scope or "inconnu"
                                m.consolidated = \
                                    self._scope == "consolide"
                                m.framework = self._framework
                            metrics.extend(page_metrics)
                    except Exception as exc:
                        msg = f"Page {page_idx}: {type(exc).__name__}: {exc}"
                        logger.debug(msg)
                        errors.append(msg)

        except Exception as exc:
            logger.error("Failed to open %s: %s", pdf_path.name, exc)
            return ExtractionResult(
                pdf_path=path_str,
                file_hash=file_hash,
                page_count=page_count,
                ocr_required=False,
                ocr_reason="",
                extraction_status="failed",
                errors=[f"{type(exc).__name__}: {exc}"],
            )

        # Deduplicate: keep highest-confidence metric per (normalized_name, year)
        metrics = self._deduplicate(metrics)

        # Étape 29 : aucun indicateur du vocabulaire n'est un
        # pourcentage — ce sont tous des montants. Une ligne
        # stockée avec l'unité « % » est donc toujours une erreur
        # de lecture (tableau de ratios ou d'indicateurs ESG lu
        # comme un tableau d'argent) : on la jette AVANT de
        # construire les états, plutôt que de la laisser passer
        # pour un vrai montant (cas réel : CIH, « part du
        # résultat net consacrée aux œuvres sociales »).
        kept: list[ExtractedMetric] = []
        for m in metrics:
            if (m.unit or "").strip() == "%":
                logger.warning(
                    "Étape 29 : ligne rejetée (unité %%) : %s %s = %s (p.%s)",
                    m.normalized_name, m.year, m.value, m.source_page,
                )
                continue
            # Étape 75 : garde DURE de magnitude, en MAD —
            # un nombre collé (deux colonnes fusionnées) ne
            # doit jamais entrer en base, même à confiance
            # 0,85. La confiance seule ne rejette rien (le
            # seuil est 0,4) ; avant cette garde, les monstres
            # d'IAM/CIH/BMCI étaient stockés puis servis, et
            # seule l'affichage (Étape 74) les arrêtait.
            if m.value is not None and not is_plausible_magnitude(
                    m.value, m.unit):
                logger.warning(
                    "Étape 75 : ligne rejetée (magnitude "
                    "impossible, nombre collé ?) : %s %s = %s %s "
                    "(p.%s)",
                    m.normalized_name, m.year, m.value, m.unit,
                    m.source_page,
                )
                continue
            kept.append(m)
        metrics = kept

        # Étape 82 : identités de contrôle par état — un
        # bilan/CPC qui ne boucle pas part en quarantaine
        # (stocké marqué, jamais servi, jamais réparé).
        # Étape 93 : quarantaine de signe AVANT les identités
        # (une ligne au signe impossible ne doit ni être
        # servie ni faire échouer une identité saine).
        sign_marked = check_signs(metrics)
        if sign_marked:
            logger.warning(
                "Étape 93 : %d ligne(s) en quarantaine de signe",
                sign_marked)
        identity_report = check_identities(
            [m for m in metrics
             if not (getattr(m, "quarantined", False)
                     and "signe:" in (m.quarantine_reason or ""))])
        for failure in identity_report.failures:
            logger.warning(
                "Étape 82 : identité %s cassée (%s, %s) — "
                "état en quarantaine",
                failure.name, failure.scope, failure.year)

        dividend_events = self._collect_dividend_events(metrics)
        shares = self._best_shares()

        # Build structured statements
        statements = self._build_statements(metrics)

        # Quality score
        quality = self._compute_quality(metrics, page_count)

        status = "completed"
        if not metrics:
            status = "partial" if not errors else "failed"
        elif errors:
            status = "partial"

        duration = time.time() - start
        logger.info(
            "Extracted %d metrics from %s in %.1fs (quality=%.2f)",
            len(metrics), pdf_path.name, duration, quality
        )

        return ExtractionResult(
            pdf_path=path_str,
            file_hash=file_hash,
            page_count=page_count,
            ocr_required=False,
            ocr_reason="",
            extraction_status=status,
            metrics=metrics,
            statements=statements,
            errors=errors,
            duration_seconds=duration,
            extraction_quality=quality,
            dividend_events=dividend_events,
            shares=shares,
            identity_report=identity_report,
        )

    # ── Private helpers ───────────────────────────────────────────────────

    def _collect_dividend_events(self, metrics):
        """Fusionne les événements lus dans le texte (AGO,
        rapport de gestion) et ceux déduits des indicateurs :
        total versé du tableau de flux (année N -> exercice
        N-1) et DPS stocké (exercice = année de la ligne).
        Même (exercice, source) : la plus confiante gagne,
        les champs manquants sont complétés."""
        events = list(self._dividend_events)
        for m in metrics:
            if m.quarantined or m.value is None:
                continue
            if m.normalized_name == "dividends":
                total = value_to_mad(abs(m.value), m.unit)
                if total:
                    events.append(ExtractedDividend(
                        fiscal_year=m.year - 1, total_mad=total,
                        source_kind="flux",
                        source_page=m.source_page,
                        confidence=min(m.confidence, 0.85),
                        paid_in_report_year=True,
                    ))
            elif m.normalized_name == "dividend_per_share":
                dps = value_to_mad(m.value, m.unit)
                if dps and 0 < dps <= 100_000:
                    events.append(ExtractedDividend(
                        fiscal_year=m.year, dps_mad=dps,
                        source_kind="rapport_gestion",
                        source_page=m.source_page,
                        confidence=min(m.confidence, 0.8),
                    ))
        merged: dict[tuple, ExtractedDividend] = {}
        for e in events:
            if e.fiscal_year is None:
                continue
            key = (e.fiscal_year, e.source_kind)
            current = merged.get(key)
            if current is None:
                merged[key] = e
                continue
            winner, loser = (
                (e, current) if e.confidence > current.confidence
                else (current, e))
            for attr in ("dps_mad", "total_mad", "payment_date",
                         "detachment_date", "source_page"):
                if getattr(winner, attr) is None:
                    setattr(winner, attr, getattr(loser, attr))
            merged[key] = winner
        return sorted(merged.values(),
                      key=lambda e: (e.fiscal_year, e.source_kind))

    def _best_shares(self):
        """La meilleure lecture du nombre d'actions : celle
        qui porte un total, à la plus haute confiance ; les
        champs manquants sont complétés par les autres."""
        candidates = [c for c in self._shares_candidates if c]
        if not candidates:
            return None
        candidates.sort(
            key=lambda c: (c.shares_end is not None,
                           c.confidence),
            reverse=True)
        best = candidates[0]
        for other in candidates[1:]:
            for attr in ("shares_end", "shares_weighted_avg",
                         "treasury_shares", "nominal_mad"):
                if getattr(best, attr) is None:
                    setattr(best, attr, getattr(other, attr))
        return best

    def _process_page(self, page, page_idx: int) -> list[ExtractedMetric]:
        """Extrait les indicateurs d'UNE page : unité de page,
        tableaux analysés, note par valeur, seuil appliqué."""
        results: list[ExtractedMetric] = []

        # Detect page-level unit from header text (first 200 chars)
        page_text = page.extract_text() or ""
        # Étape 77 : bascule de section consolidé/social,
        # lue dans l'en-tête de page.
        head = _fold(page_text[:600])
        if "comptes consolides" in head:
            self._scope = "consolide"
        elif "comptes sociaux" in head:
            self._scope = "social"
        # Étape 81 : cadre comptable, marqueurs explicites
        # seulement — jamais deviné depuis le secteur. La
        # distinction ifrs_banque / ifrs_industriel viendra
        # avec les gabarits (phase 1/3).
        wide_head = _fold(page_text[:2000])
        if "plan comptable des etablissements de credit" in wide_head:
            self._framework = "pcec"
        elif "code des assurances" in wide_head:
            self._framework = "assurance"
        elif ("code general de normalisation comptable" in wide_head
              or "plan comptable general" in wide_head):
            self._framework = "pcg"
        elif ("normes internationales d information financiere" in wide_head
              or "normes ifrs" in wide_head):
            # Ne pas écraser un cadre plus précis déjà détecté
            # (banque/industriel) par le marqueur générique.
            if self._framework not in ("ifrs_banque",
                                       "ifrs_industriel"):
                self._framework = "ifrs"
        # Étape 82 : chemins spéciaux dividende/actions —
        # lus sur le texte de la page (déjà extrait), avant
        # l'exclusion des annexes : l'affectation du résultat
        # et l'annexe capital vivent justement là.
        self._dividend_events.extend(
            extract_dividends_from_text(page_text, page_idx))
        shares = extract_shares_from_text(page_text, page_idx)
        if shares is not None:
            self._shares_candidates.append(shares)
        # Étape 82 : section banque -> cadre ifrs_banque et
        # appariement contraint au gabarit. Le PCEC social
        # garde son cadre mais partage les libellés.
        # Étape 85 : même mécanique PCG / IFRS industriel.
        # Un rapport porte souvent DEUX jeux d'états
        # (consolidé IFRS puis social PCG) : les marqueurs de
        # la page font basculer le cadre, dans les deux sens.
        # La banque et l'assurance ne basculent pas : leurs
        # états sociaux (PCEC/assurance) partagent des
        # libellés PCG sans être du PCG industriel.
        bank_page = _is_bank_statement_page(page_text)
        if bank_page and self._framework != "pcec":
            self._framework = "ifrs_banque"
        if self._framework not in ("ifrs_banque", "pcec",
                                   "assurance"):
            # Étape 86 : le cadre au PLUS de marqueurs gagne.
            # Avant, PCG était testé d'abord : un CPC IFRS par
            # fonction portant deux marqueurs PCG génériques
            # (« charges d'exploitation », « résultat
            # courant ») basculait en PCG, et ses champs
            # propres (coût des ventes…) sortaient du gabarit
            # autorisé — capture cost_of_sales = 0 au corpus.
            pcg_hits = _page_marker_hits(
                page_text, _PCG_PAGE_MARKERS)
            ifrs_hits = _page_marker_hits(
                page_text, _IFRS_IND_PAGE_MARKERS)
            if pcg_hits >= 2 and pcg_hits > ifrs_hits:
                self._framework = "pcg"
            elif ifrs_hits >= 2 and ifrs_hits >= pcg_hits:
                self._framework = "ifrs_industriel"
        if bank_page or self._framework in ("ifrs_banque", "pcec"):
            allowed_fields = _BANK_ALLOWED_FIELDS
        elif self._framework == "pcg":
            allowed_fields = _PCG_ALLOWED_FIELDS
        elif self._framework in ("ifrs_industriel", "ifrs"):
            allowed_fields = _IFRS_IND_ALLOWED_FIELDS
        else:
            allowed_fields = None
        # Étape 54 : une page d'annexe (ventilation, transition,
        # périmètre partiel) est ignorée ENTIÈREMENT — voir
        # _is_annex_page. Avant cette étape, l'exclusion ne
        # fermait que les lectures de secours plus bas.
        if _is_annex_page(page_text):
            return []
        header_text = page_text[:300]
        # Étape 75 : la déclaration explicite d'unité, où
        # qu'elle soit sur la page, prime sur la lecture des
        # 300 premiers caractères ; deux échelles déclarées =
        # pas d'unité de contexte du tout (voir
        # _page_unit_declaration).
        declared_unit, unit_ambiguous = _page_unit_declaration(page_text)
        if declared_unit:
            context_unit = declared_unit
        elif unit_ambiguous:
            context_unit = None
        else:
            context_unit, _ = detect_unit(header_text)
        statement_page = _is_statement_page(page_text)
        # Étape 29 : l'unité de page ne sert qu'à donner l'ÉCHELLE
        # des tableaux d'argent de la page (milliers, millions…).
        # Un « % » lu dans les premiers caractères ne doit jamais
        # devenir l'unité de toute la page : cas réel CIH 2021
        # p.28 — la page contient AUSSI le tableau « périmètre de
        # consolidation » dont les colonnes « % intérêts /
        # % contrôle » empoisonnaient le tableau sectoriel voisin
        # (résultat net stocké avec l'unité « % », confiance 1,00).
        if context_unit not in ("MAD", "KMAD", "MMAD", "BMMAD"):
            context_unit = None

        tables = page.extract_tables()
        results = self._metrics_from_tables(
            tables, page_idx, page_text, context_unit, "table",
            statement_page, allowed_fields=allowed_fields)
        if results and statement_page and not _is_spread_page(page):
            # Étape 77 : tableau INCOMPLET — la grille
            # pdfplumber peut couper la dernière colonne
            # d'années (état de résultat IAM : 2024 hors
            # grille, seul le compte social répondait pour
            # 2024). La lecture en lignes complète les
            # (indicateur, année) ABSENTS des tableaux, sans
            # jamais écraser une lecture de tableau.
            line_results = self._metrics_from_lines(
                page_text, page_idx, context_unit, statement_page,
                allowed_fields=allowed_fields)
            if len(line_results) >= 3:
                have = {(m.normalized_name, m.year) for m in results}
                results = results + [
                    m for m in line_results
                    if (m.normalized_name, m.year) not in have
                ]
        if not results and statement_page \
                and not _is_spread_page(page):
            # Étape 45 : la page n'a donné AUCUN indicateur avec
            # la stratégie « lignes » — cas réel : le compte de
            # résultat consolidé IFRS de COSUMAR 2022 (p.88), sans
            # grille dessinée exploitable, lu à 0 indicateur
            # alors que la page porte le chiffre d'affaires
            # (10 432,9). On réessaie avec la stratégie « texte »
            # (alignement des mots) : elle ne sert QUE sur les
            # pages à zéro — jamais elle ne remplace une lecture
            # qui marche — et ses lignes passent les mêmes gardes
            # (vocabulaire, confiance, valeurs monstres).
            # Étape 50 : la lecture des LIGNES de texte passe
            # AVANT les tableaux-texte. Le texte de la page est
            # mot pour mot celui du rapport (« Chiffre
            # d'affaires 5 7 507,6 9 645,2 »), sans géométrie
            # de colonnes à deviner ; la stratégie texte, elle,
            # peut décaler une colonne d'années (cas réel :
            # bilan Managem — le résultat net « 2023 » servi
            # était la valeur 2022). Les tableaux-texte restent
            # le repli si les lignes ne donnent pas une famille.
            line_results = self._metrics_from_lines(
                page_text, page_idx, context_unit, statement_page,
                allowed_fields=allowed_fields)
            if len(line_results) >= 3:
                results = line_results
            if not results:
                try:
                    text_tables = page.extract_tables(table_settings={
                        "vertical_strategy": "text",
                        "horizontal_strategy": "text",
                    })
                except Exception:
                    text_tables = None
                if text_tables:
                    fallback = self._metrics_from_tables(
                        text_tables, page_idx, page_text, context_unit,
                        "text_pattern", statement_page,
                        allowed_fields=allowed_fields)
                    # Garde-fou densité : un vrai état donne une
                    # famille de chiffres, pas un nombre isolé.
                    if len(fallback) >= 3:
                        results = fallback
        return results

    def _metrics_from_tables(self, tables, page_idx, page_text,
                             context_unit, method,
                             statement_page=False,
                             allowed_fields=None):
        """Analyse une liste de tableaux d'une page et renvoie
        les indicateurs qui passent le seuil de confiance."""
        results: list[ExtractedMetric] = []
        if not tables:
            return results

        for table in tables:
            if not table or len(table) < 2:
                continue

            analysis = analyze_table(
                table, page=page_idx, context_unit=context_unit,
                allowed_fields=allowed_fields)
            if not analysis.metrics:
                continue

            for cell in analysis.metrics:
                if cell.parsed.value is None:
                    continue

                conf = calculate_confidence(
                    metric_name=cell.normalized_name,
                    year=cell.year,
                    value=cell.parsed.value,
                    unit=cell.parsed.unit,
                    from_table=True,
                )

                if conf < self.confidence_threshold:
                    if self.debug:
                        logger.debug(
                            "Skipping low-confidence: %s %d = %s (conf=%.2f)",
                            cell.normalized_name, cell.year, cell.raw_value, conf
                        )
                    continue

                # Source context: first 200 chars of page text as context
                source_snippet = page_text[:200].replace("\n", " ") if page_text else None

                results.append(ExtractedMetric(
                    metric_name=cell.metric_name,
                    normalized_name=cell.normalized_name,
                    metric_category=cell.metric_category,
                    statement_type=cell.statement_type,
                    year=cell.year,
                    raw_value=cell.raw_value,
                    value=cell.parsed.value,
                    unit=cell.parsed.unit or analysis.unit,
                    currency="MAD",
                    source_page=page_idx,
                    source_text=source_snippet,
                    confidence=conf,
                    extraction_method=method,
                    from_statement_page=statement_page,
                    parent_field=cell.parent_field,
                ))

        return results

    def _metrics_from_lines(self, page_text, page_idx,
                            context_unit, statement_page=False,
                            allowed_fields=None):
        """Étape 50 — lire un état directement dans ses lignes
        de texte : « Libellé [note] valeur N valeur N-1 ».
        Les années viennent de l'en-tête de la page (dates
        « 31-déc.-23 » ou années nues ; une seule année lue =
        l'année et sa précédente, la présentation habituelle).
        Chaque ligne doit SE TERMINER par ses nombres ; le
        petit entier seul juste avant eux est le numéro de
        note, pas une valeur. Même vocabulaire, même note de
        confiance (sans le point « vient d'un tableau »), même
        seuil, même garde densité que les autres lectures."""
        results: list[ExtractedMetric] = []
        lines = (page_text or "").split("\n")
        years, header_idx = _line_header_years(lines)
        if years is None:
            return results
        # Étape 84 : l'en-tête imprimait-il vraiment toutes
        # ses années, ou la paire [N, N-1] est-elle inventée
        # depuis une seule année lue ? Dans le premier cas,
        # une ligne qui ne finit que par UN nombre (alors que
        # l'en-tête a deux colonnes) est ambiguë : cellule
        # courante vide et comparative remplie, ou l'inverse
        # — impossible à trancher, ligne sautée plutôt que
        # comparative servie comme année courante (cas
        # COSUMAR 2021). Paire inventée : l'état n'a qu'une
        # colonne imprimée, le nombre unique est l'année N.
        explicit_years = len(_years_on_line(lines[header_idx]))
        last_parent = None
        for line in lines[header_idx + 1:]:
            stripped = line.strip().lstrip("•·- ").strip()
            if len(stripped) < 8:
                continue
            matches = list(_LINE_NUM_RE.finditer(stripped))
            if not matches or matches[-1].end() < len(stripped):
                continue
            tail = [matches[-1]]
            for m in reversed(matches[:-1]):
                gap = stripped[m.end():tail[0].start()]
                if gap.strip() or len(gap) > 3:
                    break
                tail.insert(0, m)
            # Le numéro de note : un petit entier seul, sans
            # virgule ni parenthèses, juste avant les valeurs.
            # Le libellé se coupe AVANT lui.
            label_end = tail[0].start()
            if len(tail) == len(years) + 1 and \
                    re.fullmatch(r"\d{1,2}", tail[0].group()) and \
                    int(tail[0].group()) <= 99:
                tail = tail[1:]
            if not 1 <= len(tail) <= len(years):
                continue
            raw_values = [m.group() for m in tail]
            if explicit_years >= 2 and len(tail) != len(years):
                # Étape 85 : colonnes entières groupées
                # fusionnées (« 1 000 000 900 000 ») — séparation
                # seulement si unique (voir _split_merged_values).
                split = (
                    _split_merged_values(tail[0].group(),
                                         len(years))
                    if len(tail) == 1 else None
                )
                if split is None:
                    continue
                raw_values = split
            label = stripped[:label_end].strip(" :")
            if not 3 <= len(label) <= 70:
                continue
            normalized = normalize_metric_name(
                label, allowed=allowed_fields)
            if normalized is None:
                continue
            normalized, parent_field = remap_dont_line(
                label, last_parent, normalized)
            if normalized in ("consolidated_reserves",
                              "oci_equity", "net_income"):
                last_parent = normalized
            category, statement = classify_metric(normalized)
            for raw_value, yr in zip(raw_values, years):
                value = parse_number(raw_value)
                if value is None:
                    continue
                if normalized in TEMPLATE_EXPENSE_FIELDS and value < 0:
                    value = abs(value)
                conf = calculate_confidence(
                    metric_name=normalized, year=yr, value=value,
                    unit=context_unit, from_table=False)
                if conf < self.confidence_threshold:
                    continue
                results.append(ExtractedMetric(
                    metric_name=label,
                    normalized_name=normalized,
                    metric_category=category,
                    statement_type=statement,
                    year=yr,
                    raw_value=raw_value,
                    value=value,
                    unit=context_unit,
                    currency="MAD",
                    source_page=page_idx,
                    source_text=page_text[:200].replace("\n", " "),
                    confidence=conf,
                    extraction_method="text_pattern",
                    from_statement_page=statement_page,
                    parent_field=parent_field,
                ))
        return results

    def _deduplicate(self, metrics: list[ExtractedMetric]) -> list[ExtractedMetric]:
        """Dédoublonne : pour un même (indicateur, année, état),
        seule la meilleure lecture survit. Ordre des critères :
        1. Étape 75 — une vraie valeur bat un ZÉRO FANTÔME
           (cellule vide lue 0), quelle que soit la confiance :
           equity = 0 à 1,00 écrasait les vrais capitaux
           propres à 0,85. Un zéro seul survit (absence de
           concurrente = on garde ce qui est imprimé).
        2. la confiance ;
        3. Étape 75 — à confiance égale, la page d'ÉTAT bat
           le rapport d'activité : le segment/trimestre lu en
           premier à 1,00 gardait la place du total du CPC,
           lui aussi à 1,00 (CA IAM 2023 : 4 794 contre
           ≈ 36 000) ;
        4. Étape 50 — à note égale, une lecture dont
           l'échelle est CONNUE bat une lecture sans unité
           (cas réel : le vrai CA de Managem en millions
           contre un montant d'annexe sans unité, tous deux
           notés 0,85)."""
        best: dict[tuple, ExtractedMetric] = {}
        money = ("MAD", "KMAD", "MMAD", "BMMAD")

        def _wins(m: ExtractedMetric, existing: ExtractedMetric) -> bool:
            # Étape 94 : un signe impossible ne gagne jamais
            # l'arbitrage. Avant, une ligne négative interdite
            # lue en annexe à confiance 1,00 écrasait le vrai
            # poste positif du bilan, puis partait en
            # quarantaine de signe (Étape 93) — les deux
            # lectures étaient perdues. Même règle pour les
            # capitaux propres à scope égal : la ligne de
            # variation négative ne bat pas le stock positif
            # du bilan (le stock négatif vrai, sans concurrent
            # positif, survit et sera jugé au serving contre
            # le total de l'actif).
            if m.value is not None and existing.value is not None:
                if m.normalized_name in NEVER_NEGATIVE or \
                        m.normalized_name == "equity":
                    m_neg = float(m.value) < 0
                    e_neg = float(existing.value) < 0
                    if m_neg != e_neg:
                        return e_neg
            if bool(m.value) != bool(existing.value):
                return bool(m.value)
            # Étape 77 : le périmètre consolidé bat le social,
            # même lu en lignes (0,85) contre un tableau social
            # propre (1,00) — c'est le chiffre du groupe que
            # l'utilisateur demande. Garde : la lecture
            # consolidée doit être au moins correcte (0,7).
            if m.consolidated != existing.consolidated:
                winner = m if m.consolidated else existing
                if winner.confidence >= 0.7:
                    return m.consolidated
            if m.confidence != existing.confidence:
                return m.confidence > existing.confidence
            if m.from_statement_page != existing.from_statement_page:
                return m.from_statement_page
            return existing.unit not in money and m.unit in money

        for m in metrics:
            # Étape 82 : la clé porte le scope — consolidé et
            # social coexistent (chacun jugé par ses identités,
            # le picker sert le consolidé). À scope égal,
            # l'arbitrage historique est inchangé.
            key = (m.normalized_name, m.year, m.statement_type,
                   getattr(m, "scope", "inconnu") or "inconnu")
            existing = best.get(key)
            if existing is None or _wins(m, existing):
                best[key] = m
        return list(best.values())

    def _build_statements(
        self, metrics: list[ExtractedMetric]
    ) -> dict[str, ExtractedStatement]:
        """Regroupe les indicateurs en états structurés
        (résultat / bilan / flux, par année) et fait passer
        chaque état au validateur comptable."""
        statements: dict[str, ExtractedStatement] = {}

        # Group by (statement_type, year, scope) — Étape 82 :
        # consolidé et social ne se mélangent plus dans les
        # tables larges ; la quarantaine n'y entre pas.
        groups: dict[tuple, list[ExtractedMetric]] = {}
        for m in metrics:
            if getattr(m, "quarantined", False):
                continue
            key = (m.statement_type, m.year,
                   getattr(m, "scope", "inconnu") or "inconnu")
            groups.setdefault(key, []).append(m)
        # Un état large par (type, année) : le meilleur scope.
        _scope_rank = {"consolide": 2, "inconnu": 1, "social": 0}
        best_group: dict[tuple, tuple] = {}
        for key in groups:
            base = key[:2]
            if (base not in best_group
                    or _scope_rank.get(key[2], 1)
                    > _scope_rank.get(best_group[base][2], 1)):
                best_group[base] = key
        groups = {k: groups[k] for k in best_group.values()}

        # Map normalized_name → statement field name
        _FIELD_MAP = {
            # Income statement
            "revenue":               "revenue",
            "net_banking_income":    "net_banking_income",
            "gross_profit":          "gross_profit",
            "operating_income":      "operating_income",
            "ebitda":                "ebitda",
            "finance_result":        "finance_result",
            "profit_before_tax":     "profit_before_tax",
            "income_tax":            "income_tax",
            "net_income":            "net_income",
            "net_income_group_share":"net_income_group_share",
            "minority_interests":    "minority_interests",
            # Balance sheet
            "total_assets":          "total_assets",
            "current_assets":        "current_assets",
            "non_current_assets":    "non_current_assets",
            "cash":                  "cash",
            "receivables":           "receivables",
            "inventory":             "inventory",
            "total_liabilities":     "total_liabilities",
            "current_liabilities":   "current_liabilities",
            "non_current_liabilities":"non_current_liabilities",
            "debt":                  "debt",
            "equity":                "equity",
            # Cash flow
            "operating_cash_flow":   "operating_cash_flow",
            "investing_cash_flow":   "investing_cash_flow",
            "financing_cash_flow":   "financing_cash_flow",
            "capex":                 "capex",
            "free_cash_flow":        "free_cash_flow",
            "net_change_in_cash":    "net_change_in_cash",
        }

        for (stmt_type, year, _scope), group in groups.items():
            key = f"{stmt_type}_{year}"
            unit = next((m.unit for m in group if m.unit), None)
            avg_conf = sum(m.confidence for m in group) / len(group)
            source_page = min((m.source_page for m in group if m.source_page), default=None)

            fields: dict[str, Optional[float]] = {}
            for m in group:
                field_name = _FIELD_MAP.get(m.normalized_name)
                if field_name:
                    fields[field_name] = m.value

            stmt = ExtractedStatement(
                statement_type=stmt_type,
                year=year,
                unit=unit,
                source_page=source_page,
                confidence=avg_conf,
                fields=fields,
            )

            # Validation
            if stmt_type == "balance_sheet":
                val = validate_balance_sheet(
                    fields.get("total_assets"),
                    fields.get("total_liabilities"),
                    fields.get("equity"),
                )
                stmt.warnings = val.warnings

            elif stmt_type == "income_statement":
                val = validate_income_statement(
                    fields.get("revenue") or fields.get("net_banking_income"),
                    fields.get("net_income"),
                    fields.get("gross_profit"),
                )
                stmt.warnings = val.warnings

            statements[key] = stmt

        return statements

    def _compute_quality(self, metrics: list[ExtractedMetric], page_count: int) -> float:
        """Note de qualité du rapport entier, entre 0 et 1 :
        confiance moyenne (60 %) + couverture (40 %)."""
        if not metrics:
            return 0.0
        avg_conf = sum(m.confidence for m in metrics) / len(metrics)
        n_distinct = len({m.normalized_name for m in metrics})
        coverage = min(1.0, n_distinct / 10)   # 10 distinct metrics → full coverage
        return round((avg_conf * 0.6 + coverage * 0.4), 4)

    @staticmethod
    def _hash_file(path: Path) -> str:
        if not path.exists():
            return ""
        sha = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                sha.update(chunk)
        return sha.hexdigest()
