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
    # ── Ratios bancaires (Étape 82, gabarit banque) ──────
    # Le 6e élément optionnel = numérateur SOMME de champs
    # (coefficient d'exploitation : charges + dotations).
    (
        ("coefficient d'exploitation", "coef exploitation",
         "coefficient exploitation", "cost to income"),
        "Coefficient d'exploitation ((charges générales + "
        "dotations) ÷ PNB)",
        ("general_operating_expenses",),
        ("net_banking_income",),
        "pct",
        ("general_operating_expenses", "depreciation_amortization"),
    ),
    (
        ("cout du risque / pnb", "cout du risque sur pnb",
         "cout du risque en pourcentage du pnb"),
        "Coût du risque / PNB",
        ("cost_of_risk",),
        ("net_banking_income",),
        "pct",
    ),
    (
        ("cout du risque en points de base",
         "cout du risque en pb", "cout du risque sur credits",
         "cout du risque / credits"),
        "Coût du risque (points de base des crédits)",
        ("cost_of_risk",),
        ("customer_loans",),
        "bp",
    ),
    (
        ("credits depots", "credits sur depots",
         "ratio credits depots", "loan to deposit",
         "credits / depots"),
        "Crédits / dépôts",
        ("customer_loans",),
        ("customer_deposits",),
        "pct",
    ),
    (
        ("depots sur total passif", "depots / total passif",
         "part des depots dans le passif"),
        "Dépôts / total du passif",
        ("customer_deposits",),
        ("total_liabilities",),
        "pct",
    ),
    (
        ("endettement", "levier", "debt to equity"),
        "Levier d'endettement (total du passif ÷ capitaux propres)",
        ("total_liabilities",),
        ("equity",),
        "fois",
    ),
    # ── Ratios gabarits PCG / IFRS (Étape 85) ─────────────
    # 7e élément optionnel = dénominateur SOMME (achats PCG),
    # 8e = numérateur DIFFÉRENCE (liquidité réduite).
    # « gearing » quitte le levier : c'est la dette de
    # financement rapportée aux capitaux propres, pas le
    # total du passif.
    (
        ("gearing", "ratio d endettement financier",
         "endettement financier sur capitaux propres"),
        "Gearing (dettes de financement ÷ capitaux propres)",
        ("financing_debt", "noncurrent_financial_debt", "debt"),
        ("equity",),
        "fois",
    ),
    (
        ("autonomie financiere", "ratio d autonomie",
         "part des capitaux propres"),
        "Autonomie financière (capitaux propres ÷ total de "
        "l'actif)",
        ("equity",),
        ("total_assets", "total_liabilities"),
        "pct",
    ),
    (
        ("liquidite reduite", "quick ratio"),
        "Liquidité réduite ((actif circulant − stocks) ÷ "
        "passif circulant)",
        ("current_assets",),
        ("current_liabilities",),
        "fois",
        (),
        (),
        ("current_assets", "inventory"),
    ),
    (
        ("liquidite generale", "ratio de liquidite",
         "current ratio"),
        "Liquidité générale (actif circulant ÷ passif "
        "circulant)",
        ("current_assets",),
        ("current_liabilities",),
        "fois",
    ),
    (
        ("delai de rotation des stocks", "jours de stock",
         "duree de stockage", "delai stocks"),
        "Délai de rotation des stocks (stocks ÷ CA × 365)",
        ("inventory",),
        ("revenue",),
        "jours",
    ),
    (
        ("rotation des stocks", "stock turnover"),
        "Rotation des stocks (CA ÷ stocks)",
        ("revenue",),
        ("inventory",),
        "fois",
    ),
    (
        ("delai clients", "delai de paiement clients",
         "jours clients", "dso"),
        "Délai clients (créances clients ÷ CA × 365)",
        ("trade_receivables", "receivables"),
        ("revenue",),
        "jours",
    ),
    (
        ("rotation des creances", "rotation clients"),
        "Rotation des créances clients (CA ÷ créances "
        "clients)",
        ("revenue",),
        ("trade_receivables", "receivables"),
        "fois",
    ),
    (
        ("delai fournisseurs", "delai de paiement fournisseurs",
         "jours fournisseurs", "dpo"),
        "Délai fournisseurs (dettes fournisseurs ÷ achats "
        "× 365)",
        ("trade_payables",),
        ("cost_of_sales", "revenue"),
        "jours",
        (),
        ("merchandise_purchases_resold", "materials_consumed",
         "other_external_expenses"),
    ),
    (
        ("rotation des dettes fournisseurs",
         "rotation fournisseurs"),
        "Rotation des dettes fournisseurs (achats ÷ dettes "
        "fournisseurs)",
        ("cost_of_sales", "revenue"),
        ("trade_payables",),
        "fois",
        ("merchandise_purchases_resold", "materials_consumed",
         "other_external_expenses"),
    ),
)


