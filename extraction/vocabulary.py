"""Le dictionnaire des noms — traduire les libellés des rapports
en noms uniques du système.

Le problème : chaque entreprise écrit ses indicateurs à sa façon —
« Résultat net », « Bénéfice net », « Net income », « Résultat de
l'exercice »… Pour comparer et ranger dans la base, il faut UN
seul nom par indicateur, en anglais simple : net_income.

Ce fichier contient :
1. METRIC_ALIASES — le dictionnaire : pour chaque nom unique, la
   liste de toutes ses écritures connues (français et anglais,
   rapports marocains IFRS / PCM).
2. normalize_metric_name — la fonction qui traduit un libellé lu
   dans un tableau vers son nom unique (ou None si inconnu).
3. classify_metric — dit la famille d'un indicateur (profitability,
   assets…) et son état (compte de résultat, bilan, flux).
4. detect_statement_type — devine à quel état appartient un
   tableau entier, d'après les mots de ses lignes.

Avant toute comparaison, les textes sont « pliés » (_fold) :
minuscules, accents enlevés, espaces compressés — pour que
« Résultat Net » et « resultat net » soient la même chose.
"""
from __future__ import annotations

import re
import unicodedata

# ── Normalisation helpers ─────────────────────────────────────────────────────

def _fold(text: str) -> str:
    """Lowercase + strip accents + compress whitespace.

    Les apostrophes et la ponctuation deviennent des ESPACES :
    les PDF écrivent « d'investissement » avec une apostrophe
    typographique que l'encodage ASCII supprimerait (« dinvestissement »,
    illisible pour les alias), et « (diminution) » colle le mot à sa
    parenthèse. Sans cette étape, les libellés à apostrophe ne
    contiennent aucun alias — et un alias court comme « tresorerie »
    (le poste de bilan) volait alors tous les libellés de flux.
    """
    nfd = unicodedata.normalize("NFD", text)
    ascii_ = nfd.encode("ascii", "ignore").decode().lower()
    ascii_ = re.sub(r"[^a-z0-9]+", " ", ascii_)
    return re.sub(r"\s+", " ", ascii_).strip()


# ── Unités monétaires : UNE table de conversion pour tout le
# projet (Étape 81, Phase 0 gabarits). L'extraction convertit
# une fois à l'écriture (financial_metrics.value_mad), le
# serving relit cette valeur ; les deux côtés doivent utiliser
# exactement les mêmes facteurs, sinon les ratios héritent
# d'écarts d'échelle. Une unité absente ou non monétaire
# (« % ») rend None : l'échelle est inconnue, on ne devine
# jamais ×1 (Étape 29b).
UNIT_TO_MAD: dict[str, float] = {
    "MAD": 1.0,
    "KMAD": 1_000.0,
    "MMAD": 1_000_000.0,
    "BMMAD": 1_000_000_000.0,
}


def value_to_mad(value, unit) -> float | None:
    """Valeur convertie en MAD, ou None si l'unité est absente
    ou non monétaire."""
    if not unit or value is None:
        return None
    mult = UNIT_TO_MAD.get(str(unit).upper())
    if mult is None:
        return None
    return float(value) * mult


# ── Le dictionnaire : nom unique → toutes ses écritures connues ────────────────────────────────────────────────────────
# Format: {normalized_name: [alias_patterns ...]}
# Each alias can be a substring that triggers the mapping.

