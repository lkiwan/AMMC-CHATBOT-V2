"""Étape 22 — Les réponses directes : un chiffre, lu dans la base.

POURQUOI CE FICHIER EXISTE
--------------------------
Une question simple — « Quel est le chiffre d'affaires de
COSUMAR en 2021 ? » — a une réponse EXACTE dans PostgreSQL
(table financial_metrics). L'envoyer au modèle de langage avec
des extraits de texte, c'est risquer un refus ou une erreur
alors que le chiffre est là, avec sa page. Ce module répond
donc directement depuis la base, comme le mode tableau
(api/statement_tables.py) le fait pour les états complets.

LES RÈGLES (les mêmes partout, pour toutes les sociétés)
--------------------------------------------------------
- Il faut UNE société résolue et UN indicateur reconnu dans la
  question (le vocabulaire de l'extraction fait la traduction).
- Année écrite ou sélectionnée : cette année-là seulement.
- Aucune année (« Tous ») : TOUTES les années disponibles, dans
  un petit tableau — la réponse contient toutes les années.
- Deux sociétés nommées + un indicateur + une année : la
  COMPARAISON directe (les deux chiffres et l'écart).
- Confiance minimale 0,40 (le seuil du projet) : en dessous, on
  ne sert pas le chiffre.
- Questions d'explication (« pourquoi », « présente-moi »,
  « quels sont les risques »…) : pas de réponse directe, le
  chemin normal du chat continue.
- Le chiffre d'une année peut venir du rapport de l'année
  suivante (colonne comparative) : la source citée est alors le
  rapport qui contient réellement le chiffre.
"""

from __future__ import annotations

import re
import unicodedata

from db.models import Company, FinancialMetric, Report
from db.session import SessionLocal

_MIN_CONFIDENCE = 0.4

# Mots qui disent « ce n'est pas une question de chiffre simple ».
_EXCLUDED = (
    "pourquoi", "comment", "explique", "explication", "presente",
    "presentation", "apercu", "risque", "risques", "activite",
    "histoire", "evolution explique",
)

_UNIT_LABELS = {
    "MAD": "MAD",
    "KMAD": "milliers de MAD",
    "MMAD": "millions de MAD",
    "BMMAD": "milliards de MAD",
}

# Conversion vers le MAD — Étape 28 : comparer ou aligner des
# montants exige une unité COMMUNE. L'ancien code étiquetait les
# deux sociétés avec l'unité de la première (la batterie pièges
# du 4 décembre 2026 a affiché un écart en « % » parce que la
# ligne CIH portait cette unité). Une unité inconnue ou non
# monétaire (« % ») rend les montants incomparables : on rend
# None et le chat suit son chemin normal.
# Étape 81 : les facteurs vivent dans le vocabulaire, partagés
# avec l'extraction qui convertit à l'écriture (value_mad).
from extraction.vocabulary import UNIT_TO_MAD as _UNIT_TO_MAD
from extraction.vocabulary import value_to_mad as _value_to_mad


def _to_mad(value, unit) -> float | None:
    # Étape 29b : une unité ABSENTE n'est plus traitée comme du
    # MAD — l'échelle est inconnue (cas réel : les annexes
    # bancaires impriment leurs montants en milliers sans le
    # redire sur chaque page). Deviner ×1 fabriquerait des
    # écarts faux dans les comparaisons ; on rend None, comme
    # pour une unité non monétaire.
    return _value_to_mad(value, unit)


def row_mad(row) -> float | None:
    """Le montant MAD d'une ligne stockée : value_mad quand
    l'extraction l'a converti à l'écriture (Étape 81),
    sinon conversion à la lecture (lignes héritées)."""
    stored = getattr(row, "value_mad", None)
    converted = _to_mad(row.value, row.unit)
    if stored is not None:
        stored = float(stored)
        # Étape 86 : value_mad incohérent avec valeur×unité
        # (facteur 1 000 d'écart — conversion à l'écriture
        # ratée) : on recalcule depuis la valeur et l'unité
        # imprimées, jamais l'inverse.
        if converted is not None and converted != 0:
            ratio = abs(stored / converted)
            if ratio > 2 or ratio < 0.5:
                return converted
        return stored
    return converted


def format_mad_human(mad: float | None) -> str | None:
    """« 11 682 774 milliers de MAD » ne se lit pas ; « ≈ 11,7
    milliards de MAD » oui (Phase 0, unités humaines).
    None sous le milliard : l'unité stockée suffit."""
    if mad is None or abs(mad) < 1_000_000_000:
        return None
    return f"≈ {_fmt(mad / 1_000_000_000)} milliards de MAD"


def _display_unit(mad_values: list[float]) -> tuple[str, float]:
    """L'unité d'affichage selon le plus grand montant (en MAD)."""
    biggest = max((abs(v) for v in mad_values), default=0.0)
    if biggest >= 1_000_000:
        return "millions de MAD", 1_000_000.0
    if biggest >= 1_000:
        return "milliers de MAD", 1_000.0
    return "MAD", 1.0

_GENERIC_TOKENS = {
    "bank", "banque", "capital", "holding", "groupe", "group",
    "maroc", "societe", "compagnie", "industries", "international",
    "assurances", "assurance",
}


def _fold(text: str) -> str:
    """Minuscules sans accents, comme partout dans le projet."""
    return (
        unicodedata.normalize("NFD", text or "")
        .encode("ascii", "ignore")
        .decode()
        .lower()
    )


def _fmt(value) -> str:
    """1234567.8 -> « 1 234 567,8 » (format français)."""
    v = float(value)
    s = f"{v:,.1f}" if abs(v) % 1 else f"{v:,.0f}"
    return s.replace(",", " ").replace(".", ",")


def _pdf_url(stem: str) -> str:
    from extraction.build_index import load_scraper_meta

    return load_scraper_meta().get(stem, {}).get("document_url", "")


