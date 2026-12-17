"""Étape 90 — Phase 4 : les réponses humaines.

POURQUOI CE FICHIER EXISTE
--------------------------
Les utilisateurs normaux ne tapent pas « roe cosumar 2024 ».
Ils tapent « wach cosumar mzyana ? », « qui paie le plus de
dividende ? », « parle-moi des banques », « ch7al trésorerie
dyal labelvie ? » (les 120 questions de
annualedge-docs/utilisateur-normal-questions.md). Avant cette
étape, ces questions partaient dans la recherche libre et le
modèle refusait ou improvisait (batterie Étape 89 : les 5
refus restants étaient exactement de cette famille).

LES RÈGLES (les mêmes partout, pour toutes les sociétés)
--------------------------------------------------------
- Jugement (« mzyana ? », « rentable ? », « solide ? »,
  « faut-il investir ? ») : une CARTE DE FAITS calculée depuis
  la base structurée (résultat net et sa tendance, marge, ROE
  avec le repère médian du secteur, endettement, régularité du
  dividende) + un avertissement explicite. JAMAIS un conseil
  d'investissement, jamais « achetez / vendez », jamais un
  oui/non sec.
- Classement (« plus gros CA », « top 5 », « banque la plus
  rentable », « chkoun aghna ») : tableau classé depuis la
  base, année et périmètre DITS, couverture dite (« parmi les
  X sociétés ayant la donnée en AAAA »). Donnée trop mince
  (< 3 sociétés) : absence honnête, pas un classement faux.
- Secteur (« parle-moi des banques », « secteur minier »,
  « risques agroalimentaire ») : liste déterministe des
  sociétés du secteur + leurs chiffres clés récents. Les
  risques détaillés vivent dans les rapports : on le dit et on
  cadre, jamais un refus sec.
- Darija romanisée (wach, ch7al, achno, bghit, chkoun,
  katrbe7, flous…) : les motifs sont reconnus et traduits vers
  les mêmes intentions ; la réponse reste en français simple.
- Sans année = dernière année disponible, DITE dans la
  réponse (« dernière année disponible : 2024 »).
- Hors périmètre (cours du jour, halal/haram, comment
  acheter, combien pour commencer…) : frontière honnête +
  redirection utile, jamais d'invention.
- Le contrat habituel tient : une intention reconnue mais sans
  données rend une absence honnête déterministe — jamais le
  refus du modèle sur des extraits.
"""

from __future__ import annotations

import re
import statistics

from api import direct_answers as da
from db.models import Company, DividendEvent

# L'avertissement qui ferme toute carte de jugement et tout
# classement de dividende. Zéro conseil d'investissement :
# c'est la porte de la Phase 4, testée mot à mot.
_DISCLAIMER = (
    "⚠ Ceci n'est **pas un conseil d'investissement** : ce sont "
    "des faits extraits des rapports annuels. La décision "
    "d'acheter ou de vendre vous appartient — regardez aussi le "
    "cours, vos objectifs et le risque que vous acceptez."
)

# ── Darija : les mots-outils qui ne portent pas l'intention ──
# « ch7al trésorerie dyal labelvie ? » = « trésorerie labelvie ».
_DARIJA_PARTICLES = {
    "ch7al", "achno", "achnou", "wach", "bghit", "bghina",
    "dyal", "dial", "f", "fi", "l", "el", "kayna", "kayn",
    "3ndi", "3ndha", "3ndo", "men", "w", "wla", "yak", "bzaf",
    "daba", "ghir", "kifach", "3lach", "imta", "chkoun",
    "n3raf", "na3raf", "goliya", "gouliya", "sahla", "sahl",
}


def _fold(question: str) -> str:
    return da._fold(question or "")


