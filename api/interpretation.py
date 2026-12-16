"""Étape 46 — la couche « sens » : juger un résultat par le
programme, jamais par l'improvisation du modèle.

Le piège visé (exemple d'Omar, 5 décembre 2026) : un chiffre
d'affaires à −1 % puis −0,5 % — un modèle répond « l'année
s'améliore, meilleur résultat ». FAUX dans le sens : les deux
années sont en baisse ; la seconde est MOINS MAUVAISE, pas
bonne. La règle appliquée ici, dans l'ordre :

1. LE SIGNE D'ABORD — négatif = mauvais, positif = bon,
   avant toute comparaison.
2. LA TENDANCE ENSUITE, avec les bons mots — « la baisse
   ralentit », « la perte se réduit » : jamais « bon » pour
   un chiffre qui reste négatif.
3. Pour les résultats (net, exploitation), le NIVEAU compte
   autant que la variation : une perte qui diminue reste
   une perte.

La couche ne juge que ce qu'elle peut calculer depuis la
base structurée (valeur de l'année + année précédente, même
indicateur, échelles connues, années non suspectes). Sinon
elle s'abstient et le chat continue son cours normal.
"""

from __future__ import annotations

import re
import unicodedata

import api.direct_answers as da
from db.models import Company
from db.session import SessionLocal
from extraction.vocabulary import normalize_metric_name_fuzzy as normalize_metric_name

# Les questions d'ÉVALUATION : sans un de ces marqueurs, la
# couche ne se déclenche pas (une question de chiffre reste
# une question de chiffre).
_EVAL_MARKERS = (
    "bon resultat", "bonne performance", "bon signe",
    "bonne ou mauvaise", "mauvais resultat", "est ce un bon",
    "est ce une bonne", "positif ou negatif", "qu en penses tu",
    "good result", "is it a good", "bonne annee", "mauvaise annee",
    "est ce bien", "est ce bon", "est ce mauvais",
    # Étape 51 : la famille « croissance / évolution ». Cas réel
    # (vérification en direct du 6 décembre 2026) : « Le chiffre
    # d'affaires de COSUMAR en 2022 est-il en bonne croissance ? »
    # ne contenait AUCUN marqueur — la couche ne se réveillait
    # pas, la question tombait dans la réponse-chiffre simple,
    # sans verdict et sans repère secteur. Une question
    # d'évolution EST une question d'évaluation : la tendance
    # fait partie du verdict.
    "bonne croissance", "forte croissance", "faible croissance",
    "en croissance", "bonne evolution", "mauvaise evolution",
    "comment a evolue", "a augmente", "a baisse", "a progresse",
    "a recule", "en hausse", "en baisse",
    "bonne dynamique", "mauvaise dynamique",
    # Étape 55 : les formes inversées « est-elle bonne ? »,
    # « est-il bon ? » — la question réelle d'Omar sur les
    # marges était exactement de cette forme, et aucun
    # marqueur ne la reconnaissait (« est ce une bonne »
    # suppose le « ce » que l'inversion n'a pas).
    "est elle bonne", "est elle bon", "est il bon",
    "est il bonne", "est elle mauvaise", "est il mauvais",
)

# Les indicateurs de RÉSULTAT : leur niveau (bénéfice ou
# perte) fait partie du verdict. Les autres (chiffre
# d'affaires, total du bilan…) se jugent sur leur variation.
_RESULT_METRICS = {"net_income", "net_income_group_share", "operating_income"}

_STABLE = 0.05  # |variation| sous ce seuil (en %) = stable


def _fold(text: str) -> str:
    folded = unicodedata.normalize("NFKD", (text or "").lower())
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", folded)


def _growth(new: float, old: float) -> float | None:
    """La variation en %, sur la valeur absolue de l'ancienne
    (une perte qui passe de −100 à −50 donne +50 % : elle se
    RÉDUIT de moitié — le verdict, lui, dira qu'elle reste
    une perte)."""
    if old == 0:
        return None
    return (new - old) / abs(old) * 100.0


