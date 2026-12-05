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
}

# Conversion vers le MAD — Étape 28 : comparer ou aligner des
# montants exige une unité COMMUNE. L'ancien code étiquetait les
# deux sociétés avec l'unité de la première (la batterie pièges
# du 4 décembre 2026 a affiché un écart en « % » parce que la
# ligne CIH portait cette unité). Une unité inconnue ou non
# monétaire (« % ») rend les montants incomparables : on rend
# None et le chat suit son chemin normal.
_UNIT_TO_MAD = {"MAD": 1.0, "KMAD": 1_000.0, "MMAD": 1_000_000.0}


def _to_mad(value, unit) -> float | None:
    # Étape 29b : une unité ABSENTE n'est plus traitée comme du
    # MAD — l'échelle est inconnue (cas réel : les annexes
    # bancaires impriment leurs montants en milliers sans le
    # redire sur chaque page). Deviner ×1 fabriquerait des
    # écarts faux dans les comparaisons ; on rend None, comme
    # pour une unité non monétaire.
    if not unit:
        return None
    mult = _UNIT_TO_MAD.get(unit.upper())
    if mult is None or value is None:
        return None
    return float(value) * mult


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


def _best_rows(db, company: Company, metric: str) -> dict[int, FinancialMetric]:
    """La meilleure ligne par année pour un indicateur : confiance
    la plus haute ; à égalité, le rapport de l'année elle-même
    plutôt que la colonne comparative du rapport suivant.

    Étape 28b : à année égale, une ligne dont l'unité est
    monétaire (MAD/KMAD/MMAD) passe AVANT une ligne d'unité non
    monétaire (« % ») — pour un montant, une unité « % » est une
    erreur d'extraction, et elle empoisonnait les comparaisons
    (CIH 2021). S'il n'existe que la ligne fautive, elle reste
    choisie : on affiche ce qui est stocké, sans inventer."""
    rows = (
        db.query(FinancialMetric)
        .filter(
            FinancialMetric.company_id == company.id,
            FinancialMetric.normalized_metric_name == metric,
            FinancialMetric.value.isnot(None),
            FinancialMetric.confidence >= _MIN_CONFIDENCE,
        )
        .all()
    )
    best: dict[int, FinancialMetric] = {}
    for row in rows:
        current = best.get(row.year)
        if current is None:
            best[row.year] = row
            continue
        cur_own = 1 if _report_year(db, current) == current.year else 0
        new_own = 1 if _report_year(db, row) == row.year else 0
        cur_money = 1 if (current.unit or "MAD").upper() in _UNIT_TO_MAD else 0
        new_money = 1 if (row.unit or "MAD").upper() in _UNIT_TO_MAD else 0
        if (new_money, float(row.confidence), new_own) > (
            cur_money, float(current.confidence), cur_own
        ):
            best[row.year] = row
    return best


def _report_year(db, row: FinancialMetric) -> int | None:
    report = db.query(Report).filter(Report.id == row.report_id).first()
    return report.year if report else None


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
    4 décembre 2026, Q3). Les phrases canoniques vivent dans le
    suggesteur ; on retire l'article et on met la majuscule."""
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
    return (
        f"**{_label_for(row.normalized_metric_name, row.metric_name)} — {company.name} ({row.year}) : "
        f"{_fmt(row.value)} {unit}**\n\n"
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
        if (mad := _to_mad(best[y].value, best[y].unit)) is not None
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
    from extraction.vocabulary import normalize_metric_name

    metric = normalize_metric_name(question)
    if metric is None:
        # Étape 43 : l'indicateur hérité de la conversation
        # (« Et pour CIH ? » après une question sur le résultat
        # net) — seulement si la question n'en nomme aucun.
        metric = metric_hint
    if metric is None:
        return None
    try:
        return _build(company_normalized, metric, _wanted_year(year))
    except Exception as exc:  # base éteinte, table absente, etc.
        print(f"[réponse directe] indisponible ({type(exc).__name__}: {exc})")
        return None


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
                    return None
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
            return None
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
    from extraction.vocabulary import normalize_metric_name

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
            mad1 = _to_mad(r1.value, r1.unit)
            mad2 = _to_mad(r2.value, r2.unit)
            if mad1 is None or mad2 is None:
                return None
            unit, divisor = _display_unit([mad1, mad2])
            lines = [
                f"### {r1.metric_name} ({wanted}) — comparaison",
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
