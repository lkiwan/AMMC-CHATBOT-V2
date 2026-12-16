"""Alias historiques et sociétés hors périmètre (Étape 81,
Phase 0 du plan gabarits).

Les utilisateurs tapent « bmce » (ancien nom de Bank of
Africa), « ocp » (non cotée), « banque populaire » (groupe
non coté), « marjane » (non cotée)… Sans ce registre :
« rn ocp 2024 » reçoit la réponse générique « société
inconnue » alors qu'on sait exactement pourquoi il n'y a
pas de chiffre, et « bmce » ne résout vers personne.

Chaque entrée : alias plié (minuscules sans accents),
statut, société cible (nom normalisé du corpus) quand elle
existe, et la réponse honnête préparée pour les non-cotées.
Le code est la source ; la table company_aliases en est le
miroir (sync_company_aliases), le serving lit le code —
aucune dépendance base dans le chemin de réponse.

Règle : un alias ne résout que si sa cible existe dans le
corpus ; une non-cotée ne se substitue JAMAIS à une cotée
voisine (Marjane ≠ LabelVie, Wafa Assurance ≠ Attijariwafa).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass


def _fold(text: str) -> str:
    return (
        unicodedata.normalize("NFD", text or "")
        .encode("ascii", "ignore")
        .decode()
        .lower()
    )


@dataclass(frozen=True)
class CompanyAlias:
    alias: str  # plié, peut être multi-mots (« banque populaire »)
    status: str  # cotee | non_cotee | ancien_nom | groupe
    target: str | None = None  # nom normalisé du corpus
    note_fr: str | None = None  # réponse honnête (non-cotées)


ALIASES: tuple[CompanyAlias, ...] = (
    # Anciens noms / sigles usuels de sociétés cotées.
    CompanyAlias("bmce", "ancien_nom", "bank_of_africa"),
    CompanyAlias("boa", "cotee", "bank_of_africa"),
    CompanyAlias("attijari", "cotee", "attijariwafa_bank"),
    # Wafa Assurance est cotée et distincte d'Attijariwafa :
    # « wafa » ne doit jamais partir chez la banque.
    CompanyAlias("wafa", "cotee", "wafa_assurance"),
    # Non cotées fréquemment demandées.
    CompanyAlias(
        "ocp", "non_cotee", None,
        "l'OCP (Office Chérifien des Phosphates) n'est pas "
        "cotée à la Bourse de Casablanca : il n'y a donc pas "
        "d'actions OCP à acheter, et AnnualEdge ne couvre que "
        "les sociétés cotées supervisées par l'AMMC",
    ),
    CompanyAlias(
        "banque populaire", "groupe", None,
        "le Groupe Banque Populaire (Banque Centrale "
        "Populaire) n'est pas coté à la Bourse de Casablanca "
        "en tant que tel ; seules certaines de ses filiales "
        "le sont",
    ),
    CompanyAlias(
        "credit populaire", "groupe", None,
        "le Crédit Populaire du Maroc n'est pas coté à la "
        "Bourse de Casablanca en tant que tel",
    ),
    CompanyAlias(
        "marjane", "non_cotee", None,
        "Marjane Holding n'est pas cotée à la Bourse de "
        "Casablanca ; AnnualEdge ne couvre que les sociétés "
        "cotées supervisées par l'AMMC",
    ),
    CompanyAlias(
        "marjane holding", "non_cotee", None,
        "Marjane Holding n'est pas cotée à la Bourse de "
        "Casablanca ; AnnualEdge ne couvre que les sociétés "
        "cotées supervisées par l'AMMC",
    ),
)

_BY_ALIAS: dict[str, CompanyAlias] = {a.alias: a for a in ALIASES}


def resolution_aliases() -> dict[str, str]:
    """Alias → société normalisée, pour l'index de résolution
    (ancien nom / sigle d'une cotée). L'appelant vérifie que
    la cible existe dans le corpus."""
    return {
        a.alias: a.target
        for a in ALIASES
        if a.target and " " not in a.alias
    }


def boundary_match(question: str) -> CompanyAlias | None:
    """La société hors périmètre nommée dans la question,
    ou None. Correspondance sur mots entiers, alias les
    plus longs d'abord (« marjane holding » avant
    « marjane »)."""
    folded = _fold(question)
    for alias in sorted(_BY_ALIAS, key=len, reverse=True):
        entry = _BY_ALIAS[alias]
        if entry.status not in ("non_cotee", "groupe"):
            continue
        if re.search(rf"\b{re.escape(alias)}\b", folded):
            return entry
    return None


def sync_company_aliases(db, companies_by_norm: dict | None = None) -> int:
    """Recharge le miroir base depuis le code. companies_by_norm :
    nom normalisé → id, pour relier les alias de cotées.
    L'appelant commit."""
    from db.models import CompanyAlias as CompanyAliasRow

    companies_by_norm = companies_by_norm or {}
    existing = {
        row.alias_folded: row
        for row in db.query(CompanyAliasRow).all()
    }
    for entry in ALIASES:
        row = existing.pop(entry.alias, None)
        if row is None:
            row = CompanyAliasRow(alias_folded=entry.alias)
            db.add(row)
        row.company_id = companies_by_norm.get(entry.target)
        row.status = entry.status
        row.note_fr = entry.note_fr
    for stale in existing.values():
        db.delete(stale)
    db.flush()
    return len(ALIASES)
