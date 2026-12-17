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
    IFRS_IND_METRIC_ALIASES,
    METRIC_ALIASES,
    PCG_METRIC_ALIASES,
)

REGISTRY_VERSION = 3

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
    "ebitda": ("ebitda",),
    # Étape 85 : « ebe » n'est plus un alias question de
    # l'EBITDA — l'EBE PCG est son propre champ (expert :
    # EBE ≠ EBITDA, les confondre est une faute).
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

# ── Convention de signe (Étape 93) ────────────────────────────
# Chaque champ porte UNE convention, auditée champ par champ :
# - "positif"   : grandeur structurellement positive (CA, PNB,
#   total actif/passif, dépôts, stocks, créances, dettes,
#   capital…). Une ligne négative y est une erreur de lecture
#   (ligne de variation, signe de colonne, parenthèses d'une
#   autre section — cas CIH PNB −746 650 KMAD, Étape 80).
# - "magnitude" : charge/dépense imprimée souvent négative
#   (parenthèses) mais STOCKÉE en positif (convention des
#   gabarits, Étapes 82/85 : TEMPLATE_EXPENSE_FIELDS retourne
#   le signe à l'extraction). Un négatif stocké = convention
#   non appliquée ou erreur de lecture.
# - "signe"     : peut légitimement être négatif (résultats,
#   flux, marges, OCI, réserves, capitaux propres d'une
#   société en difficulté, impôt en crédit, dividende/capex
#   lus en sortie de flux…). Le signe y est une information,
#   jamais « corrigé ».
# Serving : une ligne négative "positif"/"magnitude" n'est
# jamais servie en déterministe (api/direct_answers._sane_rows).
# Extraction : elle part en quarantaine (raison "signe"),
# jamais retournée en silence — les parenthèses ne veulent
# pas dire la même chose dans tous les états.
SIGN_POSITIVE = "positif"
SIGN_MAGNITUDE = "magnitude"
SIGN_SIGNED = "signe"

_STORED_POSITIVE_MAGNITUDE: frozenset[str] = frozenset({
    # Banque (BANK_EXPENSE_FIELDS) + PCG/IFRS industriel
    # (TEMPLATE_EXPENSE_FIELDS) : l'extraction retourne déjà
    # ces charges imprimées négatives en magnitude positive.
    "interest_expense", "fee_expense", "other_activity_expense",
    "general_operating_expenses", "personnel_expenses",
    "depreciation_amortization", "cost_of_risk",
    "merchandise_purchases_resold", "materials_consumed",
    "other_external_expenses", "taxes_duties",
    "other_operating_expenses", "operating_expenses_total",
    "financial_expenses", "noncurrent_expenses",
    "cost_of_sales", "selling_expenses", "admin_expenses",
    "rd_expenses", "net_finance_cost",
})

_CAN_BE_NEGATIVE: frozenset[str] = frozenset({
    # Résultats et soldes intermédiaires
    "gross_profit", "operating_income", "ebitda", "ebe",
    "finance_result", "profit_before_tax", "net_income",
    "net_income_group_share", "gross_operating_income",
    "current_operating_income", "current_result",
    "noncurrent_result", "commercial_margin", "value_added",
    "comprehensive_income", "other_comprehensive_income",
    "oci_equity", "oci_group", "oci_minority",
    "net_fees", "gains_fvtpl", "gains_fvoci",
    "gains_other_assets", "equity_method_income",
    "goodwill_value_change", "other_operating_net",
    "other_noncurrent_net", "other_financial_net",
    "inventory_variation_products", "earnings_per_share",
    # Impôt : un crédit d'impôt est un produit, signé.
    "income_tax",
    # Capitaux propres et réserves : négatifs possibles
    # (report à nouveau débiteur, société en difficulté).
    # Étape 93 : "equity" sort de l'ensemble positif — servir
    # des capitaux propres négatifs vrais vaut mieux que les
    # cacher ; l'audit SQL les liste pour vérification.
    "equity", "capital_related_reserves",
    "consolidated_reserves", "consolidated_reserves_group",
    "consolidated_reserves_minority", "minority_interests",
    "hedging_revaluation_assets",
    "hedging_revaluation_liabilities",
    # Flux et sorties de flux signées (dividende/capex lus
    # dans le tableau de flux sont des sorties négatives ;
    # le serving dividende prend la magnitude à l'affichage).
    "operating_cash_flow", "investing_cash_flow",
    "financing_cash_flow", "net_change_in_cash",
    "free_cash_flow", "caf", "capex", "dividends",
})