def _verdict_result(label: str, v1: float, g1: float | None) -> str:
    """Le verdict pour un indicateur de résultat : niveau
    d'abord, tendance ensuite."""
    if v1 == 0:
        return "Résultat à l'équilibre : ni bénéfice ni perte."
    if v1 > 0:
        if g1 is None:
            return f"Bon résultat : le {label} est positif."
        if abs(g1) < _STABLE:
            return (f"Bon résultat : le {label} est positif "
                    f"(stable par rapport à l'an passé).")
        if g1 > 0:
            return (f"Bon résultat : le {label} est positif et en "
                    f"hausse de {da._fmt(round(g1, 1))} % par rapport "
                    f"à l'an passé.")
        return (f"Résultat positif mais en recul : le {label} reste "
                f"bénéficiaire, en baisse de {da._fmt(round(abs(g1), 1))} % "
                f"— moins bon que l'an passé, sans être un mauvais "
                f"résultat.")
    # v1 < 0 : une perte, quoi qu'il arrive.
    if g1 is not None and g1 > _STABLE:
        return (f"Perte réduite : le déficit se résorbe de "
                f"{da._fmt(round(g1, 1))} %, mais le {label} reste "
                f"négatif — cela reste un mauvais résultat, "
                f"en amélioration.")
    if g1 is not None and g1 < -_STABLE:
        return (f"Mauvais résultat qui s'aggrave : la perte augmente "
                f"de {da._fmt(round(abs(g1), 1))} %.")
    return "Mauvais résultat : le " + label + " est négatif (une perte)."


def _verdict_growth(label: str, g1: float, g0: float | None) -> str:
    """Le verdict pour un indicateur de flux (chiffre
    d'affaires…) : on juge la CROISSANCE, avec les deux
    années de variation quand elles existent — les 7 cas."""
    f1 = da._fmt(round(g1, 1))
    if abs(g1) < _STABLE:
        return (f"Stabilité : le {label} est quasi inchangé "
                f"({f1} %) — ni bon ni mauvais.")
    if g0 is None or abs(g0) < _STABLE:
        if g1 > 0:
            return (f"En croissance de {f1} % : positif — le {label} "
                    f"progresse par rapport à l'an passé.")
        return (f"En baisse de {da._fmt(round(abs(g1), 1))} % : "
                f"négatif — le {label} recule par rapport à l'an passé.")
    f0 = da._fmt(round(g0, 1))
    if g0 > 0 and g1 > 0:
        if g1 >= g0:
            return (f"Croissance qui accélère ({f0} % puis {f1} %) : "
                    f"bon signe pour le {label}.")
        return (f"Toujours en croissance ({f1} %), mais en "
                f"ralentissement (contre {f0} % l'an précédent) : "
                f"positif, avec un élan réduit.")
    if g0 > 0 and g1 < 0:
        return (f"Retournement : après +{f0} %, le {label} baisse de "
                f"{da._fmt(round(abs(g1), 1))} % — mauvais signe.")
    if g0 < 0 and g1 > 0:
        return (f"Retour à la croissance ({f1} %) après une baisse "
                f"({f0} %) : bon signe pour le {label}.")
    # g0 < 0 et g1 < 0 : le cas d'Omar.
    if abs(g1) < abs(g0):
        return (f"Toujours en baisse ({f1} %) : mauvais résultat — "
                f"la baisse ralentit seulement (contre {f0} % l'an "
                f"précédent). Moins mauvais, pas bon.")
    return (f"Baisse qui s'aggrave ({f0} % puis {f1} %) : mauvais "
            f"résultat pour le {label}.")


def _sector_peers(company_normalized):
    """(secteur, [normalized des AUTRES sociétés du même
    secteur]) depuis les métadonnées du scraper — la même
    source que la liste des sociétés de la plateforme.
    (None, []) si le secteur est inconnu."""
    try:
        from extraction.build_index import load_scraper_meta
        meta = load_scraper_meta()
    except Exception:
        return None, []
    sector = None
    by_sector = {}
    for stem, m in meta.items():
        key = m.get("company_normalized", stem)
        sec = (m.get("sector") or "").strip()
        if key == company_normalized:
            sector = sec
        if sec:
            by_sector.setdefault(sec, set()).add(key)
    if not sector:
        return None, []
    return sector, sorted(by_sector.get(sector, set())
                          - {company_normalized})


