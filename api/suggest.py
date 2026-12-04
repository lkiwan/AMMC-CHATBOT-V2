"""api/suggest.py — Le suggesteur intelligent de questions.

À QUOI ÇA SERT ?
----------------
Pendant que l'utilisateur tape sa question, ce module propose des
questions COMPLÈTES et bien formées, construites uniquement avec
des données réelles de la plateforme (sociétés indexées, leurs
années, les indicateurs du vocabulaire). Chaque suggestion est
donc, par construction, une question à laquelle le système sait
répondre. Aucun modèle de langage : rapide et gratuit.

COMMENT IL « COMPREND » LA FRAPPE ?
----------------------------------
1. La société : les mots tapés sont comparés aux noms des sociétés
   (mot exact, début de mot — « attij » trouve Attijariwafa — et
   même faute de frappe proche, via difflib). Un mot partagé par
   plusieurs sociétés (ex. « capital ») vaut peu : il ne désigne
   personne.
2. L'indicateur : les mots tapés sont comparés aux mots de
   repérage de chaque indicateur connu (« cap » → capital social,
   « tres » → trésorerie…). Le plus précis gagne.
3. L'année : un nombre de 4 chiffres dans le texte, sinon la
   dernière année disponible de la société.
4. L'intention spéciale : « bilan », « flux », « cpc » demandent
   un état complet ; « présente » demande la présentation.

Exemple : l'utilisateur tape « cih cap » → société CIH + début
d'indicateur capital → première suggestion :
« Quel est le capital social de CIH BANK en 2025 ? »

CONTEXTE DE LA BARRE LATÉRALE :
-------------------------------
- Si une société (et une année) est SÉLECTIONNÉE dans la barre
  latérale, les suggestions ne parlent que d'elle et de cette
  année-là — même si le texte nomme une autre société.
- Sinon, quand la question est générique (un indicateur sans
  société), les sociétés proposées sont tirées au HASARD parmi
  les indexées : la liste change à chaque fois au lieu de
  retomber toujours sur les mêmes.

LA CONTINUATION D'ABORD :
-------------------------
La première suggestion n'est pas une autre question : c'est le
texte de l'utilisateur COMPLÉTÉ — son dernier mot tronqué est
fini (« cosum » → « cosumar »), la phrase de l'indicateur est
complétée (« capital » → « capital social »), et la société et
l'année manquantes sont ajoutées à la fin. Les autres questions
proposées viennent ensuite.

QUE DES QUESTIONS RÉPONDABLES :
-------------------------------
Si l'appelant fournit ce que la base contient réellement
(available_metrics / available_statements : les triplets
(société, indicateur ou état, année) présents dans PostgreSQL),
le suggesteur ne propose QUE des questions auxquelles le système
sait répondre — jamais un « cours de l'action » (absent des
rapports), jamais un indicateur non extrait pour cette société
et cette année. Sans ces listes (base éteinte), il retombe sur
les années des rapports, comme avant.
"""

import difflib
import random
import re

from extraction.vocabulary import _fold

# Les indicateurs proposables : (nom normalisé, phrase affichée
# dans la question, mots de repérage pendant la frappe).
_METRICS: list[tuple[str, str, tuple[str, ...]]] = [
    ("share_capital", "le capital social", ("capital", "social")),
    ("net_banking_income", "le produit net bancaire", ("produit", "bancaire", "pnb")),
    ("revenue", "le chiffre d'affaires", ("chiffre", "affaires", "revenus", "ca")),
    ("net_income_group_share", "le résultat net part du groupe", ("rnpg",)),
    ("net_income", "le résultat net", ("resultat", "benefice")),
    ("total_assets", "le total de l'actif", ("actif",)),
    ("equity", "les capitaux propres", ("capitaux", "propres", "fonds")),
    ("cash", "la trésorerie", ("tresorerie", "liquidites")),
    ("debt", "la dette", ("dette", "endettement")),
    ("operating_income", "le résultat d'exploitation", ("exploitation", "rex")),
    ("ebitda", "l'EBITDA", ("ebitda", "ebe")),
]

# Les états complets demandables (même esprit que le mode tableau).
_STATEMENTS: list[tuple[str, str]] = [
    ("bilan", "le bilan"),
    ("flux", "le tableau de flux de trésorerie"),
    ("cpc", "le compte de produits et charges"),
]

# Correspondances phrase <-> nom normalisé / genre d'état, pour le
# filtre « questions répondables » (voir le docstring du module).
_PHRASE_TO_NORM = {phrase: norm for norm, phrase, _ in _METRICS}
_STATEMENT_KIND = {phrase: key for key, phrase in _STATEMENTS}

