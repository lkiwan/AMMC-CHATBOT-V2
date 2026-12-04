"""Étape 26 — les ratios, calculés par le programme.

Ce que ce fichier fait, simplement
----------------------------------
Certaines questions ne demandent pas un chiffre du rapport mais
un CALCUL sur deux chiffres : « Quelle est la marge nette de
COSUMAR en 2021 ? » = résultat net ÷ chiffre d'affaires.

Le modèle de langage ne doit JAMAIS faire ce calcul (il peut se
tromper sans le dire). Ici, c'est le programme qui divise, avec
les chiffres de la base structurée, et il montre sa formule :
« 9,2 % = 840,7 ÷ 9 112,5 ». Si un des deux chiffres manque, ou
si son échelle est inconnue (Étape 29b : unité absente), on ne
répond pas — le chat suit son chemin normal, honnêtement.

Ratios v1 : marge nette, marge brute, marge d'exploitation,
ROE (résultat net ÷ capitaux propres), ROA (résultat net ÷
total actif), levier d'endettement (total passif ÷ capitaux
propres). Le BPA reste impossible sans le nombre d'actions, et
le PER sans le cours de l'action — hors périmètre, assumé.

Exemple
-------
« marge nette de COSUMAR en 2021 » -> 840,7 ÷ 9 112,5 = 9,2 %.
"""

from __future__ import annotations

from api import direct_answers as da

# Chaque ratio : (mots qui le déclenchent, libellé affiché,
# indicateurs candidats pour le numérateur, indicateurs
# candidats pour le dénominateur, format). Les candidats sont
# essayés dans l'ordre : pour une banque, le « chiffre
# d'affaires » est le produit net bancaire.
_RATIOS = (
    (
        ("marge nette", "net margin"),
        "Marge nette",
        ("net_income", "net_income_group_share"),
        ("revenue", "net_banking_income"),
        "pct",
    ),
    (
        ("marge brute", "gross margin"),
        "Marge brute",
        ("gross_profit",),
        ("revenue", "net_banking_income"),
        "pct",
    ),
    (
        ("marge d'exploitation", "marge operationnelle",
         "operating margin"),
        "Marge d'exploitation",
        ("operating_income",),
        ("revenue", "net_banking_income"),
        "pct",
    ),
    (
        ("roe", "rentabilite des capitaux propres",
         "return on equity"),
        "ROE (rentabilité des capitaux propres)",
        ("net_income", "net_income_group_share"),
        ("equity",),
        "pct",
    ),
    (
        ("roa", "rentabilite des actifs", "return on assets"),
        "ROA (rentabilité des actifs)",
        ("net_income", "net_income_group_share"),
        ("total_assets",),
        "pct",
    ),
    (
        ("endettement", "levier", "debt to equity", "gearing"),
        "Levier d'endettement (total du passif ÷ capitaux propres)",
        ("total_liabilities",),
        ("equity",),
        "fois",
    ),
)


def _detect_ratio(question: str):
    """Le ratio demandé par la question, ou None."""
    folded = da._fold(question)
    for triggers, label, nums, dens, fmt in _RATIOS:
        if any(t in folded for t in triggers):
            return label, nums, dens, fmt
    return None


def _operand_rows(db, company, candidates):
    """Les meilleures lignes du premier indicateur candidat qui
    a des données : {année: ligne}."""
    for metric in candidates:
        rows = da._best_rows(db, company, metric)
        if rows:
            return metric, rows
    return None, {}


def _ratio_value(db, company, num_candidates, den_candidates, year):
    """(valeur, ligne numérateur, ligne dénominateur) pour une
    année, ou None si un ingrédient manque ou si son échelle est
    inconnue (conversion impossible -> on s'abstient)."""
    _nm, num_rows = _operand_rows(db, company, num_candidates)
    _dm, den_rows = _operand_rows(db, company, den_candidates)
    num = num_rows.get(year)
    den = den_rows.get(year)
    if num is None or den is None:
        return None
    num_mad = da._to_mad(num.value, num.unit)
    den_mad = da._to_mad(den.value, den.unit)
    if num_mad is None or den_mad is None or den_mad == 0:
        return None
    return num_mad / den_mad, num, den


def _fmt_ratio(value: float, fmt: str) -> str:
    if fmt == "pct":
        return f"{da._fmt(round(value * 100, 2))} %"
    return f"{da._fmt(round(value, 2))}×"


def _detail(num, den) -> str:
    """La formule montrée : « 840,7 ÷ 9 112,5 millions de MAD »."""
    unit = da._UNIT_LABELS.get(num.unit, num.unit)
    return f"{da._fmt(num.value)} ÷ {da._fmt(den.value)} {unit}"


def ratio_answer(question, company_normalized, year=None):
    """Le point d'entrée, appelé par api/chat.py après le mode
    tableau et avant les réponses directes simples. Rend
    (texte, sources) ou None (le chat continue)."""
    if not company_normalized:
        return None
    detected = _detect_ratio(question)
    if detected is None:
        return None
    label, num_candidates, den_candidates, fmt = detected
    if len(da._companies_in_question(question)) >= 2:
        return None  # comparaison de ratios : pas en v1
    wanted = da._wanted_year(year)
    try:
        db = da.SessionLocal()
        try:
            company = (
                db.query(da.Company)
                .filter(da.Company.normalized_name == company_normalized)
                .first()
            )
            if company is None:
                return None
            _nm, num_rows = _operand_rows(db, company, num_candidates)
            _dm, den_rows = _operand_rows(db, company, den_candidates)
            common = sorted(set(num_rows) & set(den_rows))
            if not common:
                return None

            if wanted is not None:
                got = _ratio_value(
                    db, company, num_candidates, den_candidates, wanted
                )
                if got is None:
                    return None
                value, num, den = got
                sources = [da._source_for(db, company, num)]
                den_source = da._source_for(db, company, den)
                if den_source not in sources:
                    sources.append(den_source)
                text = (
                    f"**{label} — {company.name} ({wanted}) : "
                    f"{_fmt_ratio(value, fmt)}**\n\n"
                    f"Calcul du programme : {_detail(num, den)}. "
                    f"Chiffres extraits des rapports annuels — "
                    f"base structurée, le modèle n'a rien calculé."
                )
                return text, sources

            # Pas d'année demandée (« Tous ») : un ratio par année
            # où les deux ingrédients existent.
            lines = [
                f"### {label} — {company.name} (toutes les années)",
                "",
                "| Année | Ratio | Calcul |",
                "| --- | --- | --- |",
            ]
            sources: list[dict] = []
            used = 0
            for y in common:
                got = _ratio_value(
                    db, company, num_candidates, den_candidates, y
                )
                if got is None:
                    continue
                value, num, den = got
                lines.append(
                    f"| {y} | {_fmt_ratio(value, fmt)} | "
                    f"{_detail(num, den)} |"
                )
                for row in (num, den):
                    s = da._source_for(db, company, row)
                    if s not in sources:
                        sources.append(s)
                used += 1
            if not used:
                return None
            lines += [
                "",
                "Ratios calculés par le programme à partir des "
                "chiffres extraits des rapports annuels — le "
                "modèle n'a rien calculé.",
            ]
            return "\n".join(lines), sources
        finally:
            db.close()
    except Exception as exc:  # base éteinte, table absente, etc.
        print(f"[ratio] indisponible ({type(exc).__name__}: {exc})")
        return None