METRIC_ALIASES: dict[str, list[str]] = {
    # ── Revenue ───────────────────────────────────────────────────────────
    # Étape 54 : les alias nus « ventes » et « sales » ont été
    # RETIRÉS. Cas réel (COSUMAR 2024, rapport de gestion,
    # p.104) : une ligne « Ventes de sucre » (9 428 millions)
    # devenait le chiffre d'affaires de la société, alors que
    # le vrai total (10 238,6) existe dans les comptes
    # consolidés. « Ventes de… » nomme une ligne de produit ou
    # une composante (ventes de marchandises, ventes de biens
    # et services) — jamais le total, qui s'appelle toujours
    # « Chiffre d'affaires » dans un CPC marocain. Précision
    # d'abord : un alias trop large empoisonne en silence.
    "revenue": [
        "chiffre d'affaires", "chiffre d affaires", "ca net", "ca consolide",
        # Étape 71 : le sigle nu des questions télégraphiques
        # (« ca managem 2024 »). Alias de 2 lettres : il ne
        # compte que comme MOT ENTIER (voir _match_label), donc
        # il ne peut pas voler un libellé qui contient « ca ».
        "ca",
        "revenus", "recettes", "produit net", "total produits",
        # Étape 76 : le libellé IFRS du chiffre d'affaires
        # (Maroc Telecom, banques) — absent, il ne restait que
        # la valeur segment des pages de synthèse (4 716 MMAD
        # servi pour IAM, réel ≈ 36 000).
        "produits des activites ordinaires",
        "produit des activites ordinaires",
        "turnover", "revenue", "net revenue", "total revenue",
        "produits d exploitation", "produits operationnels",
    ],
    "net_banking_income": [
        "produit net bancaire", "pnb", "net banking income", "nbi",
        "produits bancaires nets",
    ],
    # ── Profitability ─────────────────────────────────────────────────────
    "gross_profit": [
        "marge brute", "resultat brut", "gross profit", "gross margin",
        "benefice brut",
    ],
    "operating_income": [
        "resultat d exploitation", "resultat operationnel", "resultat opérationnel",
        "rex", "resx", "ebit", "operating income", "operating profit",
        "benefice d exploitation", "profit d exploitation",
        "resultat des activites ordinaires",
    ],
    "ebitda": [
        "ebitda", "ebe", "excedent brut d exploitation",
        "resultat avant interets impots", "ebita", "operating ebitda",
    ],
    "finance_result": [
        "resultat financier", "resultat de financement", "charges financieres nettes",
        "produits financiers nets", "finance result", "financial income",
        "resultat des operations financieres",
    ],
    "profit_before_tax": [
        "resultat avant impots", "resultat avant impot",
        "benefice avant impots", "ebt", "profit before tax",
        "resultat courant avant impots", "rcai",
    ],
    "income_tax": [
        "impots sur le resultat", "impot sur les societes",
        "charge d impot", "income tax", "tax expense",
        "impot sur le revenu",
        # L'abréviation « IS » seule a été RETIRÉE : en recherche par
        # contenu, « is » se trouve dans amortISsements, provISions,
        # immobilISations — des dotations devenaient des impôts
        # (constaté sur COSUMAR 2022, p.90). Les formes complètes
        # ci-dessus couvrent les vrais libellés d'impôt.
    ],
    "net_income": [
        "resultat net", "benefice net", "profit net",
        # Étape 71 : le sigle nu des questions télégraphiques
        # (« rn cosumar 2024 ») — mot entier seulement, comme
        # « rnpg » (part du groupe) juste en dessous.
        "rn",
        "net income", "net profit", "profit for the year",
        "resultat net de l exercice", "resultat de l exercice",
        "resultat net consolide", "resultat net de la periode",
        "resultat net des activites poursuivies",
    ],
    "net_income_group_share": [
        "resultat net part du groupe", "rnpg", "resultat net pdg",
        "part du groupe", "net income group share",
        "resultat part groupe", "resultat attribuable aux actionnaires",
    ],
    "minority_interests": [
        "interets minoritaires", "part des minoritaires",
        "minority interests", "non-controlling interests",
        "part des tiers", "participations ne donnant pas le controle",
    ],
    # ── Balance Sheet: Assets ─────────────────────────────────────────────
    "total_assets": [
        "total actif", "total de l actif", "total des actifs",
        "total assets", "sum of assets", "actif total",
        "total bilan actif", "total bilan", "total du bilan",
    ],
    "current_assets": [
        "actif circulant", "actif courant", "actifs courants",
        "current assets", "actif a court terme",
        "total de l actif circulant",
    ],
    "non_current_assets": [
        "actif immobilise", "actif non courant", "actifs non courants",
        "non-current assets", "fixed assets",
        "actif a long terme",
        # PAS d'alias « immobilisations » tout court : une ligne
        # « Immobilisations corporelles » est un MORCEAU de l'actif
        # non courant, pas son total — et « Produits des cessions
        # d'immobilisations » n'a rien à voir avec l'actif. L'ancien
        # alias rangeait ces lignes dans le total (erreur trouvée
        # aux tests adverses du 3 décembre 2026).
    ],
    "cash": [
        "tresorerie", "disponibilites", "tresorerie et equivalents",
        "tresorerie et equivalents de tresorerie",
        "cash", "cash and cash equivalents", "cash equivalents",
        "liquidites", "valeurs disponibles", "valeurs en caisse",
    ],
    "receivables": [
        "creances clients", "creances commerciales", "creances",
        "accounts receivable", "trade receivables",
        "creances et comptes rattaches", "creances de l actif circulant",
    ],
    "inventory": [
        "stocks", "inventaires", "inventory", "inventories",
        "marchandises", "produits finis",
    ],
    # ── Balance Sheet: Liabilities ────────────────────────────────────────
    "total_liabilities": [
        "total passif", "total du passif", "total des passifs",
        "total liabilities", "passif total",
        "total bilan passif",
    ],
    "current_liabilities": [
        "dettes a court terme", "passif courant", "passifs courants",
        "current liabilities", "dettes courantes",
        "dettes du passif circulant", "total du passif circulant",
    ],
    "non_current_liabilities": [
        "dettes a long terme", "passif non courant", "passifs non courants",
        "non-current liabilities", "dettes a moyen et long terme",
    ],
    "debt": [
        "dettes financieres", "emprunts", "dettes bancaires",
        "financial debt", "borrowings", "financial liabilities",
        "dettes financieres nettes", "credits bancaires",
        "emprunts et dettes assimilees", "dettes de financement",
    ],
    "equity": [
        "capitaux propres", "fonds propres", "capital propre",
        "equity", "shareholders equity", "net assets",
        "capitaux propres part du groupe", "total capitaux propres",
        "capitaux propres consolides",
    ],
    "share_capital": [
        # Le capital social seul (une ligne du bilan passif) —
        # ajouté pour répondre aux questions « capital de X » et
        # pour calculer le nombre d'actions (BPA).
        "capital social", "capital souscrit",
        "capital social ou personnel",
    ],
    # ── Cash Flow ─────────────────────────────────────────────────────────
    "operating_cash_flow": [
        "flux de tresorerie d exploitation", "flux operationnels",
        "flux des activites operationnelles",
        "operating cash flow", "cash flow from operations",
        "flux nets de tresorerie generes par l activite",
        "tresorerie generee par les operations",
        # Formulations du modèle CNC marocain (comptes consolidés) :
        # « Flux net de trésorerie liés aux activités opérationnelles »
        "flux net de tresorerie lies aux activites operationnelles",
        "flux nets de tresorerie lies aux activites operationnelles",
        "flux net de tresorerie lie aux activites operationnelles",
        "flux de tresorerie lies aux activites operationnelles",
        "flux nets de tresorerie provenant des activites operationnelles",
        "flux de tresorerie provenant des activites operationnelles",
        # ATTENTION : « capacité d'autofinancement » (CAF) n'est PAS
        # le flux d'exploitation — c'est un solde intermédiaire du
        # tableau. L'avoir en alias rangeait la CAF (1 353,9 chez
        # COSUMAR 2021) à la place du vrai flux (2 073,2). Retirée.
    ],
    "investing_cash_flow": [
        "flux d investissement", "flux des activites d investissement",
        "investing activities", "cash flow from investing",
        "flux nets de tresorerie lies aux investissements",
        # Modèle CNC : « …liés aux activités d'investissement »
        "flux net de tresorerie lies aux activites d investissement",
        "flux nets de tresorerie lies aux activites d investissement",
        "flux net de tresorerie lie aux activites d investissement",
        "flux de tresorerie lies aux activites d investissement",
        "flux nets de tresorerie provenant des activites d investissement",
    ],
    "financing_cash_flow": [
        "flux de financement", "flux des activites de financement",
        "financing activities", "cash flow from financing",
        "flux nets de tresorerie lies au financement",
        # Modèle CNC : « …liés aux activités de financement », et la
        # variante COSUMAR « …PROVENANT des activités de financement »
        "flux net de tresorerie provenant des activites de financement",
        "flux net de tresorerie lies aux activites de financement",
        "flux nets de tresorerie lies aux activites de financement",
        "flux net de tresorerie lie aux activites de financement",
        "flux de tresorerie lies aux activites de financement",
        "flux nets de tresorerie provenant des activites de financement",
    ],
    "capex": [
        "capex", "investissements", "acquisitions d immobilisations",
        "capital expenditures", "depenses d investissement",
        "acquisitions immobilisations corporelles",
        # Libellé réel du TFT : « Acquisition d'immobilisations
        # corporelles et incorporelles » (singulier)
        "acquisition d immobilisations corporelles et incorporelles",
        "acquisition d immobilisations",
    ],
    "free_cash_flow": [
        "free cash flow", "flux de tresorerie libre",
        "flux disponibles", "fcf",
    ],
    "net_change_in_cash": [
        "variation de tresorerie", "variation nette de tresorerie",
        "net change in cash", "cash variation",
        "augmentation diminution de tresorerie",
        # Modèle CNC : « Augmentation/(diminution) nette de la
        # trésorerie et équivalents de trésorerie », et le tableau
        # « Variation de LA trésorerie » des notes.
        "augmentation diminution nette de la tresorerie",
        "variation de la tresorerie",
        # La phrase entière : sans elle, l'alias « tresorerie et
        # equivalents de tresorerie » du poste de bilan (cash),
        # plus long, gagne sur « variation de la tresorerie ».
        "variation de la tresorerie et equivalents de tresorerie",
        "augmentation nette de la tresorerie",
        "diminution nette de la tresorerie",
    ],
    # ── Dividendes (Étape 80) ─────────────────────────────────────
    # La batterie du 16 décembre : dividende 0/12 — aucun
    # indicateur dividende n'existait dans le vocabulaire, donc
    # aucune couche déterministe ne pouvait répondre. Deux
    # grandeurs distinctes : le dividende PAR ACTION (en MAD,
    # le chiffre que l'actionnaire lit) et le total versé
    # (ligne du tableau de flux, souvent négative). L'alias le
    # plus long gagne : « dividende par action » ne tombe pas
    # dans le total.
    "dividend_per_share": [
        "dividende par action", "dividende unitaire",
        "dividend per share", "dps",
    ],
    "dividends": [
        "dividendes verses", "dividendes payes", "dividendes distribues",
        "dividendes", "dividende", "dividends paid", "dividends",
        "dividend",
    ],
}


