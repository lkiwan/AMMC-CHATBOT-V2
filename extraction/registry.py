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
    BANK_METRIC_ALIASES,
    METRIC_ALIASES,
)

REGISTRY_VERSION = 2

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
    # Étape 82 (gabarit banque) : postes de bilan et charges
    # stockées en magnitude — un négatif y est une erreur de
    # lecture, comme le PNB négatif CIH de l'Étape 80.
    "cash_central_banks", "financial_assets_fvtpl",
    "financial_assets_fvoci", "interbank_loans",
    "customer_loans", "financial_assets_amortized_cost",
    "equity_method_investments", "investment_property",
    "tangible_fixed_assets", "intangible_fixed_assets",
    "goodwill", "interbank_debt", "customer_deposits",
    "debt_securities_issued", "bank_provisions",
    "subordinated_debt", "general_operating_expenses",
    "cost_of_risk",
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
    parent_field: str | None = None  # ligne [dont] : champ parent
    templates: tuple[str, ...] = ()  # gabarits (Étape 82 : banque_ifrs)

# ── Gabarit banque IFRS (Étape 82, Phase 1) ───────────────────
# nom -> (libellé FR, section, kind, parent, alias de question)
# Les alias d'extraction vivent dans vocabulary.BANK_METRIC_ALIASES
# (appariement contraint) ; ici la carte d'identité du champ.
_BANK_FIELD_SPECS: dict[str, tuple] = {
    "cash_central_banks": ("Caisse et banques centrales", "bilan_actif", "detail", None, ("caisse banques centrales",)),
    "financial_assets_fvtpl": ("Actifs financiers à la juste valeur par résultat", "bilan_actif", "total", None, ("actifs financiers juste valeur",)),
    "financial_assets_fvtpl_trading": ("Actifs financiers détenus à des fins de transaction", "bilan_actif", "dont", "financial_assets_fvtpl", ("actifs de transaction",)),
    "financial_assets_fvtpl_option": ("Actifs financiers à la juste valeur sur option", "bilan_actif", "dont", "financial_assets_fvtpl", ("actifs juste valeur sur option",)),
    "hedging_derivatives_assets": ("Instruments dérivés de couverture (actif)", "bilan_actif", "detail", None, ("dérivés de couverture actif",)),
    "financial_assets_fvoci": ("Actifs financiers à la juste valeur par capitaux propres", "bilan_actif", "detail", None, ("actifs fvoci", "actifs disponibles à la vente")),
    "interbank_loans": ("Créances sur les établissements de crédit", "bilan_actif", "detail", None, ("créances interbancaires", "prêts interbancaires")),
    "customer_loans": ("Crédits et créances sur la clientèle", "bilan_actif", "detail", None, ("crédits", "crédits clients", "encours de crédits", "créances sur la clientèle")),
    "financial_assets_amortized_cost": ("Actifs financiers au coût amorti", "bilan_actif", "detail", None, ("actifs au coût amorti",)),
    "hedging_revaluation_assets": ("Écart de réévaluation des portefeuilles couverts (actif)", "bilan_actif", "detail", None, ("écart de réévaluation actif",)),
    "current_tax_assets": ("Actifs d'impôt courant", "bilan_actif", "detail", None, ("impôt courant actif",)),
    "deferred_tax_assets": ("Actifs d'impôt différé", "bilan_actif", "detail", None, ("impôt différé actif",)),
    "accruals_other_assets": ("Comptes de régularisation et actifs divers", "bilan_actif", "detail", None, ("régularisation actif",)),
    "held_for_sale_assets": ("Actifs non courants destinés à être cédés", "bilan_actif", "detail", None, ("actifs destinés à être cédés",)),
    "equity_method_investments": ("Participations mises en équivalence", "bilan_actif", "detail", None, ("mises en équivalence",)),
    "investment_property": ("Immeubles de placement", "bilan_actif", "detail", None, ("immeubles de placement",)),
    "tangible_fixed_assets": ("Immobilisations corporelles", "bilan_actif", "detail", None, ("immobilisations corporelles",)),
    "intangible_fixed_assets": ("Immobilisations incorporelles", "bilan_actif", "detail", None, ("immobilisations incorporelles",)),
    "goodwill": ("Écarts d'acquisition", "bilan_actif", "detail", None, ("goodwill", "écarts d'acquisition")),
    "central_bank_liabilities": ("Banques centrales et Trésor public (passif)", "bilan_passif", "detail", None, ("banques centrales passif",)),
    "financial_liabilities_fvtpl": ("Passifs financiers à la juste valeur par résultat", "bilan_passif", "total", None, ("passifs financiers juste valeur",)),
    "financial_liabilities_fvtpl_trading": ("Passifs financiers détenus à des fins de transaction", "bilan_passif", "dont", "financial_liabilities_fvtpl", ("passifs de transaction",)),
    "financial_liabilities_fvtpl_option": ("Passifs financiers à la juste valeur sur option", "bilan_passif", "dont", "financial_liabilities_fvtpl", ("passifs juste valeur sur option",)),
    "hedging_derivatives_liabilities": ("Instruments dérivés de couverture (passif)", "bilan_passif", "detail", None, ("dérivés de couverture passif",)),
    "interbank_debt": ("Dettes envers les établissements de crédit", "bilan_passif", "detail", None, ("dettes interbancaires", "financement interbancaire")),
    "customer_deposits": ("Dettes envers la clientèle (dépôts)", "bilan_passif", "detail", None, ("dépôts", "dépôts clients", "dettes envers la clientèle")),
    "debt_securities_issued": ("Titres de créance émis", "bilan_passif", "detail", None, ("titres de créance émis", "certificats de dépôt")),
    "hedging_revaluation_liabilities": ("Écart de réévaluation des portefeuilles couverts (passif)", "bilan_passif", "detail", None, ("écart de réévaluation passif",)),
    "current_tax_liabilities": ("Passifs d'impôt courant", "bilan_passif", "detail", None, ("impôt courant passif",)),
    "deferred_tax_liabilities": ("Passifs d'impôt différé", "bilan_passif", "detail", None, ("impôt différé passif",)),
    "accruals_other_liabilities": ("Comptes de régularisation et autres passifs", "bilan_passif", "detail", None, ("régularisation passif",)),
    "held_for_sale_liabilities": ("Dettes liées aux actifs destinés à être cédés", "bilan_passif", "detail", None, ("dettes actifs destinés à être cédés",)),
    "insurance_contract_liabilities": ("Passifs des contrats d'assurance", "bilan_passif", "detail", None, ("passifs d'assurance",)),
    "bank_provisions": ("Provisions (risques et charges)", "bilan_passif", "detail", None, ("provisions",)),
    "subsidies_guarantee_funds": ("Subventions et fonds assimilés", "bilan_passif", "detail", None, ("subventions fonds assimilés",)),
    "subordinated_debt": ("Dettes subordonnées", "bilan_passif", "detail", None, ("dettes subordonnées",)),
    "capital_related_reserves": ("Capital et réserves liées", "bilan_passif", "detail", "equity", ("capital et réserves liées",)),
    "consolidated_reserves": ("Réserves consolidées", "bilan_passif", "total", "equity", ("réserves consolidées",)),
    "consolidated_reserves_group": ("Réserves consolidées — part du groupe", "bilan_passif", "dont", "consolidated_reserves", ("réserves part du groupe",)),
    "consolidated_reserves_minority": ("Réserves consolidées — part des minoritaires", "bilan_passif", "dont", "consolidated_reserves", ("réserves part des minoritaires",)),
    "oci_equity": ("Gains et pertes comptabilisés en capitaux propres", "bilan_passif", "total", "equity", ("oci", "gains pertes capitaux propres")),
    "oci_group": ("OCI — part du groupe", "bilan_passif", "dont", "oci_equity", ("oci part du groupe",)),
    "oci_minority": ("OCI — part des minoritaires", "bilan_passif", "dont", "oci_equity", ("oci part des minoritaires",)),
    "interest_income": ("Intérêts et produits assimilés", "cpc_bancaire", "detail", None, ("intérêts produits", "produits d'intérêts")),
    "interest_expense": ("Intérêts et charges assimilées", "cpc_bancaire", "detail", None, ("intérêts charges", "charges d'intérêts")),
    "fee_income": ("Commissions (produits)", "cpc_bancaire", "detail", None, ("commissions produits",)),
    "fee_expense": ("Commissions (charges)", "cpc_bancaire", "detail", None, ("commissions charges",)),
    "net_fees": ("Commissions nettes", "cpc_bancaire", "detail", None, ("commissions nettes", "marge sur commissions")),
    "gains_fvtpl": ("Gains nets sur instruments à la juste valeur", "cpc_bancaire", "detail", None, ("gains juste valeur",)),
    "gains_fvoci": ("Gains nets sur actifs FVOCI", "cpc_bancaire", "detail", None, ("gains fvoci",)),
    "other_activity_income": ("Produits des autres activités", "cpc_bancaire", "detail", None, ("produits autres activités",)),
    "other_activity_expense": ("Charges des autres activités", "cpc_bancaire", "detail", None, ("charges autres activités",)),
    "general_operating_expenses": ("Charges générales d'exploitation", "cpc_bancaire", "detail", None, ("charges générales d'exploitation", "charges générales")),
    "personnel_expenses": ("Charges de personnel", "cpc_bancaire", "dont", "general_operating_expenses", ("charges de personnel",)),
    "depreciation_amortization": ("Dotations aux amortissements", "cpc_bancaire", "detail", None, ("dotations aux amortissements",)),
    "gross_operating_income": ("Résultat brut d'exploitation (RBE)", "cpc_bancaire", "total", None, ("rbe", "résultat brut d'exploitation")),
    "cost_of_risk": ("Coût du risque", "cpc_bancaire", "detail", None, ("coût du risque",)),
    "equity_method_income": ("Quote-part des entreprises mises en équivalence", "cpc_bancaire", "detail", None, ("quote-part mises en équivalence",)),
    "gains_other_assets": ("Gains nets sur autres actifs", "cpc_bancaire", "detail", None, ("gains autres actifs",)),
    "goodwill_value_change": ("Variation de valeur des écarts d'acquisition", "cpc_bancaire", "detail", None, ("variation écarts d'acquisition",)),
    "earnings_per_share": ("Résultat par action (BPA imprimé)", "cpc_bancaire", "detail", None, ("bpa", "bénéfice par action", "résultat par action")),
}

