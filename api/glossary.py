"""Étape 80 — le glossaire : les définitions, sans le modèle.

La batterie du 16 décembre 2026 : définitions 0/4 en
déterministe. « C'est quoi le BFR ? » partait dans la
recherche et le modèle refusait — alors qu'une définition ne
dépend d'aucun rapport : c'est du vocabulaire, il vit ici, en
français simple, avec la formule quand il y en a une.

La règle qui protège les vraies questions de chiffres : il
faut un marqueur de définition explicite (« c'est quoi »,
« que signifie », « définition », « what is »…). « Quel est
le ROE de COSUMAR en 2021 ? » n'en porte aucun : la couche
rend None et le calcul des ratios répond.
"""
from __future__ import annotations

import re
import unicodedata


def _fold(text: str) -> str:
    folded = (
        unicodedata.normalize("NFD", text or "")
        .encode("ascii", "ignore")
        .decode()
        .lower()
    )
    return re.sub(r"[^a-z0-9 ]+", " ", folded)


_MARKERS = (
    "c est quoi", "cest quoi", "que signifie", "signifie quoi",
    "definition", "definir", "definit", "veut dire",
    "qu est ce que", "qu est ce qu", "explique moi le terme",
    "explique le terme", "what is", "what does", "meaning of",
    "define", "definition of",
)