# ── Gabarit banque IFRS (Étape 82, Phase 1) ───────────────────
# Ces alias ne sont PAS dans METRIC_ALIASES : un libellé
# bancaire (« provisions », « dettes envers la clientèle »)
# n'a de sens que dans une section d'états bancaires. Hors
# banque, l'appariement global reste inchangé (non-régression) ;
# dans une section banque, l'appariement est CONTRAINT au
# gabarit (normalize_metric_name(label, allowed=...)) — c'est
# ce qui tue les homonymes : « provisions » banque ≠ provisions
# techniques assurance ≠ provisions PCG, et une banque n'a pas
# de « chiffre d'affaires » (c'est le PNB).
BANK_METRIC_ALIASES: dict[str, list[str]] = {
    # Bilan — actif
    "cash_central_banks": [
        "caisse banques centrales tresor public service des cheques postaux",
        "caisse et banques centrales", "caisse banques centrales",
    ],
    "financial_assets_fvtpl": [
        "actifs financiers a la juste valeur par resultat",
    ],
    "financial_assets_fvtpl_trading": [
        "actifs financiers detenus a des fins de transaction",
        "detenus a des fins de transaction",
    ],
    "financial_assets_fvtpl_option": [
        "actifs financiers a la juste valeur par resultat sur option",
        "designes a la juste valeur par resultat",
        "a la juste valeur par resultat sur option",
    ],
    "hedging_derivatives_assets": [
        "instruments derives de couverture actif",
        "derives de couverture actif",
    ],
    "financial_assets_fvoci": [
        "actifs financiers a la juste valeur par capitaux propres",
        "actifs financiers disponibles a la vente",
    ],
    "interbank_loans": [
        "prets et creances sur les etablissements de credit",
        "creances sur les etablissements de credit et assimiles",
        "creances sur les etablissements de credit",
    ],
    "customer_loans": [
        "prets et creances sur la clientele",
        "credits et creances sur la clientele",
        "creances sur la clientele",
    ],
    "financial_assets_amortized_cost": [
        "actifs financiers au cout amorti",
        "actifs financiers detenus jusqu a l echeance",
    ],
    "hedging_revaluation_assets": [
        "ecart de reevaluation des portefeuilles couverts en taux",
    ],
    "current_tax_assets": ["actifs d impot courant", "actif d impot courant"],
    "deferred_tax_assets": ["actifs d impot differe", "actif d impot differe"],
    "accruals_other_assets": [
        "comptes de regularisation et actifs divers",
        "comptes de regularisation et autres actifs",
    ],
    "held_for_sale_assets": [
        "actifs non courants destines a etre cedes",
    ],
    "equity_method_investments": [
        "participations dans les entreprises mises en equivalence",
        "participations mises en equivalence",
    ],
    "investment_property": ["immeubles de placement"],
    "tangible_fixed_assets": ["immobilisations corporelles"],
    "intangible_fixed_assets": ["immobilisations incorporelles"],
    "goodwill": ["ecarts d acquisition", "ecart d acquisition", "goodwill"],
    # Bilan — passif
    "central_bank_liabilities": [
        "banques centrales tresor public service des cheques postaux",
    ],
    "financial_liabilities_fvtpl": [
        "passifs financiers a la juste valeur par resultat",
    ],
    "financial_liabilities_fvtpl_trading": [
        "passifs financiers detenus a des fins de transaction",
    ],
    "financial_liabilities_fvtpl_option": [
        "passifs financiers a la juste valeur par resultat sur option",
    ],
    "hedging_derivatives_liabilities": [
        "instruments derives de couverture passif",
        "derives de couverture passif",
    ],
    "interbank_debt": [
        "dettes envers les etablissements de credit et assimiles",
        "dettes envers les etablissements de credit",
    ],
    "customer_deposits": [
        "dettes envers la clientele", "depots de la clientele",
        "depots clients",
    ],
    "debt_securities_issued": [
        "titres de creance emis", "certificats de depot",
    ],
    "hedging_revaluation_liabilities": [
        "ecart de reevaluation passif des portefeuilles couverts en taux",
    ],
    "current_tax_liabilities": [
        "passifs d impot courant", "passif d impot courant",
    ],
    "deferred_tax_liabilities": [
        "passifs d impot differe", "passif d impot differe",
    ],
    "accruals_other_liabilities": [
        "comptes de regularisation et autres passifs",
        "comptes de regularisation et passifs divers",
    ],
    "held_for_sale_liabilities": [
        "dettes liees aux actifs non courants destines a etre cedes",
    ],
    "insurance_contract_liabilities": [
        "passifs relatifs aux contrats des activites d assurance",
        "passifs relatifs aux contrats d assurance",
    ],
    "bank_provisions": ["provisions"],
    "subsidies_guarantee_funds": [
        "subventions et fonds assimiles",
    ],
    "subordinated_debt": [
        "dettes subordonnees et fonds speciaux de garantie",
        "dettes subordonnees",
    ],
    "capital_related_reserves": ["capital et reserves liees"],
    "consolidated_reserves": ["reserves consolidees"],
    "consolidated_reserves_group": [
        "reserves consolidees part du groupe",
    ],
    "consolidated_reserves_minority": [
        "reserves consolidees part des minoritaires",
    ],
    "oci_equity": [
        "gains et pertes comptabilises directement en capitaux propres",
        "gains et pertes comptabilises directement en fonds propres",
    ],
    "oci_group": [
        "gains et pertes comptabilises directement en capitaux propres part du groupe",
    ],
    "oci_minority": [
        "gains et pertes comptabilises directement en capitaux propres part des minoritaires",
    ],
    # CPC bancaire
    "interest_income": [
        "interets et produits assimiles",
    ],
    "interest_expense": [
        "interets et charges assimilees",
    ],
    "fee_income": ["commissions produits", "produits de commissions"],
    "fee_expense": ["commissions charges", "charges de commissions"],
    "net_fees": ["commissions nettes", "marge sur commissions"],
    "gains_fvtpl": [
        "gains ou pertes nets sur instruments financiers a la juste valeur par resultat",
        "gains nets sur instruments financiers a la juste valeur",
    ],
    "gains_fvoci": [
        "gains ou pertes nets sur actifs financiers a la juste valeur par capitaux propres",
        "gains ou pertes nets sur actifs financiers disponibles a la vente",
    ],
    "other_activity_income": ["produits des autres activites"],
    "other_activity_expense": ["charges des autres activites"],
    "general_operating_expenses": [
        "charges generales d exploitation",
    ],
    "personnel_expenses": ["charges de personnel"],
    "depreciation_amortization": [
        "dotations aux amortissements et depreciations des immobilisations",
        "dotations aux amortissements des immobilisations",
        "dotations aux amortissements et provisions",
    ],
    "gross_operating_income": [
        "resultat brut d exploitation", "rbe",
    ],
    "cost_of_risk": ["cout du risque"],
    "equity_method_income": [
        "quote part du resultat net des entreprises mises en equivalence",
        "quote part de resultat des entreprises mises en equivalence",
    ],
    "gains_other_assets": [
        "gains ou pertes nets sur autres actifs",
    ],
    "goodwill_value_change": [
        "variation de valeur des ecarts d acquisition",
    ],
    # BPA imprimé sous le CPC (Phase 2) — grandeur par action,
    # jamais le résultat net (garde Étape 75 ci-dessous).
    "earnings_per_share": [
        "resultat par action", "resultat net par action",
        "benefice par action", "earnings per share",
    ],
}

# Champs de charge bancaire : imprimés souvent en négatif
# (parenthèses) dans le CPC, stockés en magnitude positive —
# le ratio coefficient d'exploitation et l'identité
# PNB − charges − dotations = RBE lisent alors sans signe.
BANK_EXPENSE_FIELDS = frozenset({
    "interest_expense", "fee_expense", "other_activity_expense",
    "general_operating_expenses", "personnel_expenses",
    "depreciation_amortization", "cost_of_risk",
})

# ── Gabarit PCG social (CGNC) — Étape 85, Phase 3 ─────────────
# Même principe que la banque : alias HORS dictionnaire global,
# appariement contraint aux pages d'états PCG. Les homonymes
# PCG (« trésorerie-passif » = découverts, « capitaux propres
# assimilés » = quasi-fonds propres, « ventes de marchandises »
# = composante du CA) ne prennent leur sens que dans le
# gabarit. Quelques entrées visent des champs communs déjà
# existants (stocks, trésorerie…) : ce sont des alias PCG
# supplémentaires, pas de nouveaux champs.
PCG_METRIC_ALIASES: dict[str, list[str]] = {
    # Bilan — actif (masses CGNC)
    "non_value_fixed_assets": [
        "immobilisations en non valeurs",
        "immobilisations en non valeur",
    ],
    "intangible_fixed_assets": ["immobilisations incorporelles"],
    "tangible_fixed_assets": ["immobilisations corporelles"],
    "financial_fixed_assets": ["immobilisations financieres"],
    "conversion_differences_assets": [
        "ecarts de conversion actif",
    ],
    "non_current_assets": [
        "total de l actif immobilise", "actif immobilise",
    ],
    "inventory": ["stocks et en cours", "stocks"],
    "receivables": [
        "creances de l actif circulant",
        "total des creances de l actif circulant",
    ],
    "trade_receivables": [
        "clients et comptes rattaches",
        "creances clients et comptes rattaches",
        "creances clients",
    ],
    "marketable_securities": [
        "titres et valeurs de placement",
    ],
    "current_assets": [
        "actif circulant hors tresorerie",
        "total de l actif circulant",
    ],
    "cash": ["tresorerie actif"],
    "total_assets": [
        "total general actif", "total general de l actif",
        "total actif",
    ],
    # Bilan — passif
    "permanent_financing": [
        "financement permanent", "total du financement permanent",
    ],
    "equity": [
        "capitaux propres et assimiles",
        "total des capitaux propres", "capitaux propres",
    ],
    "quasi_equity": ["capitaux propres assimiles"],
    "financing_debt": ["dettes de financement"],
    "provisions_noncurrent": [
        "provisions durables pour risques et charges",
        "provisions pour risques et charges",
    ],
    "conversion_differences_liabilities": [
        "ecarts de conversion passif",
    ],
    "current_liabilities": [
        "passif circulant hors tresorerie",
        "dettes du passif circulant",
        "total du passif circulant",
    ],
    "trade_payables": [
        "fournisseurs et comptes rattaches",
        "dettes fournisseurs et comptes rattaches",
        "dettes fournisseurs",
    ],
    "customer_advances": [
        "clients crediteurs avances et acomptes recus",
        "avances et acomptes recus des clients",
        "avances et acomptes recus",
        "clients crediteurs",
    ],
    "other_current_liabilities": [
        "autres dettes du passif circulant",
        "autres creanciers",
    ],
    "provisions_current": [
        "autres provisions pour risques et charges",
    ],
    "cash_overdrafts": ["tresorerie passif"],
    "total_liabilities": [
        "total general passif", "total general du passif",
        "total passif",
    ],
    # CPC PCG (soldes intermédiaires normés)
    "sales_merchandise": ["ventes de marchandises"],
    "sales_goods_services": [
        "ventes de biens et services produits",
        "ventes de biens et services",
    ],
    "inventory_variation_products": [
        "variation de stocks de produits",
        "variation des stocks de produits",
        "variation de stocks",
    ],
    "capitalized_production": [
        "immobilisations produites par l entreprise pour elle meme",
        "immobilisations produites",
    ],
    "operating_subsidies": ["subventions d exploitation"],
    "other_operating_income": [
        "autres produits d exploitation",
    ],
    "operating_reversals": [
        "reprises d exploitation transferts de charges",
        "reprises d exploitation",
    ],
    "operating_revenue_total": [
        "total des produits d exploitation",
        "produits d exploitation",
    ],
    "merchandise_purchases_resold": [
        "achats revendus de marchandises",
    ],
    "materials_consumed": [
        "achats consommes de matieres et fournitures",
        "achats consommes de matieres",
    ],
    "other_external_expenses": ["autres charges externes"],
    "taxes_duties": ["impots et taxes"],
    "personnel_expenses": ["charges de personnel"],
    "other_operating_expenses": [
        "autres charges d exploitation",
    ],
    "depreciation_amortization": [
        "dotations d exploitation",
        "dotations aux amortissements et provisions",
    ],
    "operating_expenses_total": [
        "total des charges d exploitation",
        "charges d exploitation",
    ],
    "financial_income": [
        "produits financiers", "autres produits financiers",
    ],
    "financial_expenses": ["charges financieres"],
    "current_result": [
        "resultat courant avant impots",
        "resultat courant",
    ],
    "noncurrent_income": [
        "produits non courants", "autres produits non courants",
    ],
    "noncurrent_expenses": ["charges non courantes"],
    "noncurrent_result": ["resultat non courant"],
    "income_tax": [
        "impots sur les resultats", "impot sur les resultats",
    ],
    # ESG (tableau des soldes de gestion) + CAF
    "commercial_margin": [
        "marge brute sur ventes en l etat",
        "marge commerciale",
    ],
    "production_exercise": ["production de l exercice"],
    "value_added": ["valeur ajoutee"],
    "ebe": [
        "excedent brut d exploitation", "ebe",
    ],
    "caf": [
        "capacite d autofinancement", "caf",
    ],
}