# Mots du vocabulaire des indicateurs : ils désignent un CHIFFRE,
# pas une société — même s'ils figurent dans un nom (« capital »
# dans ARADEI CAPITAL). Ils ne doivent donc pas « détecter » une
# société par correspondance exacte (Étape 39).
_METRIC_WORDS = {w for _, _, words in _METRICS for w in words} | {"bilan"}

# Mots-outils français : ils ne désignent aucune société, même
# comme début de mot — « de » ne doit pas valoir Delattre, ni
# « le » Levivier (Étape 40). C'est EUX qu'il fallait exclure,
# pas les préfixes de 2 lettres : dès 2 lettres tapées (« co »,
# « ci », « ce »), la société doit être devinée.
_STOPWORDS = {
    "a", "au", "aux", "ce", "cet", "cette", "chez", "dans", "de",
    "des", "du", "elle", "elles", "en", "est", "et", "il", "ils",
    "la", "le", "les", "leur", "leurs", "ma", "mes", "mon",
    "nous", "on", "par", "pour", "que", "quel", "quelle",
    "quelles", "quels", "qui", "sa", "sans", "ses", "son",
    "sous", "sur", "ta", "tes", "ton", "un", "une", "vers",
    "vous", "y",
}

# Mots qui annoncent une demande de présentation de la société.
_PRESENTATION_WORDS = {"presente", "presentation", "activite", "apercu", "decouvrir"}


def _de(name: str) -> str:
    """« de COSUMAR » mais « d'ATTIJARIWAFA » (élision)."""
    if name and name[0].upper() in "AEIOUÀÂÉÈÊH":
        return f"d'{name}"
    return f"de {name}"


def _latest_year(company: dict, wanted: str | None) -> str | None:
    years = [str(y) for y in company.get("years", [])]
    if not years:
        return wanted
    if wanted and wanted in years:
        return wanted
    return max(years)


def _company_scores(tokens: list[str], folded: str, companies: list[dict]) -> list[tuple[int, dict, bool]]:
    """Note chaque société selon les mots tapés (0 = aucun rapport).

    Le 3e élément dit si un mot tapé correspond EXACTEMENT à un
    mot du nom (même partagé) : c'est un signal de détection
    fort, même sous le seuil de points (Étape 39)."""
    # Fréquence de chaque mot de nom : un mot partagé par plusieurs
    # sociétés désigne mal (ex. « capital », « bank »).
    word_freq: dict[str, int] = {}
    per_company_words: list[set[str]] = []
    for c in companies:
        words = set(_fold(c.get("company", "")).split())
        words |= set(c.get("company_normalized", "").split("_"))
        per_company_words.append(words)
        for w in words:
            word_freq[w] = word_freq.get(w, 0) + 1

    scored: list[tuple[int, dict, bool]] = []
    # Texte long = une vraie question en cours : les mots-outils
    # n'y marquent pas de points. Texte court (1 à 3 mots) =
    # l'utilisateur commence à taper un nom : tout mot peut en
    # être le début (« ce » pour Centrale).
    long_text = len(tokens) >= 4
    for c, words in zip(companies, per_company_words):
        score = 0
        exact = False
        name_words = _fold(c.get("company", "")).split()
        if _fold(c.get("company", "")) and _fold(c.get("company", "")) in folded:
            score += 120  # le nom complet est tapé
        for t in tokens:
            if t in words:
                # Un mot d'indicateur (« capital ») ne détecte
                # pas, même exact : il désigne un chiffre.
                if t not in _METRIC_WORDS:
                    exact = True
                score += 100 if word_freq.get(t, 0) == 1 else 25
                if name_words and t == name_words[0] and t not in _METRIC_WORDS:
                    # Le mot tapé COMMENCE le nom (« centrale »
                    # pour Centrale Danone, pas pour la Banque
                    # Centrale Populaire) : +20, pour départager
                    # les mots partagés (Étape 39).
                    score += 20
            elif (
                len(t) >= 2
                and not (long_text and t in _STOPWORDS)
                and any(w.startswith(t) for w in words)
            ):
                # Début de mot, dès 2 lettres (« co » → COSUMAR,
                # « ci » → CIH) — les mots-outils sont exclus
                # ci-dessus, c'est ce qui protégeait mal avant
                # (Étape 38 avait monté le minimum à 3 lettres,
                # ce qui cassait la devinette à 2 lettres).
                score += 60  # début de mot : « attij », « cih »…
                if name_words and name_words[0].startswith(t):
                    # Le début tapé vise le PREMIER mot du nom :
                    # +20 (« ce » → Centrale Danone plutôt que la
                    # Banque Centrale Populaire).
                    score += 20
            elif len(t) >= 4 and difflib.get_close_matches(t, words, n=1, cutoff=0.8):
                score += 40  # faute de frappe proche
        if score:
            scored.append((score, c, exact))
    scored.sort(key=lambda s: (-s[0], s[1].get("company", "")))
    return scored