def _companies_in_question(question: str) -> list[str]:
    """Les sociétés NOMMÉES dans la question (noms normalisés).

    Un mot ne désigne une société que s'il n'appartient qu'à elle
    (mots distinctifs, 3 lettres et plus — CIH, OCP, SBM sont des
    sigles courts —, hors mots génériques) : la même prudence que
    le suggesteur."""
    from extraction.build_index import load_scraper_meta

    meta = load_scraper_meta()
    folded = _fold(question)
    tokens = set(re.findall(r"\b\w+\b", folded))
    by_norm: dict[str, set[str]] = {}
    for stem, m in meta.items():
        norm = m.get("company_normalized", stem)
        words = {
            w
            for w in re.split(r"[_\s\-]+", _fold(m.get("company", norm)))
            if len(w) >= 3 and w not in _GENERIC_TOKENS
        }
        words |= {
            w
            for w in norm.split("_")
            if len(w) >= 3 and w not in _GENERIC_TOKENS
        }
        by_norm.setdefault(norm, set()).update(words)
    counts: dict[str, int] = {}
    for words in by_norm.values():
        for w in words:
            counts[w] = counts.get(w, 0) + 1
    found = [
        norm
        for norm, words in by_norm.items()
        if any(w in tokens and counts[w] == 1 for w in words)
    ]
    return sorted(found)


def _wanted_year(year) -> int | None:
    try:
        return int(year) if year is not None else None
    except (TypeError, ValueError):
        return None


# Étape 81 : arbitrage de scope — consolidé d'abord (le
# périmètre que les utilisateurs entendent par défaut),
# inconnu ensuite (lignes héritées, déjà arbitrées à la
# déduplication en faveur du consolidé), social seulement
# si rien d'autre n'existe. Toutes les lignes héritées
# étant 'inconnu', le classement entre elles ne change pas.
_SCOPE_RANK = {"consolide": 2, "inconnu": 1, "social": 0}


def _report_years(db, report_ids) -> dict:
    """{report_id: année} en UNE requête, cachée dans la
    session (db.info). Étape 86 : _row_rank interrogeait la
    base pour CHAQUE ligne candidate — le rendu gabarit
    (180 champs × candidates) faisait des centaines de
    requêtes par question sur le serveur 1 CPU."""
    cache = db.info.setdefault("report_years", {})
    missing = [i for i in set(report_ids) if i not in cache]
    if missing:
        for rid, year in (
            db.query(Report.id, Report.year)
            .filter(Report.id.in_(missing)).all()
        ):
            cache[rid] = year
        for rid in missing:
            cache.setdefault(rid, None)
    return cache


def _row_rank(db, row: FinancialMetric) -> tuple:
    """L'ordre de préférence entre deux lignes du même
    indicateur et de la même année : unité monétaire d'abord
    (Étape 28b), scope ensuite (Étape 81), confiance, puis
    rapport de l'année elle-même."""
    own = 1 if _report_years(db, [row.report_id]).get(
        row.report_id) == row.year else 0
    money = 1 if (row.unit or "MAD").upper() in _UNIT_TO_MAD else 0
    scope = _SCOPE_RANK.get(getattr(row, "scope", None) or "inconnu", 1)
    return (money, scope, float(row.confidence), own)


def _metric_rows(db, company: Company, metric: str):
    """Toutes les lignes stockées d'un indicateur pour une
    société (valeur présente, confiance au-dessus du seuil)."""
    return (
        db.query(FinancialMetric)
        .filter(
            FinancialMetric.company_id == company.id,
            FinancialMetric.normalized_metric_name == metric,
            FinancialMetric.value.isnot(None),
            FinancialMetric.confidence >= _MIN_CONFIDENCE,
            # Étape 82 : une ligne en quarantaine (état qui ne
            # boucle pas) n'est JAMAIS servie en déterministe.
            FinancialMetric.quarantined.is_(False),
        )
        .all()
    )


def _metric_rows_many(db, company: Company, metrics):
    """Toutes les lignes de PLUSIEURS indicateurs en une
    requête (Étape 86, rendu gabarit)."""
    return (
        db.query(FinancialMetric)
        .filter(
            FinancialMetric.company_id == company.id,
            FinancialMetric.normalized_metric_name.in_(list(metrics)),
            FinancialMetric.value.isnot(None),
            FinancialMetric.confidence >= _MIN_CONFIDENCE,
            FinancialMetric.quarantined.is_(False),
        )
        .all()
    )


def _raw_best_rows(db, company: Company, metric: str) -> dict[int, FinancialMetric]:
    """Le choix brut, sans arbitrage d'échelle : la meilleure
    ligne par année selon _row_rank.

    Étape 28b : à année égale, une ligne dont l'unité est
    monétaire (MAD/KMAD/MMAD) passe AVANT une ligne d'unité non
    monétaire (« % ») — pour un montant, une unité « % » est une
    erreur d'extraction, et elle empoisonnait les comparaisons
    (CIH 2021). S'il n'existe que la ligne fautive, elle reste
    choisie : on affiche ce qui est stocké, sans inventer."""
    best: dict[int, FinancialMetric] = {}
    for row in _metric_rows(db, company, metric):
        current = best.get(row.year)
        if current is None or _row_rank(db, row) > _row_rank(db, current):
            best[row.year] = row
    return best


# Étape 51 : l'ancre d'échelle d'une société — son total de
# bilan, à défaut son chiffre d'affaires ou son PNB.
_SCALE_ANCHOR_METRICS = ("total_assets", "revenue", "net_banking_income")
# Sous ce rapport à l'échelle (0,01 %), un montant est
# dérisoire pour la société : ce n'est pas son total.
_DERISORY_FRACTION = 1e-4
# Au-delà de ce rapport entre candidates d'une même année,
# les échelles sont incompatibles : il faut arbitrer (même
# seuil que le garde-fou des années déviantes, Étape 47).
_DIVERGENCE = 20.0