# (alias pliés, titre, définition simple + formule)
_TERMS = (
    (("bfr", "besoin en fonds de roulement"),
     "BFR (besoin en fonds de roulement)",
     "L'argent immobilisé par le cycle d'exploitation : le stock "
     "et les factures clients pas encore payées, moins les "
     "factures fournisseurs pas encore payées.\n\n"
     "**Formule : (actif circulant − trésorerie) − passif circulant.**\n\n"
     "Un BFR positif veut dire que l'activité « avance » de "
     "l'argent avant d'être payée. Essayez : « Quel est le BFR "
     "de COSUMAR en 2024 ? »"),
    (("roe", "rentabilite des capitaux propres", "return on equity"),
     "ROE (rentabilité des capitaux propres)",
     "Ce que l'entreprise gagne pour chaque dirham apporté par "
     "ses actionnaires.\n\n"
     "**Formule : résultat net ÷ capitaux propres.**\n\n"
     "Un ROE de 14 % veut dire 14 dirhams de bénéfice pour "
     "100 dirhams de capitaux propres. Essayez : « roe iam 2024 »."),
    (("roa", "rentabilite des actifs", "return on assets"),
     "ROA (rentabilité des actifs)",
     "Ce que l'entreprise gagne par rapport à tout ce qu'elle "
     "possède (son actif total).\n\n"
     "**Formule : résultat net ÷ total de l'actif.**\n\n"
     "Essayez : « roa cosumar 2024 »."),
    (("roi", "retour sur investissement", "return on investment"),
     "ROI (retour sur investissement)",
     "Le rendement d'un investissement par rapport à l'argent "
     "engagé. Sur AnnualEdge, il est calculé comme le ROA :\n\n"
     "**Formule : résultat net ÷ total de l'actif.**\n\n"
     "Essayez : « roi iam 2024 »."),
    (("marge nette", "net margin"),
     "Marge nette",
     "La part du chiffre d'affaires qui reste en bénéfice, une "
     "fois toutes les charges payées.\n\n"
     "**Formule : résultat net ÷ chiffre d'affaires** "
     "(pour une banque : ÷ produit net bancaire).\n\n"
     "Une marge nette de 9 % veut dire 9 dirhams de bénéfice "
     "pour 100 dirhams de ventes. Essayez : « marge nette "
     "cosumar 2024 »."),
    (("marge brute", "gross margin"),
     "Marge brute",
     "Ce qui reste des ventes après le coût direct de "
     "production, avant les autres charges.\n\n"
     "**Formule : marge brute ÷ chiffre d'affaires.**\n\n"
     "Essayez : « marge brute cosumar 2024 »."),
    (("marge d exploitation", "marge operationnelle", "operating margin"),
     "Marge d'exploitation",
     "La rentabilité du métier lui-même, avant les intérêts "
     "et les impôts.\n\n"
     "**Formule : résultat d'exploitation ÷ chiffre d'affaires.**\n\n"
     "Essayez : « marge d'exploitation cosumar 2024 »."),
    (("levier", "endettement", "gearing", "debt to equity"),
     "Levier d'endettement",
     "Le poids des dettes par rapport à l'argent des "
     "actionnaires.\n\n"
     "**Formule : total du passif ÷ capitaux propres.**\n\n"
     "Un levier de ×3 veut dire 3 dirhams de passif pour "
     "1 dirham de capitaux propres (normal pour une banque, "
     "élevé pour une industrie). Essayez : « levier cih 2024 »."),
    (("pnb", "produit net bancaire", "net banking income"),
     "PNB (produit net bancaire)",
     "L'équivalent du chiffre d'affaires pour une banque : "
     "les intérêts et commissions reçus, moins les intérêts "
     "payés aux déposants. Essayez : « pnb cih 2024 »."),
    (("chiffre d affaires", "chiffre daffaires", "revenue", "turnover"),
     "Chiffre d'affaires",
     "Le total des ventes de l'entreprise sur l'année, avant "
     "toute charge. Pour une banque, on parle de produit net "
     "bancaire (PNB). Essayez : « ca managem 2024 »."),
    (("resultat net", "net income", "benefice net"),
     "Résultat net",
     "Le bénéfice final de l'année, après toutes les charges, "
     "les intérêts et les impôts. Négatif, c'est une perte. "
     "Essayez : « rn cosumar 2024 »."),
    (("bilan", "balance sheet"),
     "Bilan",
     "La photographie de l'entreprise à la fin de l'année : "
     "à gauche ce qu'elle possède (l'actif), à droite d'où "
     "vient l'argent (capitaux propres + dettes = le passif). "
     "Les deux côtés sont toujours égaux. Essayez : "
     "« bilan iam 2024 »."),
    (("cpc", "compte de produits et charges", "compte de resultat",
      "income statement"),
     "CPC (compte de produits et charges)",
     "Le film de l'année : les produits (ventes…) moins les "
     "charges (achats, salaires, impôts…) donnent le résultat "
     "net. Au Maroc, c'est l'équivalent du compte de résultat. "
     "Essayez : « cpc cosumar 2024 »."),
    (("flux de tresorerie", "cash flow", "tableau de flux"),
     "Flux de trésorerie",
     "L'argent qui entre et sort réellement, en trois familles : "
     "l'exploitation (le métier), l'investissement (les achats "
     "d'équipements) et le financement (emprunts, dividendes). "
     "Essayez : « flux cosumar 2024 »."),
    (("dividende par action", "dps", "dividend per share"),
     "Dividende par action (DPS)",
     "La part du bénéfice versée en espèces pour chaque "
     "action détenue. Si vous avez 100 actions et un DPS de "
     "5 MAD, vous recevez 500 MAD. Essayez : "
     "« dividende par action iam 2024 »."),
    (("dividende", "dividend"),
     "Dividende",
     "La part du bénéfice que l'entreprise verse en espèces à "
     "ses actionnaires, décidée chaque année en assemblée "
     "générale. On le lit souvent par action (DPS). Essayez : "
     "« dividende cosumar 2024 »."),
    (("capitaux propres", "fonds propres", "equity"),
     "Capitaux propres",
     "L'argent qui appartient aux actionnaires dans "
     "l'entreprise : le capital apporté plus les bénéfices "
     "gardés au fil des années. C'est le coussin qui absorbe "
     "les pertes avant les créanciers. Essayez : "
     "« capitaux propres cosumar 2024 »."),
    (("tresorerie", "cash"),
     "Trésorerie",
     "L'argent disponible immédiatement : comptes en banque "
     "et placements à très court terme. Essayez : "
     "« trésorerie cosumar 2024 »."),
    (("ebitda", "ebe", "excedent brut d exploitation"),
     "EBITDA / EBE",
     "Le résultat du métier avant les amortissements, les "
     "intérêts et les impôts — une approximation de l'argent "
     "généré par l'exploitation. Essayez : « ebitda cosumar 2024 »."),
    (("bpa", "benefice par action", "eps"),
     "BPA (bénéfice par action)",
     "Le résultat net part du groupe divisé par le nombre "
     "d'actions. Le nombre d'actions n'est pas encore dans la "
     "base structurée : le BPA n'est donc pas calculable ici "
     "pour le moment."),
)


def definition_answer(question: str, company_named: bool = False):
    """(texte, sources) si la question demande la définition
    d'un terme connu, sinon None. L'alias le plus long gagne
    (« dividende par action » avant « dividende »).

    Étape 83 : une société nommée = intention de chiffre,
    jamais une définition — « What is the net income of
    COSUMAR in 2024? » recevait la définition du résultat
    net (batterie Étape 82) parce que « what is » est un
    marqueur. Le chat passe company_named (société résolue
    dans la question) ; une année écrite bloque aussi, dans
    toutes les langues."""
    if company_named:
        return None
    if re.search(r"\b(?:19|20)\d{2}\b", question or ""):
        return None
    folded = " " + _fold(question).strip() + " "
    if not any(marker in folded for marker in _MARKERS):
        return None
    best = None
    for aliases, title, body in _TERMS:
        for alias in aliases:
            if f" {alias} " in folded or folded.strip().endswith(alias):
                if best is None or len(alias) > best[0]:
                    best = (len(alias), title, body)
    if best is None:
        return None
    _n, title, body = best
    return f"### {title}\n\n{body}", []
