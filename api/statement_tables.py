"""Le mode tableau du chat — les états financiers servis depuis
PostgreSQL, sans passer par le modèle de langage.

POURQUOI CE FICHIER EXISTE
--------------------------
Quand un utilisateur demande « donne-moi le tableau de flux de
trésorerie de COSUMAR en 2021 », le chemin normal du chat échoue :
le modèle ne reçoit que 4 extraits de texte, coupés à 1 500
caractères, où le tableau est APLATI (les colonnes disparaissent,
les chiffres se suivent sans alignement). Lui demander de recracher
le tableau entier, c'est lui demander de deviner quel chiffre va
dans quelle colonne — il préfère ne rien répondre, et l'utilisateur
voit « Le modèle n'a pas pu générer de réponse ».

Pourtant, le tableau existe déjà, propre et aligné : l'extraction
financière (étape 5) a rangé les états de synthèse dans PostgreSQL
— bilan, compte de produits et charges, flux de trésorerie — une
ligne par poste, avec l'unité et la page source.

LA RÈGLE DU MODE TABLEAU
------------------------
La question doit remplir TROIS conditions, sinon ce fichier ne
rend rien (None) et le chat suit son chemin normal :
1. un INTENTION de tableau : le mot « tableau », ou un verbe de
   demande (« donne », « montre », « affiche »…) ;
2. un ÉTAT nommé : flux de trésorerie, bilan, ou compte de
   produits et charges (CPC) ;
3. une SOCIÉTÉ identifiée (le chat la devine depuis la question).
L'année vient de la question ; sans année, on prend l'année la
plus récente qui a un état en base. Si une année EST demandée,
on ne sert QUE cette année-là — jamais une autre en silence.
Et un état de moins de 3 lignes remplies n'est pas servi : c'est
un reste d'extraction partielle, pas un tableau.

Les chiffres sont recopiés tels quels depuis la base — le modèle
ne les touche pas, ne les recalcule pas. Chaque état garde son
unité d'origine (MAD, milliers de MAD = KMAD, millions = MMAD).

Si la base est éteinte ou l'état absent, on rend None en silence :
le chat ne doit jamais mourir à cause de ce détour.
"""
from __future__ import annotations

import re
import unicodedata

from db.models import BalanceSheet, CashFlow, Company, FinancialMetric, IncomeStatement, Report
from db.session import SessionLocal

# En dessous de 3 lignes remplies, l'« état » en base est un reste
# d'extraction partielle — on ne le sert pas comme un tableau.
_MIN_ROWS = 3

# Les mots qui signalent « je veux LE tableau », pas juste un chiffre.
_REQUEST_MARKERS = (
    "tableau", "donne", "donner", "montre", "montrer", "affiche",
    "afficher", "presente", "presenter", "etats de synthese",
    "etat de synthese",
    # Étape 80 : les verbes de demande en anglais — « Show me
    # the balance sheet of IAM in 2024 » fabriquait un tableau
    # du modèle (batterie du 16 décembre).
    "show", "give", "display", "present",
)