# Tout le reste est structurellement positif : postes de
# bilan (actif/passif), produits, masses, dividendes par
# action… La classification est EXHAUSTIVE par construction
# (défaut "positif") et un test vérifie que les trois
# ensembles partitionnent les 151 champs sans recouvrement —
# un nouveau champ doit être classé explicitement s'il peut
# être négatif ou si c'est une charge en magnitude.
def sign_convention_of(name: str) -> str:
    if name in _STORED_POSITIVE_MAGNITUDE:
        return SIGN_MAGNITUDE
    if name in _CAN_BE_NEGATIVE:
        return SIGN_SIGNED
    return SIGN_POSITIVE


# Grandeurs qui ne doivent JAMAIS être servies négatives
# ("positif" + "magnitude"). Le serving
# (api/direct_answers._POSITIVE_METRICS) relit cet ensemble
# tel quel ; un test vérifie l'égalité anti-dérive.
# STRUCTURALLY_POSITIVE / NEVER_NEGATIVE sont calculés plus
# bas, après les gabarits (ils référencent leurs champs).
STORED_POSITIVE_MAGNITUDE = _STORED_POSITIVE_MAGNITUDE
CAN_BE_NEGATIVE = _CAN_BE_NEGATIVE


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
    sign_convention: str = SIGN_POSITIVE  # Étape 93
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

# ── Gabarit PCG social (Étape 85, Phase 3) ────────────────────
# nom -> (libellé FR, section, kind, parent, alias de question)
# Alias d'extraction : vocabulary.PCG_METRIC_ALIASES. Les
# champs partagés avec l'IFRS industriel (créances clients,
# dettes fournisseurs, provisions…) sont définis ici une fois.
_PCG_FIELD_SPECS: dict[str, tuple] = {
    "non_value_fixed_assets": ("Immobilisations en non-valeurs", "bilan_actif", "detail", "non_current_assets", ("immobilisations en non-valeurs",)),
    "financial_fixed_assets": ("Immobilisations financières", "bilan_actif", "detail", "non_current_assets", ("immobilisations financières",)),
    "conversion_differences_assets": ("Écarts de conversion – actif", "bilan_actif", "detail", None, ("écarts de conversion actif",)),
    "trade_receivables": ("Créances clients et comptes rattachés", "bilan_actif", "detail", "receivables", ("créances clients",)),
    "marketable_securities": ("Titres et valeurs de placement", "bilan_actif", "detail", "current_assets", ("titres et valeurs de placement", "tvp")),
    "permanent_financing": ("Financement permanent", "bilan_passif", "total", None, ("financement permanent",)),
    "quasi_equity": ("Capitaux propres assimilés", "bilan_passif", "detail", "equity", ("capitaux propres assimilés",)),
    "financing_debt": ("Dettes de financement", "bilan_passif", "detail", "permanent_financing", ("dettes de financement",)),
    "provisions_noncurrent": ("Provisions durables pour risques et charges", "bilan_passif", "detail", None, ("provisions pour risques", "provisions durables")),
    "conversion_differences_liabilities": ("Écarts de conversion – passif", "bilan_passif", "detail", None, ("écarts de conversion passif",)),
    "trade_payables": ("Dettes fournisseurs et comptes rattachés", "bilan_passif", "detail", "current_liabilities", ("dettes fournisseurs",)),
    "customer_advances": ("Avances et acomptes reçus des clients", "bilan_passif", "detail", "current_liabilities", ("avances clients", "avances et acomptes reçus")),
    "other_current_liabilities": ("Autres dettes du passif circulant", "bilan_passif", "detail", "current_liabilities", ("autres dettes courantes",)),
    "provisions_current": ("Autres provisions pour risques et charges", "bilan_passif", "detail", "current_liabilities", ("provisions courantes",)),
    "cash_overdrafts": ("Trésorerie – passif (découverts)", "bilan_passif", "detail", None, ("trésorerie passif", "découverts")),
    "sales_merchandise": ("Ventes de marchandises", "cpc_pcg", "detail", "revenue", ("ventes de marchandises",)),
    "sales_goods_services": ("Ventes de biens et services produits", "cpc_pcg", "detail", "revenue", ("ventes de biens et services",)),
    "inventory_variation_products": ("Variation de stocks de produits", "cpc_pcg", "detail", None, ("variation de stocks de produits",)),
    "capitalized_production": ("Immobilisations produites", "cpc_pcg", "detail", None, ("immobilisations produites",)),
    "operating_subsidies": ("Subventions d'exploitation", "cpc_pcg", "detail", None, ("subventions d'exploitation",)),
    "other_operating_income": ("Autres produits d'exploitation", "cpc_pcg", "detail", None, ("autres produits d'exploitation",)),
    "operating_reversals": ("Reprises d'exploitation", "cpc_pcg", "detail", None, ("reprises d'exploitation",)),
    "operating_revenue_total": ("Produits d'exploitation (total)", "cpc_pcg", "total", None, ("produits d'exploitation",)),
    "merchandise_purchases_resold": ("Achats revendus de marchandises", "cpc_pcg", "detail", None, ("achats revendus",)),
    "materials_consumed": ("Achats consommés de matières et fournitures", "cpc_pcg", "detail", None, ("achats consommés",)),
    "other_external_expenses": ("Autres charges externes", "cpc_pcg", "detail", None, ("charges externes",)),
    "taxes_duties": ("Impôts et taxes", "cpc_pcg", "detail", None, ("impôts et taxes",)),
    "other_operating_expenses": ("Autres charges d'exploitation", "cpc_pcg", "detail", None, ("autres charges d'exploitation",)),
    "operating_expenses_total": ("Charges d'exploitation (total)", "cpc_pcg", "total", None, ("charges d'exploitation",)),
    "financial_income": ("Produits financiers", "cpc_pcg", "detail", None, ("produits financiers",)),
    "financial_expenses": ("Charges financières", "cpc_pcg", "detail", None, ("charges financières",)),
    "current_result": ("Résultat courant", "cpc_pcg", "total", None, ("résultat courant",)),
    "noncurrent_income": ("Produits non courants", "cpc_pcg", "detail", None, ("produits non courants",)),
    "noncurrent_expenses": ("Charges non courantes", "cpc_pcg", "detail", None, ("charges non courantes",)),
    "noncurrent_result": ("Résultat non courant", "cpc_pcg", "total", None, ("résultat non courant",)),
    "commercial_margin": ("Marge commerciale (ESG)", "cpc_pcg", "total", None, ("marge commerciale",)),
    "production_exercise": ("Production de l'exercice (ESG)", "cpc_pcg", "total", None, ("production de l'exercice",)),
    "value_added": ("Valeur ajoutée (ESG)", "cpc_pcg", "total", None, ("valeur ajoutée",)),
    "ebe": ("Excédent brut d'exploitation (EBE)", "cpc_pcg", "total", None, ("ebe", "excédent brut d'exploitation")),
    "caf": ("Capacité d'autofinancement (CAF)", "flux", "total", None, ("caf", "capacité d'autofinancement")),
}

