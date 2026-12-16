"""Le traducteur de nombres — du texte d'un tableau vers un nombre
propre, en dirhams.

Le problème : dans les rapports, un montant est un TEXTE écrit à la
française, avec une unité quelque part : « 1 245,50 MDH »,
« (250) », « 12,5 % »… La base, elle, veut un nombre, toujours dans
la même unité : le dirham.

Ce fichier fait trois travaux :
1. detect_unit — trouver l'unité dans un texte et son multiplicateur
   (MDH = millions -> x 1 000 000 ; milliers -> x 1 000 ; dirhams
   -> x 1 ; les % sont à part).
2. parse_number — lire un nombre au format français : l'espace ou
   le point séparent les milliers, la virgule est le point décimal,
   et entre parenthèses veut dire NÉGATIF en comptabilité.
3. parse_value_with_unit — le tout ensemble : valeur + unité +
   signe + un premier score de confiance, rendus dans une petite
   fiche (ParsedValue) dont la propriété value_in_mad donne
   directement le montant en dirhams.

Un texte qui n'est pas un nombre (« N/A », « — », « néant »…)
donne None : pas de nombre, jamais un zéro inventé.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional


# ── Le registre des unités : chaque écriture -> (unité propre, multiplicateur) ─────────────────────────────────────────────────────────────

# Maps variant → (canonical_unit, multiplier_to_MAD)
# multiplier_to_MAD: multiply value by this to get MAD
_UNIT_REGISTRY: dict[str, tuple[str, float]] = {
    # MAD / DH
    "mad":    ("MAD",   1.0),
    "dh":     ("MAD",   1.0),
    "dhs":    ("MAD",   1.0),
    "dirham": ("MAD",   1.0),
    "dirhams": ("MAD",  1.0),
    # Thousands
    "kdh":    ("KMAD",  1_000.0),
    "kmad":   ("KMAD",  1_000.0),
    "k mad":  ("KMAD",  1_000.0),
    "k dh":   ("KMAD",  1_000.0),
    "millier": ("KMAD", 1_000.0),
    "milliers": ("KMAD",1_000.0),
    "milliers de dirhams": ("KMAD", 1_000.0),
    "milliers de mad": ("KMAD", 1_000.0),
    "kmdh":   ("KMAD",  1_000.0),
    "k.dh":   ("KMAD",  1_000.0),
    # Étape 75 : formes réelles qui tombaient sur une unité
    # 1 000 à 1 000 000 de fois trop petite par correspondance
    # partielle — « MDhs » contient « dhs » (MAD) et « BMMAD »
    # contient « mmad » (MMAD) : l'abréviation complète doit
    # exister dans le registre pour gagner.
    "kdhs":   ("KMAD",  1_000.0),
    "milliers de dh": ("KMAD", 1_000.0),
    "milliers dh": ("KMAD", 1_000.0),
    "millier de dirhams": ("KMAD", 1_000.0),
    # Millions
    "mdh":    ("MMAD",  1_000_000.0),
    "mmad":   ("MMAD",  1_000_000.0),
    "m mad":  ("MMAD",  1_000_000.0),
    "m dh":   ("MMAD",  1_000_000.0),
    "m.dh":   ("MMAD",  1_000_000.0),
    "mmdh":   ("MMAD",  1_000_000.0),
    "million": ("MMAD", 1_000_000.0),
    "millions": ("MMAD",1_000_000.0),
    "millions de dirhams": ("MMAD", 1_000_000.0),
    "millions de mad": ("MMAD",     1_000_000.0),
    "millions mad": ("MMAD",        1_000_000.0),
    "mio":    ("MMAD",  1_000_000.0),
    "mio dh": ("MMAD",  1_000_000.0),
    "mdhs":   ("MMAD",  1_000_000.0),
    "millions de dh": ("MMAD", 1_000_000.0),
    "millions dh": ("MMAD", 1_000_000.0),
    "million de dirhams": ("MMAD", 1_000_000.0),
    # Billions
    "bmdh":   ("BMMAD", 1_000_000_000.0),
    "bmmad":  ("BMMAD", 1_000_000_000.0),
    "milliards de dh": ("BMMAD", 1_000_000_000.0),
    "milliards dh": ("BMMAD", 1_000_000_000.0),
    "milliard de dirhams": ("BMMAD", 1_000_000_000.0),
    "milliard": ("BMMAD", 1_000_000_000.0),
    "milliards": ("BMMAD",1_000_000_000.0),
    "milliards de dirhams": ("BMMAD", 1_000_000_000.0),
    "milliards de mad": ("BMMAD",     1_000_000_000.0),
    "md":     ("BMMAD", 1_000_000_000.0),
    # Percentages — not a MAD unit, handled separately
    "%":      ("%",     1.0),
    "pct":    ("%",     1.0),
    "pc":     ("%",     1.0),
}

# Sorted by length descending for greedy matching
_UNIT_PATTERNS = sorted(_UNIT_REGISTRY.keys(), key=len, reverse=True)


@dataclass
class ParsedValue:
    raw_text: str
    value: Optional[float]
    unit: Optional[str]       # canonical unit (MMAD, KMAD, MAD, %)
    multiplier: float         # to convert value → base MAD (1.0 if unit=MAD or %)
    is_negative: bool
    is_percentage: bool
    confidence: float = 1.0
    notes: list[str] = field(default_factory=list)

    @property
    def value_in_mad(self) -> Optional[float]:
        if self.value is None or self.is_percentage:
            return None
        return self.value * self.multiplier


def detect_unit(text: str) -> tuple[str | None, float]:
    """Trouve l'unité dans un texte. Rend (unité propre, multiplicateur
    vers le dirham), ou (None, 1.0) si aucune unité n'est trouvée.
    Les unités sont essayées de la plus longue à la plus courte,
    pour que « millions de dirhams » gagne sur « dirhams »."""
    normalized = " ".join(text.lower().split())
    for pat in _UNIT_PATTERNS:
        # Étape 75 : correspondance en MOT ENTIER pour les
        # motifs alphabétiques. La recherche par contenu
        # trouvait « dh » dans « adhésion » (unité MAD
        # inventée) et « dhs » dans « MDhs » avant « mdh »
        # (millions lus comme des dirhams). Un chiffre collé
        # devant reste accepté (« 1245MDH ») : seule une
        # LETTRE voisine disqualifie.
        if pat[0].isalpha():
            hit = re.search(
                rf"(?<![a-z]){re.escape(pat)}(?![a-z])", normalized)
        else:
            hit = pat in normalized
        if hit:
            canonical, multiplier = _UNIT_REGISTRY[pat]
            return canonical, multiplier
    return None, 1.0


def parse_number(text: str) -> Optional[float]:
    """Lit un nombre écrit à la française et rend un nombre propre.

    Exemples :
      "1 245"        -> 1245.0
      "1 245,50"     -> 1245.50
      "1.245,50"     -> 1245.50
      "1.245.500"    -> 1245500.0
      "17.236.165.00" -> 17236165.0 (le dernier point est la
                          décimale : la virgule du PDF a été lue
                          comme un point — groupes de 3, puis 2)
      "944.871"      -> 944871.0  (point des milliers français :
                          un groupe de 3, partie entière courte)
      "0.125"        -> 0.125     (mais un « 0 » devant = décimale)
      "(125)"        -> -125.0   (parenthèses = négatif)
      "-125"         -> -125.0
      "N/A", "—"     -> None     (pas un nombre)
    La difficulté : décider si le point et la virgule sont des
    milliers ou des décimales. La fonction compte les points et
    les virgules et applique la règle du format trouvé."""
    if not text:
        return None

    original = text
    # Étape 75 : les espaces insécables des PDF (U+00A0,
    # U+202F, U+2009) sont des séparateurs de milliers comme
    # l'espace ordinaire — sans cette normalisation,
    # « 1\u00a0245 » rendait None et le chiffre était perdu.
    text = re.sub(r"[\u00a0\u202f\u2009]", " ", text).strip()

    # Reject non-numeric placeholders
    _NULLISH = {"n/a", "na", "—", "-", "–", "néant", "nd", "ns", "/", "...", "nc", "non communiqué"}
    if text.lower() in _NULLISH:
        return None

    # Strip surrounding whitespace and footnote markers (e.g. "1 245 (1)")
    text = re.sub(r"\s*\([^)0-9-]+\)\s*$", "", text)   # remove "(note)" at end
    text = re.sub(r"\*+\s*$", "", text)                  # remove trailing *
    text = text.strip()

    # Handle parenthetical negatives: "(1 245)" → -1245
    negative_parens = False
    if text.startswith("(") and text.endswith(")"):
        text = text[1:-1].strip()
        negative_parens = True

    # Handle explicit minus
    negative_sign = text.startswith("-")
    if negative_sign:
        text = text[1:].strip()

    # Strip trailing unit text (MDH etc.)
    text = re.sub(
        r"(?i)\s*(milliards?|millions?|milliers?|mdh|mmad|kdh|kmad|mad|dh|%|pct|mio)\s*$",
        "", text
    ).strip()

    if not text:
        return None

    # Now we have a bare number possibly with French formatting
    # Determine thousands separator vs decimal separator:
    # French: "1 245,50" or "1.245,50" (dot = thousands, comma = decimal)
    # International: "1,245.50" (comma = thousands, dot = decimal)

    # Étape 75 : deux nombres COLLÉS dans une cellule ne sont
    # pas un nombre. Cas réels de la batterie du 16 décembre :
    # deux colonnes fusionnées par pdfplumber (« 36 000 34 500 »
    # lu 3600034500, « 1 245,50 987,30 » lu 12455098730) —
    # servis ensuite comme des montants. Un nombre français
    # imprimé groupe ses milliers par 3 exactement ; tout
    # groupe d'une autre taille signe la fusion de deux
    # valeurs, et on rend None (absence honnête) plutôt qu'un
    # monstre. La forme anglaise à virgules de milliers
    # (« 1,245,678.50 ») reste acceptée telle quelle.
    if text.count(",") >= 2 and not re.fullmatch(
            r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", text):
        return None
    if " " in text:
        groups = text.split(" ")
        grouping_ok = (
            re.fullmatch(r"\d{1,3}(?:\.\d{3})*", groups[0]) is not None
            and all(re.fullmatch(r"\d{3}", g) for g in groups[1:-1])
            and re.fullmatch(r"\d{3}(?:[.,]\d+)?", groups[-1]) is not None
        )
        if not grouping_ok:
            return None

    # Count dots and commas
    n_dots = text.count(".")
    n_commas = text.count(",")

    try:
        if n_commas == 1 and n_dots == 0:
            # "1 245,50" or "1245,50" — comma is decimal
            text = text.replace(" ", "").replace(",", ".")
        elif n_dots >= 1 and n_commas == 1:
            # "1.245,50" or "1.245.500" with comma
            # Comma is decimal, dots are thousands
            text = text.replace(" ", "").replace(".", "").replace(",", ".")
        elif n_dots >= 2 and n_commas == 0:
            # "1.245.500" — dots are thousands.
            # MAIS "17.236.165.00" : groupes de 3 chiffres puis un
            # dernier groupe de 2 — le dernier point est en réalité
            # la décimale (la virgule du document lue comme un point
            # par pdfplumber). Sans ce cas, la valeur sortait x100.
            parts = text.replace(" ", "").split(".")
            if len(parts[-1]) == 2 and all(len(p) == 3 for p in parts[1:-1]):
                text = "".join(parts[:-1]) + "." + parts[-1]
            else:
                text = text.replace(" ", "").replace(".", "")
        elif n_dots == 1 and n_commas == 0:
            # "1245.50" — le point est la décimale.
            # MAIS "944.871" dans un document français = 944 871 :
            # point des milliers (groupe de 3 après le point, partie
            # entière courte, jamais « 0 » — « 0.125 » reste une
            # décimale). Sans ce cas, un capital écrit 944.871 dans
            # un tableau en milliers sortait 1000 fois trop petit.
            compact = text.replace(" ", "")
            head, _, tail = compact.partition(".")
            if (
                len(tail) == 3
                and 1 <= len(head) <= 3
                and not head.startswith("0")
            ):
                text = compact.replace(".", "")
            else:
                text = compact
        else:
            # Spaces only as thousands separators, or no separator
            text = text.replace(" ", "").replace(",", "")

        value = float(text)
    except ValueError:
        return None

    if negative_parens or negative_sign:
        value = -abs(value)

    return value


def parse_unit(text: str) -> tuple[str | None, float]:
    """Lit l'unité d'une cellule ou d'un en-tête (raccourci de detect_unit)."""
    return detect_unit(text)