# Les trois états, dans l'ordre où on les cherche dans la question.
# Pour chacun : les mots qui le désignent, le titre affiché, la
# relation SQLAlchemy sur le rapport, et les lignes à afficher
# (attribut en base -> libellé français), dans l'ordre du document.
_STATEMENTS = (
    {
        "kind": "flux",
        "keywords": ("flux de tresorerie", "tableau de flux", "cash flow",
                     "cashflow", "flux de liquidites",
                     "statement of cash flows"),
        "title": "Tableau de flux de trésorerie",
        "relation": "cash_flow",
        "fields": (
            ("operating_cash_flow", "Flux de trésorerie liés à l'exploitation"),
            ("investing_cash_flow", "Flux de trésorerie liés à l'investissement"),
            ("financing_cash_flow", "Flux de trésorerie liés au financement"),
            ("capex", "Dépenses d'investissement (CAPEX)"),
            ("free_cash_flow", "Flux de trésorerie disponible"),
            ("net_change_in_cash", "Variation de la trésorerie"),
        ),
    },
    {
        "kind": "cpc",
        "keywords": ("produits et charges", "compte de resultat",
                     "compte de produits", "income statement",
                     "profit and loss", "statement of income"),
        "title": "Compte de produits et charges",
        "relation": "income_statement",
        "fields": (
            ("revenue", "Chiffre d'affaires"),
            ("net_banking_income", "Produit net bancaire"),
            ("cost_of_revenue", "Coût des ventes"),
            ("gross_profit", "Marge brute"),
            ("operating_income", "Résultat d'exploitation"),
            ("ebitda", "EBITDA"),
            ("finance_result", "Résultat financier"),
            ("profit_before_tax", "Résultat avant impôts"),
            ("income_tax", "Impôt sur les sociétés"),
            ("net_income", "Résultat net"),
            ("net_income_group_share", "Résultat net — part du groupe"),
            ("minority_interests", "Intérêts minoritaires"),
        ),
    },
    {
        "kind": "bilan",
        "keywords": ("bilan", "balance sheet"),
        "title": "Bilan",
        "relation": "balance_sheet",
        "fields": (
            ("total_assets", "Total de l'actif"),
            ("non_current_assets", "Actif non courant"),
            ("current_assets", "Actif courant"),
            ("inventory", "Stocks"),
            ("receivables", "Créances"),
            ("cash", "Trésorerie et équivalents de trésorerie"),
            ("equity", "Capitaux propres"),
            ("minority_interests_bs", "Intérêts minoritaires"),
            ("non_current_liabilities", "Passif non courant"),
            ("current_liabilities", "Passif courant"),
            ("debt", "Dette financière"),
            ("total_liabilities", "Total du passif"),
        ),
    },
)

_UNIT_LABELS = {"MAD": "MAD", "KMAD": "milliers de MAD", "MMAD": "millions de MAD"}


def _fold(text: str) -> str:
    """Minuscules sans accents : « trésorerie » devient « tresorerie »,
    pour comparer la question aux mots-clés sans faute d'accent."""
    return unicodedata.normalize("NFD", text).encode("ascii", "ignore").decode().lower()


def detect_statement_kind(question: str) -> dict | None:
    """La question demande-t-elle un état complet ? Rend la fiche de
    l'état (voir _STATEMENTS), ou None si ce n'est pas une demande
    de tableau. Exemple : « Donne-moi le tableau de flux de
    trésorerie de COSUMAR en 2021 » -> la fiche « flux »."""
    folded = _fold(question)
    # Étape 71 : la forme télégraphique « bilan iam 2025 »
    # (indicateur + société + année, règle d'Omar) EST la
    # demande — pas besoin d'un marqueur (« donne », « tableau »…).
    # Avant, elle tombait dans la recherche et le modèle
    # fabriquait un tableau (vu en direct : un « bilan » en
    # millions d'euros pour Maroc Telecom). Une question
    # LONGUE qui mentionne un état en passant garde, elle,
    # l'exigence du marqueur.
    tokens = folded.split()
    terse = len(tokens) <= 3 or (
        len(tokens) <= 6
        and any(re.fullmatch(r"(?:19|20)\d{2}", t) for t in tokens)
    )
    if not terse and not any(marker in folded for marker in _REQUEST_MARKERS):
        return None
    for spec in _STATEMENTS:
        if any(kw in folded for kw in spec["keywords"]):
            return spec
    if re.search(r"\bcpc\b", folded):
        return _STATEMENTS[1]
    # Étape 71 : « flux iam 2025 » — le mot seul, en forme
    # télégraphique, désigne le tableau de flux.
    if terse and re.search(r"\bflux\b", folded):
        return _STATEMENTS[0]
    # Étape 80 : la faute de frappe sur le nom de l'état
    # (« bilam cosumar 2024 ») — même tolérance que les
    # indicateurs (Étape 71), dans la même porte (forme
    # télégraphique ou marqueur de demande, déjà vérifiée
    # ci-dessus) pour ne pas voler les questions ordinaires.
    import difflib

    words = re.findall(r"[a-z]+", folded)
    scored = []
    for spec in _STATEMENTS:
        best = 0.0
        for kw in spec["keywords"]:
            if len(kw) < 5:
                continue
            n = kw.count(" ") + 1
            for i in range(len(words) - n + 1):
                window = " ".join(words[i:i + n])
                # Mot-clé court (« bilan », 5 lettres) : une
                # lettre de travers vaut déjà 0,80 — même
                # première lettre exigée pour ne pas voler un
                # mot ordinaire.
                if len(kw) <= 6 and window[:1] != kw[:1]:
                    continue
                ratio = difflib.SequenceMatcher(None, kw, window).ratio()
                if ratio > best:
                    best = ratio
        if best >= 0.80:
            scored.append((best, spec))
    if not scored:
        return None
    scored.sort(key=lambda x: -x[0])
    if len(scored) > 1 and scored[0][0] - scored[1][0] < 0.05:
        return None
    return scored[0][1]