# ── Gabarit IFRS industriel — Étape 85, Phase 3 ───────────────
# Consolidé IFRS hors banque : bilan courant/non courant, CPC
# par fonction (coût des ventes, charges commerciales/admin).
# L'EBITDA n'est pris que s'il est IMPRIMÉ tel quel — jamais
# reconstruit, et l'EBE PCG n'est pas un EBITDA (expert).
IFRS_IND_METRIC_ALIASES: dict[str, list[str]] = {
    # Bilan — actif
    "goodwill": ["ecarts d acquisition", "goodwill"],
    "intangible_fixed_assets": [
        "immobilisations incorporelles",
        "autres immobilisations incorporelles",
    ],
    "tangible_fixed_assets": ["immobilisations corporelles"],
    "right_of_use_assets": [
        "droits d utilisation", "droit d utilisation",
        "actifs au titre du droit d utilisation",
    ],
    "investment_property": ["immeubles de placement"],
    "equity_method_investments": [
        "participations dans les entreprises mises en equivalence",
        "participations mises en equivalence",
    ],
    "other_noncurrent_financial_assets": [
        "actifs financiers non courants",
        "autres actifs financiers non courants",
    ],
    "deferred_tax_assets": [
        "actifs d impot differe", "impots differes actif",
    ],
    "non_current_assets": [
        "total des actifs non courants", "actifs non courants",
    ],
    "inventory": ["stocks et en cours", "stocks"],
    "trade_receivables": [
        "creances clients et comptes rattaches",
        "creances clients", "clients et comptes rattaches",
    ],
    "other_current_assets": [
        "autres actifs courants", "autres creances",
    ],
    "cash": [
        "tresorerie et equivalents de tresorerie",
        "tresorerie et equivalents",
    ],
    "current_assets": [
        "total des actifs courants", "actifs courants",
    ],
    "held_for_sale_assets": [
        "actifs non courants destines a etre cedes",
    ],
    "total_assets": ["total de l actif", "total actif"],
    # Bilan — passif
    "equity": [
        "total des capitaux propres", "capitaux propres",
    ],
    "consolidated_reserves": ["reserves consolidees"],
    "minority_interests": [
        "participations ne donnant pas le controle",
        "interets minoritaires",
    ],
    "noncurrent_financial_debt": [
        "dettes financieres non courantes",
        "emprunts et dettes financieres non courants",
        "dettes financieres a long terme",
    ],
    "lease_liabilities_noncurrent": [
        "dettes locatives non courantes",
        "obligations locatives non courantes",
    ],
    "provisions_noncurrent": [
        "provisions non courantes",
        "provisions pour risques et charges",
    ],
    "deferred_tax_liabilities": [
        "passifs d impot differe", "impots differes passif",
    ],
    "employee_benefit_liabilities": [
        "engagements de retraite",
        "provisions pour engagements de retraite",
        "avantages du personnel",
    ],
    "non_current_liabilities": [
        "total des passifs non courants", "passifs non courants",
    ],
    "trade_payables": [
        "dettes fournisseurs et comptes rattaches",
        "dettes fournisseurs",
        "fournisseurs et comptes rattaches",
    ],
    "current_financial_debt": [
        "dettes financieres courantes",
        "emprunts et dettes financieres courants",
        "dettes financieres a court terme",
    ],
    "lease_liabilities_current": [
        "dettes locatives courantes",
        "obligations locatives courantes",
    ],
    "other_current_liabilities": [
        "autres passifs courants", "autres dettes courantes",
    ],
    "provisions_current": ["provisions courantes"],
    "current_liabilities": [
        "total des passifs courants", "passifs courants",
    ],
    "total_liabilities": ["total du passif", "total passif"],
    # CPC par fonction
    "cost_of_sales": [
        "cout des ventes", "cout de revient des ventes",
        "cout des produits vendus",
        "cout de revient des produits vendus",
        "cout des marchandises vendues",
        "cost of sales", "cost of goods sold",
    ],
    "selling_expenses": [
        "charges commerciales", "frais de distribution",
        "frais commerciaux",
    ],
    "admin_expenses": [
        "frais generaux et administratifs",
        "charges administratives",
        "frais d administration",
    ],
    "rd_expenses": [
        "frais de recherche et developpement",
        "charges de recherche et developpement",
    ],
    "other_operating_net": [
        "autres produits et charges operationnels",
        "autres produits et charges d exploitation",
    ],
    "current_operating_income": [
        "resultat operationnel courant",
    ],
    "other_noncurrent_net": [
        "autres produits et charges non courants",
        "elements non recurrents",
    ],
    "net_finance_cost": [
        "cout de l endettement financier net",
        "cout de l endettement net",
    ],
    "other_financial_net": [
        "autres produits et charges financiers",
    ],
    "equity_method_income": [
        "quote part du resultat net des entreprises mises en equivalence",
        "quote part de resultat des entreprises mises en equivalence",
    ],
    "other_comprehensive_income": [
        "autres elements du resultat global",
    ],
    "comprehensive_income": [
        "resultat global total", "resultat global",
    ],
    "earnings_per_share": [
        "resultat par action", "benefice par action",
    ],
}

# Champs de charge des gabarits PCG/IFRS : imprimés parfois en
# négatif (parenthèses, CPC par fonction) parfois en positif
# (CPC PCG en liste) — stockés en magnitude positive, comme
# les charges bancaires. Les soldes NETS (autres produits et
# charges…) et l'impôt (crédit possible) gardent leur signe.
TEMPLATE_EXPENSE_FIELDS = BANK_EXPENSE_FIELDS | frozenset({
    "merchandise_purchases_resold", "materials_consumed",
    "other_external_expenses", "taxes_duties",
    "other_operating_expenses", "operating_expenses_total",
    "financial_expenses", "noncurrent_expenses",
    "cost_of_sales", "selling_expenses", "admin_expenses",
    "rd_expenses", "net_finance_cost",
})

# Build a reverse lookup: folded_alias → normalized_name
_ALIAS_LOOKUP: dict[str, str] = {}
for _norm_name, _aliases in METRIC_ALIASES.items():
    for _alias in _aliases:
        _ALIAS_LOOKUP[_fold(_alias)] = _norm_name

# Étape 82 : lookup complet (communs + gabarits) pour
# l'appariement CONTRAINT au gabarit et pour les questions.
# L'extraction globale continue d'utiliser _ALIAS_LOOKUP seul :
# hors section gabarit, un libellé de gabarit ne mappe rien.
# Ordre de fusion : les alias de gabarit ÉCRASENT les alias
# communs de même écriture (« dettes de financement » = champ
# PCG précis dans le gabarit, « dette » générique hors gabarit ;
# « excedent brut d exploitation » = EBE, pas EBITDA).
_BANK_ALIAS_LOOKUP: dict[str, str] = {}
for _norm_name, _aliases in BANK_METRIC_ALIASES.items():
    for _alias in _aliases:
        _BANK_ALIAS_LOOKUP[_fold(_alias)] = _norm_name
