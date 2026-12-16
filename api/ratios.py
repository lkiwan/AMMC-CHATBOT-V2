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
        # Étape 72 : « ROI IAM 2024 » (question d'Omar) tombait
        # dans le refus du modèle — le sigle n'existait pas.
        # Formule affichée dans le libellé : aucun chiffre servi
        # sans dire comment il est calculé.
        ("roi", "retour sur investissement", "return on investment"),
        "ROI (retour sur investissement — résultat net ÷ total de l'actif)",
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
    """Le ratio demandé par la question, ou None. Les
    déclencheurs sigles (3 lettres ou moins : roe, roa, roi)
    ne comptent que comme MOT ENTIER — « roi » dans
    « croissance » n'est pas une demande de ROI (Étape 72)."""
    import re

    folded = da._fold(question)
    for triggers, label, nums, dens, fmt in _RATIOS:
        for t in triggers:
            if len(t) <= 3:
                if re.search(rf"(?:^| ){re.escape(t)}(?: |$)", folded):
                    return label, nums, dens, fmt
            elif t in folded:
                return label, nums, dens, fmt
    # Étape 80 : la faute de frappe sur le nom du ratio
    # (« marge nett cosumar 2024 », batterie du 16 décembre)
    # ne doit pas renvoyer la question au modèle. Même règle
    # que les indicateurs (Étape 71) : fenêtres de mots,
    # seuil 0,82, marge 0,05 sur le deuxième ratio — et
    # questions seulement, jamais les libellés extraits.
    import difflib

    words = re.findall(r"[a-z]+", folded)
    scored = []
    for triggers, label, nums, dens, fmt in _RATIOS:
        best = 0.0
        for t in triggers:
            if len(t) < 6:
                continue
            n = t.count(" ") + 1
            for i in range(len(words) - n + 1):
                window = " ".join(words[i:i + n])
                ratio = difflib.SequenceMatcher(None, t, window).ratio()
                if ratio > best:
                    best = ratio
        if best >= 0.82:
            scored.append((best, label, nums, dens, fmt))
    if not scored:
        return None
    scored.sort(key=lambda x: -x[0])
    if len(scored) > 1 and scored[0][0] - scored[1][0] < 0.05:
        return None
    _score, label, nums, dens, fmt = scored[0]
    return label, nums, dens, fmt