def _fmt(value) -> str:
    """Un nombre à la française : 12155.3 -> « 12 155,3 »,
    764.0 -> « 764 », -580.7 -> « -580,7 »."""
    v = float(value)
    sign = "-" if v < 0 else ""
    v = abs(v)
    whole = int(v)
    cents = round((v - whole) * 100)
    if cents == 100:
        whole += 1
        cents = 0
    grouped = f"{whole:,}".replace(",", " ")
    if cents == 0:
        return f"{sign}{grouped}"
    return f"{sign}{grouped},{cents:02d}".rstrip("0")


def _wanted_year(year) -> int | None:
    """L'année demandée, qu'elle arrive en texte (« 2021 »), en
    liste ([« 2021 »]) ou déjà en nombre. None si pas d'année."""
    if year is None:
        return None
    if isinstance(year, (list, tuple)):
        year = year[0] if year else None
        if year is None:
            return None
    try:
        return int(str(year))
    except (TypeError, ValueError):
        return None


def _find_company(db, normalized: str) -> Company | None:
    """Retrouve la société en base depuis son nom normalisé du chat
    (« cosumar »). Si l'égalité exacte échoue, on compare en
    ignorant underscores et espaces (« attijariwafa_bank » contre
    « attijariwafabank ») — les deux mondes n'écrivent pas toujours
    le nom de la même façon."""
    company = (
        db.query(Company)
        .filter(Company.normalized_name == normalized)
        .first()
    )
    if company is not None:
        return company
    target = normalized.replace("_", "").replace(" ", "")
    for candidate in db.query(Company).all():
        if candidate.normalized_name.replace("_", "").replace(" ", "") == target:
            return candidate
    return None


def statement_answer(question: str, company_normalized: str | None,
                     year=None) -> tuple[str, list[dict]] | None:
    """Le point d'entrée, appelé par api/chat.py AVANT la recherche
    texte. Rend (texte markdown du tableau, sources) si la question
    est une demande de tableau ET que l'état existe en base ;
    None dans tous les autres cas (le chat continue normalement)."""
    spec = detect_statement_kind(question)
    if spec is None or not company_normalized:
        return None
    try:
        return _build_answer(spec, company_normalized, _wanted_year(year))
    except Exception as exc:
        # Étape 86 : état reconnu + société nommée = jamais
        # de chute dans le LLM (cas réel batterie Étape 85 :
        # LookupError enum « template », bilan/CPC servis en
        # refus du modèle). Absence honnête déterministe.
        print(f"[mode tableau] indisponible ({type(exc).__name__}: {exc})")
        wanted = _wanted_year(year)
        when = f" ({wanted})" if wanted else ""
        return (
            f"**{spec['title']}{when} : non disponible dans la "
            f"base structurée pour le moment.**\n\n"
            f"L'état n'a pas pu être lu en base structurée. "
            f"Réessayez dans un instant, ou demandez un "
            f"indicateur précis de cette société.",
            [],
        )


# ── Rendu gabarit (Étape 82 banque, Étape 85 PCG/IFRS) ───────
# Quand les champs d'un gabarit existent pour l'année, le
# bilan/CPC se rend dans l'ordre d'impression du gabarit,
# depuis financial_metrics (une seule vérité), lignes
# manquantes simplement absentes, quarantaine exclue par le
# picker. Le gabarit retenu est celui qui a le plus de
# champs spécifiques remplis (≥ 4). Sinon, le rendu
# historique (tables larges) reste le repli.