_PCG_ALIAS_LOOKUP: dict[str, str] = {}
for _norm_name, _aliases in PCG_METRIC_ALIASES.items():
    for _alias in _aliases:
        _PCG_ALIAS_LOOKUP[_fold(_alias)] = _norm_name
_IFRS_IND_ALIAS_LOOKUP: dict[str, str] = {}
for _norm_name, _aliases in IFRS_IND_METRIC_ALIASES.items():
    for _alias in _aliases:
        _IFRS_IND_ALIAS_LOOKUP[_fold(_alias)] = _norm_name
_ALL_ALIAS_LOOKUP: dict[str, str] = {
    **_ALIAS_LOOKUP, **_BANK_ALIAS_LOOKUP,
    **_PCG_ALIAS_LOOKUP, **_IFRS_IND_ALIAS_LOOKUP,
}

# Formes courtes de QUESTION des champs banque (jamais des
# libellés d'extraction : « dépôts » seul dans un rapport
# n'est pas un poste, mais « dépôts atw 2024 » est la
# question télégraphique d'Omar).
_QUESTION_ONLY_ALIASES: dict[str, str] = {
    "depots": "customer_deposits",
    "depots clients": "customer_deposits",
    "credits": "customer_loans",
    "credits clients": "customer_loans",
    "encours de credits": "customer_loans",
    "cout du risque": "cost_of_risk",
    "rbe": "gross_operating_income",
    "resultat brut d exploitation": "gross_operating_income",
    "dettes subordonnees": "subordinated_debt",
    "provisions": "bank_provisions",
    "bpa": "earnings_per_share",
    "benefice par action": "earnings_per_share",
    "resultat par action": "earnings_per_share",
    # Étape 85 : formes courtes PCG / IFRS industriel.
    "ebe": "ebe",
    "excedent brut d exploitation": "ebe",
    "caf": "caf",
    "capacite d autofinancement": "caf",
    "valeur ajoutee": "value_added",
    "marge commerciale": "commercial_margin",
    "dettes fournisseurs": "trade_payables",
    "creances clients": "trade_receivables",
    "charges de personnel": "personnel_expenses",
    "dettes de financement": "financing_debt",
    "tresorerie passif": "cash_overdrafts",
    "decouverts": "cash_overdrafts",
    "decouverts bancaires": "cash_overdrafts",
    "financement permanent": "permanent_financing",
    "capitaux propres assimiles": "quasi_equity",
    "provisions pour risques": "provisions_noncurrent",
    "avances clients": "customer_advances",
    "titres et valeurs de placement": "marketable_securities",
    "tvp": "marketable_securities",
    "resultat courant": "current_result",
    "resultat non courant": "noncurrent_result",
    "produits financiers": "financial_income",
    "charges financieres": "financial_expenses",
    "achats revendus": "merchandise_purchases_resold",
    "achats consommes": "materials_consumed",
    "charges externes": "other_external_expenses",
    "impots et taxes": "taxes_duties",
    "ventes de marchandises": "sales_merchandise",
    "cout des ventes": "cost_of_sales",
    "charges commerciales": "selling_expenses",
    "frais generaux": "admin_expenses",
    "resultat operationnel courant": "current_operating_income",
    "cout de l endettement": "net_finance_cost",
    "cout de l endettement financier net": "net_finance_cost",
    "droits d utilisation": "right_of_use_assets",
    "dettes locatives": "lease_liabilities_noncurrent",
    "resultat global": "comprehensive_income",
    # Étape 87 : mots télégraphiques courants (test Omar :
    # « capital cih 2025 » tombait dans le refus du modèle —
    # « capital » seul n'était alias de question nulle part,
    # seul « capital social » l'était). Formes de QUESTION
    # uniquement, jamais des libellés d'extraction : dans un
    # rapport, « capital » nu peut être une sous-ligne.
    # Désambiguïsation : « capital » = capital social ;
    # « fonds propres » / « capitaux propres » = equity
    # (alias plus longs, ils gagnent dans _match_label).
    "capital": "share_capital",
    "dettes": "debt",
    "dette": "debt",
    "ventes": "revenue",
    "benefice": "net_income",
    "impot": "income_tax",
    "reserves": "consolidated_reserves",
    "amortissements": "depreciation_amortization",
    "dotations": "depreciation_amortization",
    "subventions": "operating_subsidies",
    "clients": "trade_receivables",
    "fournisseurs": "trade_payables",
    "masse salariale": "personnel_expenses",
    "personnel": "personnel_expenses",
    "immobilisations corporelles": "tangible_fixed_assets",
    "immobilisations incorporelles": "intangible_fixed_assets",
}
_QUESTION_ALIAS_LOOKUP: dict[str, str] = {
    **_ALL_ALIAS_LOOKUP, **_QUESTION_ONLY_ALIASES,
}

# ── Statement type classification ─────────────────────────────────────────────

_INCOME_KEYWORDS = {
    "chiffre d affaires", "resultat net", "resultat d exploitation",
    "marge brute", "ebitda", "ebe", "produit net bancaire", "pnb",
    "impot sur le resultat", "resultat financier", "benefice net",
    "produits d exploitation", "charges d exploitation",
}

_BALANCE_KEYWORDS = {
    "total actif", "total passif", "capitaux propres",
    "actif immobilise", "actif circulant",
    "dettes financieres", "emprunts",
    "actif non courant", "actif courant",
    "passif courant", "passif non courant",
}

_CASHFLOW_KEYWORDS = {
    "flux de tresorerie", "flux d exploitation",
    "flux d investissement", "flux de financement",
    "capacite d autofinancement", "caf",
    "variation de tresorerie",
}

_CATEGORY_MAP: dict[str, str] = {
    "revenue": "revenue",
    "net_banking_income": "revenue",
    "gross_profit": "profitability",
    "operating_income": "profitability",
    "ebitda": "profitability",
    "finance_result": "profitability",
    "profit_before_tax": "profitability",
    "income_tax": "profitability",
    "net_income": "profitability",
    "net_income_group_share": "profitability",
    "minority_interests": "profitability",
    "total_assets": "assets",
    "current_assets": "assets",
    "non_current_assets": "assets",
    "cash": "assets",
    "receivables": "assets",
    "inventory": "assets",
    "total_liabilities": "liabilities",
    "current_liabilities": "liabilities",
    "non_current_liabilities": "liabilities",
    "debt": "liabilities",
    "equity": "equity",
    "share_capital": "equity",
    "operating_cash_flow": "cash_flow",
    "investing_cash_flow": "cash_flow",
    "financing_cash_flow": "cash_flow",
    "capex": "cash_flow",
    "free_cash_flow": "cash_flow",
    "net_change_in_cash": "cash_flow",
    "dividend_per_share": "dividend",
    "dividends": "dividend",
}

_STATEMENT_MAP: dict[str, str] = {
    "revenue": "income_statement",
    "net_banking_income": "income_statement",
    "gross_profit": "income_statement",
    "operating_income": "income_statement",
    "ebitda": "income_statement",
    "finance_result": "income_statement",
    "profit_before_tax": "income_statement",
    "income_tax": "income_statement",
    "net_income": "income_statement",
    "net_income_group_share": "income_statement",
    "minority_interests": "income_statement",
    "total_assets": "balance_sheet",
    "current_assets": "balance_sheet",
    "non_current_assets": "balance_sheet",
    "cash": "balance_sheet",
    "receivables": "balance_sheet",
    "inventory": "balance_sheet",
    "total_liabilities": "balance_sheet",
    "current_liabilities": "balance_sheet",
    "non_current_liabilities": "balance_sheet",
    "debt": "balance_sheet",
    "equity": "balance_sheet",
    "share_capital": "balance_sheet",
    "operating_cash_flow": "cash_flow",
    "investing_cash_flow": "cash_flow",
    "financing_cash_flow": "cash_flow",
    "capex": "cash_flow",
    "free_cash_flow": "cash_flow",
    "net_change_in_cash": "cash_flow",
    "dividend_per_share": "other",
    "dividends": "cash_flow",
}



# Étape 82 : catégorie/état des champs banque (classify_metric).
for _name in BANK_METRIC_ALIASES:
    _CATEGORY_MAP.setdefault(_name, "banking")
    _STATEMENT_MAP.setdefault(
        _name,
        "income_statement" if _name in (
            "interest_income", "interest_expense", "fee_income",
            "fee_expense", "net_fees", "gains_fvtpl", "gains_fvoci",
            "other_activity_income", "other_activity_expense",
            "general_operating_expenses", "personnel_expenses",
            "depreciation_amortization", "gross_operating_income",
            "cost_of_risk", "equity_method_income",
            "gains_other_assets", "goodwill_value_change",
            "earnings_per_share",
        ) else "balance_sheet",
    )