def _company_scale_mad(db, company: Company, year: int) -> float | None:
    """L'échelle de la société, en MAD : la MÉDIANE, sur
    toutes les années disponibles, du total de bilan choisi
    au brut (à défaut le chiffre d'affaires, à défaut le
    PNB). None si aucun de ces indicateurs n'est connu —
    l'arbitrage dégrade alors en ⚠.

    Étape 56 : avant, l'ancre était la valeur de l'année
    demandée. Le cas qui l'a cassée (COSUMAR, total de
    l'actif 2021, vérifié en direct) : la ligne choisie
    pour 2021 — 12 155,3 libellée « MAD », confiance 1,00,
    alors que le nombre est en millions — ÉTAIT la ligne
    empoisonnée. L'ancre valait donc 12 mille MAD ; la
    fausse ligne comme la vraie (12 155,3 MMAD) passaient
    le seuil de plausibilité, l'arbitrage se jugeait
    lui-même, et la présentation a servi « Total de
    l'actif : 0,0 ». La médiane des années résiste à une
    année empoisonnée : l'échelle d'une société ne saute
    pas d'un facteur 1 000 d'une année à l'autre. Le
    paramètre `year` est conservé pour les appelants ; il
    ne sert plus à choisir la valeur."""
    import statistics

    cache = db.info.setdefault("company_scale", {})
    if company.id in cache:
        return cache[company.id]
    result = _company_scale_uncached(db, company)
    cache[company.id] = result
    return result


def _company_scale_uncached(db, company: Company):
    import statistics

    for anchor_metric in _SCALE_ANCHOR_METRICS:
        rows = _raw_best_rows(db, company, anchor_metric)
        mads = [
            mad
            for mad in (row_mad(r) for r in rows.values())
            if mad
        ]
        if mads:
            return statistics.median(mads)
    return None


def _arbitrate_scale(db, company: Company, rows, best):
    """Étape 51 — l'arbitrage d'échelle, après le choix brut.

    Le trou qu'il ferme (cas réel, vérification en direct du
    6 décembre 2026) : pour le résultat net 2024
    d'Attijariwafa, deux lignes se disputaient l'année — la
    vraie (11 682 774 KMAD, confiance 0,85, lue dans le compte
    de résultat) et une ligne de la ventilation par pôle
    (599 MAD, confiance 1,00). Les deux unités sont
    monétaires : la confiance a décidé, et la plateforme a
    servi « 599 MAD » pour une banque dont le résultat réel
    est de 11,7 milliards. Le garde-fou des années déviantes
    (Étape 47) ne protège que le tableau toutes-années ; le
    chiffre simple n'avait AUCUN contrôle d'échelle.

    La règle, pour chaque année où les candidates divergent
    de plus de 20 fois une fois converties en MAD :
    - si l'échelle de la société est connue et que la ligne
      choisie est dérisoire devant elle (moins de 0,01 % du
      total bilan / CA / PNB) alors qu'une candidate
      plausible existe, on prend la meilleure plausible ;
    - sinon (aucune plausible, ou échelle inconnue), on
      garde la ligne mais on la marque « suspecte » : le
      rendu du chiffre simple affichera un ⚠ au lieu de
      servir un montant sec.
    Une ligne seule n'est jamais touchée : sans concurrente,
    il n'y a rien à arbitrer."""
    by_year: dict[int, list] = {}
    for row in rows:
        by_year.setdefault(row.year, []).append(row)
    for year, chosen in list(best.items()):
        cands = by_year.get(year, [])
        if len(cands) < 2:
            continue
        mads = {id(r): row_mad(r) for r in cands}
        known = [v for v in mads.values() if v]
        if len(known) < 2 or max(known) / min(known) <= _DIVERGENCE:
            continue
        chosen_mad = mads.get(id(chosen))
        if chosen_mad is None:
            continue  # échelle de la ligne inconnue : déjà signalée au rendu
        anchor = _company_scale_mad(db, company, year)
        if anchor is not None:
            plausible = [
                r for r in cands
                if mads[id(r)] is not None
                and mads[id(r)] >= anchor * _DERISORY_FRACTION
            ]
            if plausible and chosen not in plausible:
                best[year] = max(plausible, key=lambda r: _row_rank(db, r))
                continue
            if not plausible:
                chosen._scale_suspect = True
        else:
            chosen._scale_suspect = True
    return best


def _arbitrate_duplicates(db, company: Company, rows, best):
    """Étape 52 — le garde anti-doublon, après l'arbitrage
    d'échelle.

    Le trou qu'il ferme (cas réel, vérifié le 6 décembre
    2026) : le résultat net 2023 d'Attijariwafa était servi
    à 6 156 766 milliers de MAD — la valeur EXACTE du
    résultat net 2021. Une annexe de transition du rapport
    2023 (le bilan d'ouverture retraité au 31/12/2021) avait
    été tamponnée « 2023 » à l'extraction, et à confiance et
    unité égales, la préférence « rapport d'origine » la
    faisait battre le vrai comparatif (9 063 420, rapport
    2024). L'arbitrage d'échelle ne voit rien : 6,16 et 9,06
    milliards sont la même échelle.

    La signature d'une recopie ou d'un décalage de colonnes :
    la MÊME valeur, au dirham près une fois convertie en
    MAD, sur deux années NON adjacentes, alors que l'année
    du milieu porte une valeur différente. Un résultat, un
    chiffre d'affaires, un flux ne retombent jamais
    exactement sur un montant d'il y a deux ans ; et la
    condition « années non adjacentes + milieu différent »
    protège les grandeurs naturellement constantes — un
    capital social inchangé produit des doublons ADJACENTS
    (2021 = 2022 = 2023), jamais touchés ici.

    Le traitement, pour une paire suspecte (A, B) :
    - si UNE seule des deux années possède une candidate de
      valeur différente, c'est elle la fautive (l'autre est
      corroborée telle quelle) : on la remplace par sa
      meilleure candidate différente ;
    - sinon (les deux ou aucune n'ont d'alternative), on ne
      peut pas trancher : les lignes choisies sont marquées
      suspectes et le chiffre simple affichera un ⚠ plutôt
      qu'un montant sec."""
    by_year: dict[int, list] = {}
    for row in rows:
        by_year.setdefault(row.year, []).append(row)
    chosen_mad = {
        year: row_mad(row) for year, row in best.items()
    }
    years = sorted(y for y, v in chosen_mad.items() if v is not None)
    for i, y1 in enumerate(years):
        for y2 in years[i + 1:]:
            if y2 - y1 < 2:
                continue  # années adjacentes : jamais touchées
            if chosen_mad[y1] is None or chosen_mad[y1] != chosen_mad[y2]:
                continue
            middle_differs = any(
                chosen_mad[y] is not None and chosen_mad[y] != chosen_mad[y1]
                for y in years
                if y1 < y < y2
            )
            if not middle_differs:
                continue
            alts = {}
            for year in (y1, y2):
                different = [
                    r for r in by_year.get(year, [])
                    if row_mad(r) is not None
                    and row_mad(r) != chosen_mad[year]
                ]
                if different:
                    alts[year] = max(
                        different, key=lambda r: _row_rank(db, r))
            if len(alts) == 1:
                year, alt_row = next(iter(alts.items()))
                best[year] = alt_row
                chosen_mad[year] = row_mad(alt_row)
            else:
                for year in (y1, y2):
                    best[year]._scale_suspect = True
    return best


