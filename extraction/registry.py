"""Le registre des champs — la carte d'identité de chaque
indicateur (Étape 81, Phase 0 du plan gabarits).

Avant : un indicateur n'existait que comme une entrée du
dictionnaire d'alias (extraction/vocabulary.py), une ligne des
tables de catégorie/état, un libellé dans le suggesteur, un
ensemble « structurellement positif » dans le serving… Quatre
vérités partielles qui pouvaient diverger en silence.

Ici : UNE entrée par champ — nom unique stable, libellé
français, catégorie, état, alias d'EXTRACTION (repris du
vocabulaire, jamais recopiés à la main), alias de QUESTION
(les formes courtes que les utilisateurs tapent : « ca »,
« rn », « dps »…), et le drapeau « structurellement positif »
(une ligne négative y est une erreur de lecture, Étape 80).

Les alias d'extraction et de question restent deux listes
séparées : un alias de question (« ca ») ne doit jamais
mapper un libellé de rapport, et inversement (leçon des
Étapes 54/71).

Le registre vit dans le code, versionné par git
(REGISTRY_VERSION). La table field_registry en base n'est
qu'un miroir requêtable (classements, tableaux de bord),
rechargé depuis ce fichier par sync_field_registry() —
jamais éditée à la main.

Phase 0 : les 31 indicateurs existants, mêmes noms, zéro
rupture. Les gabarits par cadre (banque IFRS, PCG, IFRS
industriel…) viendront référencer ces champs et en ajouter.
"""
from __future__ import annotations

from dataclasses import dataclass, field as _dc_field

from extraction.vocabulary import (
    _CATEGORY_MAP,
    _STATEMENT_MAP,
    METRIC_ALIASES,
)

REGISTRY_VERSION = 1

# Libellés français propres, un par champ. C'est ce que
# l'utilisateur lit dans les réponses ; le libellé brut du
# rapport reste en provenance (financial_metrics.metric_name).
_LABELS_FR: dict[str, str] = {
    "revenue": "Chiffre d'affaires",
    "net_banking_income": "Produit net bancaire",
    "gross_profit": "Marge brute",
    "operating_income": "Résultat d'exploitation",
    "ebitda": "EBITDA",
    "finance_result": "Résultat financier",
    "profit_before_tax": "Résultat avant impôt",
    "income_tax": "Impôt sur le résultat",
    "net_income": "Résultat net",
    "net_income_group_share": "Résultat net part du groupe",
    "minority_interests": "Intérêts minoritaires",
    "total_assets": "Total de l'actif",
    "current_assets": "Actif courant",
    "non_current_assets": "Actif non courant",
    "cash": "Trésorerie",
    "receivables": "Créances",
    "inventory": "Stocks",
    "total_liabilities": "Total du passif",
    "current_liabilities": "Passif courant",
    "non_current_liabilities": "Passif non courant",
    "debt": "Dette",
    "equity": "Capitaux propres",
    "share_capital": "Capital social",
    "operating_cash_flow": "Flux de trésorerie d'exploitation",
    "investing_cash_flow": "Flux de trésorerie d'investissement",
    "financing_cash_flow": "Flux de trésorerie de financement",
    "capex": "Investissements (capex)",
    "free_cash_flow": "Free cash flow",
    "net_change_in_cash": "Variation de trésorerie",
    "dividend_per_share": "Dividende par action",
    "dividends": "Dividendes versés (total)",
}