# Étape 85 : catégorie/état des champs PCG / IFRS industriel.
_TEMPLATE_INCOME_FIELDS = frozenset({
    "sales_merchandise", "sales_goods_services",
    "inventory_variation_products", "capitalized_production",
    "operating_subsidies", "other_operating_income",
    "operating_reversals", "operating_revenue_total",
    "merchandise_purchases_resold", "materials_consumed",
    "other_external_expenses", "taxes_duties",
    "other_operating_expenses", "operating_expenses_total",
    "financial_income", "financial_expenses", "current_result",
    "noncurrent_income", "noncurrent_expenses",
    "noncurrent_result", "commercial_margin",
    "production_exercise", "value_added", "ebe",
    "cost_of_sales", "selling_expenses", "admin_expenses",
    "rd_expenses", "other_operating_net",
    "current_operating_income", "other_noncurrent_net",
    "net_finance_cost", "other_financial_net",
    "other_comprehensive_income", "comprehensive_income",
})
for _name in {**PCG_METRIC_ALIASES, **IFRS_IND_METRIC_ALIASES}:
    _CATEGORY_MAP.setdefault(_name, "template")
    _STATEMENT_MAP.setdefault(
        _name,
        "cash_flow" if _name == "caf"
        else "income_statement" if _name in _TEMPLATE_INCOME_FIELDS
        else "balance_sheet",
    )

# Pluriels fréquents des libellés : les alias sont écrits au
# singulier (« charge d'impot ») mais les rapports écrivent souvent
# le pluriel (« Charges d'impôt sur les bénéfices ») — sans ce
# secours, ces lignes n'étaient reconnues par personne et l'impôt
# de plusieurs rapports était perdu en silence.
_SINGULARS: tuple[tuple[str, str], ...] = (
    (r"\bcharges\b", "charge"),
    (r"\bimpots\b", "impot"),
    (r"\bproduits\b", "produit"),
    (r"\bactifs\b", "actif"),
    (r"\bpassifs\b", "passif"),
    (r"\bdettes\b", "dette"),
    (r"\bresultats\b", "resultat"),
    (r"\bbenefices\b", "benefice"),
)


# ── Étape 94 : sémantique des libellés (cause racine des
# signes impossibles) ───────────────────────────────────────
# L'audit Étape 93 a compté 682 lignes négatives interdites
# en base (immobilisations corporelles 83, dette 70,
# trésorerie 64, incorporelles 64, crédits clientèle 41,
# produits non courants 41, produits financiers 38, stocks
# 37, provisions bancaires 33…). Le serving les bloque,
# mais la cause est à l'EXTRACTION : un libellé de MOUVEMENT
# (variation, augmentation, remboursement, dotation…)
# tombait sur l'alias du POSTE de bilan qu'il contient —
# « Variation des stocks » devenait le stock, « Amortissements
# des immobilisations corporelles » (imprimé en négatif dans
# le détail du bilan) devenait les immobilisations, « Charges
# non courantes » lues dans une colonne charges devenaient
# les produits non courants. Un alias contenu ne suffit pas :
# le libellé entier dit si c'est un stock, un flux, une
# charge ou un produit. Les gardes ci-dessous tranchent
# APRÈS l'appariement, sur le libellé plié complet.

# Champs de FLUX : un libellé de variation/flux y est chez
# lui (variation de trésorerie, variation des stocks de
# produits du CPC PCG, variation de valeur des écarts
# d'acquisition…).
FLOW_FIELDS = frozenset({
    "operating_cash_flow", "investing_cash_flow",
    "financing_cash_flow", "free_cash_flow",
    "net_change_in_cash", "caf", "capex", "dividends",
    "inventory_variation_products", "goodwill_value_change",
})

# Postes d'ACTIF (stocks) : une ligne d'amortissement,
# dépréciation, perte de valeur ou valeur BRUTE n'est pas
# le poste NET du bilan.
ASSET_STOCK_FIELDS = frozenset({
    "total_assets", "current_assets", "non_current_assets",
    "cash", "cash_central_banks", "receivables",
    "trade_receivables", "inventory", "marketable_securities",
    "other_current_assets", "tangible_fixed_assets",
    "intangible_fixed_assets", "goodwill",
    "right_of_use_assets", "investment_property",
    "equity_method_investments", "financial_fixed_assets",
    "non_value_fixed_assets", "conversion_differences_assets",
    "deferred_tax_assets", "current_tax_assets",
    "accruals_other_assets", "held_for_sale_assets",
    "financial_assets_fvtpl", "financial_assets_fvtpl_trading",
    "financial_assets_fvtpl_option", "financial_assets_fvoci",
    "financial_assets_amortized_cost", "interbank_loans",
    "customer_loans", "hedging_derivatives_assets",
    "other_noncurrent_financial_assets",
})

# Postes de bilan (actif + passif + capitaux propres) : un
# libellé de mouvement (remboursement, émission, acquisition,
# cession, mouvement…) n'y est jamais le stock de clôture.
BALANCE_STOCK_FIELDS = frozenset(
    name for name, stmt in _STATEMENT_MAP.items()
    if stmt == "balance_sheet"
) | {"minority_interests"}

# Champs PRODUITS : un libellé « charges… » n'y entre jamais
# (et inversement pour les champs charges ci-dessous). Les
# soldes NETS (résultat financier, autres produits et
# charges…) ne sont dans aucune des deux listes : leur
# libellé porte légitimement les deux mots.
INCOME_FIELDS = frozenset({
    "revenue", "net_banking_income", "interest_income",
    "fee_income", "other_activity_income",
    "operating_revenue_total", "financial_income",
    "noncurrent_income", "other_operating_income",
    "operating_subsidies", "operating_reversals",
    "sales_merchandise", "sales_goods_services",
    "capitalized_production", "production_exercise",
})
EXPENSE_FIELDS = TEMPLATE_EXPENSE_FIELDS

# Stocks de provisions : dotations/reprises/utilisations
# sont des FLUX de l'exercice, pas le stock au bilan.
PROVISION_STOCK_FIELDS = frozenset({
    "bank_provisions", "provisions_noncurrent",
    "provisions_current",
})

# « Écart » légitime au bilan (pas un mouvement) : écarts
# d'acquisition (goodwill), de conversion, de réévaluation.
_ECART_LEGITIMATE = (
    "ecart d acquisition", "ecarts d acquisition",
    "ecart de conversion", "ecarts de conversion",
    "ecart de reevaluation", "ecarts de reevaluation",
    "ecart d evaluation", "ecarts d evaluation",
)

_AUG_DIM_RE = re.compile(
    r"^(?:augmentation|diminution)s?\b"
    r"|\b(?:augmentation|diminution)s? (?:nette? )?"
    r"(?:de|des|du|d)\b"
    r"|\b(?:increase|decrease) (?:in|of)\b"
)

# Mouvements de financement/investissement : le libellé
# contient le poste (« remboursements d'emprunts » contient
# « emprunts ») mais dit un flux, pas le stock.
_FLOW_VERB_TOKENS = frozenset({
    "remboursement", "remboursements", "emission", "emissions",
    "souscription", "souscriptions", "tirage", "tirages",
    "acquisition", "acquisitions", "cession", "cessions",
    "encaissement", "encaissements", "decaissement",
    "decaissements", "mouvement", "mouvements",
})