# Étape 74 (batterie du 16 décembre) : aucun montant d'une
# société cotée à Casablanca n'approche 5 000 milliards de MAD
# (le bilan d'Attijariwafa, le plus gros, ≈ 700 milliards).
# Au-delà, c'est un nombre COLLÉ à l'extraction (deux colonnes
# fusionnées : « 8 219 028 622 430 ») — servi tel quel, il
# produisait « marge nette CIH 2024 : 81 868 548,6 % ». Un
# chiffre faux est pire qu'une absence honnête.
_MAX_PLAUSIBLE_MAD = 5e12


# Étape 80 : les grandeurs structurellement positives. Un
# chiffre d'affaires, un PNB, un total d'actif négatifs sont
# des erreurs de lecture (ligne de variation, signe de
# colonne) — cas réel du 16 décembre : « marge nette cih
# 2024 » = −12,1 % parce qu'une ligne PNB à −746 650 KMAD
# avait gagné l'arbitrage sur le vrai PNB. La ligne négative
# perd contre une sœur positive de la même année ; seule,
# elle restait servie seule jusqu'à l'Étape 93, qui la
# refuse désormais toujours (voir _sane_rows).
# Étape 82 : l'ensemble vit dans le registre (une vérité) ;
# le serving le relit tel quel.
from extraction.registry import STRUCTURALLY_POSITIVE as _POSITIVE_METRICS


def _sane_rows(rows, metric=None):
    """Écarte les lignes invraisemblables avant tout choix :
    magnitudes absurdes (nombres collés), zéros fantômes
    (cellule vide extraite comme 0) quand une vraie ligne
    existe pour la même année, et — pour les grandeurs
    structurellement positives — les lignes négatives quand
    une sœur positive existe (Étape 80)."""
    sane = []
    for row in rows:
        mad = row_mad(row)
        if mad is not None and abs(mad) > _MAX_PLAUSIBLE_MAD:
            continue
        # Étape 83 : unité inconnue, la borne brute passe de
        # 1e13 à 5e11. Un nombre collé de deux colonnes KMAD
        # (cas réel batterie Étape 82 : « rn managem 2021 »
        # = 859 162 259 528, soit 859 162 + 259 528 fusionnés)
        # passait sous 1e13. Aucun montant KMAD réel
        # n'approche 5e11 (le bilan d'Attijariwafa ≈ 7e8
        # KMAD) ; une ligne sans unité au-delà est un collé,
        # pas un montant en MAD — ceux-là portent leur unité.
        if mad is None and row.value is not None and abs(float(row.value)) > 5e11:
            continue
        sane.append(row)
    years_with_value = {r.year for r in sane if r.value}
    sane = [
        r for r in sane
        if r.value or r.year not in years_with_value
    ]
    # Étape 93 : une ligne négative sur un champ « positif »
    # ou « magnitude » (registre, convention de signe) n'est
    # JAMAIS servie — avant, seule une sœur positive la
    # disqualifiait et, seule, elle était servie « pour dire
    # ce qui est stocké ». Un chiffre au signe impossible est
    # une erreur de lecture : la candidate suivante gagne,
    # sinon absence honnête. Tous les chemins déterministes
    # passent ici (indicateur, état gabarit, ratio, jugement,
    # classement via _best_rows/_best_rows_many).
    sane = [
        r for r in sane
        if not (
            r.value and float(r.value) < 0
            and (metric or r.normalized_metric_name)
            in _POSITIVE_METRICS
        )
    ]
    return sane


# Étape 85 : grandeurs naturellement constantes d'une année
# sur l'autre — l'égalité adjacente y est normale, la garde
# anti-colonne-comparative ne s'y applique pas.
_NATURALLY_CONSTANT = frozenset({"share_capital"})


def _arbitrate_wrong_year(db, company, rows, best, metric=None):
    """Étape 85 — garde anti-colonne-comparative adjacente
    (bug Étape 84 : en-têtes fusionnés « 31-déc-21 31-déc-20 »
    lus comme une seule année, la colonne 2020 servie comme
    2021 — COSUMAR flux). Les données stockées ne sont pas
    encore ré-extraites ; en attendant, au serving :

    si la valeur choisie pour Y égale EXACTEMENT (en MAD)
    celle de Y−1, et qu'une candidate DIFFÉRENTE existe pour
    Y (typiquement la colonne comparative du rapport Y+1,
    elle correctement étiquetée), la ligne égale est rétrogradée
    au profit de la meilleure candidate différente.

    Sans candidate différente, on ne touche à rien : une
    égalité adjacente peut être vraie (capital inchangé —
    exempté d'office —, stocks stables…). L'arbitrage
    anti-doublon Étape 52 couvre les années non adjacentes ;
    celle-ci couvre exactement l'adjacent, qu'elle épargnait."""
    if metric in _NATURALLY_CONSTANT:
        return best
    by_year: dict[int, list] = {}
    for row in rows:
        by_year.setdefault(row.year, []).append(row)
    for year in sorted(best):
        previous = best.get(year - 1)
        if previous is None:
            continue
        chosen_mad = row_mad(best[year])
        previous_mad = row_mad(previous)
        if chosen_mad is None or previous_mad is None:
            continue
        if chosen_mad == 0 or chosen_mad != previous_mad:
            continue
        different = [
            r for r in by_year.get(year, [])
            if row_mad(r) is not None and row_mad(r) != chosen_mad
        ]
        if different:
            best[year] = max(
                different, key=lambda r: _row_rank(db, r))
    return best