def _entry_parts(entry):
    """(libellé, numérateurs, dénominateurs, format, somme
    numérateur, somme dénominateur, différence numérateur).
    Les trois derniers sont optionnels dans _RATIOS."""
    label, nums, dens, fmt = entry[1:5]
    num_sum = entry[5] if len(entry) > 5 else ()
    den_sum = entry[6] if len(entry) > 6 else ()
    num_diff = entry[7] if len(entry) > 7 else ()
    return label, nums, dens, fmt, num_sum, den_sum, num_diff


def _detect_ratio(question: str):
    """Le ratio demandé par la question, ou None. Les
    déclencheurs sigles (3 lettres ou moins : roe, roa, roi)
    ne comptent que comme MOT ENTIER — « roi » dans
    « croissance » n'est pas une demande de ROI (Étape 72)."""
    import re

    folded = da._fold(question)
    for entry in _RATIOS:
        triggers = entry[0]
        for t in triggers:
            if len(t) <= 3:
                if re.search(rf"(?:^| ){re.escape(t)}(?: |$)", folded):
                    return _entry_parts(entry)
            elif t in folded:
                return _entry_parts(entry)
    # Étape 80 : la faute de frappe sur le nom du ratio
    # (« marge nett cosumar 2024 », batterie du 16 décembre)
    # ne doit pas renvoyer la question au modèle. Même règle
    # que les indicateurs (Étape 71) : fenêtres de mots,
    # seuil 0,82, marge 0,05 sur le deuxième ratio — et
    # questions seulement, jamais les libellés extraits.
    import difflib

    words = re.findall(r"[a-z]+", folded)
    scored = []
    for entry in _RATIOS:
        triggers = entry[0]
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
            scored.append((best, _entry_parts(entry)))
    if not scored:
        return None
    scored.sort(key=lambda x: -x[0])
    if len(scored) > 1 and scored[0][0] - scored[1][0] < 0.05:
        return None
    return scored[0][1]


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
        v = da.row_mad(row)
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


def _sum_operand(db, company, metrics, year):
    """Somme de champs pour une année : (total MAD, première
    ligne, détail) ou None si le premier champ manque. Les
    suivants comptent 0 s'ils manquent — le détail le dit."""
    parts = []
    total = 0.0
    for i, metric in enumerate(metrics):
        row = da._best_rows(db, company, metric).get(year)
        mad = da.row_mad(row) if row is not None else None
        if mad is None:
            if i == 0:
                return None
            continue
        parts.append((row, mad))
        total += abs(mad)
    first = parts[0][0]
    detail = " + ".join(f"{da._fmt(row.value)}" for row, _m in parts)
    return total, first, detail


