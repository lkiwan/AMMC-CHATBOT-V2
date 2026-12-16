"""Dividendes et nombre d'actions — les chemins spéciaux
(Étape 82, Phase 2 du plan gabarits).

Le dividende ne vit pas dans les états de synthèse : il est
voté en assemblée générale (résolution d'affectation du
résultat), proposé dans le rapport de gestion, et le total
versé apparaît dans les variations des capitaux propres /
le tableau de flux. Piège temporel (rapport expert) : le
dividende de l'exercice 2024 est voté et payé en 2025 ; un
total VERSÉ pendant l'exercice N est le dividende de
l'exercice N-1. Chaque événement porte donc son exercice
d'origine ET, quand elle est imprimée, sa date de paiement.

Ordre de fiabilité : résolution AGO > proposition du rapport
de gestion > total versé (variations CP / flux). L'avis de
détachement Bourse est une source externe (phase marché).

Le nombre d'actions vit dans l'annexe capital / le rapport
de gestion : « capital composé de X actions de Y dirhams »,
« nombre d'actions : X », actions autodétenues, moyenne
pondérée IAS 33. C'est le dénominateur du BPA.

Tout est regex sur le texte des pages qui parlent de
dividende/actions — aucun chiffre deviné : un motif qui ne
matche pas ne produit rien, l'absence honnête répondra.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Optional

from .vocabulary import _fold

_MONTHS = {
    "janvier": 1, "fevrier": 2, "mars": 3, "avril": 4,
    "mai": 5, "juin": 6, "juillet": 7, "aout": 8,
    "septembre": 9, "octobre": 10, "novembre": 11,
    "decembre": 12,
}

_NUM = r"\d{1,3}(?:[ .]\d{3})*(?:,\d+)?|\d+(?:,\d+)?"
_DATE_FR = (
    r"(\d{1,2})\s+(janvier|fevrier|mars|avril|mai|juin|juillet|"
    r"aout|septembre|octobre|novembre|decembre)\s+(20\d{2})"
)


@dataclass
class ExtractedDividend:
    fiscal_year: Optional[int]  # None -> l'appelant tranche
    dps_mad: Optional[float] = None
    total_mad: Optional[float] = None
    payment_date: Optional[date] = None
    detachment_date: Optional[date] = None
    source_kind: str = "rapport_gestion"
    source_page: Optional[int] = None
    confidence: float = 0.7
    # True : le texte parle d'un versement pendant l'exercice
    # du rapport -> exercice d'origine = année du rapport - 1.
    paid_in_report_year: bool = False


@dataclass
class ExtractedShares:
    shares_end: Optional[int] = None
    shares_weighted_avg: Optional[int] = None
    treasury_shares: Optional[int] = None
    nominal_mad: Optional[float] = None
    source_page: Optional[int] = None
    confidence: float = 0.7


def _parse_fr_number(text: str) -> Optional[float]:
    cleaned = text.replace(" ", "").replace(".", "").replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return None


def _parse_fr_date(day: str, month: str, year: str) -> Optional[date]:
    try:
        return date(int(year), _MONTHS[month], int(day))
    except (KeyError, ValueError):
        return None


def _scale(word: Optional[str]) -> float:
    return {
        "milliers": 1_000.0,
        "millions": 1_000_000.0,
        "milliards": 1_000_000_000.0,
    }.get(word or "", 1.0)


def extract_dividends_from_text(
    page_text: str, page_idx: int,
) -> list[ExtractedDividend]:
    """Les dividendes énoncés sur une page. Motifs, du plus
    fiable au moins fiable ; chaque événement dit sa source."""
    folded = _fold(page_text)
    if "dividende" not in folded and "dividend" not in folded:
        return []
    events: list[ExtractedDividend] = []

    is_ago = any(marker in folded for marker in (
        "affectation du resultat", "assemblee generale",
        "resolution",
    ))
    source_kind = "ago" if is_ago else "rapport_gestion"
    confidence = 0.9 if is_ago else 0.75

    # Dates de paiement / détachement imprimées sur la page.
    payment_date = None
    detachment_date = None
    for m in re.finditer(
            r"(mise en paiement|paiement|detachement|"
            r"date de detachement)[^.]{0,60}?" + _DATE_FR, folded):
        parsed = _parse_fr_date(m.group(2), m.group(3), m.group(4))
        if "detachement" in m.group(1):
            detachment_date = detachment_date or parsed
        else:
            payment_date = payment_date or parsed

    # DPS : « dividende de 12,50 dirhams par action »,
    # « dividende unitaire de 12,50 MAD », « DPS : 12,50 ».
    dps_patterns = (
        r"dividende (?:unitaire |par action )?(?:de |: )?(" + _NUM +
        r")\s*(?:dirhams|mad|dh)\s*par action",
        r"dividende unitaire (?:de |: )?(" + _NUM +
        r")\s*(?:dirhams|mad|dh)?",
        r"dividende par action (?:de |: )?(" + _NUM +
        r")\s*(?:dirhams|mad|dh)?",
    )
    for pattern in dps_patterns:
        for m in re.finditer(pattern, folded):
            dps = _parse_fr_number(m.group(1))
            if dps is None or dps <= 0 or dps > 100_000:
                continue
            fiscal = _fiscal_year_near(folded, m.start())
            events.append(ExtractedDividend(
                fiscal_year=fiscal, dps_mad=dps,
                payment_date=payment_date,
                detachment_date=detachment_date,
                source_kind=source_kind, source_page=page_idx,
                confidence=confidence,
            ))

    # Total : « dividende global de 1 234 millions de
    # dirhams », « distribution d'un dividende de X MDH »,
    # « dividendes versés : X milliers de dirhams ».
    total_patterns = (
        (r"dividende (?:global|total) (?:de |: )?(" + _NUM +
         r")\s*(milliers|millions|milliards)?\s*(?:de )?"
         r"(?:dirhams|mad|dh|mdh|kdh)", False),
        (r"distribution d un dividende (?:global )?(?:de )?(" +
         _NUM + r")\s*(milliers|millions|milliards)?\s*(?:de )?"
         r"(?:dirhams|mad|dh|mdh|kdh)", False),
        (r"dividendes verses (?:de |: )?(" + _NUM +
         r")\s*(milliers|millions|milliards)?\s*(?:de )?"
         r"(?:dirhams|mad|dh|mdh|kdh)", True),
    )
    for pattern, paid in total_patterns:
        for m in re.finditer(pattern, folded):
            amount = _parse_fr_number(m.group(1))
            if amount is None or amount <= 0:
                continue
            total = amount * _scale(m.group(2))
            if m.group(0).endswith("mdh"):
                total = amount * 1_000_000.0
            elif m.group(0).endswith("kdh"):
                total = amount * 1_000.0
            fiscal = _fiscal_year_near(folded, m.start())
            events.append(ExtractedDividend(
                fiscal_year=fiscal, total_mad=total,
                payment_date=payment_date,
                detachment_date=detachment_date,
                source_kind=("variations_cp" if paid
                             else source_kind),
                source_page=page_idx,
                confidence=0.85 if paid else confidence,
                paid_in_report_year=paid,
            ))

    # Déduplication sur la page : même (exercice, DPS, total).
    seen = set()
    unique = []
    for e in events:
        key = (e.fiscal_year, e.dps_mad, e.total_mad,
               e.source_kind)
        if key not in seen:
            seen.add(key)
            unique.append(e)
    return unique


def _fiscal_year_near(folded: str, pos: int) -> Optional[int]:
    """« au titre de l'exercice 2024 » près du motif (fenêtre
    ±220 caractères) — l'exercice d'origine explicite."""
    window = folded[max(0, pos - 220):pos + 220]
    m = re.search(r"exercice (20\d{2})", window)
    if m:
        return int(m.group(1))
    m = re.search(r"au titre de (20\d{2})", window)
    return int(m.group(1)) if m else None


def extract_shares_from_text(
    page_text: str, page_idx: int,
) -> Optional[ExtractedShares]:
    """Le nombre d'actions énoncé sur une page, ou None."""
    folded = _fold(page_text)
    if "actions" not in folded:
        return None
    shares = ExtractedShares(source_page=page_idx)

    # « capital ... composé de 123 456 789 actions de 10
    # dirhams » / « divisé en X actions d'une valeur nominale
    # de Y dirhams ».
    m = re.search(
        r"(?:compose de|divise en|represente par)\s+(" + _NUM +
        r")\s+actions(?:\s+d une valeur nominale de|\s+de)?\s*(" +
        _NUM + r")?\s*(?:dirhams|mad|dh)?",
        folded,
    )
    if m:
        count = _parse_fr_number(m.group(1))
        if count and count >= 1_000:
            shares.shares_end = int(count)
            shares.confidence = 0.9
        if m.group(2):
            nominal = _parse_fr_number(m.group(2))
            if nominal and 0 < nominal <= 100_000:
                shares.nominal_mad = nominal

    if shares.shares_end is None:
        m = re.search(
            r"nombre (?:total )?d actions(?:\s+en circulation)?"
            r"\s*(?::|de)?\s*(" + _NUM + r")",
            folded,
        )
        if m:
            count = _parse_fr_number(m.group(1))
            if count and count >= 1_000:
                shares.shares_end = int(count)
                shares.confidence = 0.85

    m = re.search(
        r"nombre moyen pondere d actions\s*(?::|de)?\s*(" +
        _NUM + r")",
        folded,
    )
    if m:
        count = _parse_fr_number(m.group(1))
        if count and count >= 1_000:
            shares.shares_weighted_avg = int(count)

    m = re.search(
        r"(" + _NUM + r")\s+actions autodetenues|"
        r"actions autodetenues\s*(?::|de)?\s*(" + _NUM + r")",
        folded,
    )
    if m:
        count = _parse_fr_number(m.group(1) or m.group(2))
        if count and count > 0:
            shares.treasury_shares = int(count)

    if shares.nominal_mad is None:
        m = re.search(
            r"valeur nominale (?:de |: )?(" + _NUM +
            r")\s*(?:dirhams|mad|dh)",
            folded,
        )
        if m:
            nominal = _parse_fr_number(m.group(1))
            if nominal and 0 < nominal <= 100_000:
                shares.nominal_mad = nominal

    if (shares.shares_end is None
            and shares.shares_weighted_avg is None
            and shares.treasury_shares is None):
        return None
    return shares