# Étape 94 : sous ce rapport au total de l'actif, des
# capitaux propres négatifs sont suspects — une ligne de
# l'état de variation des capitaux propres prise pour le
# stock (audit Étape 93 : ATW −317 840 KMAD en 2023, soit
# ~0,05 % de son bilan ; BCP −2 933 800 KMAD ; CIH
# −258 250 KMAD). Des capitaux propres négatifs VRAIS
# (société en difficulté : Maghreb Steel, Med Paper…)
# pèsent une fraction visible du bilan — ils restent
# servis, c'est une information.
_EQUITY_SUSPECT_FRACTION = 0.02


def _total_assets_mad(db, company, year, scope=None):
    """Total de l'actif MAD de l'année, même périmètre que
    la ligne jugée quand il est déclaré (ou « inconnu »
    hérité) — un bilan social ne juge pas des capitaux
    propres consolidés. Caché dans la session."""
    cache = db.info.setdefault("equity_ta", {})
    key = (company.id, year, scope or "inconnu")
    if key in cache:
        return cache[key]
    rows = _metric_rows(db, company, "total_assets")
    if scope and scope != "inconnu":
        rows = [
            r for r in rows
            if (getattr(r, "scope", None) or "inconnu")
            in (scope, "inconnu")
        ]
    row = _best_from_rows(db, company, "total_assets",
                          rows).get(year)
    mad = row_mad(row) if row is not None else None
    cache[key] = mad
    return mad


def _arbitrate_equity(db, company, rows, best):
    """Étape 94 — cohérence des capitaux propres négatifs.

    Le champ est signé (Étape 93 : une société en difficulté
    peut avoir des capitaux propres négatifs vrais), donc
    _sane_rows ne peut pas trancher. Deux règles :
    - une candidate POSITIVE du même périmètre et de la
      même année bat la négative choisie (la ligne de
      variation ne bat pas le stock du bilan) ;
    - sinon, négative dérisoire devant le total de l'actif
      du même périmètre (< 2 %) = suspecte, l'année est
      retirée (absence honnête) plutôt que servie fausse.
      Négative cohérente en magnitude, ou total de l'actif
      inconnu : servie telle quelle."""
    by_year: dict[int, list] = {}
    for row in rows:
        by_year.setdefault(row.year, []).append(row)
    for year, chosen in list(best.items()):
        if not chosen.value or float(chosen.value) >= 0:
            continue
        scope = getattr(chosen, "scope", None) or "inconnu"
        positives = [
            r for r in by_year.get(year, [])
            if r.value and float(r.value) > 0
            and (getattr(r, "scope", None) or "inconnu")
            in (scope, "inconnu")
        ]
        if positives:
            best[year] = max(
                positives, key=lambda r: _row_rank(db, r))
            continue
        equity_mad = row_mad(chosen)
        if equity_mad is None:
            continue  # échelle inconnue : déjà signalée au rendu
        ta = _total_assets_mad(db, company, year, scope)
        if ta and ta > 0 and abs(equity_mad) \
                < _EQUITY_SUSPECT_FRACTION * ta:
            del best[year]
    return best


def _best_from_rows(db, company, metric, rows):
    rows = _sane_rows(rows, metric)
    _report_years(db, [r.report_id for r in rows])
    best: dict[int, FinancialMetric] = {}
    for row in rows:
        current = best.get(row.year)
        if current is None or _row_rank(db, row) > _row_rank(db, current):
            best[row.year] = row
    best = _arbitrate_scale(db, company, rows, best)
    best = _arbitrate_duplicates(db, company, rows, best)
    best = _arbitrate_wrong_year(db, company, rows, best, metric)
    if metric == "equity":
        best = _arbitrate_equity(db, company, rows, best)
    return best


def _best_rows(db, company: Company, metric: str) -> dict[int, FinancialMetric]:
    """La meilleure ligne par année pour un indicateur : le
    choix brut (_row_rank), puis l'arbitrage d'échelle de
    l'Étape 51, le garde anti-doublon de l'Étape 52 et la
    garde anti-colonne-comparative de l'Étape 85."""
    return _best_from_rows(
        db, company, metric, _metric_rows(db, company, metric))


def _best_rows_many(db, company: Company, metrics) -> dict:
    """{indicateur: {année: ligne}} pour tout un gabarit en
    UNE requête métriques (Étape 86) — même arbitrage que
    _best_rows, champ par champ."""
    metrics = list(dict.fromkeys(metrics))
    by_metric: dict[str, list] = {m: [] for m in metrics}
    for row in _metric_rows_many(db, company, metrics):
        by_metric[row.normalized_metric_name].append(row)
    return {
        m: _best_from_rows(db, company, m, rows)
        for m, rows in by_metric.items()
    }


def _report_year(db, row: FinancialMetric) -> int | None:
    return _report_years(db, [row.report_id]).get(row.report_id)


def _source_for(db, company: Company, row: FinancialMetric) -> dict:
    report = db.query(Report).filter(Report.id == row.report_id).first()
    stem = (
        report.chroma_stem
        if report and report.chroma_stem
        else f"{company.normalized_name}_{report.year if report else row.year}"
    )
    page = row.source_page or 1
    return {
        "label": f"{company.name} ({row.year}), p.{page}",
        "page": page,
        "report": stem,
        "year": str(row.year),
        "url": _pdf_url(stem),
    }



def _label_for(normalized: str, fallback: str) -> str:
    """Le libellé français propre d'un indicateur (« Résultat
    net »), au lieu du libellé brut stocké — qui peut être un
    en-tête de tableau entier de 300 caractères (batterie du
    4 décembre 2026, Q3). Étape 81 : le registre des champs
    est la source (31 libellés) ; le suggesteur reste en
    secours pour tout nom hors registre."""
    try:
        from extraction.registry import get_field

        f = get_field(normalized)
        if f is not None:
            return f.label_fr
    except Exception:
        pass
    try:
        from api.suggest import _METRICS

        for norm, phrase, _words in _METRICS:
            if norm == normalized:
                label = phrase
                for article in ("le ", "la ", "les ", "l'"):
                    if label.startswith(article):
                        label = label[len(article):]
                        break
                return label[:1].upper() + label[1:]
    except Exception:
        pass
    return fallback[:80]