def _metric_match(tokens: list[str]) -> tuple[str, str] | None:
    """Le meilleur indicateur deviné depuis les mots tapés."""
    best: tuple[int, str, str] | None = None
    for norm, phrase, words in _METRICS:
        score = 0
        for w in words:
            if w in tokens:
                score += len(w)
            elif len(w) >= 4 and any(
                len(t) >= 3 and w.startswith(t) for t in tokens
            ):
                # Début de mot tapé (« cap »…) : points fixes, pour
                # ne pas favoriser le mot le plus long — « cap »
                # vise « capital » autant que « capitaux », et à
                # égalité l'ordre du tableau tranche (capital
                # social est premier).
                score += 5
        if score and (best is None or score > best[0]):
            best = (score, norm, phrase)
    if best is None:
        return None
    return best[1], best[2]


def _statement_match(tokens: list[str]) -> str | None:
    for key, phrase in _STATEMENTS:
        if key in tokens:
            return phrase
    return None


def _metric_core(phrase: str) -> str:
    """La phrase d'indicateur sans son article : « le capital
    social » -> « capital social », « l'EBITDA » -> « ebitda »."""
    core = _fold(phrase)
    for art in ("les ", "le ", "la ", "l "):
        if core.startswith(art):
            return core[len(art):]
    return core


def _build_completion(
    text: str,
    company: dict | None,
    metric: tuple[str, str] | None,
    year: str | None,
) -> str | None:
    """Continue le texte de l'utilisateur au lieu de proposer une
    autre question : mot tronqué fini, phrase d'indicateur
    complétée, société et année manquantes ajoutées, « ? » final.
    Exemple : « quel est le capital de cih en » devient
    « quel est le capital social de cih en 2025 ? »."""
    out = text.strip()
    if not out or company is None:
        return None
    tokens = re.findall(r"\b\w+\b", _fold(out))
    if not tokens:
        return None

    # 0) Étape 34 : année en cours de frappe (« en 20 »,
    #    « en 202 ») — on complète CE jeton au lieu d'ajouter une
    #    deuxième année plus loin (audit du 4 décembre 2026 : la
    #    suggestion devenait « … en 20 de COSUMAR en 2021 ? »).
    partial = re.search(r"\ben\s+(\d{1,3})\s*$", _fold(out))
    if partial:
        if year and year.startswith(partial.group(1)):
            out = re.sub(r"\d{1,3}\s*$", year, out)
        else:
            out = re.sub(r"\d{1,3}\s*$", "", out).rstrip()
        tokens = re.findall(r"\b\w+\b", _fold(out))

    # 1) Dernier mot tronqué -> mot complet (société ou indicateur).
    targets: list[str] = []
    if metric:
        targets += _metric_core(metric[1]).split()
    targets += _fold(company.get("company", "")).split()
    last = tokens[-1]
    if len(last) >= 3:
        for w in targets:
            if w != last and w.startswith(last):
                out = re.sub(r"\S+$", w, out)
                tokens = re.findall(r"\b\w+\b", _fold(out))
                break

    # 2) Phrase de l'indicateur complétée : capital -> capital social.
    if metric:
        words = _metric_core(metric[1]).split()
        if len(words) > 1 and words[1] not in tokens:
            if words[0] in tokens:
                out = re.sub(
                    rf"\b{re.escape(words[0])}\b",
                    f"{words[0]} {' '.join(words[1:])}",
                    out,
                    count=1,
                    flags=re.I,
                )
                tokens = re.findall(r"\b\w+\b", _fold(out))
            else:
                # Fragment de l'indicateur, même au milieu du
                # texte : « cap » -> « capital social ».
                frag = next(
                    (
                        t
                        for t in tokens
                        if len(t) >= 3
                        and t != words[0]
                        and words[0].startswith(t)
                    ),
                    None,
                )
                if frag:
                    out = re.sub(
                        rf"\b{re.escape(frag)}\b",
                        " ".join(words),
                        out,
                        count=1,
                        flags=re.I,
                    )
                    tokens = re.findall(r"\b\w+\b", _fold(out))

    # 3) Société absente -> ajoutée (avant un « en » final, pour
    #    garder « … de CIH BANK en 2025 » et non « en de CIH BANK » ;
    #    Étape 34 : aussi avant une année déjà complète).
    name = company.get("company", "")
    name_words = [w for w in _fold(name).split() if len(w) >= 3]
    if name and not any(w in tokens for w in name_words):
        year_tail = re.search(r"\s+en\s+(?:19|20)\d{2}\s*$", out)
        if year_tail:
            out = (out[:year_tail.start()] + f" {_de(name)}"
                   + out[year_tail.start():])
        elif tokens and tokens[-1] == "en":
            out = re.sub(r"\ben\s*$", "", out, flags=re.I).rstrip()
            out = f"{out} {_de(name)} en"
        else:
            out = f"{out} {_de(name)}"
        tokens = re.findall(r"\b\w+\b", _fold(out))

    # 4) Année absente -> ajoutée.
    if year and not re.search(r"\b(?:19|20)\d{2}\b", out):
        out += f" {year}" if tokens and tokens[-1] == "en" else f" en {year}"

    # 5) Ponctuation finale.
    out = out.rstrip()
    if not out.endswith("?"):
        out += " ?"
    return out