def _sector_benchmark(db, company_normalized, metric, year):
    """Étape 49 — le repère secteur : la médiane des
    variations du même indicateur, la même année, chez les
    pairs du même secteur (croissances calculées par le
    programme, échelles connues et années non suspectes
    uniquement). Au moins 3 pairs, sinon on s'abstient —
    une médiane sur 1 ou 2 sociétés ne veut rien dire.
    Rend (secteur, médiane %, nombre de pairs) ou None."""
    import statistics

    from api.ratios import _suspect_years

    sector, peers = _sector_peers(company_normalized)
    if not sector or len(peers) < 3:
        return None
    growths = []
    for peer in peers:
        pco = (db.query(Company)
               .filter(Company.normalized_name == peer).first())
        if pco is None:
            continue
        rows = da._best_rows(db, pco, metric)
        r1, r0 = rows.get(year), rows.get(year - 1)
        if r1 is None or r0 is None:
            continue
        suspects = _suspect_years(rows)
        if year in suspects or (year - 1) in suspects:
            continue
        v1 = da._to_mad(r1.value, r1.unit)
        v0 = da._to_mad(r0.value, r0.unit)
        if v1 is None or v0 is None:
            continue
        g = _growth(v1, v0)
        if g is not None:
            growths.append(g)
    if len(growths) < 3:
        return None
    return sector, statistics.median(growths), len(growths)


def interpretation_answer(question, company_normalized, year=None,
                          metric_hint=None):
    """« Le résultat net de COSUMAR en 2022 est-il un bon
    résultat ? » -> les deux chiffres, la variation calculée
    et le verdict cadré par la règle du signe. Rend
    (texte, sources) ou None."""
    if not company_normalized:
        return None
    folded = _fold(question)
    if not any(marker in folded for marker in _EVAL_MARKERS):
        return None
    metric = normalize_metric_name(question) or metric_hint
    try:
        # Étape 55 : une question d'évaluation sur une MARGE
        # reçoit le double verdict (niveau + tendance) —
        # avant l'Étape 55, la couche des ratios servait le
        # pourcentage sec et cette couche ne voyait jamais la
        # question (voir _detect_margin).
        margin = _detect_margin(question)
        if margin is not None:
            if len(da._companies_in_question(question)) >= 2:
                return None  # comparaison : une autre couche
            return _build_margin(
                company_normalized, margin, da._wanted_year(year))
        if metric is None:
            return None
        return _build(company_normalized, metric, da._wanted_year(year))
    except Exception as exc:  # base éteinte, table absente, etc.
        print(f"[interprétation] indisponible ({type(exc).__name__}: {exc})")
        return None


def _build(company_normalized, metric, wanted):
    from api.ratios import _suspect_years

    db = SessionLocal()
    try:
        company = (
            db.query(Company)
            .filter(Company.normalized_name == company_normalized)
            .first()
        )
        if company is None:
            return None
        rows = da._best_rows(db, company, metric)
        if not rows:
            return None
        year = wanted if wanted is not None else max(rows)
        row1 = rows.get(year)
        row0 = rows.get(year - 1)
        if row1 is None or row0 is None:
            return None  # pas d'année précédente : pas de jugement
        suspects = _suspect_years(rows)
        if year in suspects or (year - 1) in suspects:
            return None  # unité suspecte : on ne juge pas
        v1 = da._to_mad(row1.value, row1.unit)
        v0 = da._to_mad(row0.value, row0.unit)
        if v1 is None or v0 is None:
            return None  # échelle inconnue : on s'abstient
        g1 = _growth(v1, v0)
        if g1 is None and v1 != 0:
            return None
        rowm1 = rows.get(year - 2)
        vm1 = da._to_mad(rowm1.value, rowm1.unit) if rowm1 else None
        g0 = _growth(v0, vm1) if vm1 is not None else None

        label = da._label_for(metric, row1.metric_name).lower()
        unit_label, divisor = da._display_unit([v0, v1])
        d1 = da._fmt(round(v1 / divisor, 1))
        d0 = da._fmt(round(v0 / divisor, 1))
        if metric in _RESULT_METRICS:
            verdict = _verdict_result(label, v1, g1)
        else:
            if g1 is None:
                return None
            verdict = _verdict_growth(label, g1, g0)
        bench = (_sector_benchmark(db, company_normalized, metric, year)
                 if g1 is not None else None)
        bench_line = ""
        if bench is not None:
            sector, median_g, n_peers = bench
            if g1 > median_g + 0.5:
                position = "au-dessus de la médiane de son secteur"
            elif g1 < median_g - 0.5:
                position = "en dessous de la médiane de son secteur"
            else:
                position = "en ligne avec la médiane de son secteur"
            bench_line = (
                f"- Repère secteur ({sector}) : médiane des pairs "
                f"à {da._fmt(round(median_g, 1))} % ({n_peers} sociétés) "
                f"— {company.name} est {position}.\n"
            )
        src1 = da._source_for(db, company, row1)
        src0 = da._source_for(db, company, row0)
        text = (
            f"**Interprétation — {label} de {company.name} en {year}** "
            f"(calculée par le programme)\n\n"
            f"- {year} : {d1} {unit_label}\n"
            f"- {year - 1} : {d0} {unit_label}\n"
            f"- Variation : {da._fmt(round(g1, 1)) if g1 is not None else '—'} %\n"
            f"{bench_line}\n"
            f"**Verdict : {verdict}**\n\n"
            f"Chiffres extraits des rapports annuels "
            f"(p.{src1['page']} et p.{src0['page']}) — base structurée. "
            f"Jugement descriptif du passé, pas un conseil "
            f"d'investissement."
        )
        return text, [src1, src0]
    finally:
        db.close()


