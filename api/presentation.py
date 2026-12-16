"""Étape 53 — La présentation d'une société, depuis la base.

POURQUOI CE FICHIER EXISTE
--------------------------
« Presente moi cosumar en 2024 » n'avait AUCUNE route
déterministe : les réponses directes excluent volontairement
les présentations (voir les règles de l'Étape 22), donc la
question partait au modèle avec des morceaux de texte.
Vérifié en direct le 6 décembre 2026 : la question a échoué
deux fois (« Le modèle n'a pas pu générer de réponse »), et
la reformulation qui a répondu a cousu des nombres faux lus
dans l'infographie « chiffres clés » de la p.16 — chiffre
d'affaires « 1 07 361,2 » (deux nombres fusionnés), EBE
quasi égal au chiffre d'affaires, « 5 190,7 jours d'arrêt ».

Or une présentation, c'est un ensemble FIXE de chiffres clés
— exactement ce que la base structurée sait servir sans
calcul et sans modèle. Ce module la construit donc depuis
PostgreSQL, comme les autres réponses directes.

LES RÈGLES
----------
- Un marqueur de présentation (« présente », « présentation »,
  « aperçu », « qui est »), UNE société résolue, et AUCUN
  indicateur précis demandé : si un indicateur est nommé,
  ce n'est plus une présentation — les autres couches
  répondent. Un état nommé (bilan, compte de résultat…)
  relève du mode tableau, pas d'ici.
- Les chiffres clés d'UNE année : chiffre d'affaires ou
  produit net bancaire, résultat d'exploitation, résultat
  net, capitaux propres, total du bilan — ceux qui existent.
- L'année demandée si elle porte au moins 3 chiffres clés ;
  sinon l'année la plus complète, ANNONCÉE par un ⚠ (jamais
  de substitution silencieuse).
- Moins de 3 chiffres clés partout : on s'abstient (None)
  et le chemin normal du chat continue.
"""

from __future__ import annotations

from db.models import Company
from db.session import SessionLocal

import api.direct_answers as da

_MARKERS = ("presente", "presentation", "apercu", "qui est")

# Les chiffres clés d'une présentation, dans l'ordre
# d'affichage. Une banque n'a pas de chiffre d'affaires :
# son produit net bancaire prend la place.
_KEY_METRICS = (
    "revenue",
    "net_banking_income",
    "operating_income",
    "net_income",
    "total_equity",
    "total_assets",
)

_MIN_FIGURES = 3


def presentation_answer(
    question: str, company: str | None = None, year=None
) -> tuple[str, list[dict]] | None:
    """« Présente-moi COSUMAR en 2024 » -> les chiffres clés
    de l'année, lus dans la base structurée (voir l'en-tête
    du module pour les règles). None si ce n'est pas une
    présentation ou si la base n'a pas de quoi la servir."""
    folded = da._fold(question)
    if not any(marker in folded for marker in _MARKERS):
        return None
    # Un indicateur précis nommé = une question de chiffre,
    # pas une présentation.
    from extraction.vocabulary import normalize_metric_name_fuzzy as normalize_metric_name

    if normalize_metric_name(question) is not None:
        return None
    # Un état nommé relève du mode tableau.
    from api.statement_tables import detect_statement_kind

    if detect_statement_kind(question) is not None:
        return None
    # La société : celle du contexte, sinon exactement une
    # société nommée dans la question.
    norm = company
    if not norm:
        named = da._companies_in_question(question)
        if len(named) != 1:
            return None
        norm = named[0]
    wanted = da._wanted_year(year)
    try:
        db = SessionLocal()
        try:
            comp = (
                db.query(Company)
                .filter(Company.normalized_name == norm)
                .first()
            )
            if comp is None:
                return None
            # Les chiffres clés disponibles, par année.
            figures: dict[int, list] = {}
            for metric in _KEY_METRICS:
                for y, row in da._best_rows(db, comp, metric).items():
                    figures.setdefault(y, []).append((metric, row))
            if not figures:
                return None
            if wanted is not None and len(figures.get(wanted, [])) >= _MIN_FIGURES:
                chosen = wanted
            else:
                chosen = max(figures, key=lambda y: (len(figures[y]), y))
                if len(figures[chosen]) < _MIN_FIGURES:
                    return None
            rows = figures[chosen]
            mads = {
                metric: da._to_mad(row.value, row.unit)
                for metric, row in rows
            }
            rows = [(m, r) for m, r in rows if mads[m] is not None]
            if len(rows) < _MIN_FIGURES:
                return None
            unit, divisor = da._display_unit([mads[m] for m, _ in rows])
            lines = [f"### Présentation — {comp.name} — exercice {chosen}", ""]
            if comp.sector:
                lines += [f"Secteur : {comp.sector}", ""]
            if wanted is not None and chosen != wanted:
                lines += [
                    f"⚠ L'année {wanted} n'a pas assez de chiffres en "
                    f"base — voici {chosen}, l'année la plus complète.",
                    "",
                ]
            lines += [
                f"| Indicateur | Montant ({unit}) |",
                "| --- | --- |",
            ]
            for metric, row in rows:
                lines.append(
                    f"| {da._label_for(metric, row.metric_name)} | "
                    f"{da._fmt(mads[metric] / divisor)} |"
                )
            lines += [
                "",
                "Chiffres extraits des rapports annuels — base "
                "structurée, recopiés sans calcul du modèle. "
                "Présentation chiffrée : pour l'activité et "
                "l'histoire de la société, posez une question précise.",
            ]
            sources = [da._source_for(db, comp, row) for _m, row in rows]
            return "\n".join(lines), sources
        finally:
            db.close()
    except Exception as exc:
        print(f"[présentation] indisponible ({type(exc).__name__}: {exc})")
        return None