def _ratio_value(db, company, num_candidates, den_candidates, year,
                 fmt="pct", num_sum=(), den_sum=(), num_diff=()):
    """(valeur, ligne numérateur, ligne dénominateur) pour une
    année, ou None si un ingrédient manque ou si son échelle est
    inconnue (conversion impossible -> on s'abstient)."""
    # Dénominateur : somme de champs si elle existe (achats
    # PCG), sinon le premier candidat présent (coût des
    # ventes IFRS, à défaut CA — le libellé du ratio dit
    # « achats », le détail affiché montre le chiffre réel).
    den = None
    den_mad = None
    if den_sum:
        got = _sum_operand(db, company, den_sum, year)
        if got is not None:
            den_mad, den, den_detail = got
            den._sum_detail = den_detail
    if den is None:
        _dm, den_rows = _operand_rows(db, company, den_candidates)
        den = den_rows.get(year)
        if den is None:
            return None
        den_mad = da.row_mad(den)
    if num_diff:
        # Numérateur différence (liquidité réduite :
        # actif circulant − stocks) : les deux requis.
        rows = []
        mads = []
        for metric in num_diff:
            row = da._best_rows(db, company, metric).get(year)
            mad = da.row_mad(row) if row is not None else None
            if mad is None:
                return None
            rows.append(row)
            mads.append(mad)
        num = rows[0]
        num_mad = mads[0] - mads[1]
        num._sum_detail = (
            f"{da._fmt(rows[0].value)} − {da._fmt(rows[1].value)}")
        num._sum_unit = num.unit
    elif num_sum:
        # Numérateur somme (coefficient d'exploitation,
        # achats PCG) ; si le premier champ manque, repli sur
        # les candidats simples (coût des ventes IFRS).
        got = _sum_operand(db, company, num_sum, year)
        if got is not None:
            num_mad, num, detail = got
            num._sum_detail = detail
            num._sum_unit = num.unit
        else:
            _nm, num_rows = _operand_rows(
                db, company, num_candidates)
            num = num_rows.get(year)
            if num is None:
                return None
            num_mad = da.row_mad(num)
    else:
        _nm, num_rows = _operand_rows(db, company, num_candidates)
        num = num_rows.get(year)
        if num is None:
            return None
        num_mad = da.row_mad(num)
    # Étape 80 : un dénominateur négatif (CA, PNB, actif,
    # capitaux propres) est une ligne mal lue, pas une
    # performance — « marge nette cih 2024 » servait −12,1 %
    # sur un PNB à −746 650 KMAD. On s'abstient : l'absence
    # honnête répondra, ou l'arbitrage aura déjà écarté la
    # ligne négative au profit d'une sœur positive.
    if num_mad is None or den_mad is None or den_mad <= 0:
        return None
    # Étape 87 : liquidité — mêmes gardes que le BFR. Un
    # passif circulant supérieur au total du bilan, ou des
    # ingrédients consolidé+social mélangés, donnent un
    # ratio propre sur des masses fausses (« bfr iam 2022 »
    # servait −28 734 MMAD sur cette famille de lignes).
    num_name = getattr(num, "normalized_metric_name", None)
    den_name = getattr(den, "normalized_metric_name", None)
    if "current_assets" in (num_name, den_name) or \
            "current_liabilities" in (num_name, den_name):
        declared = {
            _scope_of(r) for r in (num, den)
            if _scope_of(r) != "inconnu"
        }
        if len(declared) > 1:
            return None
        ca = num_mad if num_name == "current_assets" else None
        cl = den_mad if den_name == "current_liabilities" else None
        if num_diff:
            # Liquidité réduite : le numérateur affiché est
            # CA − stocks ; la masse à contrôler est le CA.
            ca_row = da._best_rows(
                db, company, "current_assets").get(year)
            ca = da.row_mad(ca_row) if ca_row is not None else None
        if not _circulant_coherent(
                db, company, year, ca, cl,
                scope=_scope_of(den) if cl is not None
                else _scope_of(num)):
            return None
    value = num_mad / den_mad
    if fmt == "bp":
        value = value * 10_000  # points de base
    if fmt == "jours":
        value = value * 365  # délai en jours d'activité
    # Étape 85 : une rotation, un délai ou une liquidité
    # négatifs sont un ingrédient mal lu (stocks > actif
    # circulant, créances négatives…), pas une performance.
    if fmt in ("jours", "fois") and value < 0:
        return None
    # Étape 74 : un ratio en % au-delà de ±1 000 % est un
    # ingrédient empoisonné (nombre collé, unité fausse), pas
    # une performance — on s'abstient, l'absence honnête
    # répondra. Le levier (format « fois », ~×12 pour une
    # banque) n'est pas concerné.
    if fmt == "pct" and abs(value) > 10:
        return None
    return value, num, den


def _fmt_ratio(value: float, fmt: str) -> str:
    if fmt == "bp":
        return f"{da._fmt(round(value, 1))} pb"
    if fmt == "pct":
        return f"{da._fmt(round(value * 100, 2))} %"
    if fmt == "jours":
        return f"{da._fmt(round(value, 1))} jours"
    return f"{da._fmt(round(value, 2))}×"


def _detail(num, den) -> str:
    """La formule montrée : « 840,7 ÷ 9 112,5 millions de MAD »."""
    unit = da._UNIT_LABELS.get(num.unit, num.unit)
    num_detail = getattr(num, "_sum_detail", None) \
        or da._fmt(num.value)
    den_detail = getattr(den, "_sum_detail", None) \
        or da._fmt(den.value)
    if getattr(num, "_sum_detail", None) \
            or getattr(den, "_sum_detail", None):
        return f"({num_detail}) ÷ ({den_detail}) {unit}"
    return f"{num_detail} ÷ {den_detail} {unit}"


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


# ── BPA et payout (Étape 82, Phase 2) ─────────────────────────

def _detect_bpa_payout(question: str) -> str | None:
    import re

    folded = da._fold(question)
    if any(t in folded for t in (
            "taux de distribution", "payout",
            "part du benefice distribue")):
        return "payout"
    if (re.search(r"\bbpa\b", folded)
            or "benefice par action" in folded
            or "resultat par action" in folded
            or "earnings per share" in folded):
        return "bpa"
    return None


def _shares_for(db, company, year):
    from db.models import SharesOutstanding

    try:
        return (
            db.query(SharesOutstanding)
            .filter_by(company_id=company.id, year=year)
            .first()
        )
    except Exception:
        db.rollback()
        return None