def parse_value_with_unit(text: str, context_unit: str | None = None) -> ParsedValue:
    """Le travail complet sur une cellule : valeur + unité + signe
    + confiance, dans une fiche ParsedValue.

    text : le texte brut de la cellule (ex. « 1 245,50 MDH »).
    context_unit : l'unité annoncée par l'en-tête du tableau,
    utilisée si la cellule elle-même n'en porte pas.
    Confiance : 1.0 si valeur et unité sont claires ; 0.7 si
    l'unité manque ; 0.0 si ce n'est pas un nombre."""
    raw = text.strip()
    is_negative = False
    is_percentage = "%" in text or re.search(r"\bpct\b|\bpc\b", text, re.I) is not None

    # Detect inline unit
    unit, multiplier = detect_unit(raw)

    # Fall back to context unit
    if unit is None and context_unit:
        cu = context_unit.lower().strip()
        unit, multiplier = _UNIT_REGISTRY.get(cu, (context_unit, 1.0))

    if is_percentage:
        unit = "%"
        multiplier = 1.0

    value = parse_number(raw)
    if value is not None and value < 0:
        is_negative = True

    # Confidence: higher if we found explicit unit or value is clean
    confidence = 1.0
    if value is None:
        confidence = 0.0
    elif unit is None:
        confidence = 0.7

    return ParsedValue(
        raw_text=raw,
        value=value,
        unit=unit,
        multiplier=multiplier,
        is_negative=is_negative,
        is_percentage=is_percentage,
        confidence=confidence,
    )