def _label_semantics_guard(folded: str, found: str | None,
                           allowed=None,
                           is_delta: bool = False) -> str | None:
    """Étape 94 — le libellé entier contre le champ apparié.

    Rend le champ (éventuellement remappé : une variation de
    trésorerie est la variation nette, pas le stock), ou
    None si le libellé dit autre chose que le champ :
    mouvement vs stock, amortissement/dépréciation/brut vs
    poste net, charges vs produits, dotation/reprise vs
    stock de provisions, affectation vs capitaux propres."""
    if found is None:
        return None
    tokens = folded.split()
    token_set = set(tokens)

    # 1. Mouvement vs stock. « Variation des stocks »,
    # « Diminution des dépôts », « Écart de trésorerie »,
    # « Δ créances » : des flux. Seuls les champs de flux
    # les acceptent ; une variation DE TRÉSORERIE est
    # remappée sur son vrai champ (cas OCP : −8,1 milliards
    # stockés en trésorerie, c'était la variation).
    is_movement = (
        is_delta
        or "variation" in token_set
        or "variations" in token_set
        or "delta" in token_set
        or bool(_AUG_DIM_RE.search(folded))
        or (
            folded.startswith(("ecart ", "ecarts "))
            and not folded.startswith(_ECART_LEGITIMATE)
        )
        or " ecart de variation" in folded
    )
    if is_movement and found not in FLOW_FIELDS:
        # Remappage trésorerie seulement pour une vraie
        # variation/augmentation/diminution — un « écart de
        # trésorerie » peut être un écart au budget.
        if found == "cash" and "tresorerie" in folded and (
                "variation" in token_set
                or "variations" in token_set
                or _AUG_DIM_RE.search(folded)) and (
                allowed is None
                or "net_change_in_cash" in allowed):
            return "net_change_in_cash"
        return None
    # Un libellé de flux (« flux de… », « remboursements
    # d'emprunts », « mouvements des capitaux propres »)
    # n'est pas le poste de bilan qu'il contient.
    if "flux" in token_set and found not in FLOW_FIELDS:
        return None
    if token_set & _FLOW_VERB_TOKENS \
            and found in BALANCE_STOCK_FIELDS \
            and not folded.startswith(_ECART_LEGITIMATE):
        # « Écarts d'acquisition » porte le mot acquisition
        # mais c'est le goodwill, un stock du bilan.
        return None

    # 2. Contra-actif et brut vs net. « Amortissements des
    # immobilisations corporelles », « Dépréciations des
    # stocks », « Pertes de valeur sur crédits »,
    # « Immobilisations corporelles brutes » : imprimés en
    # négatif ou en brut dans le détail/annexe, ce ne sont
    # pas les postes nets du bilan (83 + 64 lignes de
    # l'audit pour les seules immobilisations).
    if found in ASSET_STOCK_FIELDS and (
            token_set & {"amortissement", "amortissements",
                         "depreciation", "depreciations",
                         "brut", "brute", "brutes", "bruts",
                         "cumule", "cumules", "cumulee",
                         "cumulees"}
            or "pertes de valeur" in folded
            or "perte de valeur" in folded):
        return None

    # 3. Charges vs produits, dans les deux sens. Une ligne
    # « charges… » ne remplit jamais un champ produits
    # (produits non courants/financiers négatifs de l'audit)
    # et une ligne « produits… » jamais un champ charges.
    if token_set & {"charge", "charges"} \
            and found in INCOME_FIELDS \
            and not folded.startswith(
                ("reprises", "reprise ", "transferts")):
        # « Reprises d'exploitation, transferts de charges »
        # est un PRODUIT du CPC PCG malgré le mot charges.
        return None
    # « Produits vendus/finis/en cours » sont des BIENS, pas
    # des produits du CPC (« coût des produits vendus » est
    # une charge légitime, Étape 86).
    if re.search(
            r"\bproduits?\b(?!\s+(?:vendus|finis|en cours|semi"
            r"|fabriques|transformes))", folded) \
            and found in EXPENSE_FIELDS:
        return None
    if "expense" in token_set and found.endswith("_income"):
        return None
    if "expenses" in token_set and found.endswith("_income"):
        return None
    if "income" in token_set and found in EXPENSE_FIELDS:
        return None

    # 4. Provisions : dotations, reprises et utilisations
    # sont les flux de l'exercice ; le stock au bilan
    # s'appelle « provisions pour risques et charges »,
    # sans verbe de flux (33 lignes bank_provisions).
    if found in PROVISION_STOCK_FIELDS and token_set & {
            "dotation", "dotations", "reprise", "reprises",
            "utilisation", "utilisations"}:
        return None

    # 5. Capitaux propres : l'affectation/distribution du
    # résultat et le solde d'ouverture ne sont pas le stock
    # de clôture (ATW −317 840 KMAD, BCP −2 933 800 KMAD :
    # des lignes de l'état de variation des capitaux
    # propres prises pour les capitaux propres).
    if found in ("equity", "share_capital") and (
            token_set & {"affectation", "distribution",
                         "ouverture"}
            or "solde initial" in folded
            or "1er janvier" in folded
            or "au 1 janvier" in folded):
        return None
    return found


def _match_label(folded: str, lookup: dict | None = None) -> str | None:
    """Le cœur de la reconnaissance : correspondance exacte, sinon
    l'alias contenu le plus long (le plus précis gagne). Les alias
    très courts (3 lettres ou moins : PNB, EBE, REX…) sont des
    sigles — ils ne comptent que comme MOT ENTIER. lookup permet
    l'appariement contraint (Étape 82) : seuls les alias du
    gabarit en cours concourent."""
    lookup = _ALIAS_LOOKUP if lookup is None else lookup
    if folded in lookup:
        return lookup[folded]
    best: tuple[int, str] | None = None
    for alias, norm_name in lookup.items():
        if len(alias) <= 3:
            hit = re.search(rf"(?:^| ){re.escape(alias)}(?: |$)", folded)
            if not hit:
                continue
        elif alias not in folded:
            continue
        if best is None or len(alias) > best[0]:
            best = (len(alias), norm_name)
    return best[1] if best else None