# Le gabarit PCG, ordre d'impression CGNC (bilan en masses,
# CPC en liste, soldes ESG). Champs communs référencés.
PCG_TEMPLATE: tuple[str, ...] = (
    # Bilan actif
    "non_value_fixed_assets", "intangible_fixed_assets",
    "tangible_fixed_assets", "financial_fixed_assets",
    "conversion_differences_assets", "non_current_assets",
    "inventory", "receivables", "trade_receivables",
    "marketable_securities", "current_assets", "cash",
    "total_assets",
    # Bilan passif
    "permanent_financing", "equity", "share_capital",
    "quasi_equity", "financing_debt", "provisions_noncurrent",
    "conversion_differences_liabilities", "current_liabilities",
    "trade_payables", "customer_advances",
    "other_current_liabilities", "provisions_current",
    "cash_overdrafts", "net_income", "total_liabilities",
    # CPC
    "sales_merchandise", "sales_goods_services", "revenue",
    "inventory_variation_products", "capitalized_production",
    "operating_subsidies", "other_operating_income",
    "operating_reversals", "operating_revenue_total",
    "merchandise_purchases_resold", "materials_consumed",
    "other_external_expenses", "taxes_duties",
    "personnel_expenses", "other_operating_expenses",
    "depreciation_amortization", "operating_expenses_total",
    "operating_income", "financial_income",
    "financial_expenses", "finance_result", "current_result",
    "noncurrent_income", "noncurrent_expenses",
    "noncurrent_result", "profit_before_tax", "income_tax",
    "net_income_group_share", "minority_interests",
    # ESG + flux + dividende
    "commercial_margin", "production_exercise", "value_added",
    "ebe", "caf", "operating_cash_flow", "investing_cash_flow",
    "financing_cash_flow", "net_change_in_cash", "dividends",
)