def suggest_questions(
    text: str,
    companies: list[dict],
    limit: int = 6,
    focus_company: str | None = None,
    focus_year: str | None = None,
    rng: random.Random | None = None,
    available_metrics: set[tuple[str, str, str]] | None = None,
    available_statements: set[tuple[str, str, str]] | None = None,
) -> list[str]:
    """Propose jusqu'à `limit` questions complètes à partir du
    texte en cours de frappe et des sociétés réellement indexées
    (même forme que la sortie de /api/companies).

    focus_company / focus_year : la sélection de la barre
    latérale. Si une société est sélectionnée, on ne propose
    qu'elle, et son année sélectionnée gagne sur celle du texte.
    Sans sélection, les sociétés des questions génériques sont
    tirées au hasard (rng injectable pour les tests)."""
    if not text or len(text.strip()) < 2 or not companies:
        return []
    if rng is None:
        rng = random.Random()
    if focus_company:
        focused = [
            c for c in companies
            if c.get("company_normalized") == focus_company
        ]
        if focused:
            companies = focused
    folded = _fold(text)
    tokens = re.findall(r"\b\w+\b", folded)
    year_match = re.search(r"\b(?:19|20)\d{2}\b", text)
    wanted_year = focus_year or (year_match.group(0) if year_match else None)

    ranked = _company_scores(tokens, folded, companies)
    # Seuil de détection : un mot partagé seul (ex. « capital »,
    # 25 points) ne « détecte » pas une société — sinon taper
    # « capital social » ne proposerait que les sociétés avec
    # Capital dans le nom. Étape 39 : un mot tapé qui EST un mot
    # du nom (correspondance exacte) détecte toujours — « centrale »
    # seul (25 points, partagé avec la Banque Centrale Populaire)
    # laissait Centrale Danone invisible.
    ranked = [r for r in ranked if r[0] >= 40 or r[2]]
    metric = _metric_match(tokens)
    statement = _statement_match(tokens)
    presentation = any(t in _PRESENTATION_WORDS for t in tokens)

    out: list[str] = []
    main_company: dict | None = None

    def add(q: str | None) -> None:
        if q and q not in out:
            out.append(q)

    def _avail_years(
        avail: set[tuple[str, str, str]] | None, company: dict, item: str | None
    ) -> set[str] | None:
        """Les années où (société, indicateur/état) existe vraiment
        dans la base ; None = pas de filtre (base inconnue)."""
        if avail is None or item is None:
            return None
        norm = company.get("company_normalized", "")
        return {y for (c, i, y) in avail if c == norm and i == item}

    def _pick_year(company: dict, avail_years: set[str] | None) -> str | None:
        if avail_years is None:
            return _latest_year(company, wanted_year)
        if wanted_year and str(wanted_year) in avail_years:
            return str(wanted_year)
        return max(avail_years) if avail_years else None

    def metric_q(company: dict, phrase: str) -> str | None:
        year = _pick_year(
            company,
            _avail_years(available_metrics, company, _PHRASE_TO_NORM.get(phrase)),
        )
        if year is None:
            return None
        return f"Quel est {phrase} {_de(company.get('company', ''))} en {year} ?"

    def statement_q(company: dict, phrase: str) -> str | None:
        year = _pick_year(
            company,
            _avail_years(available_statements, company, _STATEMENT_KIND.get(phrase)),
        )
        if year is None:
            return None
        return f"Donne-moi {phrase} {_de(company.get('company', ''))} en {year}"

    def presentation_q(company: dict) -> str:
        year = _latest_year(company, wanted_year)
        return (
            f"Présente-moi {company.get('company', '')} "
            f"à partir de son rapport {year}"
        )

    if ranked:
        primary = ranked[0][1]
        main_company = primary
        if presentation:
            add(presentation_q(primary))
        if metric:
            add(metric_q(primary, metric[1]))
        if statement:
            add(statement_q(primary, statement))
        if metric and not out:
            # Étape 38 : l'indicateur tapé n'existe pas pour
            # cette société — proposer un indicateur DISPONIBLE
            # de la même société, sinon sa présentation (toujours
            # répondable par le texte). Avant, la liste restait
            # vide : les suggestions « ne marchaient que pour
            # certaines entreprises ».
            # Pour une banque, l'équivalent du chiffre
            # d'affaires est le produit net bancaire : on
            # l'essaie en premier quand le CA tapé n'existe pas
            # (Étape 39, vu avec « chiffre affaires attij »).
            candidates = list(_METRICS)
            if metric[0] == "revenue":
                candidates.sort(
                    key=lambda m: 0 if m[0] == "net_banking_income" else 1)
            for norm2, phrase2, _w2 in candidates:
                if norm2 == metric[0]:
                    continue
                q2 = metric_q(primary, phrase2)
                if q2:
                    add(q2)
                    break
            if not out:
                add(presentation_q(primary))
        if not (presentation or metric or statement):
            # Société seule : les questions les plus utiles, selon
            # le secteur (une banque : le PNB d'abord).
            sector = _fold(primary.get("sector", ""))
            if "banque" in sector or "assurance" in sector:
                top = ["le produit net bancaire", "le résultat net", "le total de l'actif"]
            else:
                top = ["le chiffre d'affaires", "le résultat net", "le total de l'actif"]
            for phrase in top:
                add(metric_q(primary, phrase))
            add(statement_q(primary, "le bilan"))
            add(presentation_q(primary))
        # Une deuxième société devinée peut compléter la liste —
        # seulement si elle est presque aussi sûre que la première
        # (sinon « cap de cih » proposerait aussi Aradei Capital).
        if len(ranked) > 1 and metric and ranked[1][0] >= ranked[0][0] * 0.8:
            add(metric_q(ranked[1][1], metric[1]))
    elif metric:
        # Indicateur sans société : tirage au hasard parmi les
        # sociétés indexées — la liste varie au lieu de retomber
        # toujours sur les mêmes noms. Étape 38 : on parcourt
        # TOUTES les sociétés (dans un ordre mélangé) jusqu'à 3
        # questions répondables — avec un petit échantillon, une
        # société porteuse de l'indicateur pouvait ne jamais
        # être tirée et la liste restait vide.
        pool = rng.sample(companies, len(companies))
        main_company = pool[0] if pool else None
        added = 0
        for company in pool:
            before = len(out)
            add(metric_q(company, metric[1]))
            if len(out) > before:
                added += 1
                if added >= 3:
                    break
    elif statement:
        pool = rng.sample(companies, len(companies))
        main_company = pool[0] if pool else None
        added = 0
        for company in pool:
            before = len(out)
            add(statement_q(company, statement))
            if len(out) > before:
                added += 1
                if added >= 3:
                    break

    result = out[:limit]

    # La continuation du texte tapé, en première position : pas
    # une autre question, la sienne — complétée.
    if main_company is None and focus_company and companies:
        main_company = companies[0]
    if main_company is not None and (metric or statement or presentation):
        comp = None
        ft = _fold(text)
        for q in result:
            fq = _fold(q)
            if fq.startswith(ft) or ft in fq:
                comp = q  # une suggestion continue déjà le texte
                break
        if comp is None:
            # L'année de la continuation doit elle aussi être
            # répondable : si l'indicateur n'existe pas pour la
            # société principale, pas de continuation mensongère.
            if metric:
                comp_year = _pick_year(
                    main_company,
                    _avail_years(available_metrics, main_company, metric[0]),
                )
            elif statement:
                comp_year = _pick_year(
                    main_company,
                    _avail_years(
                        available_statements,
                        main_company,
                        _STATEMENT_KIND.get(statement),
                    ),
                )
            else:
                comp_year = _latest_year(main_company, wanted_year)
            if comp_year is not None:
                comp = _build_completion(
                    text,
                    main_company,
                    metric,
                    comp_year,
                )
        if comp and comp not in result and _fold(comp) != ft:
            result = [comp] + [r for r in result if r != comp][: limit - 1]
    return result