def _bpa_value(db, company, year):
    """(BPA en MAD, détail, sources) ou None : RNPG ÷ actions
    (moyenne pondérée d'abord, sinon fin d'exercice moins
    autodétenues) ; à défaut, le BPA imprimé sous le CPC."""
    rnpg = da._best_rows(
        db, company, "net_income_group_share").get(year)
    if rnpg is None:
        rnpg = da._best_rows(db, company, "net_income").get(year)
    shares_row = _shares_for(db, company, year)
    if rnpg is not None and shares_row is not None:
        rnpg_mad = da.row_mad(rnpg)
        count = shares_row.shares_weighted_avg
        count_label = "actions (moyenne pondérée)"
        if not count and shares_row.shares_end:
            count = shares_row.shares_end - (
                shares_row.treasury_shares or 0)
            count_label = "actions en circulation"
        if rnpg_mad is not None and count:
            detail = (
                f"{da._fmt(rnpg.value)} "
                f"{da._UNIT_LABELS.get(rnpg.unit, rnpg.unit or '')} "
                f"÷ {da._fmt(count)} {count_label}"
            )
            return rnpg_mad / count, detail, [
                da._source_for(db, company, rnpg)]
    printed = da._best_rows(
        db, company, "earnings_per_share").get(year)
    if printed is not None:
        mad = da.row_mad(printed)
        if mad is not None:
            return mad, "BPA imprimé sous le compte de résultat", [
                da._source_for(db, company, printed)]
    return None


def _payout_value(db, company, year):
    """(payout, détail, sources) ou None : dividende total de
    l'exercice ÷ RNPG du même exercice (événement dividende
    d'abord, ligne de flux versée en N+1 en secours), sinon
    DPS ÷ BPA."""
    from db.models import DividendEvent

    rnpg = da._best_rows(
        db, company, "net_income_group_share").get(year)
    if rnpg is None:
        rnpg = da._best_rows(db, company, "net_income").get(year)
    rnpg_mad = da.row_mad(rnpg) if rnpg is not None else None
    total = None
    detail = None
    sources = []
    try:
        events = (
            db.query(DividendEvent)
            .filter_by(company_id=company.id, fiscal_year=year)
            .all()
        )
    except Exception:
        db.rollback()
        events = []
    for event in sorted(events, key=lambda e: -(e.confidence or 0)):
        if event.total_mad:
            total = float(event.total_mad)
            detail = (
                f"dividende total de l'exercice {year} ÷ "
                f"résultat net part du groupe {year}")
            break
    if total is None:
        # Ligne de flux : versé en N+1 = exercice N.
        row = da._best_rows(db, company, "dividends").get(year + 1)
        if row is not None:
            mad = da.row_mad(row)
            if mad is not None:
                total = abs(mad)
                detail = (
                    f"dividendes versés en {year + 1} (exercice "
                    f"{year}) ÷ résultat net part du groupe {year}")
                sources = [da._source_for(db, company, row)]
    if total is not None and rnpg_mad:
        if rnpg is not None:
            src = da._source_for(db, company, rnpg)
            if src not in sources:
                sources.append(src)
        return total / rnpg_mad, detail, sources
    # Secours : DPS ÷ BPA.
    dps = None
    for event in events:
        if event.dps_mad:
            dps = float(event.dps_mad)
            break
    if dps is None:
        row = da._best_rows(
            db, company, "dividend_per_share").get(year)
        if row is not None:
            dps = da.row_mad(row)
    bpa = _bpa_value(db, company, year)
    if dps and bpa and bpa[0]:
        return dps / bpa[0], (
            f"dividende par action {year} ÷ BPA {year}"), bpa[2]
    return None