# ── Étape 55 : le double verdict des marges ──────────────────
# Une marge (nette, brute, d'exploitation) ne se juge ni comme
# un montant — son signe seul ne dit pas si elle est bonne —
# ni comme une croissance : elle bouge en POINTS, pas en %.
# Le verdict est donc DOUBLE, et ses deux moitiés sont dites
# séparément, jamais fondues en un seul mot :
# 1. le NIVEAU — le signe d'abord (une marge négative est une
#    perte, quel que soit le secteur), puis la position par
#    rapport à la médiane du secteur la même année. Il
#    n'existe pas de seuil universel : 8 % est excellent dans
#    l'agroalimentaire et faible ailleurs — seul le secteur
#    situe le niveau, avec au moins 3 pairs (sinon on ne
#    situe pas) ;
# 2. la TENDANCE — la variation en points contre l'année
#    précédente, avec la discipline du signe de l'Étape 46 :
#    une marge qui remonte en restant négative s'améliore,
#    mais elle reste une perte.
# Avant cette étape, « la marge nette de X est-elle bonne ? »
# était servie par la couche des ratios (Étape 26) avec le
# pourcentage sec : aucun jugement. La détection des marges
# réutilise celle des ratios ; le calcul aussi (_ratio_value).

_LEVEL_TOLERANCE_PTS = 0.5  # écart à la médiane (points) pour situer
_TREND_STABLE_PTS = 0.1     # variation (points) sous laquelle : stable


def _detect_margin(question):
    """Le ratio « marge » demandé par la question (nette,
    brute ou d'exploitation), ou None — la détection est
    celle des ratios (Étape 26), restreinte aux marges."""
    from api.ratios import _detect_ratio

    detected = _detect_ratio(question)
    if detected is None:
        return None
    label, _nums, _dens, fmt = detected
    if fmt != "pct" or not label.startswith("Marge"):
        return None
    return detected


def _sector_margin_benchmark(db, company_normalized, num_c, den_c, year):
    """Étape 55 — le niveau du secteur : la médiane de la
    MÊME marge, la même année, chez les pairs du même
    secteur (au moins 3, années d'ingrédients non suspectes
    uniquement — même prudence que l'Étape 49). Rend
    (secteur, médiane en fraction, nombre de pairs) ou
    None."""
    import statistics

    from api.ratios import _operand_rows, _ratio_value, _suspect_years

    sector, peers = _sector_peers(company_normalized)
    if not sector or len(peers) < 3:
        return None
    values = []
    for peer in peers:
        pco = (db.query(Company)
               .filter(Company.normalized_name == peer).first())
        if pco is None:
            continue
        _n, num_rows = _operand_rows(db, pco, num_c)
        _d, den_rows = _operand_rows(db, pco, den_c)
        if year in (_suspect_years(num_rows) | _suspect_years(den_rows)):
            continue
        got = _ratio_value(db, pco, num_c, den_c, year)
        if got is not None:
            values.append(got[0])
    if len(values) < 3:
        return None
    return sector, statistics.median(values), len(values)