_TEMPLATE_SECTIONS = {
    "bilan": ("bilan_actif", "bilan_passif"),
    "cpc": ("cpc_bancaire", "cpc_pcg", "cpc_ifrs"),
}
_TEMPLATE_COMMON = {
    "bilan": ("total_assets", "non_current_assets",
              "current_assets", "inventory", "receivables",
              "cash", "equity", "share_capital",
              "minority_interests", "non_current_liabilities",
              "current_liabilities", "debt", "net_income",
              "total_liabilities"),
    "cpc": ("revenue", "net_banking_income", "gross_profit",
            "operating_income", "ebitda", "finance_result",
            "profit_before_tax", "income_tax", "net_income",
            "net_income_group_share", "minority_interests"),
}
_TEMPLATE_FRAMEWORK = {
    "banque_ifrs": "ifrs_banque",
    "pcg": "pcg",
    "ifrs_industriel": "ifrs_industriel",
}
_TEMPLATE_LABEL = {
    "banque_ifrs": "gabarit banque",
    "pcg": "gabarit PCG",
    "ifrs_industriel": "gabarit IFRS industriel",
}


def _coherent_bilan_rows(rows):
    """Étape 87 : lignes de bilan incohérentes entre elles
    supprimées plutôt que servies (batterie Étape 86 :
    IAM 2024 financement permanent 16 743 < capitaux
    propres 18 702, dettes de financement = 1,
    trésorerie-passif 12 156 ; COSUMAR total passif
    6 703,6 face à un total actif de 12 589,2). Règles
    générales, tolérance 2 % :
    - total passif ≠ total actif : la ligne total passif
      (souvent les dettes seules, autre sémantique) est
      retirée — jamais deux totaux contradictoires ;
    - détail > total actif, ou dérisoire (< 0,01 % du
      total, ligne mal lue) : retiré ;
    - enfant > parent imprimé (dettes fournisseurs >
      passif circulant…) : l'enfant est retiré ;
    - financement permanent < capitaux propres : retiré
      (le permanent contient les capitaux propres)."""
    from extraction.registry import FIELDS

    by_name = {name: mad for name, _r, mad in rows}
    ta = by_name.get("total_assets")
    drop = set()
    if ta:
        tl = by_name.get("total_liabilities")
        if tl and abs(tl - ta) > 0.02 * abs(ta):
            drop.add("total_liabilities")
        for name, _r, mad in rows:
            if name in ("total_assets", "total_liabilities"):
                continue
            if abs(mad) > abs(ta) * 1.02:
                drop.add(name)
            elif abs(mad) < abs(ta) * 1e-4:
                drop.add(name)
    parents = {
        "current_assets", "current_liabilities",
        "non_current_assets", "non_current_liabilities",
        "permanent_financing", "receivables",
    }
    for name, _r, mad in rows:
        parent = FIELDS[name].parent_field
        if parent in parents and parent in by_name:
            if abs(mad) > abs(by_name[parent]) * 1.02:
                drop.add(name)
    pf = by_name.get("permanent_financing")
    equity = by_name.get("equity")
    if pf and equity and pf < equity * 0.98:
        drop.add("permanent_financing")
    # Étape 94 : capitaux propres négatifs dérisoires
    # devant le total de l'actif (< 2 %) = ligne de
    # variation prise pour le stock (ATW −317 840 KMAD) —
    # retirés du bilan affiché. Négatifs cohérents en
    # magnitude (société en difficulté) : gardés.
    if ta and ta > 0 and equity is not None and equity < 0 \
            and abs(equity) < 0.02 * ta:
        drop.add("equity")
    return [r for r in rows if r[0] not in drop]