def _suspect_years(rows: dict) -> set[int]:
    """Les années dont la valeur, convertie en MAD, s'écarte de
    plus de 20 fois de la médiane des autres années : la signature
    d'une erreur d'unité à l'extraction (le garde-fou de
    l'Étape 28, appliqué ici aux ingrédients des ratios — sans
    lui, la batterie du 4 décembre 2026 a affiché une marge
    nette de 12 412,9 %). Moins de 3 années : on ne peut pas
    juger, aucun suspect."""
    converted = {}
    for y, row in rows.items():
        v = da._to_mad(row.value, row.unit)
        if v is not None and v != 0:
            converted[y] = abs(v)
    if len(converted) < 3:
        return set()
    ordered = sorted(converted.values())
    median = ordered[len(ordered) // 2]
    if median <= 0:
        return set()
    return {
        y for y, v in converted.items()
        if v > 20 * median or v < median / 20
    }


def _operand_rows(db, company, candidates):
    """Les meilleures lignes du premier indicateur candidat qui
    a des données : {année: ligne}."""
    for metric in candidates:
        rows = da._best_rows(db, company, metric)
        if rows:
            return metric, rows
    return None, {}


def _ratio_value(db, company, num_candidates, den_candidates, year, fmt="pct"):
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
    # Étape 80 : un dénominateur négatif (CA, PNB, actif,
    # capitaux propres) est une ligne mal lue, pas une
    # performance — « marge nette cih 2024 » servait −12,1 %
    # sur un PNB à −746 650 KMAD. On s'abstient : l'absence
    # honnête répondra, ou l'arbitrage aura déjà écarté la
    # ligne négative au profit d'une sœur positive.
    if num_mad is None or den_mad is None or den_mad <= 0:
        return None
    value = num_mad / den_mad
    # Étape 74 : un ratio en % au-delà de ±1 000 % est un
    # ingrédient empoisonné (nombre collé, unité fausse), pas
    # une performance — on s'abstient, l'absence honnête
    # répondra. Le levier (format « fois », ~×12 pour une
    # banque) n'est pas concerné.
    if fmt == "pct" and abs(value) > 10:
        return None
    return value, num, den


def _fmt_ratio(value: float, fmt: str) -> str:
    if fmt == "pct":
        return f"{da._fmt(round(value * 100, 2))} %"
    return f"{da._fmt(round(value, 2))}×"


def _detail(num, den) -> str:
    """La formule montrée : « 840,7 ÷ 9 112,5 millions de MAD »."""
    unit = da._UNIT_LABELS.get(num.unit, num.unit)
    return f"{da._fmt(num.value)} ÷ {da._fmt(den.value)} {unit}"


def _ratio_absent(label, company, wanted, years):
    """Étape 72 : le ratio demandé mais non calculable depuis
    la base structurée — absence honnête et déterministe,
    jamais le refus du modèle sur des extraits (cas réels :
    « ROI IAM 2024 », « roe iam 2023 »). Les années
    calculables sont nommées."""
    if wanted is not None:
        head = (
            f"**{label} — {company.name} ({wanted}) : non "
            f"calculable depuis la base structurée.**"
        )
        body = (
            f"Un des deux ingrédients du calcul manque dans la "
            f"base structurée pour {company.name} en {wanted} "
            f"(ou son unité y est incohérente)."
        )
    else:
        head = (
            f"**{label} — {company.name} : non calculable "
            f"depuis la base structurée.**"
        )
        body = (
            f"Les ingrédients du calcul ne figurent pas "
            f"ensemble dans la base structurée pour "
            f"{company.name}."
        )
    if years:
        body += (
            f" Années calculables : "
            f"{', '.join(str(y) for y in years)}."
        )
    body += " Demandez par exemple un indicateur précis de cette société."
    return f"{head}\n\n{body}", []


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
                return _ratio_absent(label, company, wanted, [])
            # Étape 31 : les années dont un ingrédient porte une
            # unité incohérente avec les autres années sont
            # écartées — jamais un ratio absurde affiché.
            suspects = _suspect_years(num_rows) | _suspect_years(den_rows)

            if wanted is not None:
                got = None
                if wanted not in suspects:
                    got = _ratio_value(
                        db, company, num_candidates, den_candidates, wanted, fmt
                    )
                if got is None:
                    computable = [
                        y for y in common
                        if y not in suspects
                        and _ratio_value(
                            db, company, num_candidates,
                            den_candidates, y, fmt,
                        )
                    ]
                    return _ratio_absent(label, company, wanted, computable)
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
            skipped: list[int] = []
            for y in common:
                if y in suspects:
                    skipped.append(y)
                    continue
                got = _ratio_value(
                    db, company, num_candidates, den_candidates, y, fmt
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
                return _ratio_absent(label, company, None, [])
            if skipped:
                years_txt = ", ".join(str(y) for y in skipped)
                lines += [
                    "",
                    f"⚠ Année(s) {years_txt} écartée(s) : "
                    f"l'unité stockée d'un ingrédient est "
                    f"incohérente avec les autres années (erreur "
                    f"d'unité probable à l'extraction).",
                ]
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


def ratio_comparison_answer(question, year=None):
    """Étape 36 — comparer le MÊME ratio pour deux sociétés.

    La comparaison d'indicateurs existe depuis l'Étape 22, pas
    celle de ratios : le modèle répondait « aucun chiffre » alors
    que la plateforme sait calculer les deux côtés (batterie du
    4 décembre 2026, Q13). Ici, chaque côté est calculé par le
    programme ; un côté non calculable (ingrédient manquant ou
    échelle inconnue) est dit tel quel, jamais inventé."""
    detected = _detect_ratio(question)
    if detected is None:
        return None
    label, num_candidates, den_candidates, fmt = detected
    names = da._companies_in_question(question)
    if len(names) != 2:
        return None
    wanted = da._wanted_year(year)
    try:
        db = da.SessionLocal()
        try:
            sides = []
            sources: list[dict] = []
            for norm in names:
                company = (
                    db.query(da.Company)
                    .filter(da.Company.normalized_name == norm)
                    .first()
                )
                if company is None:
                    continue
                _n, num_rows = _operand_rows(db, company, num_candidates)
                _d, den_rows = _operand_rows(db, company, den_candidates)
                common = sorted(set(num_rows) & set(den_rows))
                suspects = _suspect_years(num_rows) | _suspect_years(den_rows)
                usable = [y for y in common if y not in suspects]
                y = wanted if wanted in usable else (max(usable) if usable else None)
                if y is None:
                    sides.append((company.name, None, None, None))
                    continue
                got = _ratio_value(db, company, num_candidates,
                                   den_candidates, y, fmt)
                if got is None:
                    sides.append((company.name, None, None, None))
                    continue
                value, num, den = got
                sides.append((company.name, y, value, _detail(num, den)))
                for row in (num, den):
                    s = da._source_for(db, company, row)
                    if s not in sources:
                        sources.append(s)
            if len(sides) != 2 or all(s[2] is None for s in sides):
                return None
            lines = [f"### {label} — comparaison", ""]
            for name, y, value, detail in sides:
                if value is None:
                    lines.append(
                        f"- **{name}** : non calculable (ingrédient "
                        f"manquant ou échelle inconnue dans la base)."
                    )
                else:
                    lines.append(
                        f"- **{name} ({y})** : {_fmt_ratio(value, fmt)} "
                        f"— calcul : {detail}."
                    )
            ok = [s for s in sides if s[2] is not None]
            if len(ok) == 2 and ok[0][1] == ok[1][1]:
                a, b = ok
                gap = a[2] - b[2]
                if fmt == "pct":
                    gap_txt = f"{da._fmt(round(abs(gap) * 100, 2))} points"
                else:
                    gap_txt = f"{da._fmt(round(abs(gap), 2))}×"
                lines += [
                    "",
                    f"Écart ({a[1]}) : {gap_txt} en faveur de "
                    f"{a[0] if gap >= 0 else b[0]}.",
                ]
            lines += [
                "",
                "Ratios calculés par le programme à partir des "
                "chiffres extraits — le modèle n'a rien calculé.",
            ]
            return "\n".join(lines), sources
        finally:
            db.close()
    except Exception as exc:  # base éteinte, table absente, etc.
        print(f"[ratio] comparaison indisponible "
              f"({type(exc).__name__}: {exc})")
        return None


# ── Étape 41 : le BFR, lui aussi calculé par le programme ─────
# Le besoin en fonds de roulement n'est pas un chiffre imprimé
# tel quel dans le bilan : c'est un calcul sur trois postes.
#   BFR = (actif circulant − trésorerie) − passif circulant
# La trésorerie-passif n'est pas stockée séparément : la
# formule utilisée est donc affichée, comme pour les ratios.
# Avant cette étape, « bfr » était même traité comme du
# charabia par la couche conversation (aucune voyelle !) —
# alors que c'est un terme financier de base (Omar, 4 déc. 2026).

_BFR_PARTS = ("current_assets", "cash", "current_liabilities")


def _detect_bfr(question: str) -> bool:
    folded = da._fold(question)
    return "bfr" in folded.split() or "fonds de roulement" in folded


def _bfr_value(db, company, year):
    """(valeur en MAD, {poste: ligne}) ou None — les trois
    composantes de la même année, toutes d'échelle connue."""
    parts = {}
    mads = {}
    for metric in _BFR_PARTS:
        row = da._best_rows(db, company, metric).get(year)
        if row is None:
            return None
        mad = da._to_mad(row.value, row.unit)
        if mad is None:
            return None
        parts[metric] = row
        mads[metric] = mad
    value = (mads["current_assets"] - mads["cash"]) - mads["current_liabilities"]
    return value, parts


def _bfr_detail(parts) -> str:
    def one(metric):
        row = parts[metric]
        unit = da._UNIT_LABELS.get(row.unit, row.unit or "")
        return f"{da._fmt(row.value)} {unit}".strip()
    return (
        f"({one('current_assets')} − {one('cash')}) "
        f"− {one('current_liabilities')}"
    )


def _bfr_absent(company, wanted, years):
    """Étape 71 : le BFR demandé mais non calculable depuis la
    base structurée — réponse honnête et déterministe, jamais
    le refus du modèle sur des extraits au hasard (cas réel,
    revérifié en direct : « bfr cih 2022 », une banque,
    recevait un refus citant quatre pages du rapport)."""
    if wanted is not None:
        head = (
            f"**BFR (besoin en fonds de roulement) — "
            f"{company.name} ({wanted}) : non calculable "
            f"depuis la base structurée.**"
        )
    else:
        head = (
            f"**BFR (besoin en fonds de roulement) — "
            f"{company.name} : non calculable depuis la base "
            f"structurée.**"
        )
    if getattr(company, "sector", None) == "Banques":
        # Le BFR est un concept d'entreprise industrielle ou
        # commerciale (stock + créances clients − dettes
        # fournisseurs) ; le bilan d'une banque (crédits,
        # dépôts) ne contient pas ces lignes — question réelle
        # d'Omar le 16 décembre : « but why can't calculate it ? »
        body = (
            "Le BFR mesure l'argent bloqué dans le stock et les "
            "factures clients impayées, moins les factures "
            "fournisseurs pas encore payées : c'est un concept "
            "d'entreprise industrielle ou commerciale. Le bilan "
            "d'une banque (crédits accordés, dépôts reçus) ne "
            "contient pas ces lignes, donc le calcul ne s'y "
            "applique pas."
        )
    else:
        body = (
            "Le calcul demande l'actif circulant hors trésorerie et "
            "le passif circulant de la même année ; ces composantes "
            "ne figurent pas dans la base structurée pour cette "
            "société"
            + (f" en {wanted}." if wanted is not None else ".")
        )
    if years:
        body += (
            f" Années calculables pour {company.name} : "
            f"{', '.join(str(y) for y in years)}."
        )
    body += " Demandez par exemple son bilan ou son chiffre d'affaires."
    return f"{head}\n\n{body}", []


def bfr_answer(question, company_normalized, year=None):
    """Même contrat que ratio_answer : (texte, sources) ou None."""
    if not company_normalized or not _detect_bfr(question):
        return None
    if len(da._companies_in_question(question)) >= 2:
        return None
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
            row_sets = [
                set(da._best_rows(db, company, m)) for m in _BFR_PARTS
            ]
            common = sorted(set.intersection(*row_sets)) if row_sets else []
            if not common:
                return _bfr_absent(company, wanted, [])

            if wanted is not None:
                got = _bfr_value(db, company, wanted)
                if got is None:
                    computable = [
                        y for y in common if _bfr_value(db, company, y)
                    ]
                    return _bfr_absent(company, wanted, computable)
                value, parts = got
                unit_label, divisor = da._display_unit([value])
                sources = []
                for m in _BFR_PARTS:
                    s = da._source_for(db, company, parts[m])
                    if s not in sources:
                        sources.append(s)
                text = (
                    f"**BFR (besoin en fonds de roulement) — "
                    f"{company.name} ({wanted}) : "
                    f"{da._fmt(value / divisor)} {unit_label}**\n\n"
                    f"Calcul du programme : {_bfr_detail(parts)}. "
                    f"Formule : (actif circulant − trésorerie) "
                    f"− passif circulant. Chiffres extraits des "
                    f"rapports annuels — le modèle n'a rien calculé."
                )
                return text, sources

            lines = [
                f"### BFR (besoin en fonds de roulement) — "
                f"{company.name} (toutes les années)",
                "",
                "| Année | BFR | Calcul |",
                "| --- | --- | --- |",
            ]
            sources: list[dict] = []
            used = 0
            for y in common:
                got = _bfr_value(db, company, y)
                if got is None:
                    continue
                value, parts = got
                unit_label, divisor = da._display_unit([value])
                lines.append(
                    f"| {y} | {da._fmt(value / divisor)} {unit_label} "
                    f"| {_bfr_detail(parts)} |"
                )
                for m in _BFR_PARTS:
                    s = da._source_for(db, company, parts[m])
                    if s not in sources:
                        sources.append(s)
                used += 1
            if not used:
                return _bfr_absent(company, None, [])
            lines += [
                "",
                "BFR calculé par le programme : (actif circulant "
                "− trésorerie) − passif circulant, à partir des "
                "chiffres extraits des rapports annuels.",
            ]
            return "\n".join(lines), sources
        finally:
            db.close()
    except Exception:
        return None