# Les formes que les utilisateurs tapent, pas celles des
# rapports. « ca » et « rn » sont la forme télégraphique
# d'Omar (info + société + année, Étape 71).
_QUESTION_ALIASES: dict[str, tuple[str, ...]] = {
    "revenue": ("ca", "chiffre d'affaires", "ventes", "revenue"),
    "net_banking_income": ("pnb", "produit net bancaire"),
    "gross_profit": ("marge brute",),
    "operating_income": ("rex", "résultat d'exploitation"),
    "ebitda": ("ebitda", "ebe"),
    "finance_result": ("résultat financier",),
    "profit_before_tax": ("résultat avant impôt",),
    "income_tax": ("impôt", "is"),
    "net_income": ("rn", "résultat net", "bénéfice net", "net income"),
    "net_income_group_share": ("rnpg", "résultat net part du groupe"),
    "minority_interests": ("minoritaires",),
    "total_assets": ("total actif", "total de l'actif", "total assets"),
    "current_assets": ("actif courant", "actif circulant"),
    "non_current_assets": ("actif non courant", "actif immobilisé"),
    "cash": ("trésorerie", "liquidités", "cash"),
    "receivables": ("créances", "créances clients"),
    "inventory": ("stocks", "stock"),
    "total_liabilities": ("total passif", "total du passif"),
    "current_liabilities": ("passif courant", "passif circulant"),
    "non_current_liabilities": ("passif non courant",),
    "debt": ("dette", "endettement", "dettes"),
    "equity": ("capitaux propres", "fonds propres", "equity"),
    "share_capital": ("capital social", "capital"),
    "operating_cash_flow": ("flux d'exploitation", "cash flow d'exploitation"),
    "investing_cash_flow": ("flux d'investissement",),
    "financing_cash_flow": ("flux de financement",),
    "capex": ("capex", "investissements"),
    "free_cash_flow": ("free cash flow", "fcf"),
    "net_change_in_cash": ("variation de trésorerie",),
    "dividend_per_share": ("dps", "dividende par action"),
    "dividends": ("dividende", "dividendes", "dividend"),
}

# Grandeurs structurellement positives : une ligne négative
# y est une erreur de lecture (ligne de variation, signe de
# colonne — cas CIH PNB −746 650 KMAD, Étape 80). Le serving
# (api/direct_answers._POSITIVE_METRICS) doit rester égal à
# cet ensemble ; un test le vérifie pour empêcher la dérive.
STRUCTURALLY_POSITIVE: frozenset[str] = frozenset({
    "revenue", "net_banking_income", "total_assets",
    "current_assets", "non_current_assets", "equity",
    "share_capital", "total_liabilities",
    "current_liabilities", "non_current_liabilities",
    "inventory", "receivables",
})


@dataclass(frozen=True)
class Field:
    """Un champ du registre. name est stable pour toujours :
    les questions, l'historique et la base pointent dessus.
    Un renommage = un nouveau champ + alias de compatibilité,
    jamais un renommage silencieux."""
    name: str
    label_fr: str
    category: str
    statement: str  # income_statement | balance_sheet | cash_flow | other
    aliases_extract: tuple[str, ...] = ()
    aliases_question: tuple[str, ...] = ()
    structurally_positive: bool = False
    kind: str = "detail"  # total | detail | dont (gabarits, phases suivantes)
    frameworks: tuple[str, ...] = ()  # vide = tous cadres (phase 0)
    unit_family: str = "monnaie"  # monnaie | pourcent | nombre | par_action
    source: str = "etat"  # etat | annexe (réglementaire, phases suivantes)


def _build_fields() -> dict[str, Field]:
    fields: dict[str, Field] = {}
    for name, aliases in METRIC_ALIASES.items():
        fields[name] = Field(
            name=name,
            label_fr=_LABELS_FR.get(name, name),
            category=_CATEGORY_MAP.get(name, "other"),
            statement=_STATEMENT_MAP.get(name, "other"),
            aliases_extract=tuple(aliases),
            aliases_question=_QUESTION_ALIASES.get(name, ()),
            structurally_positive=name in STRUCTURALLY_POSITIVE,
            unit_family=(
                "par_action" if name == "dividend_per_share" else "monnaie"
            ),
        )
    return fields


FIELDS: dict[str, Field] = _build_fields()


def get_field(name: str) -> Field | None:
    return FIELDS.get(name)


def sync_field_registry(db) -> int:
    """Recharge le miroir base depuis le code. Le code est la
    source, la base un cache requêtable : on écrase les
    entrées connues, on ajoute les nouvelles, on retire
    celles que le code ne connaît plus. Rend le nombre de
    champs synchronisés. L'appelant commit."""
    from db.models import FieldRegistry

    existing = {row.name: row for row in db.query(FieldRegistry).all()}
    for name, f in FIELDS.items():
        row = existing.pop(name, None)
        if row is None:
            row = FieldRegistry(name=name)
            db.add(row)
        row.label_fr = f.label_fr
        row.category = f.category
        row.statement = f.statement
        row.kind = f.kind
        row.frameworks = list(f.frameworks)
        row.aliases_question = list(f.aliases_question)
        row.structurally_positive = f.structurally_positive
        row.unit_family = f.unit_family
        row.source = f.source
        row.version = REGISTRY_VERSION
    for stale in existing.values():
        db.delete(stale)
    db.flush()
    return len(FIELDS)