def _render_template(spec, company, year, db):
    """(texte, source) ou None si aucun gabarit n'est assez
    rempli pour cette année (< 4 champs spécifiques)."""
    if spec["kind"] not in _TEMPLATE_SECTIONS:
        return None
    from api import direct_answers as da
    from extraction.registry import FIELDS, TEMPLATES

    sections = _TEMPLATE_SECTIONS[spec["kind"]]
    # Étape 86 : UNE requête pour tous les champs des trois
    # gabarits (avant : un _best_rows par champ, ~180
    # requêtes + N+1 rapports par bilan demandé).
    all_fields = list(dict.fromkeys(
        name for template in TEMPLATES.values() for name in template
        if FIELDS[name].statement in sections
        or name in _TEMPLATE_COMMON[spec["kind"]]
    ))
    # Étape 87 : candidates par champ ET par scope — le
    # rendu ne mélange plus les périmètres (batterie Étape
    # 86 : bilan IAM 2024, financement permanent social
    # sous les capitaux propres consolidés). Un seul scope
    # rendu : consolidé d'abord, puis inconnu (hérité),
    # puis social étiqueté.
    candidates: dict[str, list] = {m: [] for m in all_fields}
    for row in da._metric_rows_many(db, company, all_fields):
        if row.year == year:
            candidates[row.normalized_metric_name].append(row)
    da._report_years(
        db, [r.report_id for rows_ in candidates.values()
             for r in rows_])

    def _pick(name, scope):
        rows_ = [
            r for r in da._sane_rows(candidates[name], name)
            if (getattr(r, "scope", None) or "inconnu") == scope
            and da.row_mad(r) not in (None, 0)
        ]
        if not rows_:
            return None
        # Étape 94 : à scope égal, des capitaux propres
        # positifs battent une ligne négative (variation des
        # capitaux propres prise pour le stock) — même
        # règle que l'arbitrage des chiffres simples.
        if name == "equity":
            positives = [
                r for r in rows_ if r.value and float(r.value) > 0
            ]
            if positives:
                rows_ = positives
        row = max(rows_, key=lambda r: da._row_rank(db, r))
        return row, da.row_mad(row)

    best = None  # (champs spécifiques, nom gabarit, lignes, scope)
    for template_name, template in TEMPLATES.items():
        framework = _TEMPLATE_FRAMEWORK[template_name]
        fields = [
            name for name in template
            if FIELDS[name].statement in sections
            or name in _TEMPLATE_COMMON[spec["kind"]]
        ]
        fields = list(dict.fromkeys(fields))
        for scope in ("consolide", "inconnu", "social"):
            rows = []
            specific_filled = 0
            for name in fields:
                got = _pick(name, scope)
                if got is None:
                    continue
                row, mad = got
                rows.append((name, row, mad))
                if framework in FIELDS[name].frameworks:
                    specific_filled += 1
            if spec["kind"] == "bilan":
                rows = _coherent_bilan_rows(rows)
                specific_filled = sum(
                    1 for name, _r, _m in rows
                    if framework in FIELDS[name].frameworks)
            if specific_filled < 4 or len(rows) < _MIN_ROWS:
                continue
            # À remplissage égal, le scope le plus haut
            # (consolidé) déjà rencontré gagne.
            if best is None or specific_filled > best[0]:
                best = (specific_filled, template_name, rows, scope)
    if best is None:
        return None
    _filled, template_name, rows, scope = best
    unit_label, divisor = da._display_unit(
        [mad for _n, _r, mad in rows])
    lines = [
        f"### {spec['title']} — {company.name} ({year})",
        "",
        f"| Ligne | Montant ({unit_label}) |",
        "| --- | --- |",
    ]
    for name, _row, mad in rows:
        lines.append(
            f"| {FIELDS[name].label_fr} | "
            f"{_fmt(mad / divisor)} |")
    source = da._source_for(db, company, rows[0][1])
    scope_note = (
        " (comptes sociaux)" if scope == "social" else "")
    lines += [
        "",
        f"Données structurées extraites du rapport annuel "
        f"(p.{source['page']}) — "
        f"{_TEMPLATE_LABEL[template_name]}{scope_note}, "
        f"chiffres recopiés de la base, sans calcul du "
        f"modèle.",
    ]
    return "\n".join(lines), source


# Compatibilité : l'ancien nom banque (tests Étape 82).
_render_bank_template = _render_template