def normalize_metric_name(raw_label: str, allowed=None) -> str | None:
    """Traduit un libellé lu dans un rapport vers son nom unique.

    Rend le nom unique (ex. 'net_income'), ou None si le libellé
    n'est pas reconnu. Si aucun alias ne correspond, on réessaie
    avec le libellé mis au singulier (voir _SINGULARS) : ce secours
    ne peut pas casser une correspondance existante, il ne sert
    que lorsqu'on n'avait rien trouvé.

    Étape 82 — allowed : ensemble de champs du gabarit en
    cours (section banque). L'appariement est alors contraint
    à ces champs : un libellé ne peut pas mapper hors gabarit
    (« chiffre d'affaires » dans un CPC bancaire -> None,
    « provisions » -> provisions bancaires). Sans allowed,
    comportement global inchangé."""
    folded = _fold(raw_label)
    if not folded:
        return None

    # Étape 29 : un libellé qui commence par « part » ou
    # « pourcentage » parle d'une PART d'un indicateur, pas de
    # l'indicateur lui-même. Exemple réel (CIH, rapport ESG) :
    # « Part du résultat net de la banque consacré aux œuvres
    # sociales » = le budget des œuvres sociales, PAS le résultat
    # net — l'alias « résultat net » au milieu empoisonnait la
    # base. « Résultat net part du groupe » n'est pas touché : il
    # commence par l'indicateur, pas par « part ».
    if folded.startswith("pourcentage "):
        return None
    if folded.startswith("part ") and allowed is None:
        return None
    # Étape 82 : en appariement contraint, « Part du Groupe »
    # nu est une ligne [dont] du gabarit banque ; le parent
    # (réserves / OCI / résultat net) est tranché par
    # l'appelant qui suit la séquence (table_analyzer /
    # lecteur de lignes). Ici on rend le marqueur du parent
    # par défaut le plus fréquent sous le résultat net ;
    # l'appelant remappe selon le dernier total vu.
    if allowed is not None and folded in (
            "part du groupe", "part des minoritaires"):
        return ("net_income_group_share"
                if folded == "part du groupe"
                else "minority_interests")
    # Étape 85 : le PNB n'existe que dans le gabarit banque.
    # Hors banque, l'alias commun « produit net » du chiffre
    # d'affaires le volait (« produit net bancaire » dans un
    # CPC PCG/IFRS industriel devenait un CA).
    if "produit net bancaire" in folded and allowed is not None \
            and "net_banking_income" not in allowed:
        return None

    # Étape 32 (audit du 4 décembre 2026) : trois autres formes
    # qui ne sont JAMAIS l'indicateur qu'elles contiennent.
    # « Trésorerie passif » est un PASSIF (découverts bancaires),
    # pas la trésorerie actif — l'ancien alias « tresorerie »
    # l'attrapait et produisait des trésoreries négatives.
    # « Autres produits d'exploitation » n'est pas le chiffre
    # d'affaires : c'est une ligne résiduelle du CPC.
    if folded.startswith(("tresorerie passif", "autres produits")):
        # Étape 85 : dans le gabarit PCG/IFRS, ces libellés
        # SONT des postes du gabarit (découverts, autres
        # produits d'exploitation / solde net opérationnel) —
        # l'appariement contraint tranche, le garde global
        # reste pour tout le reste.
        _template_targets = {
            "cash_overdrafts", "other_operating_income",
            "other_operating_net", "noncurrent_income",
            "financial_income",
        }
        if allowed is None or not (_template_targets & set(allowed)):
            return None

    # Étape 54, suite : un libellé qui commence par « ventes
    # de » est un FLUX de vente — une ligne de produit ou une
    # composante du CPC — jamais un stock et jamais le
    # chiffre d'affaires total. Cas réel (COSUMAR 2024) :
    # « Ventes de marchandises » tombait sur l'alias
    # « marchandises » de l'inventaire : une vente devenait
    # un stock. Même famille que le garde de l'Étape 32
    # ci-dessous (un flux n'est pas un stock), appliquée dès
    # l'entrée du libellé.
    if folded.startswith(("ventes de", "ventes des", "vente de",
                            "sales of")):
        # Étape 85 : dans le CPC PCG, « ventes de
        # marchandises / de biens et services » sont les
        # composantes normées du CA — champs du gabarit,
        # jamais le CA total ni un stock.
        if allowed is None or not (
                {"sales_merchandise", "sales_goods_services"}
                & set(allowed)):
            return None

    # Étape 75 : un libellé QUALIFIÉ par un sous-périmètre ou
    # une sous-période n'est pas le total annuel de la
    # société. Cas réel (batterie du 16 décembre) : le
    # chiffre d'affaires IAM 2023 servi à 4 794 MMAD (réel
    # ≈ 36 000) — un segment ou un trimestre pris pour le
    # total, confiance 1,00. Même famille : « Résultat net
    # par action » (le BPA, ~10 MAD) tombait sur l'alias
    # « résultat net » et devenait le résultat net. Et une
    # CROISSANCE d'indicateur (« Croissance du chiffre
    # d'affaires », un %) n'est pas l'indicateur. « Variation
    # de la trésorerie » reste épargnée : seuls « variation
    # du/des » sont gardés.
    # Étape 80 : « dividende par action » est SA propre grandeur
    # (le DPS), pas un sous-périmètre — le garde « par action »
    # ne s'applique pas aux libellés de dividende.
    # Étape 82 : le BPA imprimé est SA grandeur (par action),
    # comme le DPS — il mappe earnings_per_share, jamais le RN.
    if any(marker in folded for marker in (
            "resultat par action", "resultat net par action",
            "benefice par action", "earnings per share")):
        if allowed is None or "earnings_per_share" in allowed:
            return "earnings_per_share"
        return None
    if "dividende" not in folded and "dividend" not in folded and any(
            marker in folded for marker in (
            "par action", "per share", "par segment",
            "par activite", "par pole", "par secteur",
            "par zone", "par region", "par pays",
            "trimestriel", "semestriel", "quarterly",
            "half year")):
        return None
    if folded.startswith(("croissance ", "evolution ",
                           "variation du ", "variation des ")):
        # Étape 85 : « variation des stocks de produits »
        # est une ligne du CPC PCG, pas une croissance.
        if not (allowed is not None
                and "inventory_variation_products" in allowed
                and "stocks" in folded):
            return None

    # Étape 76 : une SOUS-LIGNE du bilan n'est pas le poste
    # parent. Cas réels IAM (vérification du 16 décembre) :
    # « Capitaux propres assimilés (B) » = 0 devenait les
    # capitaux propres, « Résultat net en instance
    # d'affectation (b) » = 0 le résultat net, « Moins :
    # Capital souscrit non appelé » le capital. Nuance PCG :
    # « Capitaux propres ET assimilés » est le TOTAL du
    # passif — seul « capitaux propres assimilés » sans
    # « et » est la sous-ligne.
    if any(marker in folded for marker in (
            "en instance daffectation",
            "en instance d affectation",
            "capital souscrit non appele",
            "variations des comptes courants",
            "capitaux propres assimiles")):
        # Étape 85 : « capitaux propres assimilés » est le
        # quasi-fonds propres du gabarit PCG — champ propre,
        # jamais les capitaux propres eux-mêmes.
        if not (allowed is not None
                and "quasi_equity" in allowed
                and "capitaux propres assimiles" in folded):
            return None
    if folded.lstrip(". ").startswith("moins"):
        return None

    # Étape 77 : une ligne du tableau de FLUX n'est pas le
    # poste de bilan. Cas réels IAM (état des flux consolidé,
    # confiance 1,00) : « Opérations sur les capitaux
    # propres » devenait les capitaux propres (-4 521),
    # « Opérations sur les emprunts » la dette, « Effet de
    # change & Autres éléments non cash » la trésorerie,
    # « Marge brute d'autofinancement » (la CAF) la marge
    # brute.
    if folded.startswith(("operations sur", "effet de change",
                           "marge brute d autofinancement",
                           "marge brute dautofinancement")):
        return None
    # Étape 77 : un solde d'OUVERTURE n'est pas le solde de
    # clôture (« Trésorerie début de période » servait la
    # trésorerie IAM 2024 à la place de la fin d'exercice).
    if any(marker in folded for marker in (
            "debut de periode", "debut d exercice",
            "debut de l exercice", "a l ouverture")):
        return None

    if allowed is None:
        lookup = _ALIAS_LOOKUP
    else:
        lookup = {
            alias: name for alias, name in _ALL_ALIAS_LOOKUP.items()
            if name in allowed
        }
    found = _match_label(folded, lookup)
    if not found:
        singular = folded
        for pattern, repl in _SINGULARS:
            singular = re.sub(pattern, repl, singular)
        if singular != folded:
            found = _match_label(singular, lookup)

    # Étape 32, suite : un FLUX n'est pas un STOCK. Un libellé de
    # flux coupé en cellules (« Flux net de trésorerie » sans la
    # suite « liés aux activités opérationnelles ») tombait sur
    # l'alias « tresorerie » de cash — et la question
    # « trésorerie » servait alors le flux d'exploitation
    # (2 073,2) au lieu de la position (1 152,0).
    # Étape 94 : cette garde se généralise à toute la
    # sémantique du libellé (mouvement vs stock,
    # amortissement/brut vs net, charges vs produits,
    # dotations vs stock de provisions — voir
    # _label_semantics_guard). Le « Δ » des annexes est lu
    # sur le libellé brut : le pliage l'effacerait.
    return _label_semantics_guard(
        folded, found, allowed=allowed,
        is_delta=("Δ" in raw_label or "δ" in raw_label))


def normalize_metric_name_fuzzy(question: str) -> str | None:
    """Étape 71 — la reconnaissance d'indicateur TOLÉRANTE aux
    fautes, pour les QUESTIONS uniquement (jamais pour les
    libellés extraits des rapports : un alias approximatif ne
    doit pas empoisonner la base).

    Cas réel (batterie du 6 décembre, revérifié en direct le
    16) : « rezultat net cosumar 2024 » recevait « le rapport
    ne mentionne pas le montant » alors que le résultat net
    2024 (850,3) est dans la base — une lettre de travers et
    la couche directe ratait l'indicateur, la question partait
    dans la recherche et le modèle refusait à tort.

    Règle : d'abord la reconnaissance exacte ; sinon chaque
    alias d'au moins 6 caractères est comparé aux fenêtres de
    mots de la question (même nombre de mots) ; le meilleur
    score gagne s'il atteint 0,82 ET devance le deuxième
    indicateur différent de 0,05 — sinon on ne devine pas."""
    # Étape 85 : le lookup QUESTION d'abord — ses formes
    # courtes priment sur les alias globaux d'extraction
    # (« ebe » = EBE PCG, pas EBITDA ; « créances clients »
    # = le poste précis, pas les créances génériques).
    folded_q = _fold(question)
    found_q = _match_label(folded_q, _QUESTION_ALIAS_LOOKUP)
    if found_q:
        return found_q
    exact = normalize_metric_name(question)
    if exact:
        return exact
    folded = _fold(question)
    if not folded:
        return None
    import difflib

    words = folded.split()
    scored: list[tuple[float, str]] = []
    for alias, norm_name in _QUESTION_ALIAS_LOOKUP.items():
        if len(alias) < 6:
            continue
        n = alias.count(" ") + 1
        if n > len(words):
            continue
        best = 0.0
        for i in range(len(words) - n + 1):
            window = " ".join(words[i:i + n])
            ratio = difflib.SequenceMatcher(None, alias, window).ratio()
            if ratio > best:
                best = ratio
        if best >= 0.82:
            scored.append((best, norm_name))
    if not scored:
        return None
    scored.sort(reverse=True)
    if (
        len(scored) > 1
        and scored[0][1] != scored[1][1]
        and scored[0][0] - scored[1][0] < 0.05
    ):
        return None
    return scored[0][1]


def classify_metric(normalized_name: str) -> tuple[str, str]:
    """Dit la famille et l'état d'un indicateur déjà normalisé.
    Exemple : net_income -> (profitability, income_statement)."""
    category = _CATEGORY_MAP.get(normalized_name, "other")
    statement = _STATEMENT_MAP.get(normalized_name, "other")
    return category, statement


def detect_statement_type(cell_texts: list[str]) -> str | None:
    """Devine l'état d'un tableau (résultat, bilan ou flux) en
    comptant les mots-clés de chaque état dans ses libellés.
    L'état qui a le plus de mots gagne ; zéro partout -> None."""
    folded_cells = {_fold(c) for c in cell_texts if c}

    income_hits = sum(1 for kw in _INCOME_KEYWORDS if any(kw in c for c in folded_cells))
    balance_hits = sum(1 for kw in _BALANCE_KEYWORDS if any(kw in c for c in folded_cells))
    cashflow_hits = sum(1 for kw in _CASHFLOW_KEYWORDS if any(kw in c for c in folded_cells))

    scores = {
        "income_statement": income_hits,
        "balance_sheet": balance_hits,
        "cash_flow": cashflow_hits,
    }

    best = max(scores, key=scores.get)  # type: ignore[arg-type]
    if scores[best] == 0:
        return None
    return best