def _bpa_payout_answer(question, company_normalized, year=None):
    kind = _detect_bpa_payout(question)
    if kind is None:
        return None
    if len(da._companies_in_question(question)) >= 2:
        return None
    label = ("BPA (bénéfice par action)" if kind == "bpa"
             else "Taux de distribution (payout)")
    wanted = da._wanted_year(year)
    try:
        db = da.SessionLocal()
        try:
            company = (
                db.query(da.Company)
                .filter(da.Company.normalized_name
                        == company_normalized)
                .first()
            )
            if company is None:
                return None
            fn = _bpa_value if kind == "bpa" else _payout_value
            if wanted is not None:
                got = fn(db, company, wanted)
                if got is None:
                    computable = [
                        y for y in range(2015, 2031)
                        if fn(db, company, y)
                    ]
                    return _ratio_absent(
                        label, company, wanted, computable)
                value, detail, sources = got
                shown = (
                    f"{value:,.2f} MAD par action"
                    .replace(",", " ").replace(".", ",")
                    if kind == "bpa" else _fmt_ratio(value, "pct"))
                text = (
                    f"**{label} — {company.name} ({wanted}) : "
                    f"{shown}**\n\n"
                    f"Calcul du programme : {detail}. Chiffres "
                    f"extraits des rapports annuels — base "
                    f"structurée, le modèle n'a rien calculé."
                )
                return text, sources
            lines = [
                f"### {label} — {company.name} (toutes les années)",
                "", "| Année | Valeur | Calcul |",
                "| --- | --- | --- |",
            ]
            sources = []
            used = 0
            for y in range(2015, 2031):
                got = fn(db, company, y)
                if got is None:
                    continue
                value, detail, srcs = got
                shown = (
                    f"{value:,.2f} MAD"
                    .replace(",", " ").replace(".", ",")
                    if kind == "bpa" else _fmt_ratio(value, "pct"))
                lines.append(f"| {y} | {shown} | {detail} |")
                for src in srcs:
                    if src not in sources:
                        sources.append(src)
                used += 1
            if not used:
                return _ratio_absent(label, company, None, [])
            lines += [
                "",
                "Calculé par le programme à partir des chiffres "
                "extraits des rapports annuels.",
            ]
            return "\n".join(lines), sources
        finally:
            db.close()
    except Exception as exc:
        print(f"[bpa/payout] indisponible "
              f"({type(exc).__name__}: {exc})")
        return None


class _AbsentCompany:
    """Nom affichable quand la base casse avant la lecture
    de la société (absence honnête Étape 86)."""

    def __init__(self, normalized):
        self.name = (normalized or "").replace("_", " ").upper()