def _render_from_metrics(spec, company, year, db):
    """Étape 83 : l'état rendu depuis financial_metrics quand
    la table large est absente (construite à l'extraction en
    excluant la quarantaine — un CPC quarantainé en famille
    à l'Étape 82 n'existait plus en table large, « cpc
    managem 2024 » répondait absence alors que les lignes
    sont en base). Même picker que les chiffres simples :
    quarantaine et magnitudes absurdes exclues, ≥ 3 lignes."""
    from api import direct_answers as da

    picked = da._best_rows_many(
        db, company, [name for name, _l in spec["fields"]])
    named = []
    for name, label in spec["fields"]:
        row = picked.get(name, {}).get(year)
        if row is None:
            continue
        mad = da.row_mad(row)
        if mad is None or mad == 0:
            continue
        named.append((name, row, mad))
    if spec["kind"] == "bilan" and named:
        # Étape 87 : un seul scope (le plus haut présent),
        # lignes incohérentes retirées — même règle que le
        # rendu gabarit.
        for scope in ("consolide", "inconnu", "social"):
            same = [
                r for r in named
                if (getattr(r[1], "scope", None) or "inconnu")
                == scope
            ]
            if len(same) >= _MIN_ROWS:
                named = same
                break
        named = _coherent_bilan_rows(named)
    labels = dict(spec["fields"])
    rows = [(labels[name], row, mad) for name, row, mad in named]
    if len(rows) < _MIN_ROWS:
        return None
    unit_label, divisor = da._display_unit(
        [mad for _l, _r, mad in rows])
    lines = [
        f"### {spec['title']} — {company.name} ({year})",
        "",
        f"| Ligne | Montant ({unit_label}) |",
        "| --- | --- |",
    ]
    for label, _row, mad in rows:
        lines.append(f"| {label} | {_fmt(mad / divisor)} |")
    source = da._source_for(db, company, rows[0][1])
    lines += [
        "",
        f"Données structurées extraites du rapport annuel "
        f"(p.{source['page']}) — chiffres recopiés de la "
        f"base, sans calcul du modèle.",
    ]
    return "\n".join(lines), source


def _is_wrong_year_statement(spec, company, report, statement, db):
    """Étape 85 — garde anti-colonne-comparative (bug Étape 84,
    données pas encore ré-extraites) : un état large dont les
    lignes recopient celles de l'année précédente (≥ 3 lignes
    exactement égales ET strictement plus de la moitié des lignes
    comparables) est la colonne N−1 étiquetée N — on le
    supprime, le rendu gabarit/métriques ou l'absence honnête
    répondra. Quelques lignes naturellement constantes
    (capital, stocks inchangés) au milieu de lignes
    différentes ne déclenchent pas la garde."""
    previous = (
        db.query(Report)
        .filter(Report.company_id == company.id,
                Report.year == report.year - 1)
        .first()
    )
    if previous is None:
        return False
    prev_statement = getattr(previous, spec["relation"])
    if prev_statement is None:
        return False
    compared = 0
    equal = 0
    for attr, _label in spec["fields"]:
        current = getattr(statement, attr)
        before = getattr(prev_statement, attr)
        if current in (None, 0) or before in (None, 0):
            continue
        compared += 1
        if float(current) == float(before):
            equal += 1
    return equal >= 3 and compared > 0 and equal * 2 > compared


def _render_report(spec: dict, company: Company, report: Report,
                   db) -> tuple[str, dict] | None:
    """Le tableau d'UN rapport, s'il est utilisable (état présent
    et au moins _MIN_ROWS lignes remplies). Rend (texte, source)."""
    statement = getattr(report, spec["relation"])
    if statement is None:
        return None
    if _is_wrong_year_statement(spec, company, report,
                                statement, db):
        return None
    # Étape 93 : les tables larges contournent _sane_rows —
    # même garde de signe ici. Une ligne négative sur un
    # champ « positif »/« magnitude » du registre est une
    # erreur de lecture, retirée du tableau (les champs
    # signés — résultats, flux, capitaux propres — gardent
    # leur signe, c'est une information).
    from extraction.registry import NEVER_NEGATIVE
    _wide_alias = {"cost_of_revenue": "cost_of_sales",
                   "minority_interests_bs": "minority_interests"}
    _ta = getattr(statement, "total_assets", None)
    _equity = getattr(statement, "equity", None)
    # Étape 94 : même cohérence capitaux propres que le
    # rendu gabarit — négatifs dérisoires (< 2 % du total
    # de l'actif) retirés, négatifs cohérents gardés.
    _equity_suspect = (
        _ta is not None and float(_ta) > 0
        and _equity is not None and float(_equity) < 0
        and abs(float(_equity)) < 0.02 * float(_ta))
    rows = [
        (label, getattr(statement, attr))
        for attr, label in spec["fields"]
        # Étape 74 : une ligne à exactement 0 est un zéro
        # fantôme d'extraction (batterie : bilan IAM 2024
        # affichait « Créances 0, Trésorerie 0 »).
        if getattr(statement, attr) not in (None, 0)
        and not (
            float(getattr(statement, attr)) < 0
            and _wide_alias.get(attr, attr) in NEVER_NEGATIVE
        )
        and not (attr == "equity" and _equity_suspect)
    ]
    if len(rows) < _MIN_ROWS:
        return None
    text, sources = _render(spec, company, report, statement, rows, db)
    return text, sources[0]