# ── Gabarit IFRS industriel (Étape 85, Phase 3) ───────────────
_IFRS_IND_FIELD_SPECS: dict[str, tuple] = {
    "right_of_use_assets": ("Droits d'utilisation (IFRS 16)", "bilan_actif", "detail", "non_current_assets", ("droits d'utilisation",)),
    "other_noncurrent_financial_assets": ("Actifs financiers non courants", "bilan_actif", "detail", "non_current_assets", ("actifs financiers non courants",)),
    "other_current_assets": ("Autres actifs courants", "bilan_actif", "detail", "current_assets", ("autres actifs courants",)),
    "noncurrent_financial_debt": ("Dettes financières non courantes", "bilan_passif", "detail", "non_current_liabilities", ("dettes financières non courantes",)),
    "lease_liabilities_noncurrent": ("Dettes locatives non courantes", "bilan_passif", "detail", "non_current_liabilities", ("dettes locatives",)),
    "employee_benefit_liabilities": ("Engagements de retraite", "bilan_passif", "detail", "non_current_liabilities", ("engagements de retraite",)),
    "current_financial_debt": ("Dettes financières courantes", "bilan_passif", "detail", "current_liabilities", ("dettes financières courantes",)),
    "lease_liabilities_current": ("Dettes locatives courantes", "bilan_passif", "detail", "current_liabilities", ("dettes locatives courantes",)),
    "cost_of_sales": ("Coût des ventes", "cpc_ifrs", "detail", None, ("coût des ventes",)),
    "selling_expenses": ("Charges commerciales", "cpc_ifrs", "detail", None, ("charges commerciales",)),
    "admin_expenses": ("Frais généraux et administratifs", "cpc_ifrs", "detail", None, ("frais généraux", "frais généraux et administratifs")),
    "rd_expenses": ("Frais de recherche et développement", "cpc_ifrs", "detail", None, ("frais de recherche et développement", "r&d")),
    "other_operating_net": ("Autres produits et charges opérationnels", "cpc_ifrs", "detail", None, ("autres produits et charges opérationnels",)),
    "current_operating_income": ("Résultat opérationnel courant", "cpc_ifrs", "total", None, ("résultat opérationnel courant",)),
    "other_noncurrent_net": ("Autres produits et charges non courants", "cpc_ifrs", "detail", None, ("autres produits et charges non courants",)),
    "net_finance_cost": ("Coût de l'endettement financier net", "cpc_ifrs", "detail", None, ("coût de l'endettement", "coût de l'endettement financier net")),
    "other_financial_net": ("Autres produits et charges financiers", "cpc_ifrs", "detail", None, ("autres produits et charges financiers",)),
    "other_comprehensive_income": ("Autres éléments du résultat global (OCI)", "cpc_ifrs", "detail", None, ("autres éléments du résultat global",)),
    "comprehensive_income": ("Résultat global", "cpc_ifrs", "total", None, ("résultat global",)),
}

IFRS_IND_TEMPLATE: tuple[str, ...] = (
    # Bilan actif
    "goodwill", "intangible_fixed_assets",
    "tangible_fixed_assets", "right_of_use_assets",
    "investment_property", "equity_method_investments",
    "other_noncurrent_financial_assets", "deferred_tax_assets",
    "non_current_assets", "inventory", "trade_receivables",
    "other_current_assets", "cash", "current_assets",
    "held_for_sale_assets", "total_assets",
    # Bilan passif
    "equity", "share_capital", "consolidated_reserves",
    "oci_equity", "minority_interests",
    "noncurrent_financial_debt", "lease_liabilities_noncurrent",
    "provisions_noncurrent", "deferred_tax_liabilities",
    "employee_benefit_liabilities", "non_current_liabilities",
    "trade_payables", "current_financial_debt",
    "lease_liabilities_current", "other_current_liabilities",
    "provisions_current", "current_liabilities",
    "total_liabilities",
    # CPC par fonction
    "revenue", "cost_of_sales", "gross_profit",
    "selling_expenses", "admin_expenses", "rd_expenses",
    "other_operating_net", "current_operating_income",
    "other_noncurrent_net", "operating_income", "ebitda",
    "net_finance_cost", "other_financial_net",
    "equity_method_income", "profit_before_tax", "income_tax",
    "net_income", "net_income_group_share",
    "minority_interests", "earnings_per_share",
    "other_comprehensive_income", "comprehensive_income",
    # Flux + dividende
    "operating_cash_flow", "investing_cash_flow",
    "financing_cash_flow", "net_change_in_cash", "dividends",
)