def _margin_level(m1, bench):
    """La moitié NIVEAU du double verdict (voir l'en-tête) :
    le signe d'abord, la position dans le secteur ensuite."""
    if m1 < 0:
        return "négatif — la marge est en perte, quel que soit le secteur"
    if m1 == 0:
        return "à l'équilibre — ni gain ni perte"
    if bench is None:
        return ("positif — pas assez de pairs pour situer ce "
                "niveau dans son secteur")
    _sector, median, _n = bench
    gap_pts = (m1 - median) * 100
    if gap_pts > _LEVEL_TOLERANCE_PTS:
        return "élevé pour son secteur"
    if gap_pts < -_LEVEL_TOLERANCE_PTS:
        return "faible pour son secteur"
    return "dans la norme de son secteur"


def _margin_trend(m1, m0):
    """La moitié TENDANCE du double verdict : la variation
    en points, avec la discipline du signe."""
    delta_pts = (m1 - m0) * 100
    f = da._fmt(round(abs(delta_pts), 1))
    if abs(delta_pts) < _TREND_STABLE_PTS:
        return "stable par rapport à l'an passé"
    if delta_pts > 0:
        if m1 < 0:
            return (f"en amélioration de {f} points, mais la "
                    f"marge reste négative")
        if m0 < 0:
            return (f"en retour positif (+{f} points) après une "
                    f"année négative")
        return f"en amélioration de {f} points"
    if m1 < 0:
        return f"en dégradation de {f} points — la perte s'aggrave"
    return f"en recul de {f} points"


def _build_margin(company_normalized, detected, wanted):
    """Le double verdict d'une marge pour une société et une
    année : les deux valeurs, la variation en points, le
    repère secteur du niveau, et le verdict en deux moitiés.
    None si un ingrédient manque, si l'année précédente
    n'existe pas (pas de tendance, pas de jugement) ou si
    une année d'ingrédient est suspecte."""
    from api.ratios import (
        _fmt_ratio,
        _operand_rows,
        _ratio_value,
        _suspect_years,
    )

    label, num_c, den_c, _fmt = detected
    db = SessionLocal()
    try:
        company = (
            db.query(Company)
            .filter(Company.normalized_name == company_normalized)
            .first()
        )
        if company is None:
            return None
        _n, num_rows = _operand_rows(db, company, num_c)
        _d, den_rows = _operand_rows(db, company, den_c)
        suspects = _suspect_years(num_rows) | _suspect_years(den_rows)
        common = sorted(set(num_rows) & set(den_rows))
        year = wanted if wanted is not None else (
            max(common) if common else None)
        if year is None or year in suspects or (year - 1) in suspects:
            return None
        got1 = _ratio_value(db, company, num_c, den_c, year)
        got0 = _ratio_value(db, company, num_c, den_c, year - 1)
        if got1 is None or got0 is None:
            return None
        m1, num1, den1 = got1
        m0, num0, den0 = got0
        bench = _sector_margin_benchmark(
            db, company_normalized, num_c, den_c, year)
        delta_pts = (m1 - m0) * 100
        level = _margin_level(m1, bench)
        trend = _margin_trend(m1, m0)
        bench_line = ""
        if bench is not None:
            sector, median, n_peers = bench
            bench_line = (
                f"- Repère secteur ({sector}) : médiane des pairs "
                f"à {_fmt_ratio(median, 'pct')} ({n_peers} sociétés).\n"
            )
        sources: list[dict] = []
        for row in (num1, den1, num0, den0):
            s = da._source_for(db, company, row)
            if s not in sources:
                sources.append(s)
        text = (
            f"**Interprétation — {label.lower()} de {company.name} "
            f"en {year}** (calculée par le programme)\n\n"
            f"- {year} : {_fmt_ratio(m1, 'pct')}\n"
            f"- {year - 1} : {_fmt_ratio(m0, 'pct')}\n"
            f"- Variation : {da._fmt(round(delta_pts, 1))} points\n"
            f"{bench_line}\n"
            f"**Verdict : niveau {level} ; tendance {trend}.**\n\n"
            f"Chiffres extraits des rapports annuels — base "
            f"structurée, ratios calculés par le programme. "
            f"Jugement descriptif du passé, pas un conseil "
            f"d'investissement."
        )
        return text, sources
    finally:
        db.close()