# Le gabarit banque IFRS, dans l'ordre d'impression des états
# (~60 champs : lignes principales + sous-totaux ; les lignes
# [dont] fines restent au registre, interrogeables, hors gabarit
# d'affichage). Les champs communs (PNB, RN, totaux…) y sont
# référencés, pas redéfinis.
BANK_TEMPLATE: tuple[str, ...] = (
    # Bilan actif
    "cash_central_banks", "financial_assets_fvtpl",
    "hedging_derivatives_assets", "financial_assets_fvoci",
    "interbank_loans", "customer_loans",
    "financial_assets_amortized_cost", "current_tax_assets",
    "deferred_tax_assets", "accruals_other_assets",
    "equity_method_investments", "investment_property",
    "tangible_fixed_assets", "intangible_fixed_assets",
    "goodwill", "total_assets",
    # Bilan passif
    "central_bank_liabilities", "financial_liabilities_fvtpl",
    "hedging_derivatives_liabilities", "interbank_debt",
    "customer_deposits", "debt_securities_issued",
    "current_tax_liabilities", "deferred_tax_liabilities",
    "accruals_other_liabilities", "insurance_contract_liabilities",
    "bank_provisions", "subsidies_guarantee_funds",
    "subordinated_debt", "equity", "capital_related_reserves",
    "consolidated_reserves", "oci_equity", "net_income",
    "total_liabilities",
    # CPC bancaire
    "interest_income", "interest_expense", "net_fees",
    "gains_fvtpl", "gains_fvoci", "other_activity_income",
    "other_activity_expense", "net_banking_income",
    "general_operating_expenses", "personnel_expenses",
    "depreciation_amortization", "gross_operating_income",
    "cost_of_risk", "operating_income", "equity_method_income",
    "gains_other_assets", "profit_before_tax", "income_tax",
    "net_income_group_share", "minority_interests",
    "earnings_per_share",
    # Flux + dividende
    "operating_cash_flow", "investing_cash_flow",
    "financing_cash_flow", "net_change_in_cash", "dividends",
)

TEMPLATES: dict[str, tuple[str, ...]] = {
    "banque_ifrs": BANK_TEMPLATE,
}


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
            templates=(
                ("banque_ifrs",) if name in BANK_TEMPLATE else ()
            ),
        )
    # Étape 82 : les champs du gabarit banque.
    for name, aliases in BANK_METRIC_ALIASES.items():
        label, section, kind, parent, q_aliases = _BANK_FIELD_SPECS[name]
        fields[name] = Field(
            name=name,
            label_fr=label,
            category=_CATEGORY_MAP.get(name, "banking"),
            statement=section,
            aliases_extract=tuple(aliases),
            aliases_question=q_aliases,
            structurally_positive=name in STRUCTURALLY_POSITIVE,
            kind=kind,
            frameworks=("ifrs_banque",),
            unit_family=(
                "par_action" if name == "earnings_per_share"
                else "monnaie"
            ),
            parent_field=parent,
            templates=(
                ("banque_ifrs",) if name in BANK_TEMPLATE else ()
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