TEMPLATES: dict[str, tuple[str, ...]] = {
    "banque_ifrs": BANK_TEMPLATE,
    "pcg": PCG_TEMPLATE,
    "ifrs_industriel": IFRS_IND_TEMPLATE,
}


def _templates_of(name: str) -> tuple[str, ...]:
    return tuple(
        tname for tname, template in TEMPLATES.items()
        if name in template
    )


def _frameworks_of(name: str, base: tuple[str, ...]) -> tuple[str, ...]:
    """Cadres où le champ est défini : un champ banque réutilisé
    par le PCG/IFRS industriel (immobilisations corporelles,
    charges de personnel…) porte les trois cadres — le rendu
    gabarit compte les champs spécifiques par cadre."""
    frameworks = list(base)
    if name in PCG_TEMPLATE and "pcg" not in frameworks:
        frameworks.append("pcg")
    if name in IFRS_IND_TEMPLATE \
            and "ifrs_industriel" not in frameworks:
        frameworks.append("ifrs_industriel")
    return tuple(frameworks)


def _all_aliases(name: str, *alias_dicts) -> tuple[str, ...]:
    seen: list[str] = []
    for alias_dict in alias_dicts:
        for alias in alias_dict.get(name, ()):
            if alias not in seen:
                seen.append(alias)
    return tuple(seen)


STRUCTURALLY_POSITIVE: frozenset[str] = frozenset(
    name for name in (
        set(METRIC_ALIASES) | set(BANK_METRIC_ALIASES)
        | set(_PCG_FIELD_SPECS) | set(_IFRS_IND_FIELD_SPECS)
    )
    if sign_convention_of(name) != SIGN_SIGNED
)
# Alias explicite Étape 93 (même ensemble, nom parlant).
NEVER_NEGATIVE = STRUCTURALLY_POSITIVE


def _build_fields() -> dict[str, Field]:
    fields: dict[str, Field] = {}
    for name, aliases in METRIC_ALIASES.items():
        fields[name] = Field(
            name=name,
            label_fr=_LABELS_FR.get(name, name),
            category=_CATEGORY_MAP.get(name, "other"),
            statement=_STATEMENT_MAP.get(name, "other"),
            aliases_extract=_all_aliases(
                name, METRIC_ALIASES, PCG_METRIC_ALIASES,
                IFRS_IND_METRIC_ALIASES),
            aliases_question=_QUESTION_ALIASES.get(name, ()),
            structurally_positive=name in STRUCTURALLY_POSITIVE,
            sign_convention=sign_convention_of(name),
            unit_family=(
                "par_action" if name == "dividend_per_share" else "monnaie"
            ),
            templates=_templates_of(name),
        )
    # Étape 82 : les champs du gabarit banque.
    for name in BANK_METRIC_ALIASES:
        label, section, kind, parent, q_aliases = _BANK_FIELD_SPECS[name]
        fields[name] = Field(
            name=name,
            label_fr=label,
            category=_CATEGORY_MAP.get(name, "banking"),
            statement=section,
            aliases_extract=_all_aliases(
                name, BANK_METRIC_ALIASES, PCG_METRIC_ALIASES,
                IFRS_IND_METRIC_ALIASES),
            aliases_question=q_aliases,
            structurally_positive=name in STRUCTURALLY_POSITIVE,
            sign_convention=sign_convention_of(name),
            kind=kind,
            frameworks=_frameworks_of(name, ("ifrs_banque",)),
            unit_family=(
                "par_action" if name == "earnings_per_share"
                else "monnaie"
            ),
            parent_field=parent,
            templates=_templates_of(name),
        )
    # Étape 85 : champs PCG (dont les partagés IFRS industriel)
    # puis champs propres IFRS industriel.
    for specs, base_framework in (
            (_PCG_FIELD_SPECS, "pcg"),
            (_IFRS_IND_FIELD_SPECS, "ifrs_industriel")):
        for name, (label, section, kind, parent, q_aliases) \
                in specs.items():
            fields[name] = Field(
                name=name,
                label_fr=label,
                category=_CATEGORY_MAP.get(name, "template"),
                statement=section,
                aliases_extract=_all_aliases(
                    name, PCG_METRIC_ALIASES,
                    IFRS_IND_METRIC_ALIASES),
                aliases_question=q_aliases,
                structurally_positive=name in STRUCTURALLY_POSITIVE,
            sign_convention=sign_convention_of(name),
                kind=kind,
                frameworks=_frameworks_of(name, (base_framework,)),
                parent_field=parent,
                templates=_templates_of(name),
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