def _render_single(company: Company, row: FinancialMetric, source: dict) -> str:
    # Étape 29b : sans unité stockée, on affiche le chiffre tel
    # quel en disant que l'échelle est inconnue — jamais « MAD »
    # deviné.
    if not row.unit:
        return (
            f"**{_label_for(row.normalized_metric_name, row.metric_name)} — {company.name} ({row.year}) : "
            f"{_fmt(row.value)}** (unité non précisée dans le "
            f"tableau source — échelle inconnue)\n\n"
            f"Chiffre extrait du rapport annuel (p.{source['page']}) — "
            f"base structurée, recopié sans calcul du modèle."
        )
    unit = _UNIT_LABELS.get(row.unit, row.unit)
    # Étape 81 : unité humaine — un montant en milliers à
    # 9 chiffres se relit en milliards entre parenthèses.
    human = ""
    if (row.unit or "").upper() == "KMAD":
        readable = format_mad_human(row_mad(row))
        if readable:
            human = f" ({readable})"
    # Étape 81 : un chiffre social servi faute de consolidé
    # est ÉTIQUETÉ — jamais présenté comme le périmètre
    # par défaut.
    scope_note = ""
    if getattr(row, "scope", None) == "social":
        scope_note = " (comptes sociaux)"
    # Étape 51 : une ligne marquée par l'arbitrage d'échelle
    # (candidates incompatibles, aucune tranchée) se sert
    # avec un ⚠, jamais comme un montant sec.
    warn = ""
    if getattr(row, "_scale_suspect", False):
        warn = (
            "\n\n⚠ D'autres lignes du même indicateur divergent "
            "fortement pour cette année (échelles incompatibles) : "
            "vérifiez ce chiffre à la page source avant de l'utiliser."
        )
    return (
        f"**{_label_for(row.normalized_metric_name, row.metric_name)} — {company.name} ({row.year}) : "
        f"{_fmt(row.value)} {unit}{human}**{scope_note}{warn}\n\n"
        f"Chiffre extrait du rapport annuel (p.{source['page']}) — "
        f"base structurée, recopié sans calcul du modèle."
    )