def _statement_absent(spec, company, reports, wanted, db):
    """Étape 71 (suite, prouvée en direct) : l'état demandé
    n'est pas servable depuis la base structurée — absence
    honnête et déterministe, jamais le refus du modèle sur des
    extraits (cas réel : « bilan iam 2025 » recevait un refus
    citant quatre pages, alors que la détection avait bien
    reconnu la demande). Les années disponibles sont nommées."""
    # Étape 86 : années disponibles SANS rendre chaque état
    # (avant : rendu complet × ~5 rapports × 3 chemins, des
    # centaines de requêtes pour une absence). Table large
    # présente, ou ≥ 3 lignes métriques de l'état, en une
    # requête groupée.
    # Étape 87 : une année n'est « disponible » que si son
    # état est servable — avant, « cpc fenie brossette
    # 2024 » répondait absence en annonçant « Années
    # disponibles : 2024 » (table large présente mais
    # supprimée par la garde anti-colonne-comparative).
    available = set()
    for r in reports:
        statement = getattr(r, spec["relation"])
        if statement is None:
            continue
        filled = sum(
            1 for attr, _l in spec["fields"]
            if getattr(statement, attr) not in (None, 0))
        if filled >= _MIN_ROWS and not _is_wrong_year_statement(
                spec, company, r, statement, db):
            available.add(r.year)
    from sqlalchemy import func

    names = [name for name, _l in spec["fields"]]
    for yr, count in (
        db.query(FinancialMetric.year, func.count())
        .filter(
            FinancialMetric.company_id == company.id,
            FinancialMetric.normalized_metric_name.in_(names),
            FinancialMetric.quarantined.is_(False),
        )
        .group_by(FinancialMetric.year).all()
    ):
        if count >= _MIN_ROWS:
            available.add(yr)
    available = sorted(available)
    title = spec["title"]
    if wanted is not None:
        head = (
            f"**{title} — {company.name} ({wanted}) : non "
            f"disponible dans la base structurée.**"
        )
        body = (
            f"Le {title.lower()} {wanted} de {company.name} n'a "
            f"pas pu être extrait en tableau structuré."
        )
    else:
        head = (
            f"**{title} — {company.name} : non disponible dans "
            f"la base structurée.**"
        )
        body = (
            f"Aucun {title.lower()} de {company.name} n'a pu être "
            f"extrait en tableau structuré."
        )
    if available:
        body += (
            f" Années disponibles : "
            f"{', '.join(str(y) for y in available)}."
        )
    body += (
        " Demandez par exemple un indicateur précis (chiffre "
        "d'affaires, résultat net…), ou le même état pour une "
        "année disponible."
    )
    return f"{head}\n\n{body}", []


def _build_answer(spec: dict, company_normalized: str,
                  wanted: int | None) -> tuple[str, list[dict]] | None:
    db = SessionLocal()
    try:
        company = _find_company(db, company_normalized)
        if company is None:
            return None
        reports = (
            db.query(Report)
            .filter(Report.company_id == company.id)
            .order_by(Report.year.desc())
            .all()
        )
        # Année demandée = cette année-là seulement, jamais une
        # autre servie en silence.
        if wanted is not None:
            block = _render_bank_template(spec, company, wanted, db)
            if block is not None:
                return block[0], [block[1]]
            for report in reports:
                if report.year != wanted:
                    continue
                block = _render_report(spec, company, report, db)
                if block is not None:
                    return block[0], [block[1]]
            block = _render_from_metrics(spec, company, wanted, db)
            if block is not None:
                return block[0], [block[1]]
            return _statement_absent(spec, company, reports, wanted, db)
        # « Tous » (aucune année) : un tableau PAR année, de la
        # plus ancienne à la plus récente — la réponse contient
        # toutes les années, comme demandé par le filtre.
        blocks: list[str] = []
        sources: list[dict] = []
        for report in sorted(reports, key=lambda r: r.year):
            block = (
                _render_bank_template(spec, company, report.year, db)
                or _render_report(spec, company, report, db)
                or _render_from_metrics(spec, company, report.year, db)
            )
            if block is not None:
                blocks.append(block[0])
                sources.append(block[1])
        if not blocks:
            return _statement_absent(spec, company, reports, None, db)
        return "\n\n".join(blocks), sources
    finally:
        db.close()