def ratio_answer(question, company_normalized, year=None):
    """Le point d'entrée, appelé par api/chat.py après le mode
    tableau et avant les réponses directes simples. Rend
    (texte, sources) ou None (le chat continue)."""
    if not company_normalized:
        return None
    # Étape 82 (Phase 2) : BPA et payout — dénominateurs hors
    # financial_metrics (nombre d'actions, événements
    # dividende), calculés par le programme comme les autres.
    special = _bpa_payout_answer(question, company_normalized, year)
    if special is not None:
        return special
    detected = _detect_ratio(question)
    if detected is None:
        return None
    (label, num_candidates, den_candidates, fmt,
     num_sum, den_sum, num_diff) = detected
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
                        db, company, num_candidates, den_candidates,
                        wanted, fmt, num_sum, den_sum, num_diff
                    )
                if got is None:
                    computable = [
                        y for y in common
                        if y not in suspects
                        and _ratio_value(
                            db, company, num_candidates,
                            den_candidates, y, fmt, num_sum,
                            den_sum, num_diff,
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
                    db, company, num_candidates, den_candidates, y,
                    fmt, num_sum, den_sum, num_diff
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
    except Exception as exc:
        # Étape 86 : ratio reconnu + société nommée = absence
        # honnête déterministe, jamais le LLM (même règle que
        # tableau/indicateur ; cas « délai clients » Étape 85).
        print(f"[ratio] indisponible ({type(exc).__name__}: {exc})")
        return _ratio_absent(label, _AbsentCompany(company_normalized),
                             wanted, [])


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
    (label, num_candidates, den_candidates, fmt,
     num_sum, den_sum, num_diff) = detected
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
                                   den_candidates, y, fmt, num_sum,
                                   den_sum, num_diff)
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
                if fmt == "bp":
                    gap_txt = f"{da._fmt(round(abs(gap), 1))} pb"
                elif fmt == "pct":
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


def _scope_of(row) -> str:
    return getattr(row, "scope", None) or "inconnu"


def _pick_same_scope(db, company, metrics, year):
    """{métrique: (ligne, MAD)} : toutes les composantes du
    MÊME scope (consolidé d'abord, puis inconnu, puis
    social), ou à défaut un mélange où seul « inconnu »
    (hérité) côtoie un scope déclaré. Un mélange
    consolidé+social dans une formule est refusé (Étape 87 :
    « bfr iam 2022 » servait −28 734 MMAD sur un passif
    circulant de 42 535 incompatible avec l'actif circulant
    consolidé — ligne d'un autre périmètre)."""
    candidates = {}
    for metric in metrics:
        rows = [
            r for r in da._sane_rows(
                da._metric_rows(db, company, metric), metric)
            if r.year == year and da.row_mad(r) is not None
        ]
        if not rows:
            return None
        candidates[metric] = rows
    for scope in ("consolide", "inconnu", "social"):
        picked = {}
        for metric, rows in candidates.items():
            same = [r for r in rows if _scope_of(r) == scope]
            if not same:
                break
            row = max(same, key=lambda r: da._row_rank(db, r))
            picked[metric] = (row, da.row_mad(row))
        if len(picked) == len(metrics):
            return picked
    picked = {}
    declared = set()
    for metric, rows in candidates.items():
        row = max(rows, key=lambda r: da._row_rank(db, r))
        picked[metric] = (row, da.row_mad(row))
        if _scope_of(row) != "inconnu":
            declared.add(_scope_of(row))
    if len(declared) <= 1:
        return picked
    return None


def _total_mad(db, company, metric, year, scope=None):
    """Montant MAD de la meilleure ligne d'un indicateur.
    Étape 89 : quand le scope de la masse contrôlée est
    déclaré, l'ancre/détail doit venir du même périmètre
    (ou « inconnu » hérité) — une ligne sociale ne
    corrobore pas une masse consolidée, et un chiffre
    d'affaires social ne juge pas un passif consolidé."""
    if scope and scope != "inconnu":
        rows = [
            r for r in da._metric_rows(db, company, metric)
            if _scope_of(r) in (scope, "inconnu")
        ]
        row = da._best_from_rows(db, company, metric,
                                 rows).get(year)
    else:
        row = da._best_rows(db, company, metric).get(year)
    return da.row_mad(row) if row is not None else None


def _detail_sum(db, company, year, names, scope=None):
    """(somme MAD, {nom: MAD}) des lignes de détail du
    gabarit présentes et positives pour l'année, dans le
    périmètre de la masse quand il est déclaré (Étape 89)."""
    found = {}
    for name in names:
        mad = _total_mad(db, company, name, year, scope)
        if mad is not None and mad > 0:
            found[name] = mad
    return sum(found.values()), found


# Lignes de détail (gabarits PCG/IFRS, Étape 85) qui
# composent les masses circulantes. « receivables » n'est
# compté que si « trade_receivables » est absent (sinon
# double compte clients).
_CL_DETAIL = ("trade_payables", "customer_advances",
              "other_current_liabilities", "provisions_current",
              "current_financial_debt", "lease_liabilities_current",
              "cash_overdrafts")
_CA_DETAIL = ("inventory", "trade_receivables",
              "other_current_assets", "marketable_securities",
              "cash")


def _circulant_coherent(db, company, year, ca=None, cl=None,
                        cash=None, scope=None) -> bool:
    """Étape 87 : les masses circulantes doivent tenir dans
    le bilan. Passif circulant > total passif ou > total
    actif, actif circulant > total actif, trésorerie >
    actif circulant, identité capitaux propres + passif
    non courant + passif circulant ≠ total actif : un
    ingrédient est mal lu (total pris pour la masse,
    scope mélangé) — on refuse le calcul, absence honnête.
    Tolérance 2 % (arrondis d'impression), identité 10 %.

    Étape 88 : « bfr iam 2022 » servait encore −28 734
    MMAD — passif circulant 42 535, même scope que
    l'actif circulant, sous le total actif (~70k) et sous
    le passif hors capitaux propres, identité non
    vérifiable (passif non courant absent/mal lu) : toutes
    les gardes Étape 87 passaient. Deux contrôles ajoutés :
    (1) la masse imprimée contre la somme de ses lignes
    de détail du gabarit (fournisseurs + avances + autres
    dettes courantes + dettes financières courantes…) —
    masse ≫ détail ou détail > masse = ligne mal lue ;
    (2) signaux d'échelle du passif circulant (supérieur
    au chiffre d'affaires, > 55 % du total bilan,
    > 2,5× l'actif circulant) : deux signaux sans
    corroboration par le détail = refus. Un seul signal
    ne refuse jamais (avances clients du BTP, négoce).

    Étape 89 : « bfr iam 2022 » servait TOUJOURS −28 734
    (et liquidité 0,4×) après l'Étape 88. Lignes réelles
    consolidées 2022 : CA 35 731, total actif 65 530,
    capitaux propres 13 895, actif circulant 15 673,
    passif circulant 42 535, fournisseurs 14 660 MMAD —
    les trois signaux sonnent, mais le détail présent en
    base dépassait 50 % de la masse (fournisseurs seuls
    34 %, + autres lignes de détail) et la corroboration
    faible annulait le refus ; les lignes de détail
    étaient en outre cherchées sans filtre de scope, un
    détail social pouvait corroborer une masse consolidée.
    Correctifs : corroboration par paliers (≥ 3 signaux :
    il faut un détail ≥ 80 % de la masse, ≥ 2 lignes dont
    les fournisseurs ; 2 signaux : ≥ 50 % comme avant),
    quatrième signal (passif circulant > 75 % du passif
    hors capitaux propres — IAM : 82 %, alors que les
    fournisseurs n'en font que 34 %), ancres et détail
    cherchés dans le périmètre de la masse."""
    ta = _total_mad(db, company, "total_assets", year, scope)
    tl = _total_mad(db, company, "total_liabilities", year,
                    scope)
    equity = _total_mad(db, company, "equity", year, scope)
    nca = _total_mad(db, company, "non_current_assets", year,
                     scope)
    ncl = _total_mad(db, company, "non_current_liabilities",
                     year, scope)
    if ca is not None and cash is not None and cash > ca * 1.02:
        return False
    if ta:
        if ca is not None and ca > ta * 1.02:
            return False
        if cl is not None and cl > ta * 1.02:
            return False
        if ca is not None and nca:
            if abs(ca + nca - ta) > 0.10 * abs(ta):
                return False
        if cl is not None and equity and ncl:
            if abs(equity + ncl + cl - ta) > 0.10 * abs(ta):
                return False
        if cl is not None and equity and ta > equity:
            # Le passif circulant tient dans le passif hors
            # capitaux propres.
            if cl > (ta - equity) * 1.02:
                return False
    if cl is not None and tl and cl > tl * 1.02:
        return False
    # Étape 88 (1) : masse contre somme de ses détails.
    cl_detail = 0.0
    cl_found = {}
    if cl is not None and cl > 0:
        cl_detail, cl_found = _detail_sum(db, company, year,
                                          _CL_DETAIL, scope)
        if len(cl_found) >= 2 and "trade_payables" in cl_found:
            if cl > 2.2 * cl_detail or cl_detail > cl * 1.02:
                return False
    if ca is not None and ca > 0:
        ca_detail, found = _detail_sum(db, company, year,
                                       _CA_DETAIL, scope)
        if "trade_receivables" not in found:
            extra = _total_mad(db, company, "receivables",
                               year, scope)
            if extra is not None and extra > 0:
                found["receivables"] = extra
                ca_detail += extra
        if len(found) >= 2 and ("inventory" in found or
                                "trade_receivables" in found or
                                "receivables" in found):
            if ca > 2.2 * ca_detail or ca_detail > ca * 1.02:
                return False
    # Étape 88 (2) + 89 : signaux d'échelle du passif
    # circulant, corroboration par paliers.
    if cl is not None and cl > 0:
        revenue = _total_mad(db, company, "revenue", year,
                             scope)
        signals = 0
        if revenue and cl > revenue:
            signals += 1
        if ta and cl > 0.55 * ta:
            signals += 1
        if ca and cl > 2.5 * ca:
            signals += 1
        if ta and equity and ta > equity and \
                cl > 0.75 * (ta - equity):
            # Le circulant écrase tout le passif hors
            # capitaux propres : soit la société n'a quasi
            # aucune dette longue (négoce — ses fournisseurs
            # dominent alors le détail), soit la masse est
            # un total mal étiqueté (IAM 2022 : 82 %).
            signals += 1
        weak = cl_detail >= 0.5 * cl
        strong = (cl_detail >= 0.8 * cl
                  and len(cl_found) >= 2
                  and "trade_payables" in cl_found)
        if signals >= 3 and not strong:
            return False
        if signals == 2 and not weak:
            return False
    return True


def _fmt_row(row) -> str:
    unit = da._UNIT_LABELS.get(row.unit, row.unit or "")
    return f"{da._fmt(row.value)} {unit}".strip()


def _bfr_value(db, company, year):
    """(valeur MAD, détail, formule, lignes sources) ou None.

    Trois voies, dans l'ordre, toutes soumises à la
    cohérence d'échelle/scope (Étape 87) :
    1. masses imprimées (actif circulant − trésorerie)
       − passif circulant, même scope ;
    2. masses dérivées du bilan (actif circulant = total
       actif − actif non courant ; passif circulant =
       total passif − financement permanent, ou − capitaux
       propres − passif non courant) ;
    3. BFR d'exploitation (stocks + créances clients
       − dettes fournisseurs) — la voie qui récupère
       « bfr cosumar 2024 », perdu à la ré-extraction
       Étape 85 alors que les postes clients/fournisseurs
       du gabarit sont en base. La formule servie est
       toujours celle réellement calculée."""
    picked = _pick_same_scope(db, company, _BFR_PARTS, year)
    if picked is not None:
        ca = picked["current_assets"][1]
        cash = picked["cash"][1]
        cl = picked["current_liabilities"][1]
        if _circulant_coherent(
                db, company, year, ca, cl, cash,
                scope=_scope_of(
                    picked["current_liabilities"][0])):
            detail = (
                f"({_fmt_row(picked['current_assets'][0])} − "
                f"{_fmt_row(picked['cash'][0])}) − "
                f"{_fmt_row(picked['current_liabilities'][0])}")
            return ((ca - cash) - cl, detail,
                    "(actif circulant − trésorerie) "
                    "− passif circulant",
                    [picked[m][0] for m in _BFR_PARTS])
    # Voie 2 : masses dérivées.
    ta = _pick_same_scope(
        db, company, ("total_assets", "non_current_assets",
                      "cash"), year)
    if ta is not None:
        ca = ta["total_assets"][1] - ta["non_current_assets"][1]
        cash = ta["cash"][1]
        cl = None
        cl_detail = None
        cl_rows = []
        for metrics, label in (
                (("total_liabilities", "permanent_financing"),
                 "total passif − financement permanent"),
                (("total_liabilities", "equity",
                  "non_current_liabilities"),
                 "total passif − capitaux propres "
                 "− passif non courant")):
            got = _pick_same_scope(db, company, metrics, year)
            if got is None:
                continue
            cl = got["total_liabilities"][1] - sum(
                got[m][1] for m in metrics[1:])
            cl_detail = label
            cl_rows = [got[m][0] for m in metrics]
            break
        if cl is not None and ca > 0 and cl > 0 and \
                _circulant_coherent(
                    db, company, year, ca, cl, cash,
                    scope=_scope_of(cl_rows[0])
                    if cl_rows else None):
            detail = (
                f"actif circulant dérivé (total actif − actif "
                f"non courant), passif circulant dérivé "
                f"({cl_detail}), trésorerie "
                f"{_fmt_row(ta['cash'][0])}")
            return ((ca - cash) - cl, detail,
                    "(actif circulant − trésorerie) "
                    "− passif circulant (masses dérivées du "
                    "bilan)",
                    [ta[m][0] for m in ta] + cl_rows)
    # Voie 3 : BFR d'exploitation.
    for receivables in ("trade_receivables", "receivables"):
        parts = ("inventory", receivables, "trade_payables")
        picked = _pick_same_scope(db, company, parts, year)
        if picked is None:
            continue
        ta_mad = _total_mad(db, company, "total_assets", year)
        if ta_mad and any(
                abs(picked[m][1]) > ta_mad * 1.02 for m in parts):
            continue
        value = (picked["inventory"][1]
                 + picked[receivables][1]
                 - picked["trade_payables"][1])
        detail = (
            f"{_fmt_row(picked['inventory'][0])} + "
            f"{_fmt_row(picked[receivables][0])} − "
            f"{_fmt_row(picked['trade_payables'][0])}")
        return (value, detail,
                "stocks + créances clients − dettes "
                "fournisseurs (BFR d'exploitation)",
                [picked[m][0] for m in parts])
    return None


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
            # Années candidates : toute année portant au moins
            # une composante d'une des trois voies de calcul.
            candidate_metrics = _BFR_PARTS + (
                "total_assets", "inventory", "trade_payables")
            common = sorted({
                y for m in candidate_metrics
                for y in da._best_rows(db, company, m)
            })

            if wanted is not None:
                got = _bfr_value(db, company, wanted)
                if got is None:
                    computable = [
                        y for y in common if _bfr_value(db, company, y)
                    ]
                    return _bfr_absent(company, wanted, computable)
                value, detail, formula, rows = got
                unit_label, divisor = da._display_unit([value])
                sources = []
                for row in rows:
                    s = da._source_for(db, company, row)
                    if s not in sources:
                        sources.append(s)
                text = (
                    f"**BFR (besoin en fonds de roulement) — "
                    f"{company.name} ({wanted}) : "
                    f"{da._fmt(value / divisor)} {unit_label}**\n\n"
                    f"Calcul du programme : {detail}. "
                    f"Formule : {formula}. Chiffres extraits des "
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
                value, detail, _formula, rows = got
                unit_label, divisor = da._display_unit([value])
                lines.append(
                    f"| {y} | {da._fmt(value / divisor)} {unit_label} "
                    f"| {detail} |"
                )
                for row in rows:
                    s = da._source_for(db, company, row)
                    if s not in sources:
                        sources.append(s)
                used += 1
            if not used:
                return _bfr_absent(company, None, [])
            lines += [
                "",
                "BFR calculé par le programme à partir des "
                "chiffres extraits des rapports annuels "
                "(formule de chaque année dans le détail).",
            ]
            return "\n".join(lines), sources
        finally:
            db.close()
    except Exception as exc:
        # Étape 87 : BFR reconnu + société nommée = absence
        # honnête, jamais le LLM (avant : None silencieux).
        print(f"[bfr] indisponible ({type(exc).__name__}: {exc})")
        return _bfr_absent(
            _AbsentCompany(company_normalized), wanted, [])