def _tokens(question: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", _fold(question))


def _has(folded: str, *phrases: str) -> bool:
    return any(p in folded for p in phrases)


def _fmt_mad(mad: float | None) -> str:
    """Montant lisible : milliards / millions / MAD, jamais un
    KMAD brut à 9 chiffres (unités humaines, Phase 0)."""
    if mad is None:
        return "—"
    sign = "−" if mad < 0 else ""
    v = abs(mad)
    if v >= 1e9:
        return f"{sign}{da._fmt(round(v / 1e9, 2))} milliards de MAD"
    if v >= 1e6:
        return f"{sign}{da._fmt(round(v / 1e6, 1))} millions de MAD"
    return f"{sign}{da._fmt(round(v))} MAD"


def _fmt_pct(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{da._fmt(round(value * 100, 1))} %"


def _company(db, normalized: str | None):
    if not normalized:
        return None
    comp = (
        db.query(Company)
        .filter(Company.normalized_name == normalized)
        .first()
    )
    if comp is None:
        from api.statement_tables import _find_company

        comp = _find_company(db, normalized)
    return comp


def _values(db, comp, metric: str) -> dict[int, float]:
    """{année: montant MAD} — la meilleure ligne par année,
    mêmes arbitrages que les réponses directes (échelle,
    doublons, colonne comparative, scope consolidé d'abord)."""
    out = {}
    for year, row in da._best_rows(db, comp, metric).items():
        mad = da.row_mad(row)
        if mad is not None:
            out[year] = mad
    return out


def _first_values(db, comp, metrics) -> tuple[str | None, dict]:
    for metric in metrics:
        values = _values(db, comp, metric)
        if values:
            return metric, values
    return None, {}


def _is_bank(comp) -> bool:
    sector = _fold(comp.sector or "")
    return "banque" in sector or "bank" in sector


def _dividend_events(db, comp) -> dict[int, object]:
    try:
        rows = (
            db.query(DividendEvent)
            .filter_by(company_id=comp.id)
            .all()
        )
    except Exception:
        db.rollback()
        return {}
    best = {}
    for row in rows:
        if row.dps_mad is None and row.total_mad is None:
            continue
        rank = (row.confidence or 0, row.dps_mad is not None)
        if row.fiscal_year not in best or rank > best[row.fiscal_year][0]:
            best[row.fiscal_year] = (rank, row)
    return {y: r for y, (_rank, r) in best.items()}


def _sector_median_ratio(db, comp, num_metrics, den_metrics, year):
    """Repère secteur : médiane du ratio chez les pairs du même
    secteur, même année, calculée depuis NOTRE base (jamais un
    seuil inventé). Au moins 3 pairs, sinon None."""
    if not comp.sector:
        return None
    peers = (
        db.query(Company)
        .filter(Company.sector == comp.sector,
                Company.id != comp.id)
        .all()
    )
    ratios = []
    for peer in peers:
        _m, nums = _first_values(db, peer, num_metrics)
        _m, dens = _first_values(db, peer, den_metrics)
        if year in nums and dens.get(year):
            value = nums[year] / dens[year]
            if abs(value) <= 10:  # même garde que les ratios
                ratios.append(value)
    if len(ratios) < 3:
        return None
    return statistics.median(ratios), len(ratios)


# ── 1. La carte de jugement ──────────────────────────────────

_JUDGMENT_MARKERS = (
    "mzyana", "mzyan", "bonne societe", "bonne entreprise",
    "est ce une bonne", "est elle bonne", "est il bon",
    "faut il investir", "investir dans", "investissement daba",
    "l investissement", "rentable", "profitable", "solide",
    "elle va bien", "va bien", "katrbe7", "kayrbe7",
    "katkhser", "katkhsser", "gagne combien", "katrbeh",
    "analyse complete", "analyse financiere complete",
    "risque ila chrit", "wach nchri", "nchri actions",
    "bonne affaire", "worth investing", "good company",
    "is it good", "should i invest", "flous dyal",
    "flous dial", "bghit n3raf flous", "flous bzaf",
    "dette bzaf",
)


def _judgment_card(db, comp, wanted: int | None) -> tuple[str, list]:
    """Les faits récents d'une société, sans verdict d'achat :
    activité (CA ou PNB), résultat net + tendance, marge,
    ROE + repère secteur, endettement (ou dépôts pour une
    banque), régularité du dividende."""
    bank = _is_bank(comp)
    act_metric, activity = _first_values(
        db, comp,
        ("net_banking_income", "revenue") if bank
        else ("revenue", "net_banking_income"))
    _m, net = _first_values(
        db, comp, ("net_income", "net_income_group_share"))
    _m, equity = _first_values(db, comp, ("equity",))
    years = sorted(set(activity) | set(net))
    if not years:
        return (
            f"**{comp.name} : pas de donnée structurée pour "
            f"juger.**\n\nAucun chiffre d'affaires ni résultat "
            f"net n'a encore été extrait pour {comp.name} "
            f"(rapports peut-être scannés). Je ne peux donc pas "
            f"donner de faits récents — et je n'invente pas.\n\n"
            + _DISCLAIMER,
            [],
        )
    if wanted is not None and wanted in years:
        year = wanted
        year_note = f"année demandée : {year}"
    elif wanted is not None:
        year = min(years, key=lambda y: (abs(y - wanted), y))
        year_note = (f"pas de donnée structurée en {wanted} — "
                     f"année la plus proche : {year}")
    else:
        year = years[-1]
        year_note = f"dernière année disponible : {year}"

    act_label = ("Produit net bancaire" if act_metric
                 == "net_banking_income" else "Chiffre d'affaires")
    lines = [
        f"### {comp.name} — les faits ({year_note})",
        "",
    ]
    sources = []
    if year in activity:
        lines.append(
            f"- **{act_label} {year}** : {_fmt_mad(activity[year])}")
    if year in net:
        trend = ""
        prev = net.get(year - 1)
        if prev:
            growth = (net[year] - prev) / abs(prev) * 100
            sens = "en hausse" if growth > 0 else "en baisse"
            trend = (f" ({sens} de {da._fmt(round(abs(growth), 1))} % "
                     f"par rapport à {year - 1} : "
                     f"{_fmt_mad(prev)})")
        signe = "bénéfice" if net[year] > 0 else (
            "perte" if net[year] < 0 else "équilibre")
        lines.append(
            f"- **Résultat net {year}** : {_fmt_mad(net[year])} "
            f"({signe}){trend}")
        # Tendance sur les années connues, en une ligne.
        serie = [y for y in sorted(net) if y <= year][-4:]
        if len(serie) >= 3:
            lines.append(
                "- **Résultat net, années connues** : " + " · ".join(
                    f"{y} : {_fmt_mad(net[y])}" for y in serie))
    if year in net and activity.get(year):
        lines.append(
            f"- **Marge nette {year}** : "
            f"{_fmt_pct(net[year] / activity[year])} "
            f"(résultat net ÷ {act_label.lower()})")
    if year in net and equity.get(year):
        roe = net[year] / equity[year]
        if abs(roe) <= 10:
            repere = ""
            bench = _sector_median_ratio(
                db, comp,
                ("net_income", "net_income_group_share"),
                ("equity",), year)
            if bench:
                median, n = bench
                position = ("au-dessus de" if roe > median else
                            "en dessous de" if roe < median
                            else "au niveau de")
                repere = (f" — {position} la médiane du secteur "
                          f"{comp.sector} en {year} "
                          f"({_fmt_pct(median)}, {n} sociétés)")
            lines.append(
                f"- **ROE {year}** : {_fmt_pct(roe)} "
                f"(résultat net ÷ capitaux propres){repere}")
    if bank:
        _m, deposits = _first_values(db, comp, ("customer_deposits",))
        if year in deposits:
            lines.append(
                f"- **Dépôts de la clientèle {year}** : "
                f"{_fmt_mad(deposits[year])} (pour une banque, "
                f"les dépôts sont un passif normal, pas une dette "
                f"inquiétante en soi)")
    else:
        _m, fin_debt = _first_values(
            db, comp, ("financing_debt", "debt"))
        _m, cash = _first_values(db, comp, ("cash",))
        if year in fin_debt and equity.get(year):
            gearing = fin_debt[year] / equity[year]
            lines.append(
                f"- **Dettes de financement {year}** : "
                f"{_fmt_mad(fin_debt[year])}, soit "
                f"{da._fmt(round(gearing, 2))}× les capitaux "
                f"propres (gearing)")
            if year in cash:
                lines.append(
                    f"- **Dette nette {year}** : "
                    f"{_fmt_mad(fin_debt[year] - cash[year])} "
                    f"(dettes de financement − trésorerie "
                    f"{_fmt_mad(cash[year])})")
    events = _dividend_events(db, comp)
    dps_years = sorted(y for y, e in events.items()
                       if e.dps_mad is not None)
    if dps_years:
        last = dps_years[-1]
        span = dps_years[-1] - dps_years[0] + 1
        lines.append(
            f"- **Dividende** : versé {len(dps_years)} exercice(s) "
            f"sur {span} connus ({dps_years[0]}–{last}) ; "
            f"dernier connu, exercice {last} : "
            f"{da._fmt(events[last].dps_mad)} MAD par action")
    else:
        lines.append(
            "- **Dividende** : aucun dividende par action dans la "
            "base structurée pour cette société (absence de "
            "donnée, pas preuve qu'elle n'en verse pas)")
    lines += ["", _DISCLAIMER]
    return "\n".join(lines), sources


# ── 2. Les classements ───────────────────────────────────────

_RANKING_MARKERS = (
    "plus gros", "plus grande", "plus grand", "plus rentable",
    "plus de dividende", "meilleur roe", "meilleure",
    "top ", "classement", "qui paie le plus", "qui gagne le plus",
    "le plus de", "la plus", "le plus gros", "le plus grand",
    "aghna", "chkoun kbar", "most profitable", "biggest",
    "largest", "highest", "perdu", "en perte en", "societes en perte",
)

# (mots dans la question, libellé, champs, format)
_RANKING_FIELDS = (
    (("dividende", "dividend", "dps"),
     "Dividende par action", ("dividend_per_share",), "dps"),
    (("roe", "rentabilite des capitaux"),
     "ROE (résultat net ÷ capitaux propres)", ("roe",), "pct"),
    (("chiffre d affaires", "chiffre d'affaire", " ca ",
      "ventes", "revenue"),
     "Chiffre d'affaires", ("revenue",), "mad"),
    (("pnb", "produit net bancaire", "net banking"),
     "Produit net bancaire", ("net_banking_income",), "mad"),
    (("benefice", "resultat net", " rn ", "gagne le plus",
      "aghna", "profitable", "perdu"),
     "Résultat net", ("net_income",), "mad"),
    (("bilan", "total actif", "plus grande banque",
      "plus grand bilan", "plus grande", "plus grand"),
     "Total du bilan", ("total_assets",), "mad"),
    (("depot", "depots"),
     "Dépôts de la clientèle", ("customer_deposits",), "mad"),
    (("capitaux propres",),
     "Capitaux propres", ("equity",), "mad"),
)

_SECTOR_WORDS = (
    (("banque", "bancaire", "bank"), "banque"),
    (("minier", "miniere", "mines", "mine"), "mine"),
    (("agroalimentaire", "agro alimentaire", "agro"), "agro"),
    (("assurance", "assurances"), "assurance"),
    (("telecom", "telecommunications"), "telecom"),
    (("immobilier", "immobiliere", "hotelier"), "immobil"),
    (("metallurgie", "metallurgique"), "metallurg"),
    (("sante", "pharma", "pharmaceutique"), "sante"),
    (("btp", "construction", "batiment"), "construction"),
    (("distribution", "commerce"), "distribution"),
    (("energie", "petrole", "gaz"), "energie"),
    (("transport",), "transport"),
    (("textile",), "textile"),
    (("ciment", "materiaux"), "materiaux"),
)


def _sector_stem(folded: str) -> str | None:
    tokens = set(re.findall(r"[a-z]+", folded))
    for words, stem in _SECTOR_WORDS:
        if any(w in tokens or w in folded for w in words):
            return stem
    return None


def _companies_scope(db, stem: str | None):
    companies = db.query(Company).all()
    if stem is None:
        return companies, "toutes les sociétés couvertes"
    scoped = [c for c in companies
              if stem in _fold(c.sector or "")]
    if scoped:
        sector = scoped[0].sector
        return scoped, f"le secteur {sector}"
    return [], stem


def _ranking_values(db, companies, metric: str):
    """{année: [(société, valeur)]} pour un champ, ou le ROE
    calculé, ou le DPS des événements datés."""
    by_year: dict[int, list] = {}
    for comp in companies:
        if metric == "roe":
            _m, net = _first_values(
                db, comp, ("net_income", "net_income_group_share"))
            _m, equity = _first_values(db, comp, ("equity",))
            for year in set(net) & set(equity):
                if equity[year] > 0:
                    value = net[year] / equity[year]
                    if abs(value) <= 10:
                        by_year.setdefault(year, []).append(
                            (comp, value))
        elif metric == "dividend_per_share":
            events = _dividend_events(db, comp)
            seen = set()
            for year, event in events.items():
                if event.dps_mad is not None:
                    by_year.setdefault(year, []).append(
                        (comp, float(event.dps_mad)))
                    seen.add(year)
            for year, mad in _values(db, comp, metric).items():
                if year not in seen:
                    # Le champ stocké peut être en MAD/action.
                    by_year.setdefault(year, []).append((comp, mad))
        else:
            for year, mad in _values(db, comp, metric).items():
                by_year.setdefault(year, []).append((comp, mad))
    return by_year


def _ranking_answer(db, question, wanted):
    folded = " " + _fold(question) + " "
    if not _has(folded, *_RANKING_MARKERS):
        return None
    # Capitalisation / cours : pas de données de marché ici.
    if _has(folded, "capitalisation", "market cap", "cours"):
        return (
            "**Classement par capitalisation : pas de données "
            "de marché ici.**\n\nAnnualEdge couvre les rapports "
            "annuels, pas les cours de bourse. Je peux classer "
            "par résultat net, chiffre d'affaires, bilan ou "
            "dividende — par exemple : « qui a le plus gros "
            "bénéfice en 2024 ? »",
            [],
        )
    field = None
    for words, label, metrics, fmt in _RANKING_FIELDS:
        if any(w in folded for w in words):
            field = (label, metrics[0], fmt)
            break
    if field is None:
        return None
    label, metric, fmt = field
    stem = _sector_stem(folded)
    # « plus gros CA » sans secteur : les banques sont traitées
    # à part (PNB ≠ CA) et on le dit.
    companies, scope_label = _companies_scope(db, stem)
    banks_excluded = False
    if metric == "revenue" and stem is None:
        companies = [c for c in companies if not _is_bank(c)]
        banks_excluded = True
        scope_label = "les sociétés couvertes hors banques"
    if metric == "net_banking_income" and stem is None:
        companies = [c for c in companies if _is_bank(c)]
        scope_label = "les banques couvertes"
    if not companies:
        return (
            f"**Classement — {label} : secteur non reconnu "
            f"dans la base.**\n\nJe n'ai pas trouvé de sociétés "
            f"de ce secteur parmi les sociétés couvertes. "
            f"Essayez « quelles sont les sociétés du secteur "
            f"bancaire ? » pour voir les secteurs couverts.",
            [],
        )
    by_year = _ranking_values(db, companies, metric)
    losses_only = _has(folded, "perdu", "en perte")
    if wanted is not None:
        year = wanted
        year_note = f"année demandée : {year}"
    elif by_year:
        # Dernière année COMMUNE : celle qui couvre le plus de
        # sociétés parmi les années récentes, dite dans la
        # réponse. Une année à 2 sociétés ne classe rien.
        recent = sorted(by_year)[-3:]
        year = max(recent, key=lambda y: (len(by_year[y]), y))
        year_note = f"dernière année commune : {year}"
    else:
        year = None
        year_note = ""
    rows = by_year.get(year, []) if year else []
    if losses_only:
        rows = [(c, v) for c, v in rows if v < 0]
    if len(rows) < 3:
        return (
            f"**Classement — {label} : donnée trop mince pour "
            f"classer.**\n\n"
            + (f"En {year}, seules {len(rows)} société(s) de "
               f"{scope_label} ont cette donnée dans la base "
               f"structurée : un classement serait trompeur. "
               if year else
               f"Aucune société de {scope_label} n'a cette "
               f"donnée dans la base structurée. ")
            + "Demandez un indicateur précis d'une société, par "
              "exemple « rn cosumar 2024 ».",
            [],
        )
    top_n = 10
    match = re.search(r"\btop\s*(\d{1,2})\b", folded)
    if match:
        top_n = max(1, min(20, int(match.group(1))))
    rows.sort(key=lambda item: item[1], reverse=not losses_only)
    shown = rows[:top_n]
    unit = {"mad": "", "pct": "", "dps": " (MAD par action)"}[fmt]
    lines = [
        f"### {label}{unit} — classement {year}",
        "",
        f"Périmètre : {scope_label} ; {year_note} ; "
        f"{len(rows)} sociétés avec la donnée en {year} "
        f"(sur {len(companies)} dans le périmètre).",
        "",
        "| Rang | Société | Valeur |",
        "| --- | --- | --- |",
    ]
    for rank, (comp, value) in enumerate(shown, 1):
        rendered = (_fmt_pct(value) if fmt == "pct"
                    else f"{da._fmt(value)} MAD" if fmt == "dps"
                    else _fmt_mad(value))
        lines.append(f"| {rank} | {comp.name} | {rendered} |")
    lines.append("")
    if fmt == "dps":
        lines.append(
            "⚠ Un gros dividende par action ne veut pas dire un "
            "meilleur rendement : le rendement dépend du cours "
            "de l'action, que cette plateforme ne couvre pas.")
        lines.append("")
    if banks_excluded:
        lines.append(
            "Les banques sont exclues : leur « chiffre "
            "d'affaires » est le produit net bancaire (PNB), "
            "pas comparable. Demandez « top 5 PNB 2024 » pour "
            "les banques.")
        lines.append("")
    lines.append(
        "Classement calculé par le programme depuis la base "
        "structurée (rapports annuels AMMC) — le modèle n'a "
        "rien classé.")
    lines += ["", _DISCLAIMER]
    return "\n".join(lines), []


# ── 3. Les questions de secteur ──────────────────────────────

_SECTOR_QUESTION_MARKERS = (
    "parle moi des", "parle moi du", "parle moi de",
    "secteur", "risques du", "risques des", "risque du",
    "les banques", "des banques", "banques au maroc",
    "en moyenne", "gagne une banque", "gagnent les banques",
)


def _sector_answer(db, question, wanted):
    folded = _fold(question)
    if not _has(folded, *_SECTOR_QUESTION_MARKERS):
        return None
    stem = _sector_stem(folded)
    if stem is None:
        return None
    companies, scope_label = _companies_scope(db, stem)
    if not companies:
        return (
            "**Secteur non reconnu dans la base.**\n\nJe n'ai "
            "pas trouvé de sociétés de ce secteur parmi les "
            "sociétés couvertes. Essayez « quelles sont les "
            "sociétés du secteur bancaire ? ».",
            [],
        )
    sector = companies[0].sector
    # Chiffres clés : résultat net de la dernière année commune.
    by_year = _ranking_values(db, companies, "net_income")
    if wanted is not None and by_year.get(wanted):
        year = wanted
    elif by_year:
        recent = sorted(by_year)[-3:]
        year = max(recent, key=lambda y: (len(by_year[y]), y))
    else:
        year = None
    lines = [
        f"### Secteur {sector} — {len(companies)} sociétés couvertes",
        "",
        ", ".join(sorted(c.name for c in companies)) + ".",
        "",
    ]
    if year and len(by_year.get(year, [])) >= 2:
        rows = sorted(by_year[year], key=lambda i: i[1],
                      reverse=True)
        median = statistics.median(v for _c, v in rows)
        lines += [
            f"**Résultat net {year}** (dernière année commune, "
            f"{len(rows)} sociétés avec la donnée ; médiane : "
            f"{_fmt_mad(median)}) :",
            "",
            "| Société | Résultat net |",
            "| --- | --- |",
        ]
        for comp, value in rows[:12]:
            lines.append(f"| {comp.name} | {_fmt_mad(value)} |")
        lines.append("")
    if _has(folded, "risque"):
        lines += [
            "**Les risques détaillés** (marché, crédit, "
            "réglementation…) sont décrits société par société "
            "dans les rapports annuels, pas dans la base "
            "structurée : je ne peux pas les résumer ici sans "
            "risquer d'inventer. Demandez par exemple « quels "
            f"sont les risques de {sorted(c.name for c in companies)[0]} ? » "
            "pour chercher dans son rapport, ou un chiffre "
            "précis (résultat net, dette, dividende) d'une "
            "société du secteur ci-dessus.",
            "",
        ]
    lines.append(
        "Liste et chiffres issus du registre des rapports "
        "indexés (AMMC) et de la base structurée.")
    return "\n".join(lines), []


# ── 4. Comparaison généralisée « chkoun 7sen / kbar » ───────

_COMPARISON_MARKERS = (
    "chkoun 7sen", "chkoun kbar", "qui est meilleur",
    "laquelle est meilleure", "lequel est meilleur",
    " vs ", " versus ", "wla", "ou bien",
    # Étape 92 : le verbe nu — « compare cosumar et managem
    # 2024 » partait au modèle (batterie conversations).
    "compare", "comparer", "comparaison", "compares",
    "comparez", "comparons",
)


def _comparison_card(db, question, wanted, named):
    folded = " " + _fold(question) + " "
    if len(named) != 2:
        return None
    if not _has(folded, *_COMPARISON_MARKERS):
        return None
    # Un indicateur précis + une année : la comparaison
    # directe existante répond mieux, on ne la vole pas.
    from extraction.vocabulary import (
        normalize_metric_name_fuzzy as normalize_metric_name)

    if normalize_metric_name(question) and wanted is not None:
        return None
    comps = [_company(db, norm) for norm in named]
    if any(c is None for c in comps):
        return None
    data = []
    for comp in comps:
        bank = _is_bank(comp)
        act_label, activity = _first_values(
            db, comp,
            ("net_banking_income", "revenue") if bank
            else ("revenue", "net_banking_income"))
        _m, net = _first_values(
            db, comp, ("net_income", "net_income_group_share"))
        _m, equity = _first_values(db, comp, ("equity",))
        events = _dividend_events(db, comp)
        data.append((comp, act_label, activity, net, equity,
                     events))
    # Étape 92 : « Compare le bilan de X et de Y en 2024 » —
    # comparaison de bilans ligne à ligne (sole refus réel de
    # la batterie Étape 90), pas la carte par défaut.
    bilan = " bilan " in folded or " balance sheet " in folded
    bilan_rows = []
    if bilan:
        bilan_fields = (
            ("Total de l'actif", ("total_assets",)),
            ("Capitaux propres", ("equity",)),
            ("Dettes de financement", ("financing_debt", "debt")),
            ("Trésorerie", ("cash",)),
            ("Stocks", ("inventory", "inventories")),
            ("Créances clients", ("trade_receivables",)),
            ("Dettes fournisseurs", ("trade_payables",)),
            ("Actif circulant", ("current_assets",)),
            ("Passif circulant", ("current_liabilities",)),
        )
        per_comp = []
        for comp in comps:
            series = {}
            for label, metrics in bilan_fields:
                _m, values = _first_values(db, comp, metrics)
                series[label] = values
            per_comp.append(series)
        bilan_rows = (bilan_fields, per_comp)
        common = (set(per_comp[0]["Total de l'actif"])
                  & set(per_comp[1]["Total de l'actif"]))
        if not common:
            common = set(data[0][3]) & set(data[1][3])
    else:
        common = set(data[0][3]) & set(data[1][3])
    if wanted is not None and (wanted in common or (
            bilan and any(wanted in s["Total de l'actif"]
                          for s in bilan_rows[1]))):
        year = wanted
        year_note = f"année demandée : {year}"
    elif common:
        year = max(common)
        year_note = f"dernière année commune : {year}"
    else:
        return (
            f"**Comparaison {comps[0].name} / {comps[1].name} : "
            f"pas d'année commune en base structurée.**\n\n"
            f"Je ne peux pas comparer honnêtement sans la même "
            f"année des deux côtés. Demandez le résultat net de "
            f"chacune, par exemple « rn {comps[0].name.lower()} "
            f"2024 ».",
            [],
        )
    title = (f"Comparaison du bilan {year} — {comps[0].name} "
             f"vs {comps[1].name}" if bilan else
             f"{comps[0].name} vs {comps[1].name}")
    lines = [
        f"### {title} ({year_note})",
        "",
        f"| Indicateur | {comps[0].name} | {comps[1].name} |",
        "| --- | --- | --- |",
    ]
    if bilan:
        bilan_fields, per_comp = bilan_rows
        shown = 0
        for label, _metrics in bilan_fields:
            values = [per_comp[i][label].get(year)
                      for i in (0, 1)]
            if all(v is None for v in values):
                continue
            shown += 1
            lines.append(
                f"| {label} | {_fmt_mad(values[0])} "
                f"| {_fmt_mad(values[1])} |")
        if not shown:
            return (
                f"**Comparaison du bilan {year} — "
                f"{comps[0].name} / {comps[1].name} : pas de "
                f"donnée structurée.**\n\nAucune ligne de bilan "
                f"n'a encore été extraite pour ces sociétés en "
                f"{year}. Demandez le bilan de chacune, par "
                f"exemple « bilan {comps[0].name.lower()} "
                f"{year} ».",
                [],
            )
        lines += [
            "",
            "Lignes de bilan issues de la base structurée "
            "(rapports annuels AMMC) — « — » = ligne non "
            "extraite pour cette société cette année-là, pas "
            "un zéro.",
            "",
            _DISCLAIMER,
        ]
        return "\n".join(lines), []
    act_names = {
        "net_banking_income": "Produit net bancaire",
        "revenue": "Chiffre d'affaires",
    }
    for idx, label in ((2, None), (3, "Résultat net")):
        values = []
        for comp, act_metric, activity, net, equity, events in data:
            series = activity if idx == 2 else net
            values.append(_fmt_mad(series.get(year)))
        row_label = label or " / ".join(
            act_names.get(d[1], "Activité") for d in data)
        lines.append(
            f"| {row_label} | {values[0]} | {values[1]} |")
    roes = []
    for comp, _a, _act, net, equity, _e in data:
        if year in net and equity.get(year):
            roes.append(_fmt_pct(net[year] / equity[year]))
        else:
            roes.append("—")
    lines.append(f"| ROE | {roes[0]} | {roes[1]} |")
    dps = []
    for comp, _a, _act, _n, _eq, events in data:
        event = events.get(year)
        dps.append(
            f"{da._fmt(event.dps_mad)} MAD" if event is not None
            and event.dps_mad is not None else "—")
    lines.append(
        f"| Dividende par action (exercice {year}) | {dps[0]} "
        f"| {dps[1]} |")
    if "compte" in _fold(question):
        lines += [
            "",
            "Pour un **compte bancaire** : les tarifs, "
            "l'application et la qualité de service ne sont "
            "pas dans les rapports annuels — le tableau "
            "ci-dessus compare seulement la taille et la "
            "rentabilité des deux banques.",
        ]
    lines += [
        "",
        "Pas de « gagnant » absolu : la taille, la rentabilité "
        "et le dividende ne disent pas la même chose, et le "
        "cours de l'action compte aussi.",
        "",
        _DISCLAIMER,
    ]
    return "\n".join(lines), []


# ── 5. Frontières et guidance (vie réelle, débutant) ────────

_GUIDANCE = (
    # (motifs, réponse) — jamais de recommandation personnalisée.
    (("quelle societe choisir", "quelle action choisir",
      "mettre 20000", "mettre mon argent", "n7ot flousi",
      "ou investir", "dans quoi investir",
      "je veux investir", "bghit nstathmer",
      "compte ou la bourse", "cih wla la bourse",
      "epargne ou bourse"),
     "**Je ne peux pas choisir une société pour vous** — ce "
     "serait un conseil d'investissement personnalisé.\n\n"
     "Ce que vous pouvez regarder avant de décider :\n"
     "- le **résultat net** et sa tendance (bénéfice ou perte, "
     "en hausse ou en baisse) ;\n"
     "- le **dividende** : versé régulièrement ou non ;\n"
     "- l'**endettement** (dettes de financement par rapport "
     "aux capitaux propres) ;\n"
     "- le **cours** de l'action par rapport à ces chiffres "
     "(hors de cette plateforme).\n\n"
     "Posez-moi ces questions société par société, par "
     "exemple : « wach cosumar mzyana ? », « qui paie le plus "
     "de dividende ? », « roe iam 2024 ».\n\n" + _DISCLAIMER),
    (("7lal", "halal", "haram", "7ram"),
     "Je ne peux pas donner d'avis religieux : ce n'est pas "
     "mon rôle, et les avis diffèrent selon les savants.\n\n"
     "Ce que je peux expliquer simplement : une **action** "
     "est une part de propriété d'une entreprise réelle — "
     "vous partagez ses bénéfices (dividende) et ses pertes "
     "(le cours baisse). Une **obligation**, elle, est un "
     "prêt avec intérêts. Pour l'avis religieux, demandez à "
     "une autorité religieuse en qui vous avez confiance ; "
     "pour les chiffres des sociétés, je suis là."),
    (("kifach nchri", "comment acheter des actions",
      "comment acheter une action", "acheter des actions",
      "n9der nchri ghir action", "une seule action",
      "action wa7da", "compte titres"),
     "**Comment acheter une action, en général :**\n\n"
     "1. Ouvrir un **compte-titres** chez une société de "
     "bourse ou une banque au Maroc (pièce d'identité, "
     "justificatif, signature d'une convention).\n"
     "2. Alimenter le compte, puis passer un ordre d'achat "
     "pour la société choisie.\n"
     "3. Vous pouvez en principe acheter **une seule "
     "action**, mais des frais s'appliquent à chaque ordre : "
     "sur un très petit montant, ils pèsent lourd.\n\n"
     "Je ne recommande aucun titre. Pour comparer les "
     "sociétés avant de décider, demandez-moi leurs "
     "chiffres : « wach cosumar mzyana ? »"),
    (("khassni dyal flous", "combien pour commencer",
      "combien faut il pour investir", "budget pour commencer",
      "nbda b ch7al"),
     "Il n'y a pas de montant minimum officiel pour acheter "
     "une action : cela dépend du prix de l'action choisie. "
     "Mais en pratique :\n\n"
     "- des **frais** s'appliquent à l'achat et à la vente ;\n"
     "- sur un petit montant, ces frais mangent une grande "
     "part d'un éventuel gain ;\n"
     "- vous pouvez **perdre** une partie ou la totalité de "
     "la somme si le cours baisse — n'investissez que de "
     "l'argent dont vous n'avez pas besoin bientôt.\n\n"
     "Je ne donne pas de montant « conseillé ». Pour "
     "comprendre les sociétés, commencez par leurs chiffres "
     "ici, gratuitement."),
    (("nkhsser flousi", "perdre tout", "perdre mon argent",
      "ymken nkhsser", "risque de perdre",
      "societe khsrat", "ach kayw9a3"),
     "**Oui, on peut perdre de l'argent en bourse.** "
     "Simplement :\n\n"
     "- si l'entreprise va mal, le **cours de l'action "
     "baisse** et le **dividende peut disparaître** ;\n"
     "- si l'entreprise fait faillite, l'action peut ne "
     "plus rien valoir ;\n"
     "- en revanche, votre perte est limitée à la somme "
     "investie : on ne vous demandera pas de payer les "
     "dettes de l'entreprise (responsabilité limitée).\n\n"
     "C'est pour cela qu'on regarde les chiffres avant : "
     "résultat net, dette, dividende. Essayez « wach "
     "cosumar mzyana ? »."),
    (("achno hiya la bourse", "c est quoi la bourse",
      "qu est ce que la bourse", "what is the stock market"),
     "**La Bourse, simplement :** un marché où l'on achète "
     "et vend des parts d'entreprises, les **actions**.\n\n"
     "Exemple : si une entreprise vaut 100 millions de "
     "dirhams et qu'elle est découpée en 1 million "
     "d'actions, chaque action vaut environ 100 dirhams. Si "
     "l'entreprise gagne plus d'argent, les acheteurs sont "
     "prêts à payer plus cher l'action ; si elle va mal, le "
     "prix baisse.\n\n"
     "AnnualEdge couvre les rapports annuels des sociétés "
     "cotées à la Bourse de Casablanca. Essayez : « wach "
     "cosumar mzyana ? »"),
    (("action w obligation", "action et obligation",
      "difference entre action", "action ou obligation"),
     "**Action vs obligation, simplement :**\n\n"
     "- Une **action** : vous devenez copropriétaire de "
     "l'entreprise. Vous touchez une part des bénéfices "
     "(le dividende, s'il y en a) et vous subissez les "
     "baisses du cours.\n"
     "- Une **obligation** : vous prêtez de l'argent à "
     "l'entreprise ou à l'État, qui vous verse des intérêts "
     "et vous rembourse à une date prévue.\n\n"
     "L'action peut rapporter plus, mais elle peut aussi "
     "perdre de la valeur ; l'obligation est en général "
     "plus régulière."),
    (("achno howa dividende", "c est quoi un dividende",
      "dividende b darija", "que veut dire dividende"),
     "**Le dividende, simplement :** quand une entreprise "
     "gagne de l'argent, elle peut en distribuer une partie "
     "à ses actionnaires. C'est le dividende.\n\n"
     "Exemple fictif : l'entreprise gagne 10 millions de "
     "dirhams, elle en distribue 4 millions, et il y a "
     "1 million d'actions → chaque action reçoit **4 "
     "dirhams**. Ce n'est pas garanti : certaines années, "
     "il n'y a pas de dividende.\n\n"
     "Pour un vrai chiffre : « dividende iam 2024 »."),
    (("achno howa rapport annuel", "c est quoi un rapport annuel",
      "rapport annuel c est quoi"),
     "**Le rapport annuel, simplement :** chaque année, "
     "une société cotée publie un document officiel qui dit "
     "combien elle a vendu, gagné ou perdu, ce qu'elle "
     "possède et ce qu'elle doit.\n\n"
     "AnnualEdge lit ces rapports (déposés à l'AMMC) et "
     "répond à vos questions avec les chiffres et leur "
     "page source. Essayez : « bilan cosumar 2024 »."),
    (("3lach les actions", "pourquoi les actions montent",
      "actions kaytla3ou", "cours monte et descend"),
     "**Pourquoi un cours monte ou descend, simplement :** "
     "c'est l'offre et la demande. Si beaucoup de gens "
     "veulent acheter une action (bons résultats annoncés, "
     "dividende attendu…), son prix monte. Si beaucoup "
     "veulent vendre (perte, mauvaise nouvelle…), il "
     "descend.\n\n"
     "Le prix ne dit donc pas tout : regardez aussi les "
     "chiffres de l'entreprise, par exemple « wach "
     "managem katrbe7 wla katkhsser ? »."),
    (("ma kanfhamch", "je ne comprends rien",
      "debutant en finance", "bda m3aya", "par ou commencer"),
     "**Bienvenue, on commence simple.** Trois notions :\n\n"
     "1. **Chiffre d'affaires** : ce que l'entreprise a "
     "vendu dans l'année.\n"
     "2. **Résultat net** : ce qui reste après toutes les "
     "charges — bénéfice si positif, perte si négatif.\n"
     "3. **Dividende** : la part du bénéfice distribuée "
     "aux actionnaires, quand il y en a une.\n\n"
     "Essayez une première question : « wach cosumar "
     "mzyana ? » ou « dividende iam 2024 »."),
    (("hiya bmce", "est bmce", "bmce bank", "ancien nom bmce"),
     "**Oui : Bank of Africa est l'ancien nom BMCE Bank.** "
     "C'est la même banque cotée, renommée. Ses chiffres "
     "sont sous « Bank of Africa » ici — par exemple « rn "
     "bank of africa 2024 » ou « wach bank of africa "
     "mzyana ? »."),
    (("meme que wafa", "wafa bank", "wafa assurance c est"),
     "**Wafa Assurance et Attijariwafa Bank sont deux "
     "sociétés cotées différentes** du même groupe : "
     "l'assurance d'un côté, la banque de l'autre. Leurs "
     "chiffres ne se mélangent pas — précisez laquelle, "
     "par exemple « rn wafa assurance 2024 » ou « pnb "
     "attijari 2024 »."),
    (("societe generale maroc", "saham bank"),
     "**Saham Bank est l'ancien périmètre Société "
     "Générale Maroc**, repris sous le nom Saham. Les "
     "rapports anciens et récents peuvent porter des noms "
     "différents pour un périmètre proche : je sers les "
     "chiffres sous le nom de la société couverte, sans "
     "mélanger les exercices."),
    (("frais de compte", "taux credit", "taux du credit",
      "credit immobilier", "application mobile",
      "recrute", "offres d emploi", "salaire moyen",
      "kaykhallas mzyan", "salaire du patron",
      "kayrbe7 l patron"),
     "**Cette information n'est pas dans les rapports "
     "annuels** que couvre AnnualEdge (frais et taux "
     "bancaires, recrutement, salaires individuels et "
     "applications mobiles vivent ailleurs : site de la "
     "banque, offres d'emploi…).\n\n"
     "Ce que je peux donner : les chiffres officiels des "
     "sociétés cotées — résultat net, dividende, dette, "
     "bilan. Par exemple : « rn cih 2024 »."),
)


def _guidance_answer(question: str):
    folded = _fold(question)
    for markers, text in _GUIDANCE:
        if _has(folded, *markers):
            return text, []
    return None


def _count_answer(db, question):
    folded = _fold(question)
    if not _has(folded, "combien de societes cotees",
                "combien de societes sont cotees",
                "nombre de societes cotees",
                "ch7al men societe cotee"):
        return None
    count = db.query(Company).count()
    return (
        f"**{count} sociétés** sont couvertes par AnnualEdge "
        f"(rapports annuels déposés à l'AMMC). C'est le "
        f"périmètre de cette plateforme ; le total officiel de "
        f"la Bourse de Casablanca peut différer légèrement "
        f"(introductions et radiations récentes).",
        [],
    )


def _dividend_date_answer(db, question, company_normalized):
    """« imta ghadi ykoun dividende dyal cosumar ? » : la date
    future n'est pas dans les rapports passés — frontière +
    dernier dividende connu."""
    folded = _fold(question)
    if not (_has(folded, "imta", "quand sera", "quand est verse",
                 "date de paiement", "date du dividende",
                 "ghadi ykoun dividende", "prochain dividende")
            and _has(folded, "dividende", "dividend")):
        return None
    if not company_normalized:
        return (
            "**La date du prochain dividende n'est pas dans "
            "les rapports annuels passés.**\n\nLe dividende est "
            "voté en assemblée générale (AGO) après la clôture "
            "de l'exercice, puis payé quelques semaines plus "
            "tard. Dites-moi la société et je vous donnerai le "
            "dernier dividende connu, par exemple « dividende "
            "cosumar ».",
            [],
        )
    comp = _company(db, company_normalized)
    if comp is None:
        return None
    events = _dividend_events(db, comp)
    dps = sorted(y for y, e in events.items()
                 if e.dps_mad is not None)
    last_line = ""
    if dps:
        last = dps[-1]
        last_line = (
            f"\n\nDernier connu pour {comp.name} : exercice "
            f"{last}, {da._fmt(events[last].dps_mad)} MAD par "
            f"action.")
    return (
        f"**La date du prochain dividende de {comp.name} "
        f"n'est pas dans les rapports annuels passés.**\n\n"
        f"Le dividende d'un exercice est proposé, voté en "
        f"assemblée générale (AGO) l'année suivante, puis "
        f"payé après le détachement. La date exacte est "
        f"annoncée par la société et la Bourse, pas dans le "
        f"rapport annuel.{last_line}",
        [],
    )


def _darija_metric_answer(question, company_normalized, year):
    """« ch7al trésorerie dyal labelvie ? », « bghit n3raf
    capital dyal akdital » : on retire les particules darija
    et on laisse les couches déterministes existantes répondre
    (indicateur, dividende) — même contrat, absence honnête
    comprise."""
    tokens = _tokens(question)
    if not any(t in _DARIJA_PARTICLES for t in tokens):
        return None
    cleaned = " ".join(
        t for t in tokens if t not in _DARIJA_PARTICLES)
    if not cleaned or not company_normalized:
        return None
    from api.dividends import dividend_answer

    return (
        dividend_answer(cleaned, company_normalized, year)
        or da.metric_answer(cleaned, company_normalized, year)
    )


def _net_debt_answer(db, question, company_normalized, wanted):
    """« dette nette managem 2024 » : dettes de financement
    moins trésorerie, calcul montré — pas la dette brute
    servie sous le mauvais nom."""
    if "dette nette" not in _fold(question):
        return None
    if not company_normalized:
        return None
    comp = _company(db, company_normalized)
    if comp is None:
        return None
    _m, fin_debt = _first_values(db, comp, ("financing_debt", "debt"))
    _m, cash = _first_values(db, comp, ("cash",))
    years = sorted(set(fin_debt) & set(cash))
    if not years:
        return (
            f"**Dette nette — {comp.name} : non calculable "
            f"depuis la base structurée.**\n\nIl manque les "
            f"dettes de financement ou la trésorerie pour "
            f"{comp.name}. Demandez par exemple son bilan.",
            [],
        )
    if wanted is not None and wanted in years:
        year = wanted
        note = f"année demandée : {year}"
    elif wanted is not None:
        year = min(years, key=lambda y: (abs(y - wanted), y))
        note = (f"pas de donnée en {wanted} — année la plus "
                f"proche : {year}")
    else:
        year = years[-1]
        note = f"dernière année disponible : {year}"
    return (
        f"**Dette nette — {comp.name} ({year}) : "
        f"{_fmt_mad(fin_debt[year] - cash[year])}**\n\n"
        f"Calcul du programme : dettes de financement "
        f"{_fmt_mad(fin_debt[year])} − trésorerie "
        f"{_fmt_mad(cash[year])} ({note}). Chiffres extraits "
        f"des rapports annuels — base structurée.",
        [],
    )


_ACTIVITY_MARKERS = (
    "carnet de commandes", "nombre d abonnes", "nombre abonnés",
    "ch7al men agence", "combien d agences", "nombre d agences",
    "ch7al men clinique", "combien de cliniques",
    "combien de magasins", "ouvre combien de magasins",
    "proprietaire de", "qui possede", "actionnariat de",
    "primes 20", "primes emises", "usines fin",
    "ou sont les usines", "katdir achno", "ach katdir",
    "c est marocain", "dyal dawla wla privee",
)


def _activity_boundary(db, question, company_normalized):
    """Questions d'activité / actionnariat : pas dans la base
    structurée financière — frontière honnête nommant où
    l'info vit, jamais un chiffre inventé."""
    folded = _fold(question)
    if not _has(folded, *_ACTIVITY_MARKERS):
        return None
    name = "cette société"
    if company_normalized:
        comp = _company(db, company_normalized)
        if comp is not None:
            name = comp.name
            if _has(folded, "katdir achno", "ach katdir",
                    "c est marocain"):
                sector = comp.sector or "secteur non précisé"
                return (
                    f"**{comp.name}** est une société cotée à "
                    f"la Bourse de Casablanca, secteur "
                    f"{sector}. Pour ses chiffres : « wach "
                    f"{comp.name.lower()} mzyana ? » ou « rn "
                    f"{comp.name.lower()} 2024 ».",
                    [],
                )
    return (
        f"**Cette information sur {name} n'est pas dans la "
        f"base structurée financière** (carnet de commandes, "
        f"abonnés, agences, cliniques, magasins, primes, "
        f"actionnariat détaillé vivent dans le texte du "
        f"rapport annuel, pas dans les états financiers "
        f"extraits).\n\nJe ne l'invente pas. Demandez un "
        f"chiffre financier de {name} — résultat net, "
        f"dividende, bilan — ou posez la question d'activité "
        f"avec la société et l'année pour chercher dans son "
        f"rapport.",
        [],
    )


# ── Le point d'entrée ────────────────────────────────────────

def frame_trigger(question: str, named_count: int = 0) -> str | None:
    """Étape 92 : le CADRE humain d'une question — comparaison,
    classement ou jugement — à réinjecter dans un suivi nu
    (« et 2023 ? » après un classement, « et managem ? » après
    « wach cosumar mzyana ? »). Rend la question d'origine :
    ses marqueurs (et ses sociétés, pour une comparaison)
    suffisent à relancer la même intention, la société et
    l'année effectives venant du suivi. None si la question
    n'est aucune de ces trois intentions. L'ordre compte : un
    classement de dividende est un classement, pas un
    dividende simple ; un jugement nommant un indicateur
    reste un jugement."""
    folded = " " + _fold(question) + " "
    if named_count >= 2 and _has(folded, *_COMPARISON_MARKERS):
        return question.strip()
    if _has(folded, *_RANKING_MARKERS) and any(
            w in folded
            for words, _label, _metrics, _fmt in _RANKING_FIELDS
            for w in words):
        return question.strip()
    if _has(folded, *_JUDGMENT_MARKERS):
        return question.strip()
    return None


def human_answer(question: str, company_normalized: str | None = None,
                 year=None, named_companies=None):
    """Rend (texte, sources) ou None (le chat continue).
    Appelé par api/chat.py après le mode tableau et avant la
    chaîne directe : les intentions humaines (jugement,
    classement, secteur, darija, frontières) sont servies
    déterministiquement, sans voler les questions de chiffre
    précis des couches existantes."""
    folded = _fold(question)
    wanted = da._wanted_year(year)
    if wanted is None:
        found = re.findall(r"\b(20\d{2})\b", question or "")
        wanted = int(found[-1]) if found else None
    named = sorted(named_companies or [])
    try:
        # Frontières et guidance d'abord : une question hors
        # périmètre ne doit jamais recevoir un chiffre.
        guidance = _guidance_answer(question)
        if guidance is not None:
            return guidance
        db = da.SessionLocal()
        try:
            count = _count_answer(db, question)
            if count is not None:
                return count
            div_date = _dividend_date_answer(
                db, question, company_normalized)
            if div_date is not None:
                return div_date
            net_debt = _net_debt_answer(
                db, question, company_normalized, wanted)
            if net_debt is not None:
                return net_debt
            activity = _activity_boundary(
                db, question, company_normalized)
            if activity is not None:
                return activity
            ranking = _ranking_answer(db, question, wanted)
            if ranking is not None:
                return ranking
            sector = _sector_answer(db, question, wanted)
            if sector is not None:
                return sector
            comparison = _comparison_card(
                db, question, wanted, named)
            if comparison is not None:
                return comparison
            if _has(folded, *_JUDGMENT_MARKERS):
                if not company_normalized:
                    return (
                        "**De quelle société parlez-vous ?**\n\n"
                        "Dites-moi son nom et je vous donnerai "
                        "ses faits récents (résultat net, "
                        "dividende, dette) — par exemple « wach "
                        "cosumar mzyana ? » ou « est-ce que "
                        "labelvie est rentable ? ».\n\n"
                        + _DISCLAIMER,
                        [],
                    )
                comp = _company(db, company_normalized)
                if comp is not None:
                    return _judgment_card(db, comp, wanted)
                return (
                    "**Société non reconnue dans la base "
                    "structurée.**\n\nJe ne peux pas donner ses "
                    "faits récents. Essayez une société cotée, "
                    "par exemple « wach cosumar mzyana ? ».",
                    [],
                )
        finally:
            db.close()
        return _darija_metric_answer(
            question, company_normalized, year)
    except Exception as exc:
        # Intention reconnue + base en panne = absence honnête,
        # jamais le refus du modèle (contrat Étape 86/87).
        print(f"[réponses humaines] indisponible "
              f"({type(exc).__name__}: {exc})")
        if _has(folded, *_JUDGMENT_MARKERS, *_RANKING_MARKERS,
                *_SECTOR_QUESTION_MARKERS, *_COMPARISON_MARKERS):
            return (
                "**Non disponible dans la base structurée pour "
                "le moment.**\n\nLa réponse n'a pas pu être "
                "calculée depuis la base structurée. "
                "Réessayez dans un instant, ou demandez un "
                "indicateur précis d'une société.",
                [],
            )
        return None
