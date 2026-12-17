"""L'analyseur de tableaux — comprendre la structure d'un tableau
et en sortir les triplets (indicateur, année, valeur).

pdfplumber donne un tableau comme une simple grille de textes.
Ce fichier lui donne un sens, en 4 étapes (analyze_table) :
1. Trouver la ligne d'en-tête : celle qui contient les ANNÉES.
   Chaque colonne d'année est notée (colonne 2 = 2023, etc.).
2. Trouver l'UNITÉ du tableau, dans l'en-tête ou les premières
   lignes (« en millions de dirhams ») — elle vaut pour toutes
   les cellules qui n'en portent pas.
3. Deviner l'ÉTAT du tableau (résultat, bilan, flux) grâce au
   dictionnaire (vocabulary.detect_statement_type).
4. Lire les lignes : le libellé de la première colonne est traduit
   en nom unique (vocabulary), chaque cellule d'année est lue par
   le traducteur de nombres (normalizer) — les cellules vides ou
   non numériques sont sautées.

Chaque valeur reconnue devient une MetricCell : indicateur, année,
valeur lue, valeur convertie, et la PAGE du rapport — la source
reste traçable jusqu'au bout.

Cas tordu géré : les lignes « écrasées » où pdfplumber met le
libellé ET les valeurs dans la même cellule — _split_collapsed_row
les sépare en pêchant les nombres à la fin du texte.

Le résultat porte aussi un premier score de confiance du tableau :
années trouvées (+0,4), nombre d'indicateurs reconnus (jusqu'à
+0,6), unité trouvée (+0,1), plafonné à 1.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from .normalizer import detect_unit, parse_value_with_unit, ParsedValue
from .vocabulary import (
    ASSET_STOCK_FIELDS, EXPENSE_FIELDS, FLOW_FIELDS,
    INCOME_FIELDS, TEMPLATE_EXPENSE_FIELDS, _fold,
    detect_statement_type, normalize_metric_name,
    classify_metric,
)

# Étape 82 : lignes [dont] « Part du Groupe / des
# minoritaires » — le parent est le dernier total vu dans la
# séquence (réserves consolidées, OCI, ou résultat net).
_DONT_PARENT_MAP = {
    ("consolidated_reserves", "part du groupe"):
        "consolidated_reserves_group",
    ("consolidated_reserves", "part des minoritaires"):
        "consolidated_reserves_minority",
    ("oci_equity", "part du groupe"): "oci_group",
    ("oci_equity", "part des minoritaires"): "oci_minority",
    ("net_income", "part du groupe"): "net_income_group_share",
    ("net_income", "part des minoritaires"):
        "minority_interests",
}
_DONT_PARENTS = ("consolidated_reserves", "oci_equity", "net_income")


def remap_dont_line(label: str, last_parent: str | None,
                    normalized: str | None) -> tuple[str | None, str | None]:
    """Tranche une ligne [dont] selon le dernier total vu.
    Rend (champ, parent_field). Hors ligne [dont] : (normalized,
    None)."""
    folded = _fold(label)
    if folded in ("part du groupe", "part des minoritaires"):
        parent = last_parent or "net_income"
        mapped = _DONT_PARENT_MAP.get((parent, folded), normalized)
        return mapped, parent
    return normalized, None


@dataclass
class MetricCell:
    metric_name: str
    normalized_name: str
    metric_category: str
    statement_type: str
    year: int
    raw_value: str
    parsed: ParsedValue
    page: int
    col_index: int
    row_index: int
    parent_field: str | None = None


@dataclass
class TableAnalysisResult:
    statement_type: Optional[str]
    unit: Optional[str]
    multiplier: float
    metrics: list[MetricCell] = field(default_factory=list)
    year_columns: dict[int, int] = field(default_factory=dict)  # col_idx → year
    confidence: float = 0.5

    @property
    def years_found(self) -> list[int]:
        return sorted(set(m.year for m in self.metrics), reverse=True)


_YEAR_RE = re.compile(r"\b(20\d{2}|19\d{2})\b")
# Étape 77 : « 31-déc.-24 » (en-têtes IFRS Maroc Telecom) —
# le point après « déc » cassait le motif, les années
# n'étaient pas trouvées et les états consolidés entiers
# étaient rejetés.
_SHORT_YEAR_RE = re.compile(
    r"31[-/ ](?:déc|dec|12)\.?[-/ ](\d{2})\b", re.I)
# Un tableau trimestriel/semestriel n'est pas l'exercice :
# la page de synthèse IAM « T4 2023 / T4 2024 » stockait le
# chiffre d'affaires du trimestre (4 716) comme annuel.
_PERIOD_RE = re.compile(
    r"\b[TQ][1-4]\b|trimestre|semestre|quarter", re.I)
_MIN_ROWS_FOR_FINANCIAL = 3

_NUMBER_AT_END_RE = re.compile(
    r"(?<![\d,])(?:\(\s*-?\d{1,3}(?:[ \u00a0\u202f]\d{3})*(?:,\d+)?\s*\)"
    r"|-?\d{1,3}(?:[ \u00a0\u202f]\d{3})*(?:,\d+)?"
    r"|-?\d+(?:,\d+)?)\s*$"
)


def _split_collapsed_row(
    row: list[str | None], n_values: int
) -> tuple[str, list[str]] | None:
    """Sépare une ligne « écrasée » : libellé et valeurs mélangés
    dans la première cellule. On pêche les nombres à la fin du
    texte, un par un, en remontant ; ce qui reste est le libellé."""
    if not row:
        return None
    first = _clean_cell(row[0])
    if not first or any(_clean_cell(c) for c in row[1:]):
        return None

    remaining = first
    values: list[str] = []
    for _ in range(n_values):
        match = _NUMBER_AT_END_RE.search(remaining)
        if not match:
            return None
        values.insert(0, match.group(0).strip())
        remaining = remaining[: match.start()].rstrip()

    label = remaining.strip()
    if len(label) < 2 or not values:
        return None
    return label, values


def _years_in_cell(text: str) -> list[int]:
    """Toutes les années écrites dans UNE cellule d'en-tête,
    dans l'ordre imprimé. Exemple : « 31-déc-21 31-déc-20 »
    -> [2021, 2020]. Étape 84 : pdfplumber fusionne parfois
    les deux cellules d'années en une seule ; ne lire que la
    première (search) liait 2021 à la colonne comparative
    2020 — cas réel COSUMAR 2021, flux servis = colonne 2020
    étiquetée 2021."""
    found: list[tuple[int, int]] = []
    for m in _YEAR_RE.finditer(text):
        found.append((m.start(), int(m.group(1))))
    for m in _SHORT_YEAR_RE.finditer(text):
        found.append((m.start(), 2000 + int(m.group(1))))
    years: list[int] = []
    for _pos, year in sorted(found):
        if year not in years:
            years.append(year)
    return years


def _header_year_cells(row: list[str]) -> list[tuple[int, list[int]]]:
    """[(colonne, [années])] pour les cellules d'en-tête qui
    portent au moins une année, de gauche à droite."""
    cells = []
    for i, cell in enumerate(row):
        years = _years_in_cell(str(cell or ""))
        if years:
            cells.append((i, years))
    return cells


def _extract_years_from_headers(row: list[str]) -> dict[int, int]:
    """Return {column_index: year} for columns containing a year."""
    return {col: years[0]
            for col, years in _header_year_cells(row)}


# Une cellule de VALEUR : un nombre seul (parenthèses =
# négatif, virgule décimale, espaces de milliers), sans
# lettre. « 31-déc-20 » n'en est pas une : avant l'Étape 84,
# sa présence comptait comme « numérique » et tirait le
# décalage de colonnes vers elle.
_NUMERIC_CELL_RE = re.compile(
    r"^\(?-?\d[\d \u00a0\u202f.,]*\)?\s*%?$")


def _is_numeric_cell(text: str) -> bool:
    return bool(text) and bool(_NUMERIC_CELL_RE.match(text))


def _clean_cell(cell: str | None) -> str:
    if cell is None:
        return ""
    return " ".join(str(cell).split()).strip()


def analyze_table(
    rows: list[list[str | None]],
    page: int,
    context_unit: str | None = None,
    allowed_fields=None,
) -> TableAnalysisResult:
    """Analyse un tableau et en extrait les indicateurs.

    rows : la grille de textes rendue par pdfplumber.
    page : le numéro de la page du rapport (pour la traçabilité).
    context_unit : l'unité déjà détectée autour du tableau, si on
    en a une (titre de page ou de section).
    allowed_fields : Étape 82 — champs du gabarit en cours
    (section banque). L'appariement est contraint à ces
    champs ; sans lui, appariement global inchangé."""
    if not rows or len(rows) < _MIN_ROWS_FOR_FINANCIAL:
        return TableAnalysisResult(statement_type=None, unit=None, multiplier=1.0)

    # Step 1: Find header rows (containing years)
    # Étape 84 : on garde TOUTES les années de chaque cellule
    # — une cellule fusionnée « 31-déc-21 31-déc-20 » porte
    # deux colonnes, pas une (voir _years_in_cell).
    year_cells: list[tuple[int, list[int]]] = []
    header_row_idx = -1
    for i, row in enumerate(rows[:5]):  # look only in first 5 rows
        cleaned = [_clean_cell(c) for c in row]
        detected = _header_year_cells(cleaned)
        if detected:
            year_cells = detected
            header_row_idx = i
            break

    if not year_cells:
        return TableAnalysisResult(statement_type=None, unit=None, multiplier=1.0)

    # Étape 94 : une colonne de MOUVEMENT n'est pas une
    # colonne d'année, même si son en-tête porte des années
    # (« Variation 2024/2023 », « Augmentations 2024 »,
    # « Écart 2024-2023 », « % variation »). Avant, ses
    # années entraient dans la liaison et le tableau entier
    # était rejeté (comptes d'années incompatibles) ou, pire,
    # la colonne variation était lue comme l'année courante
    # — une des sources des 682 négatifs interdits de
    # l'audit Étape 93. L'en-tête de la colonne, c'est la
    # cellule d'années ET celle juste au-dessus (en-têtes
    # sur deux lignes).
    _above_row = (
        [_clean_cell(c) for c in rows[header_row_idx - 1]]
        if header_row_idx > 0 else [])

    def _col_head(col: int) -> str:
        head = _fold(_clean_cell(rows[header_row_idx][col])) \
            if col < len(rows[header_row_idx]) else ""
        if col < len(_above_row):
            head += " " + _fold(_above_row[col])
        return head

    _MOVEMENT_HEAD = ("variation", "evolution", "ecart",
                      "augmentation", "diminution", "%")
    year_cells = [
        (col, years) for col, years in year_cells
        if not any(kw in _col_head(col) for kw in _MOVEMENT_HEAD)
    ]
    if not year_cells:
        return TableAnalysisResult(
            statement_type=None, unit=None, multiplier=1.0)

    # Étape 77 : tableau de période (T4, trimestre, semestre)
    # — ses « années » sont des trimestres, pas l'exercice.
    header_text = " ".join(
        _clean_cell(c) for c in rows[header_row_idx])
    if _PERIOD_RE.search(header_text):
        return TableAnalysisResult(
            statement_type=None, unit=None, multiplier=1.0)

    # Étape 77 : la colonne des libellés n'est pas toujours la
    # première — le bilan IAM a une première colonne vide et
    # les libellés en colonne 1 ; tout le bilan était sauté.
    # On choisit, parmi les 3 premières colonnes, celle qui
    # porte le plus de cellules texte non numériques.
    def _text_cells(col: int) -> int:
        count = 0
        for row in rows[header_row_idx + 1:]:
            if col < len(row):
                cell = _clean_cell(row[col])
                if cell and not any(ch.isdigit() for ch in cell):
                    count += 1
        return count

    label_col = max(range(min(3, max(len(r) for r in rows))),
                    key=_text_cells)

    # Étape 84 : les colonnes de VALEURS du tableau — à
    # droite des libellés, remplies de nombres sur au moins
    # 30 % des lignes libellées. Deux exceptions, qui ne
    # sont pas des colonnes d'années : la colonne « Note »
    # (petits entiers 1-99, sans décimale) et la colonne
    # « % variation » (en-tête ou cellules en %). Sans cette
    # carte, impossible de savoir si l'en-tête lu couvre
    # bien toutes les colonnes imprimées.
    data = rows[header_row_idx + 1:]
    labelled = [r for r in data
                if len(r) > label_col and _clean_cell(r[label_col])]
    base_rows = labelled or data
    header_cells = [_clean_cell(c) for c in rows[header_row_idx]]
    above_cells = ([_clean_cell(c) for c in rows[header_row_idx - 1]]
                   if header_row_idx > 0 else [])

    def _column_cells(col: int) -> list[str]:
        return [_clean_cell(r[col]) for r in base_rows
                if col < len(r) and _clean_cell(r[col])]

    # Étape 94 : les colonnes qui ne sont pas des stocks
    # d'année — variation/écart (toujours), et, quand elles
    # ne portent pas d'année propre, brut / amortissements /
    # dépréciations / cumulés / augmentations / diminutions /
    # dotations / reprises / mouvements / flux. Le bilan PCG
    # imprime « Brut | Amort. & Prov. | Net 2024 | Net
    # 2023 » : sans cette exclusion, les colonnes brut et
    # amortissements à gauche des années faisaient rejeter
    # le tableau entier, et quand le décalage d'alignement
    # les liait à une année, la colonne amortissements
    # (négative) devenait le poste net — 83 immobilisations
    # corporelles négatives à l'audit Étape 93.
    _year_head_cols = {col for col, _ys in year_cells}
    _NON_STOCK_HEAD = (
        "augmentation", "diminution", "amort", "depreciation",
        "brut", "cumule", "dotation", "reprise", "mouvement",
        "flux",
    )
    value_cols: list[int] = []
    for col in range(label_col + 1, max(len(r) for r in rows)):
        cells = _column_cells(col)
        numeric = [c for c in cells if _is_numeric_cell(c)]
        if len(numeric) < 2 or len(numeric) < 0.3 * len(base_rows):
            continue
        head = (
            _fold(header_cells[col]) if col < len(header_cells) else ""
        ) + " " + (
            _fold(above_cells[col]) if col < len(above_cells) else "")
        if any(kw in head for kw in _MOVEMENT_HEAD):
            continue
        if col not in _year_head_cols and any(
                kw in head for kw in _NON_STOCK_HEAD):
            continue
        if all(c.endswith("%") for c in numeric):
            continue
        if all(re.fullmatch(r"\d{1,2}", c) for c in numeric):
            continue  # colonne Note
        value_cols.append(col)

    # Étape 84 : lier chaque colonne à SON année imprimée,
    # ou ne rien lier du tout. Un tableau rejeté ici laisse
    # la lecture en lignes (texte de la page, ordre imprimé)
    # répondre ; un tableau deviné sert la colonne
    # comparative sous l'année courante — le pire des deux.
    header_years = [y for _col, ys in year_cells for y in ys]
    merged = any(len(ys) >= 2 for _col, ys in year_cells)
    year_cols: dict[int, int] = {}
    if merged:
        # Cellule(s) fusionnée(s) : les années, dans l'ordre
        # imprimé, vont aux colonnes de valeurs de gauche à
        # droite. Comptes différents = géométrie illisible,
        # on rejette plutôt que deviner.
        if value_cols and len(header_years) == len(value_cols) \
                and len(set(header_years)) == len(header_years):
            year_cols = dict(zip(value_cols, header_years))
        elif not value_cols:
            # Lignes écrasées (libellé + valeurs dans une
            # cellule) : colonnes synthétiques pour le
            # découpage, l'ordre imprimé fait foi.
            year_cols = {i + 1: y
                         for i, y in enumerate(header_years)}
        else:
            return TableAnalysisResult(
                statement_type=None, unit=None, multiplier=1.0)
    else:
        year_cols = {col: ys[0] for col, ys in year_cells}
        # Étape 77 : pdfplumber décale parfois les valeurs
        # d'une colonne par rapport à l'en-tête centré
        # (bilan IAM : « 31-déc.-22 » en colonne 5, valeurs
        # en colonne 6). On choisit le décalage (-1, 0, +1)
        # qui aligne le plus de cellules NUMÉRIQUES (Étape
        # 84 : une date d'en-tête en seconde ligne ne compte
        # plus comme un nombre et ne tire plus le décalage).
        def _numeric_at(offset: int) -> int:
            count = 0
            for row in data:
                for col_i in year_cols:
                    j = col_i + offset
                    if 0 <= j < len(row) and \
                            _is_numeric_cell(_clean_cell(row[j])):
                        count += 1
            return count

        best_offset = max((-1, 0, 1), key=_numeric_at)
        if best_offset and _numeric_at(best_offset) > _numeric_at(0):
            year_cols = {
                col_i + best_offset: year
                for col_i, year in year_cols.items()
            }
        # Gardes Étape 84 — l'en-tête lu ne couvre pas les
        # colonnes imprimées :
        # 1. une colonne de valeurs à GAUCHE de la première
        #    année liée = l'année courante n'a pas été lue,
        #    la comparative prendrait sa place ;
        # 2. une seule année liée pour deux colonnes de
        #    valeurs ou plus = impossible de savoir laquelle
        #    est l'année lue ;
        # 3. aucune année liée ne tombe sur une colonne de
        #    valeurs alors qu'il y en a = alignement raté.
        if value_cols and (
                min(value_cols) < min(year_cols)
                or (len(year_cols) == 1 and len(value_cols) >= 2)
                or not set(year_cols) & set(value_cols)):
            return TableAnalysisResult(
                statement_type=None, unit=None, multiplier=1.0)

    # Step 2: Detect unit from header row or table title
    # Étape 75 : l'unité PROPRE du tableau (sa ligne de titre
    # ou son en-tête) bat l'unité de contexte de la page.
    # Avant, le contexte était posé d'abord et les premières
    # lignes n'étaient lues que s'il était vide : une page
    # dont l'en-tête annonce « milliers » (comptes sociaux)
    # étiquetait KMAD un tableau consolidé imprimé « en
    # millions de dirhams » — cas IAM, résultat net d'échelle
    # MMAD stocké KMAD. Le contexte ne sert plus que de repli.
    # Un « % » d'en-tête (« % variation ») n'est jamais
    # l'unité d'un tableau de montants : avant, il remplaçait
    # le contexte et toutes les lignes partaient étiquetées
    # « % », puis jetées par la garde de l'Étape 29.
    table_unit = None
    table_multiplier = 1.0
    for row in rows[:header_row_idx + 1]:
        row_text = " ".join(_clean_cell(c) for c in row)
        u, m = detect_unit(row_text)
        if u and u != "%":
            table_unit = u
            table_multiplier = m
            break
    if table_unit is None and context_unit and context_unit != "%":
        table_unit = context_unit
        # Le multiplicateur doit suivre l'unité de contexte :
        # il restait à 1,0 et écrasait ensuite celui, juste,
        # de parse_value_with_unit.
        _, table_multiplier = detect_unit(context_unit)

    # Step 3: Collect row labels and detect statement type
    # (label_col déjà choisi à l'Étape 84, avant la liaison
    # des colonnes d'années.)
    all_labels = [_clean_cell(rows[i][label_col]) for i in range(len(rows))
                  if rows[i] and _clean_cell(rows[i][label_col])]

    stmt_type = detect_statement_type(all_labels)

    # Step 4: Extract metric rows
    metrics: list[MetricCell] = []
    data_rows = rows[header_row_idx + 1:] if header_row_idx >= 0 else rows

    last_parent: str | None = None
    for row_i, row in enumerate(data_rows):
        if not row:
            continue

        if year_cols:
            split = _split_collapsed_row(row, len(year_cols))
            if split is not None:
                label, values = split
                # Étape 84 : s'il reste un nombre à la fin du
                # libellé découpé, la ligne imprimée portait
                # PLUS de colonnes de valeurs que d'années
                # liées — les valeurs pêchées sont les
                # dernières (comparatives), pas l'année lue.
                # Ligne sautée, jamais devinée.
                tail = _NUMBER_AT_END_RE.search(label)
                if tail and any(ch in tail.group(0)
                                for ch in ",("):
                    continue
                expanded = [""] * max(len(row), max(year_cols) + 1)
                expanded[0] = label
                for value, col_i in zip(values, sorted(year_cols)):
                    expanded[col_i] = value
                row = expanded

        label = _clean_cell(row[label_col]) if len(row) > label_col else ""
        if not label or len(label) < 2:
            continue

        norm_name = normalize_metric_name(
            label, allowed=allowed_fields)
        if norm_name is None:
            continue
        norm_name, parent_field = remap_dont_line(
            label, last_parent, norm_name)
        if norm_name in _DONT_PARENTS:
            last_parent = norm_name

        cat, stmt = classify_metric(norm_name)
        if stmt_type and stmt != stmt_type and stmt not in ("other",):
            # Allow override if statement type not yet determined
            pass

        for col_i, year in year_cols.items():
            if col_i >= len(row):
                continue
            # Étape 94 : la sémantique de la COLONNE tranche
            # aussi. Une colonne « Charges » ne remplit pas
            # un champ produits (et inversement) — le CPC à
            # colonnes Produits/Charges stockait les charges
            # non courantes en produits non courants négatifs.
            # Une colonne amortissements/dépréciations/brut/
            # cumulés liée à une année ne remplit pas le
            # poste net. Une colonne mouvement ne remplit
            # pas un stock.
            head = _col_head(col_i)
            head_tokens = set(head.split())
            if any(kw in head for kw in _MOVEMENT_HEAD) \
                    and norm_name not in FLOW_FIELDS:
                continue
            if norm_name in ASSET_STOCK_FIELDS and any(
                    kw in head for kw in (
                        "amort", "depreciation", "cumule",
                        "brut")):
                continue
            if head_tokens & {"charge", "charges"} \
                    and norm_name in INCOME_FIELDS:
                continue
            if head_tokens & {"produit", "produits"} \
                    and norm_name in EXPENSE_FIELDS:
                continue
            raw_val = _clean_cell(row[col_i])
            if not raw_val:
                continue

            pv = parse_value_with_unit(raw_val, context_unit=table_unit)
            if pv.value is None:
                continue
            # Étape 82 : charges bancaires imprimées en négatif
            # -> magnitude positive stockée (voir vocabulary).
            if norm_name in TEMPLATE_EXPENSE_FIELDS and pv.value < 0:
                pv.value = abs(pv.value)

            # Override unit/multiplier from table context
            if pv.unit is None and table_unit:
                pv.unit = table_unit
                pv.multiplier = table_multiplier
            elif pv.unit == table_unit:
                pv.multiplier = table_multiplier

            metrics.append(MetricCell(
                metric_name=label,
                normalized_name=norm_name,
                metric_category=cat,
                statement_type=stmt,
                year=year,
                raw_value=raw_val,
                parsed=pv,
                page=page,
                col_index=col_i,
                row_index=header_row_idx + 1 + row_i,
                parent_field=parent_field,
            ))

    # Confidence: based on how many metrics found and whether years were detected
    confidence = 0.0
    if year_cols:
        confidence += 0.4
    if metrics:
        confidence += min(0.6, len(metrics) * 0.05)
    if table_unit:
        confidence += 0.1
    confidence = min(1.0, confidence)

    return TableAnalysisResult(
        statement_type=stmt_type,
        unit=table_unit,
        multiplier=table_multiplier,
        metrics=metrics,
        year_columns=year_cols,
        confidence=confidence,
    )