def _pdf_url(stem: str) -> str:
    """L'adresse du PDF d'un rapport, depuis les métadonnées du
    scraper (document_url) — la même que celle des sources du chat
    normal. Import à l'intérieur : build_index tire chromadb et
    pdfplumber, on ne les charge que si un tableau est servi."""
    from extraction.build_index import load_scraper_meta
    return load_scraper_meta().get(stem, {}).get("document_url", "")


def _coherence_warnings(statement) -> list[str]:
    """Étape 25 — garde-fou d'affichage du bilan.

    Le contrôle d'équilibre stocké compare l'actif au passif du
    document source ; il peut être « vrai » alors que les lignes
    AFFICHÉES sont incohérentes entre elles (batterie du
    3 décembre 2026 : COSUMAR 2021 affichait un total du passif de
    6 736 face à un actif de 12 155, un actif non courant de 0,8
    et une trésorerie de −1 527,7, sans aucun avertissement). On
    revérifie donc les chiffres tels qu'ils seront montrés, et on
    prévient au lieu de servir un tableau faux en silence.
    """
    def num(name):
        value = getattr(statement, name, None)
        return float(value) if value is not None else None

    warnings: list[str] = []
    total = num("total_assets")
    non_current = num("non_current_assets")
    current = num("current_assets")
    cash = num("cash")
    equity = num("equity")
    liabilities = num("total_liabilities")

    if (
        total and equity is not None and liabilities is not None
        and statement.balance_check_passed is not False
        and abs(total - (equity + liabilities)) > 0.05 * abs(total)
    ):
        warnings.append(
            "⚠ Le total de l'actif affiché ne correspond pas aux "
            "capitaux propres + total du passif : une ligne de cet "
            "état est incomplète ou mal lue — vérifiez dans le PDF."
        )
    if (
        total and non_current is not None and current is not None
        and abs((non_current + current) - total) > 0.05 * abs(total)
    ):
        warnings.append(
            "⚠ L'actif non courant + l'actif courant ne donnent pas "
            "le total de l'actif affiché : une ligne de cet état est "
            "incomplète ou mal lue — vérifiez dans le PDF."
        )
    if cash is not None and cash < 0:
        warnings.append(
            "⚠ La trésorerie affichée est négative : il s'agit "
            "probablement de la trésorerie-passif (découverts) lue à "
            "la place de la trésorerie de l'actif."
        )
    return warnings


def _render(spec: dict, company: Company, report: Report, statement,
            rows: list[tuple[str, object]], db) -> tuple[str, list[dict]]:
    unit = _UNIT_LABELS.get(statement.unit or "MAD", statement.unit or "MAD")
    lines = [
        f"### {spec['title']} — {company.name} ({report.year})",
        "",
        f"| Ligne | Montant ({unit}) |",
        "| --- | --- |",
    ]
    lines += [f"| {label} | {_fmt(value)} |" for label, value in rows]
    if spec["kind"] == "bilan" and statement.balance_check_passed is False:
        lines += [
            "",
            "⚠ Le contrôle d'équilibre (actif = passif) n'a pas été "
            "validé pour cet état : chiffres à vérifier dans le PDF.",
        ]
    if spec["kind"] == "bilan":
        for warning in _coherence_warnings(statement):
            lines += ["", warning]

    page = statement.source_page
    if not page:
        metric = (
            db.query(FinancialMetric)
            .filter(FinancialMetric.report_id == report.id,
                    FinancialMetric.source_page.isnot(None))
            .first()
        )
        page = metric.source_page if metric else 1
    stem = report.chroma_stem or f"{company.normalized_name}_{report.year}"
    lines += [
        "",
        f"Données structurées extraites du rapport annuel {report.year} "
        f"(p.{page}) — chiffres recopiés de la base, sans calcul du modèle.",
    ]
    # L'adresse du PDF vient de _pdf_url (métadonnées du scraper) :
    # reports.source_url pointe vers la page de l'émetteur chez
    # l'AMMC, pas vers le PDF, et la visionneuse échouerait dessus.
    url = _pdf_url(stem) or report.source_url or ""
    sources = [{
        "label": f"{company.name}, p.{page}",
        "page": page,
        "report": stem,
        "year": str(report.year),
        "url": url,
    }]
    return "\n".join(lines), sources