def _deviant_years(best, years):
    """Étape 28+47 : les années dont le montant, converti en
    MAD avec SON unité, s'écarte de plus de 20 fois de la
    médiane des autres — signature d'une erreur d'échelle à
    l'extraction. Appliqué dans les deux branches d'affichage
    depuis l'Étape 47 : avant, la branche « unité unique » ne
    contrôlait rien (Maroc Telecom : 5 644 052 KMAD au milieu
    d'années à ~8 000, sans aucun avertissement). Les lignes
    sans unité sont hors contrôle (échelle inconnue)."""
    converted = {
        y: mad
        for y in years
        if (mad := row_mad(best[y])) is not None
    }
    if len(converted) < 3:
        return []
    ordered = sorted(abs(v) for v in converted.values())
    median = ordered[len(ordered) // 2]
    if median <= 0:
        return []
    return [
        y for y, v in converted.items()
        if abs(v) > 20 * median or abs(v) < median / 20
    ]


def _deviant_note(deviant):
    return [
        "",
        f"⚠ Année(s) {', '.join(str(y) for y in deviant)} : "
        "l'unité stockée rend le montant incohérent avec "
        "les autres années — probablement une erreur "
        "d'unité à l'extraction ; vérifiez dans le PDF.",
    ]


def _render_all_years(
    company: Company, label: str, best: dict[int, FinancialMetric],
    sources: list[dict],
) -> str:
    years = sorted(best)
    units = {best[y].unit for y in years}
    single_unit = len(units) == 1
    lines = [f"### {label} — {company.name} (toutes les années)", ""]
    if single_unit:
        only = units.pop()
        unit = (
            _UNIT_LABELS.get(only, only) if only
            else "unité non précisée"
        )
        lines += [f"| Année | Montant ({unit}) |", "| --- | --- |"]
        lines += [f"| {y} | {_fmt(best[y].value)} |" for y in years]
    else:
        # Unités différentes selon les années (erreur d'unité
        # possible) : on les affiche au lieu de les mélanger.
        lines += ["| Année | Montant | Unité |", "| --- | --- | --- |"]
        lines += [
            f"| {y} | {_fmt(best[y].value)} | "
            f"{_UNIT_LABELS.get(best[y].unit, best[y].unit) if best[y].unit else 'non précisée'} |"
            for y in years
        ]
        deviant = _deviant_years(best, years)
        if deviant:
            lines += _deviant_note(deviant)
    if single_unit:
        deviant = _deviant_years(best, years)
        if deviant:
            lines += _deviant_note(deviant)
    lines += [
        "",
        "Chiffres extraits des rapports annuels — base structurée, "
        "recopiés sans calcul du modèle. Détail des pages : "
        + " · ".join(
            f"({company.name} {s['year']}, p.{s['page']})" for s in sources
        ),
    ]
    return "\n".join(lines)


# Étape 87 : concepts que les utilisateurs tapent en forme
# télégraphique mais qui ne sont pas des champs de la base
# structurée (audit des mots courants : effectif, cours,
# actions…). Reconnus + société nommée = réponse
# déterministe ou absence honnête qui dit pourquoi, jamais
# le refus du modèle. Le nombre d'actions, lui, EST en base
# (shares_outstanding, Étape 82) : on le sert.
_CONCEPTS = (
    (("nombre d actions", "nombre de titres", "actions en circulation"),
     "shares"),
    (("effectif", "effectifs", "salaries", "employes",
      "nombre de salaries", "headcount"), "effectif"),
    (("cours de l action", "cours boursier", "cours de bourse",
      "prix de l action", "share price", "stock price"), "cours"),
    (("capitalisation", "market cap"), "capitalisation"),
    (("per", "price earning"), "per"),
    (("rendement du dividende", "dividend yield"), "yield"),
)


def _concept_answer(question, company_normalized, wanted):
    folded = _fold(question).replace("'", " ")
    tokens = set(re.findall(r"[a-z]+", folded))
    kind = None
    for markers, name in _CONCEPTS:
        for marker in markers:
            if " " in marker:
                if marker in folded:
                    kind = name
                    break
            elif marker in tokens:
                kind = name
                break
        if kind:
            break
    if kind is None:
        return None
    db = SessionLocal()
    try:
        company = (
            db.query(Company)
            .filter(Company.normalized_name == company_normalized)
            .first()
        )
        if company is None:
            from api.statement_tables import _find_company

            company = _find_company(db, company_normalized)
        if company is None:
            return None
        if kind == "shares":
            from db.models import SharesOutstanding

            rows = (
                db.query(SharesOutstanding)
                .filter_by(company_id=company.id)
                .order_by(SharesOutstanding.year)
                .all()
            )
            usable = [
                r for r in rows
                if r.shares_end or r.shares_weighted_avg
            ]
            if wanted is not None:
                row = next(
                    (r for r in usable if r.year == wanted), None)
                if row is not None:
                    count = row.shares_end or row.shares_weighted_avg
                    nominal = (
                        f", nominal {_fmt(row.nominal_mad)} MAD"
                        if row.nominal_mad else "")
                    return (
                        f"**Nombre d'actions — {company.name} "
                        f"({wanted}) : {_fmt(count)} actions**"
                        f"{nominal}\n\n"
                        f"Extrait du rapport annuel — base "
                        f"structurée, recopié sans calcul du "
                        f"modèle.",
                        [],
                    )
                years = ", ".join(str(r.year) for r in usable)
                return (
                    f"**Nombre d'actions — {company.name} "
                    f"({wanted}) : pas de donnée structurée.**"
                    + (f"\n\nAnnées disponibles : {years}."
                       if years else
                       "\n\nLe nombre d'actions n'a pas encore "
                       "été extrait pour cette société."),
                    [],
                )
            if usable:
                lines = [
                    f"### Nombre d'actions — {company.name} "
                    f"(toutes les années)",
                    "", "| Année | Actions |", "| --- | --- |",
                ]
                lines += [
                    f"| {r.year} | "
                    f"{_fmt(r.shares_end or r.shares_weighted_avg)} |"
                    for r in usable
                ]
                return "\n".join(lines), []
            return (
                f"**Nombre d'actions — {company.name} : pas de "
                f"donnée structurée.**\n\nLe nombre d'actions "
                f"n'a pas encore été extrait pour cette "
                f"société.",
                [],
            )
        reasons = {
            "effectif": (
                "L'effectif",
                "n'est pas encore extrait en base structurée "
                "(il figure dans la partie sociale du rapport "
                "annuel, hors états financiers)"),
            "cours": (
                "Le cours de l'action",
                "est une donnée de marché : AnnualEdge ne "
                "couvre que les rapports annuels supervisés "
                "par l'AMMC, pas les cotations"),
            "capitalisation": (
                "La capitalisation boursière",
                "demande le cours de marché, qu'AnnualEdge "
                "ne couvre pas (rapports annuels AMMC "
                "uniquement)"),
            "per": (
                "Le PER",
                "demande le cours de marché, qu'AnnualEdge "
                "ne couvre pas — le BPA, lui, est calculable "
                "(demandez « bpa »)"),
            "yield": (
                "Le rendement du dividende",
                "demande le cours de marché, qu'AnnualEdge "
                "ne couvre pas — le dividende par action, "
                "lui, est en base (demandez « dividende »)"),
        }
        label, why = reasons[kind]
        when = f" ({wanted})" if wanted is not None else ""
        return (
            f"**{label} — {company.name}{when} : non "
            f"disponible dans la base structurée.**\n\n"
            f"{label} {why}. Demandez par exemple son "
            f"résultat net, son bilan ou son dividende.",
            [],
        )
    finally:
        db.close()


def metric_answer(
    question: str, company_normalized: str | None, year=None,
    metric_hint: str | None = None,
) -> tuple[str, list[dict]] | None:
    """Le point d'entrée, appelé par api/chat.py après le mode
    tableau. Rend (texte, sources) ou None (le chat continue)."""
    if not company_normalized:
        return None
    folded = _fold(question)
    if any(word in folded for word in _EXCLUDED):
        return None
    named = _companies_in_question(question)
    if len(named) >= 2:
        return None  # comparaison : voir comparison_answer
    from extraction.vocabulary import normalize_metric_name_fuzzy as normalize_metric_name

    metric = normalize_metric_name(question)
    if metric is None:
        # Étape 87 : concept reconnu hors champs (effectif,
        # cours, nombre d'actions…) — avant l'indicateur
        # hérité, c'est la demande écrite qui prime.
        try:
            concept = _concept_answer(
                question, company_normalized, _wanted_year(year))
        except Exception as exc:
            print(f"[concept] indisponible "
                  f"({type(exc).__name__}: {exc})")
            concept = None
        if concept is not None:
            return concept
        # Étape 43 : l'indicateur hérité de la conversation
        # (« Et pour CIH ? » après une question sur le résultat
        # net) — seulement si la question n'en nomme aucun.
        metric = metric_hint
    if metric is None:
        return None
    try:
        return _build(company_normalized, metric, _wanted_year(year))
    except Exception as exc:
        # Étape 86 : indicateur reconnu + société nommée =
        # jamais de chute dans le LLM, même si la base casse
        # (cas réel : LookupError enum « template »). Absence
        # honnête déterministe ; le log garde la cause.
        print(f"[réponse directe] indisponible ({type(exc).__name__}: {exc})")
        label = _label_for(metric, metric)
        wanted = _wanted_year(year)
        when = f" ({wanted})" if wanted else ""
        return (
            f"**{label}{when} : non disponible dans la base "
            f"structurée pour le moment.**\n\n"
            f"Le chiffre n'a pas pu être lu en base structurée. "
            f"Réessayez dans un instant, ou demandez un autre "
            f"indicateur de cette société.",
            [],
        )


def _build(
    company_normalized: str, metric: str, wanted: int | None
) -> tuple[str, list[dict]] | None:
    db = SessionLocal()
    try:
        company = (
            db.query(Company)
            .filter(Company.normalized_name == company_normalized)
            .first()
        )
        if company is None:
            return None
        best = _best_rows(db, company, metric)
        if wanted is not None:
            row = best.get(wanted)
            if row is None:
                # Étape 44 : l'année demandée manque en base
                # structurée — plutôt qu'un refus sec, on sert
                # l'année la plus proche EN LE DISANT (à égalité,
                # l'année passée). Vu en vrai : « Et pour CIH ? »
                # (résultat net hérité, 2022) restait sans réponse
                # alors que 2021 existe.
                if not best:
                    # Étape 87 : indicateur RECONNU + société
                    # nommée = absence honnête déterministe,
                    # pour TOUS les champs (avant : seuls les
                    # champs de gabarit ; un champ commun sans
                    # donnée — « capital cih 2025 » — rendait
                    # None et partait dans le refus du modèle).
                    from extraction.registry import FIELDS

                    field = FIELDS.get(metric)
                    label = field.label_fr if field else _label_for(
                        metric, metric)
                    return (
                        f"**{label} — {company.name} "
                        f"({wanted}) : pas de donnée "
                        f"structurée.**\n\n"
                        f"Cet indicateur n'a pas encore été "
                        f"extrait pour {company.name} (aucune "
                        f"année en base). Le chiffre peut "
                        f"exister dans le rapport annuel — il "
                        f"n'est pas encore dans la base "
                        f"structurée. Demandez par exemple son "
                        f"bilan ou son résultat net.",
                        [],
                    )
                nearest = min(best, key=lambda y: (abs(y - wanted), y))
                row = best[nearest]
                source = _source_for(db, company, row)
                note = (
                    f"⚠ Pas de donnée structurée pour {company.name} "
                    f"en {wanted} — voici l'année la plus proche "
                    f"disponible :\n\n"
                )
                return note + _render_single(company, row, source), [source]
            source = _source_for(db, company, row)
            return _render_single(company, row, source), [source]
        if not best:
            # Étape 87 : même contrat sans année demandée.
            label = _label_for(metric, metric)
            return (
                f"**{label} — {company.name} : pas de donnée "
                f"structurée.**\n\n"
                f"Cet indicateur n'a pas encore été extrait "
                f"pour {company.name} (aucune année en base). "
                f"Demandez par exemple son bilan ou son "
                f"résultat net.",
                [],
            )
        if len(best) == 1:
            row = next(iter(best.values()))
            source = _source_for(db, company, row)
            return _render_single(company, row, source), [source]
        sources = [_source_for(db, company, best[y]) for y in sorted(best)]
        label = _label_for(metric, best[max(best)].metric_name)
        return _render_all_years(company, label, best, sources), sources
    finally:
        db.close()


def comparison_answer(
    question: str, year=None
) -> tuple[str, list[dict]] | None:
    """« Compare le résultat net de COSUMAR et de CIH en 2021 » :
    exactement deux sociétés nommées + un indicateur + une année
    -> les deux chiffres de la base et l'écart, sans le modèle."""
    folded = _fold(question)
    if any(word in folded for word in _EXCLUDED):
        return None
    named = _companies_in_question(question)
    if len(named) != 2:
        return None
    from extraction.vocabulary import normalize_metric_name_fuzzy as normalize_metric_name

    metric = normalize_metric_name(question)
    wanted = _wanted_year(year)
    if metric is None or wanted is None:
        return None
    try:
        db = SessionLocal()
        try:
            parts: list[tuple[Company, FinancialMetric, dict]] = []
            for norm in named:
                company = (
                    db.query(Company)
                    .filter(Company.normalized_name == norm)
                    .first()
                )
                if company is None:
                    return None
                row = _best_rows(db, company, metric).get(wanted)
                if row is None:
                    return None
                parts.append((company, row, _source_for(db, company, row)))

            # Le rendu se fait DANS la session : après fermeture,
            # les objets détachés ne répondent plus.
            (c1, r1, s1), (c2, r2, s2) = parts
            # Étape 28 : conversion dans une unité commune avant
            # tout affichage ; unité non monétaire = incomparable.
            mad1 = row_mad(r1)
            mad2 = row_mad(r2)
            if mad1 is None or mad2 is None:
                return None
            # Étape 86 : un montant dérisoire devant l'échelle
            # de SA société (< 0,01 % du total bilan/CA/PNB)
            # est une unité mal lue (batterie Étape 85 : RN
            # BMCI servi 0,9 MMAD, CIH 90,2 MMAD — ~1 000×
            # trop petits), pas un résultat. Comparaison
            # honnêtement refusée, jamais un tableau propre
            # sur des échelles fausses.
            for comp, mad in ((c1, mad1), (c2, mad2)):
                anchor = _company_scale_mad(db, comp, wanted)
                if anchor and abs(mad) < anchor * _DERISORY_FRACTION:
                    label = _label_for(metric, metric)
                    return (
                        f"**{label} ({wanted}) — comparaison non "
                        f"servable depuis la base structurée.**\n\n"
                        f"Le chiffre stocké pour {comp.name} a une "
                        f"échelle incohérente avec la taille de la "
                        f"société (unité probablement mal lue à "
                        f"l'extraction) : le comparer serait "
                        f"trompeur. Vérifiez à la page source du "
                        f"rapport {comp.name} {wanted}.",
                        [s1, s2],
                    )
            unit, divisor = _display_unit([mad1, mad2])
            lines = [
                f"### {_label_for(metric, metric)} ({wanted}) — comparaison",
                "",
                f"| Société | Montant ({unit}) |",
                "| --- | --- |",
                f"| {c1.name} | {_fmt(mad1 / divisor)} |",
                f"| {c2.name} | {_fmt(mad2 / divisor)} |",
                "",
                f"Écart : **{_fmt(abs(mad1 - mad2) / divisor)} {unit}** "
                f"en faveur de {c1.name if mad1 >= mad2 else c2.name}.",
                "",
                "Chiffres extraits des rapports annuels — base structurée, "
                "recopiés sans calcul du modèle.",
            ]
            return "\n".join(lines), [s1, s2]
        finally:
            db.close()
    except Exception as exc:
        print(f"[comparaison] indisponible ({type(exc).__name__}: {exc})")
        return None
