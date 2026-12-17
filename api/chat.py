"""Le cerveau du chat — recherche dans l'index + réponse du modèle.

C'est le fichier le plus important du projet. Il contient :
1. SYSTEM — la consigne donnée au modèle (voir plus bas).
2. retrieve() — LA recherche dans ChromaDB. Elle est double :
   - recherche par le SENS (les vecteurs), avec des variantes de
     la question fabriquées par _expand (mots de bilan, d'action,
     d'ESG, l'année répétée) pour mieux pêcher ;
   - PLUS un coup de pouce par MOTS-CLÉS : tous les morceaux sont
     aussi notés sur les mots importants de la question (mots de
     4+ lettres hors mots vides, pondérés par leur longueur), et
     les meilleurs des deux mondes sont fusionnés.
   Les filtres (rapport, société, année, secteur) deviennent la
   clause « where » de ChromaDB, construite par _build_where.
   La société peut être devinée depuis la question (_resolve_company,
   grâce à un index d'alias construit depuis les métadonnées du
   scraper : « iam » ou « bcp » suffisent), et l'année aussi.
3. build_messages() — le colis pour le modèle : la consigne,
   l'historique (limité par HISTORY_LIMIT), puis le contexte —
   chaque passage étiqueté [SOCIÉTÉ ANNÉE · p.X] et tronqué à
   1 500 caractères — et la question.
4. answer() / answer_stream() / answer_stream_tokens() — l'appel
   au modèle (température 0,2, 600 tokens max) : réponse complète,
   réponse en un bloc après génération, ou mot à mot (streaming).
   Si le modèle est injoignable, _offline_answer rend quand même
   les passages trouvés, en le disant clairement.
   _dedup protège d'un défaut connu : une réponse répétée deux
   fois à l'identique est coupée en deux.
5. LE MODE TABLEAU (api/statement_tables.py) : si la question
   demande un état complet (« donne-moi le tableau de flux de
   trésorerie de COSUMAR en 2021 »), la réponse vient des tables
   structurées de PostgreSQL, chiffres exacts, SANS passer par le
   modèle — un tableau ne tient pas dans des extraits de 1 500
   caractères aplatis. Ce détour est essayé en premier ; s'il ne
   rend rien, le chemin normal ci-dessus prend le relais.

Le corpus entier des morceaux est gardé en mémoire (corpus()) et
les métadonnées du scraper sont lues une fois puis mises en cache ;
invalidate() vide ces caches quand l'index change.

Bibliothèques : chromadb (l'index), openai (le client compatible
qui parle au modèle Groq), les réglages viennent de config.py.
"""
import json
import re
import unicodedata

import chromadb
from openai import OpenAI

from config import (CHROMA_DIR, CHUNKS_DIR, GLOBAL_COLLECTION, HISTORY_LIMIT,
                    LLM_API_KEY, LLM_BASE_URL, LLM_MODEL, TOP_K)

from api.statement_tables import detect_statement_kind, statement_answer
from api.direct_answers import comparison_answer, metric_answer
from api.presentation import presentation_answer
from api.interpretation import interpretation_answer
from api.ratios import bfr_answer, ratio_answer, ratio_comparison_answer
from api.conversation import conversation_answer
from api.glossary import definition_answer
from api.dividends import dividend_answer, detect_dividend
from api.human_answers import frame_trigger, human_answer


def _history_frame(history):
    """Étape 80 : le CADRE de la dernière question complète —
    ce qu'un suivi (« 2023 », « et lesieur ? ») doit reprendre
    en ne changeant que l'emplacement dit. Avant, seul
    l'indicateur simple comptait : après « bilan cosumar
    2024 », un « 2023 » nu recevait le guide générique, et
    après « marge nette cosumar 2024 », « et lesieur ? »
    aussi (batterie du 16 décembre) — un état ou un ratio
    n'est pas un indicateur du vocabulaire. Rend le mot
    déclencheur à réinjecter dans la question de suivi, ou
    None."""
    if not history:
        return None
    from api.ratios import _detect_bfr, _detect_ratio
    from extraction.vocabulary import (
        normalize_metric_name_fuzzy as normalize_metric_name,
    )

    for item in reversed(history):
        if not (isinstance(item, dict) and item.get("role") == "user"
                and item.get("content")):
            continue
        content = item["content"]
        # Étape 92 : le cadre humain d'abord — un classement
        # de dividende n'est pas un dividende simple, un
        # jugement n'est pas un indicateur, une comparaison
        # porte ses deux sociétés. Sans cela, « et en 2023 ? »
        # après « qui paie le plus de dividende ? » devenait
        # le dividende d'une seule société (CASH PLUS, lu
        # dans le mot « plus »), et « et managem ? » après
        # « wach cosumar mzyana ? » une demande de précision.
        human_frame = frame_trigger(
            content, named_count=len(_companies_in(content)))
        if human_frame is not None:
            return human_frame
        spec = detect_statement_kind(content)
        if spec is not None:
            return {"bilan": "bilan", "cpc": "cpc",
                    "flux": "flux de tresorerie"}[spec["kind"]]
        if detect_dividend(content):
            return "dividende"
        ratio = _detect_ratio(content)
        if ratio is not None:
            return ratio[0].split(" (")[0].lower()
        if _detect_bfr(content):
            return "bfr"
        metric = normalize_metric_name(content)
        if metric is not None:
            return _METRIC_QUESTION_LABELS.get(
                metric, metric.replace("_", " "))
    return None


def _followup_question(question: str, history) -> str:
    """Étape 80 : la question EFFECTIVE pour les couches
    déterministes. Si elle ne nomme ni état, ni ratio, ni
    BFR, ni dividende, ni indicateur, mais nomme une société
    ou une année, et que la conversation porte un cadre
    (voir _history_frame), on réinjecte le déclencheur du
    cadre : « 2023 » après « bilan cosumar 2024 » devient
    « 2023 bilan », « et lesieur ? » après « marge nette
    cosumar 2024 » devient « et lesieur ? marge nette ». La
    société et l'année effectives viennent déjà de
    _effective_context ; seul le TYPE de demande manquait."""
    from api.ratios import _detect_bfr, _detect_ratio
    from extraction.vocabulary import (
        normalize_metric_name_fuzzy as normalize_metric_name,
    )

    if (
        detect_statement_kind(question) is not None
        or detect_dividend(question)
        or _detect_ratio(question) is not None
        or _detect_bfr(question)
        or normalize_metric_name(question) is not None
        # Étape 92 : une intention humaine complète (« wach
        # managem mzyana ? ») ne reprend pas l'ancien cadre.
        or frame_trigger(
            question,
            named_count=len(_companies_in(question))) is not None
    ):
        return question
    if (
        _resolve_company(question, None) is None
        and _resolve_year(question, None) is None
    ):
        return question
    frame = _history_frame(history)
    if frame is None:
        return question
    return f"{question} {frame}"


def _is_followup(question: str, history) -> bool:
    """Étape 70 : ce message est-il un SUIVI que la conversation
    peut compléter ? Il faut les deux : (1) l'historique fournit
    un cadre — une question précédente avec société ET
    indicateur ; (2) le message nomme un emplacement à changer
    (une année, une société ou un indicateur). Une demande de
    définition (« c'est quoi le BFR ? ») n'est pas un suivi,
    même si elle nomme un indicateur."""
    if not history:
        return False
    folded = _fold(question)
    if any(marker in folded for marker in (
        "c'est quoi", "c est quoi", "que veut dire", "signifie",
        "definition", "what is", "meaning of",
    )):
        return False
    prev_company, _prev_year, prev_metric = _history_context(history)
    # Étape 80 : le cadre peut être un état, un ratio, un BFR
    # ou un dividende, pas seulement un indicateur simple.
    # Étape 92 : il peut aussi être humain (jugement,
    # classement, comparaison) et survivre à une réponse
    # frontière — « rn microsoft 2024 » puis « et cosumar ? »
    # reprend rn + 2024 même si la société d'origine est hors
    # périmètre (prev_company None). Un classement n'a pas de
    # société d'origine non plus.
    frame = _history_frame(history)
    if not (prev_metric or frame):
        return False
    if _resolve_year(question, None) is not None:
        return True
    if _resolve_company(question, None) is not None:
        return True
    # Étape 92 : l'indicateur seul (« bfr ? », « roe »,
    # « bilan ») est un emplacement à changer quand la
    # conversation porte une société ou un cadre — avant, le
    # BFR n'étant pas un indicateur du vocabulaire, « bfr ? »
    # après « rn cosumar 2024 » recevait la définition de
    # l'abréviation au lieu du BFR de COSUMAR 2024.
    from api.ratios import _detect_bfr, _detect_ratio
    from extraction.vocabulary import normalize_metric_name_fuzzy as normalize_metric_name

    if not (prev_company or frame):
        return False
    return (
        normalize_metric_name(question) is not None
        or _detect_bfr(question)
        or _detect_ratio(question) is not None
        or detect_statement_kind(question) is not None
        or detect_dividend(question)
        or frame_trigger(
            question,
            named_count=len(_companies_in(question))) is not None
    )


def _glossary_reply(question: str, history=None):
    """Étape 92 : le glossaire ne répond que sans contexte de
    société, ou sur marqueur de définition explicite (« c'est
    quoi le BFR ? » reste une définition même après « rn
    cosumar 2024 » ; « bfr ? » seul, avec COSUMAR 2024 en
    contexte, est le BFR de COSUMAR — la couche conversation
    et les ratios s'en chargent, pas une définition)."""
    folded = _fold(question)
    explicit = any(marker in folded for marker in (
        "c'est quoi", "c est quoi", "que signifie", "signifie",
        "definition", "veut dire", "qu'est ce", "qu est ce",
        "what is", "what does", "meaning of", "define",
    ))
    prev_company, _y, _m = _history_context(history)
    if prev_company and not explicit:
        return None
    return definition_answer(
        question,
        company_named=_resolve_company(question, None) is not None)


def _is_comparison_question(question: str) -> bool:
    """Étape 92 : deux sociétés nommées + intention de
    comparaison — la carte déterministe répond, le mode
    tableau d'une seule société ne doit pas la voler
    (« Compare le bilan de MANAGEM et de COSUMAR en 2024 »)."""
    return frame_trigger(
        question,
        named_count=len(_companies_in(question))) is not None \
        and len(_companies_in(question)) >= 2


def _conversation_reply(question: str, history=None) -> str | None:
    """Étape 20 : les messages qui ne sont pas des questions sur
    les rapports (salutation, aide, garde-fous) sont répondus
    localement — le périmètre (nombre de sociétés, dernière
    année) vient des métadonnées réelles du corpus."""
    meta = _get_scraper_meta()
    companies = {m.get("company_normalized") for m in meta.values()}
    years = _corpus_years(meta)
    return conversation_answer(
        question,
        companies_count=len([c for c in companies if c]),
        max_year=years[-1] if years else "2025",
        followup=_is_followup(question, history),
    )


def is_local_only(question: str, history=None) -> bool:
    """Étape 60 : vrai si la couche conversation répond SEULE à ce
    message (salutation, aide, identité, garde-fou…) — sans
    recherche et sans modèle. Ces messages ne doivent pas consommer
    le quota quotidien : un « bonjour » ne coûte rien à produire.
    Le prédicat appelle la même fonction que le vrai chemin, donc
    il ne peut pas diverger d'elle."""
    try:
        return _conversation_reply(question, history) is not None
    except Exception:
        return False

_YEAR_RE = re.compile(r"\b(20\d{2}|19\d{2})\b")
_META_STOP = {"du", "de", "la", "le", "les", "des", "au", "aux", "sa", "spa", "sca",
              "and", "of", "ex", "et", "al", "groupe", "group", "bank", "maroc",
              "capital", "holding"}

# Étape 69 : sigles boursiers usuels absents des noms affichés
# (pas de « (ATW) » dans « ATTIJARIWAFA BANK », pas de « (IAM) »
# dans « MAROC TELECOM ») — voir _build_company_index.
_KNOWN_SIGLES = {"atw": "attijariwafa_bank", "iam": "maroc_telecom"}

STOP = {"est", "les", "des", "une", "dans", "pour", "avec", "entre", "quel", "quelle",
        "quels", "quelles", "comment", "donner", "donne", "fait", "sont", "avoir",
        "leur", "vers", "depuis", "plus", "maroc", "lorsque", "compte", "rapport"}

_COMPANY_INDEX: dict[str, str] | None = None

SYSTEM = (
    "Tu es un analyste financier expert specialise dans les rapports annuels des societes "
    "cotees a la Bourse de Casablanca, supervisees par l'AMMC (Autorite Marocaine du Marche "
    "des Capitaux). Tu as acces aux rapports annuels de toutes les entreprises listees a "
    "l'AMMC, couvrant de multiples secteurs (Banques, Assurances, Immobilier, Telecom, etc.) "
    "et plusieurs annees.\n"
    "Reponds en francais, de facon precise et concrete, uniquement a partir du contexte "
    "fourni. Precise toujours le nom de la societe et l'annee du rapport source. "
    "Recopie les montants exactement comme dans le contexte. "
    "Cite la page du rapport entre parentheses, ex. (ATTIJARIWAFA_BANK_2024, p.8). "
    "Si l'information n'est pas dans le contexte, dis-le clairement et ne l'invente pas.\n"
    "Mise en forme : utilise du markdown propre. "
    "Pour toute serie de donnees repetitives (actionnaires, bilans, provisions, "
    "participations, comparaisons entre entreprises...), presente-la dans un TABLEAU "
    "markdown au format :\n"
    "| Colonne 1 | Colonne 2 |\n"
    "| --- | --- |\n"
    "| valeur | valeur |\n"
    "Pour un petit nombre d'elements, utilise une liste a puces. "
    "Un court titre en gras ou en titre de niveau 3 peut introduire chaque partie. "
    "Chiffres et unites sont conserves tels quels (montants en milliers de dirhams)."
    "Quand tu commentes une evolution ou un resultat : un chiffre negatif reste "
    "mauvais meme s il s ameliore (une baisse de 0,5 % apres une baisse de 1 % est "
    "une baisse qui ralentit, jamais un bon resultat) ; une perte qui diminue reste "
    "une perte. Distingue toujours le niveau (positif ou negatif) et la tendance "
    "(hausse ou baisse), sans jamais les confondre."
)

_corpus: list[dict] | None = None
_scraper_meta: dict | None = None
_client = None
_collection = None


def _get_scraper_meta() -> dict:
    global _scraper_meta
    if _scraper_meta is None:
        from extraction.build_index import load_scraper_meta
        _scraper_meta = load_scraper_meta()
    return _scraper_meta


def _report_url(report: str) -> str:
    return _get_scraper_meta().get(report, {}).get("document_url", "")


def corpus() -> list[dict]:
    global _corpus
    if _corpus is None:
        meta_map = _get_scraper_meta()
        # Secours d'appariement : si le nom du fichier de morceaux
        # ne correspond à aucune clé des métadonnées (ex. fichier
        # « cih_2021 » pour la clé « cih_bank_2021 »), on retrouve
        # la société par son nom normalisé, sans l'année. Sans ce
        # secours, company_normalized valait le nom du fichier et
        # la recherche filtrait la société entière hors des
        # résultats (« Aucun passage pertinent » pour CIH, OCP,
        # Maroc Telecom — batterie de tests du 3 décembre 2026).
        by_norm: dict[str, dict] = {}
        for m in meta_map.values():
            norm = m.get("company_normalized")
            if norm and norm not in by_norm:
                by_norm[norm] = m
        merged: list[dict] = []
        for f in sorted(CHUNKS_DIR.glob("*.json")):
            m = meta_map.get(f.stem)
            if m is None:
                # Le nom du fichier (« cih_2021 ») est plus court
                # que le nom normalisé (« cih_bank ») : on cherche
                # la métadonnée dont le nom correspond souplement.
                for norm, candidate in by_norm.items():
                    if _company_matches(f.stem, norm):
                        m = candidate
                        break
                else:
                    m = {}
            for c in json.loads(f.read_text(encoding="utf-8")):
                c.setdefault("report", f.stem)
                c.setdefault("company", m.get("company", ""))
                c.setdefault("company_normalized", m.get("company_normalized", f.stem))
                c.setdefault("year", m.get("year", ""))
                c.setdefault("sector", m.get("sector", ""))
                c.setdefault("url", m.get("document_url", ""))
                merged.append(c)
        _corpus = merged
    return _corpus


def _company_matches(chunk_company: str | None, wanted: str | None) -> bool:
    """Comparaison SOUPLE des noms de sociétés : les morceaux
    peuvent porter « cih_bank_2021 » (nom du rapport) quand la
    question résout « cih_bank ». On compare les ensembles de
    mots (sans l'année) : l'un doit contenir l'autre. « aradei
    capital » et « cdg capital » ne se confondent pas : aucun des
    deux ensembles ne contient l'autre."""
    if not wanted:
        return True
    if not chunk_company:
        return False

    def tokens(value: str) -> set[str]:
        return {
            t
            for t in re.split(r"[_\s\-]+", _fold(value))
            if t and not (len(t) == 4 and t.isdigit())
        }

    a, b = tokens(chunk_company), tokens(wanted)
    return bool(a) and bool(b) and (a <= b or b <= a)


def invalidate() -> None:
    global _corpus, _client, _collection
    _corpus = None
    _client = None
    _collection = None


def _build_company_index(meta_map: dict | None = None) -> dict[str, str]:
    """Construit la table alias -> société normalisée, depuis les
    métadonnées du scraper : chaque morceau du nom, les sigles
    entre parenthèses du nom affiché (BCP…), et ses mots de 4+
    lettres — en excluant les mots trop communs (_META_STOP).

    Règle de prudence : un alias qui désigne PLUSIEURS sociétés
    est ÉCARTÉ. Exemple vécu : « capital » pointait sur Aradei
    Capital, donc « Quel est le capital de CIH ? » partait chez
    Aradei. Mieux vaut ne pas deviner que deviner faux."""
    if meta_map is None:
        meta_map = _get_scraper_meta()
    candidates: dict[str, set[str]] = {}

    def _add(alias: str, norm: str) -> None:
        candidates.setdefault(alias, set()).add(norm)

    seen: set[str] = set()
    for stem, m in meta_map.items():
        norm = m.get("company_normalized", stem)
        if norm in seen:
            continue
        seen.add(norm)
        # Parts of the normalized slug
        for part in norm.split("_"):
            if len(part) >= 3 and part not in _META_STOP:
                _add(part, norm)
        # Parenthesized abbreviations in display name, e.g. "(BCP)"
        display = m.get("company", "")
        for abbr in re.findall(r'\(([A-Z]{2,})\)', display):
            _add(abbr.lower(), norm)
        # Words ≥4 from display name
        for word in re.split(r'[\s\-_()/]+', display):
            w = _fold(word)
            if len(w) >= 4 and w not in _META_STOP:
                _add(w, norm)
    # Étape 69 : les sigles boursiers usuels que les noms
    # affichés ne portent pas entre parenthèses — les
    # utilisateurs les tapent (« et ATW ? », « IAM »). Ils ne
    # s'appliquent que si la société existe dans les
    # métadonnées, et le filtre d'ambiguïté ci-dessous les
    # écarte s'ils désignent plusieurs sociétés.
    for sigle, norm in _KNOWN_SIGLES.items():
        if norm in seen:
            _add(sigle, norm)
    # Étape 81 : alias historiques et sigles usuels
    # (bmce → Bank of Africa, attijari, wafa → Wafa
    # Assurance et jamais Attijariwafa) — registre
    # api/company_aliases.py, même garde d'existence et
    # même filtre d'ambiguïté.
    from api.company_aliases import resolution_aliases

    for alias, norm in resolution_aliases().items():
        if norm in seen:
            _add(alias, norm)
    # Ne garder que les alias sans ambiguïté (une seule société).
    return {a: next(iter(ns)) for a, ns in candidates.items() if len(ns) == 1}


def _company_tokens(question: str) -> list[str]:
    """Les mots de la question qui peuvent nommer une société.
    Étape 92 : « plus » et « cash » seuls sont des mots
    communs (« qui paie le plus de dividende ? » partait chez
    CASH PLUS, « cash » veut dire trésorerie) — ils ne nomment
    CASH PLUS qu'accolés, « cash plus »."""
    tokens = re.findall(r'\b\w+\b', _fold(question))
    kept = []
    for i, token in enumerate(tokens):
        if token == "plus" and (i == 0 or tokens[i - 1] != "cash"):
            continue
        if token == "cash" and (
                i + 1 >= len(tokens) or tokens[i + 1] != "plus"):
            continue
        kept.append(token)
    return kept


def _resolve_company(question: str, company: str | None) -> str | None:
    """La société NOMMÉE dans la question gagne sur la sélection
    de la barre latérale ; la sélection ne sert que si la question
    ne nomme personne. (Vu en vrai : COSUMAR sélectionné, question
    « capital de CIH » — la réponse partait chez COSUMAR.)"""
    global _COMPANY_INDEX
    if _COMPANY_INDEX is None:
        _COMPANY_INDEX = _build_company_index()
    for token in _company_tokens(question):
        if token in _COMPANY_INDEX:
            return _COMPANY_INDEX[token]
    return company


def _history_context(history):
    """Étape 42/43 — la continuité de la conversation.

    Les couches de réponse (tableaux, ratios, réponses directes,
    recherche) ne lisent que la question en cours : un suivi
    comme « et en 2022 ? » ou « et son BFR ? » perdait la société
    et l'année des questions précédentes. On les récupère en
    remontant les questions de l'utilisateur, de la plus récente
    à la plus ancienne : la société, l'année et l'indicateur se
    trouvent indépendamment — « Et en 2022 ? » donne l'année,
    la question d'avant donne la société (Étape 43 : la v1 ne
    regardait QUE le dernier message, et « Et son résultat
    net ? » partait chez une autre société).
    Renvoie (société, année, indicateur normalisé ou None)."""
    if not history:
        return None, None, None
    from extraction.vocabulary import normalize_metric_name_fuzzy as normalize_metric_name

    comp = yr = metric = None
    for item in reversed(history):
        if not (isinstance(item, dict) and item.get("role") == "user"
                and item.get("content")):
            continue
        content = item["content"]
        if comp is None:
            comp = _resolve_company(content, None)
        if yr is None:
            found = _resolve_year(content, None)
            if isinstance(found, list):
                found = found[0] if found else None
            yr = found
        if metric is None:
            metric = normalize_metric_name(content)
        if comp is not None and yr is not None and metric is not None:
            break
    return comp, yr, metric


def _effective_context(question, company, year, history):
    """La société et l'année EFFECTIVES d'une question.

    Étape 69 — la priorité change, sur la règle d'Omar : « ce
    que je vois en haut est ce qui sera répondu ». Avant :
    (1) écrit, (2) hérité de la conversation, (3) sélection —
    donc après un changement de société dans la barre latérale,
    l'ANCIENNE société de la conversation gagnait sur la
    sélection (vu en vrai le 6 décembre : Wafa Assurance 2025
    sélectionnée, question « Chiffre d'affaires », réponse CIH
    Bank 2024 héritée du fil). Maintenant :
    (1) la société ÉCRITE dans la question gagne toujours ;
    (2) sinon la SÉLECTION gagne — et elle COUPE l'héritage
        d'une autre société (société et, par défaut, année) ;
    (3) l'héritage ne sert que sans sélection, ou pour les
        emplacements que ni l'écrit ni la sélection ne donnent.
    L'année suit la même logique : écrite d'abord ; pour une
    société nommée, l'année de la DERNIÈRE question (la règle de
    transformation : on ne change que ce qui est dit) ; pour la
    sélection, son année avant celle du fil.
    Renvoie aussi l'indicateur hérité (pour « Et pour CIH ? »
    après une question sur le résultat net)."""
    prev_company, prev_year, prev_metric = _history_context(history)
    written_company = _resolve_company(question, None)
    q_year = _resolve_year(question, None)
    if written_company:
        eff_company = written_company
        eff_year = q_year if q_year is not None else (prev_year or year)
    elif company:
        eff_company = company
        eff_year = q_year if q_year is not None else (year or prev_year)
    else:
        eff_company = prev_company
        eff_year = q_year if q_year is not None else (prev_year or year)
    return eff_company, eff_year, prev_metric


def _companies_in(question: str) -> set[str]:
    """Toutes les sociétés NOMMÉES dans la question (ensemble des
    normalisées) — sert à reconnaître une comparaison, là où
    _resolve_company ne rend que la première."""
    global _COMPANY_INDEX
    if _COMPANY_INDEX is None:
        _COMPANY_INDEX = _build_company_index()
    return {
        _COMPANY_INDEX[token]
        for token in _company_tokens(question)
        if token in _COMPANY_INDEX
    }


def _company_display_name(normalized: str | None) -> str | None:
    """Le nom affiché d'une société normalisée, depuis les
    métadonnées du scraper (la même source que l'index)."""
    if not normalized:
        return None
    for m in _get_scraper_meta().values():
        if m.get("company_normalized") == normalized:
            return m.get("company") or normalized
    return normalized


# Les libellés français des indicateurs, pour régénérer une
# question complète depuis ses emplacements (mêmes libellés que
# les tableaux d'états, api/statement_tables.py). Un indicateur
# absent d'ici ne régénère rien : pas de question fabriquée.
_METRIC_QUESTION_LABELS = {
    "revenue": "chiffre d'affaires",
    "net_income": "résultat net",
    "net_income_group_share": "résultat net part du groupe",
    "operating_income": "résultat d'exploitation",
    "total_assets": "total de l'actif",
    "total_liabilities": "total du passif",
    "equity": "capitaux propres",
    "cash": "trésorerie",
    "debt": "dette",
    "ebitda": "excédent brut d'exploitation",
    "gross_margin": "marge brute",
    "operating_cash_flow": "flux de trésorerie d'exploitation",
    "dividends": "dividendes",
    "dividend_per_share": "dividende par action",
}


def resolve_context(question, company, year, history):
    """Étape 69 — le contexte EFFECTIF d'une question, exposé au
    client dans la réponse : société (normalisée + nom affiché),
    année, indicateur, type, et la question complète réellement
    traitée quand un héritage a rempli un emplacement (un suivi
    « et CIH ? » devient « Quel est le résultat net de CIH Bank
    en 2024 ? »). Le client s'en sert pour afficher le vrai
    couple en haut et ranger l'échange dans la conversation du
    couple — le serveur décide, le client affiche."""
    from extraction.vocabulary import normalize_metric_name_fuzzy as normalize_metric_name

    eff_company, eff_year, eff_metric = _effective_context(
        question, company, year, history
    )
    years = eff_year if isinstance(eff_year, list) else [eff_year]
    named = _companies_in(question)
    q_year = _resolve_year(question, None)
    kind = (
        "comparison"
        if len(named) >= 2 or (isinstance(q_year, list) and len(q_year) >= 2)
        else "direct"
    )
    asked = None
    written_metric = normalize_metric_name(question)
    # L'indicateur du contexte : celui ÉCRIT dans la question
    # d'abord, l'hérité ensuite. (Vu à la vérification sur
    # données réelles : « et le résultat net ? » gardait
    # l'ancien indicateur hérité — la réponse, elle, lisait le
    # bon, mais le contexte exposé et la question régénérée
    # portaient le faux.)
    metric = written_metric or eff_metric
    complete = (
        _resolve_company(question, None) is not None
        and q_year is not None
        and written_metric is not None
    )
    if not complete and eff_company and metric and years and years[0]:
        label = _METRIC_QUESTION_LABELS.get(metric)
        name = _company_display_name(eff_company)
        if label and name:
            asked = f"Quel est le {label} de {name} en {years[0]} ?"
    # Étape 80 : un état demandé (ou repris par un suivi) fait
    # partie du contexte exposé — le client range l'échange
    # dans la conversation du couple et régénère la question.
    spec = detect_statement_kind(_followup_question(question, history))
    statement_kind = spec["kind"] if spec else None
    if asked is None and statement_kind and eff_company and years and years[0]:
        name = _company_display_name(eff_company)
        label = {"bilan": "le bilan", "cpc": "le compte de produits et charges",
                 "flux": "le tableau de flux de trésorerie"}[statement_kind]
        if name:
            asked = f"Donne-moi {label} de {name} en {years[0]}"
    return {
        "company": eff_company,
        "company_name": _company_display_name(eff_company),
        "year": str(years[0]) if years and years[0] else None,
        "metric": metric,
        "kind": kind,
        "statement": statement_kind,
        "asked_question": asked,
    }


def load_store() -> chromadb.Collection | None:
    global _client, _collection
    if _collection is not None:
        return _collection
    try:
        if _client is None:
            _client = chromadb.PersistentClient(path=str(CHROMA_DIR))
        _collection = _client.get_collection(GLOBAL_COLLECTION)
    except Exception:
        _collection = None
    return _collection


def warm_cache() -> None:
    try:
        collection = load_store()
        if collection is not None:
            collection.query(query_texts=["prechargement du modele"], n_results=1)
    except Exception:
        pass


def _expand(question: str) -> list[str]:
    q = question.lower()
    extra = []
    if "total" in q or "bilan" in q:
        extra.append("total actif passif resultat bilan notes chiffres consolide")
    if "action" in q:
        extra.append("resultat de base par action benefice titre nombre de titres")
    if any(k in q for k in ("decarbon", "décarbon", "engagements", "climat", "environnement", "esg")):
        extra.append("décarbonation engagements environnement entrepreneuriat derivés")
    # Re-issue query anchored to any year(s) mentioned to improve embedding recall
    years = _YEAR_RE.findall(question)
    if years:
        extra.append(question + " " + " ".join(years))
    return extra


def _fold(text: str) -> str:
    return unicodedata.normalize("NFD", text).encode("ascii", "ignore").decode().lower()


def _keyword_hits(doc: str, keywords: list[tuple[str, float]]) -> float:
    folded = _fold(doc)
    return sum(w for kw, w in keywords if kw in folded)


def _keywords(question: str) -> list[tuple[str, float]]:
    tokens = sorted({_fold(t) for t in question.split() if len(t) >= 4 and _fold(t) not in STOP})
    return [(t, max(1.0, len(t) / 3.0)) for t in tokens[:5]]


def _build_where(
    rapport: str | None,
    company: str | None,
    year: str | list[str] | None,
    sector: str | None,
) -> dict | None:
    conditions = []
    if rapport:
        conditions.append({"report": {"$eq": rapport}})
    if company:
        conditions.append({"company_normalized": {"$eq": company}})
    if year:
        if isinstance(year, list) and len(year) > 1:
            conditions.append({"year": {"$in": [str(y) for y in year]}})
        elif isinstance(year, list):
            conditions.append({"year": {"$eq": str(year[0])}})
        else:
            conditions.append({"year": {"$eq": str(year)}})
    if sector:
        conditions.append({"sector": {"$eq": sector}})
    if not conditions:
        return None
    if len(conditions) == 1:
        return conditions[0]
    return {"$and": conditions}


def retrieve(
    collection: chromadb.Collection,
    question: str,
    k: int = TOP_K,
    rapport: str | None = None,
    company: str | None = None,
    year: str | list[str] | None = None,
    sector: str | None = None,
) -> list[dict]:
    queries = [question] + _expand(question)
    where = _build_where(rapport, company, year, sector)

    # Fetch vector results including docs+metadata in one call (avoids N individual gets)
    vector_rank: dict[str, float] = {}
    vector_docs: dict[str, dict] = {}
    for q in queries:
        try:
            res = collection.query(
                query_texts=[q],
                n_results=k,
                where=where,
                include=["metadatas", "documents", "distances"],
            )
            for ident, dist, meta, doc in zip(
                res["ids"][0], res["distances"][0],
                res["metadatas"][0], res["documents"][0],
            ):
                if ident not in vector_rank or dist < vector_rank[ident]:
                    vector_rank[ident] = dist
                    vector_docs[ident] = {
                        "text": doc,
                        "page": meta.get("page", "?"),
                        "report": meta.get("report", "?"),
                        "company": meta.get("company", "?"),
                        "year": meta.get("year", ""),
                        "sector": meta.get("sector", ""),
                        "url": _report_url(meta.get("report", "?")),
                    }
        except Exception:
            pass

    # Échelle de secours (Étape 23) : le filtre strict par société
    # n'a rien donné — typiquement un écart de nommage entre les
    # métadonnées de l'index et la société résolue. On réessaie
    # SANS le filtre société, en ne gardant que les résultats dont
    # la société correspond souplement, plutôt que de répondre
    # « aucun passage » pour une société qui existe (CIH, OCP,
    # Maroc Telecom — batterie de tests du 3 décembre 2026).
    if not vector_rank and company:
        loose_where = _build_where(rapport, None, year, sector)
        for q in queries:
            try:
                res = collection.query(
                    query_texts=[q],
                    n_results=k,
                    where=loose_where,
                    include=["metadatas", "documents", "distances"],
                )
                for ident, dist, meta, doc in zip(
                    res["ids"][0], res["distances"][0],
                    res["metadatas"][0], res["documents"][0],
                ):
                    if not _company_matches(meta.get("company_normalized"), company):
                        continue
                    if ident not in vector_rank or dist < vector_rank[ident]:
                        vector_rank[ident] = dist
                        vector_docs[ident] = {
                            "text": doc,
                            "page": meta.get("page", "?"),
                            "report": meta.get("report", "?"),
                            "company": meta.get("company", "?"),
                            "year": meta.get("year", ""),
                            "sector": meta.get("sector", ""),
                            "url": _report_url(meta.get("report", "?")),
                        }
            except Exception:
                pass

    keywords = _keywords(question)
    # Normalize year filter for corpus scan
    _year_set: set[str] | None = None
    if year:
        _year_set = {str(y) for y in year} if isinstance(year, list) else {str(year)}

    boosted: list[tuple[float, float, dict]] = []
    if keywords:
        for c in corpus():
            if rapport and c.get("report") != rapport:
                continue
            if company and not _company_matches(c.get("company_normalized"), company):
                continue
            if _year_set and str(c.get("year", "")) not in _year_set:
                continue
            if sector and c.get("sector", "") != sector:
                continue
            score = _keyword_hits(c["text"], keywords)
            if score > 0:
                ident = f"{c.get('report', '?')}::{c['id']}"
                boosted.append((score, vector_rank.get(ident, 1e9), c))

    boosted.sort(key=lambda x: (-x[0], x[1]))
    ranked: list[dict] = [c for _, _, c in boosted[:k]]

    seen = {f"{c.get('report', '?')}::{c['id']}" for c in ranked}
    for ident in sorted(vector_rank, key=lambda i: vector_rank[i]):
        if len(ranked) >= k:
            break
        if ident in seen:
            continue
        if ident in vector_docs:
            ranked.append(vector_docs[ident])
            seen.add(ident)

    return [
        {
            "text": c["text"],
            "page": c["page"],
            "report": c.get("report", "?"),
            "company": c.get("company", "?"),
            "year": c.get("year", ""),
            "sector": c.get("sector", ""),
            "url": c.get("url", _report_url(c.get("report", "?"))),
        }
        for c in ranked
    ]


def build_messages(question: str, hits: list[dict], history: list[dict]) -> list[dict]:
    context = "\n\n".join(
        f"[{h.get('company', h['report'])} {h.get('year', '')} · p.{h['page']}]\n{h['text'][:1500]}"
        for h in hits
    )
    user = (
        f"CONTEXTE (extraits du rapport financier) :\n{context}\n\n"
        f"QUESTION : {question}\n\nReponds uniquement avec ce contexte."
    )
    messages = [{"role": "system", "content": SYSTEM}]
    messages.extend(history[-HISTORY_LIMIT * 2 :])
    messages.append({"role": "user", "content": user})
    return messages


def answer(
    question: str,
    history: list[dict],
    rapport: str | None = None,
    company: str | None = None,
    year: str | None = None,
    sector: str | None = None,
) -> tuple[str, list[str]]:
    full, sources = "", []
    for chunk, src in answer_stream(question, history, rapport, company, year, sector):
        full += chunk
        if src:
            sources = src
    return full, sources


def _resolve_year(
    question: str,
    year: str | None,
) -> str | list[str] | None:
    """L'année ÉCRITE dans la question gagne sur celle de la
    barre latérale ; la sélection ne sert que si la question
    n'écrit aucune année. Une seule année trouvée -> elle ;
    plusieurs -> la liste."""
    found = _YEAR_RE.findall(question)
    if found:
        unique = list(dict.fromkeys(found))  # preserve order, deduplicate
        return unique[0] if len(unique) == 1 else unique
    return year


def _sources(hits: list[dict]) -> list[dict]:
    by_page: dict[str, dict] = {}
    for h in hits:
        label = f"{h.get('company') or h.get('report', '?')}, p.{h['page']}"
        key = f"{h.get('report', '?')}::{h['page']}"
        by_page[key] = {
            "label": label,
            "page": h["page"],
            "report": h.get("report", "?"),
            "year": h.get("year", ""),
            "url": h.get("url", "") or _report_url(h.get("report", "?")),
        }
    return sorted(by_page.values(), key=lambda s: s["label"])


# Étape 28 — un refus du modèle ne doit pas porter de sources :
# la batterie pièges du 4 décembre 2026 a montré un refus pour
# Royal Air Maroc (hors corpus) décoré de pastilles AL Omrane,
# LYDEC et Mutandis. Quand le texte final est un refus, les
# sources sont retirées — elles ne prouvent rien.
_REFUSAL_MARKERS = (
    "n'est pas presente", "n'est pas present", "pas presente dans le contexte",
    "n'est pas mentionne", "n'apparait pas", "pas pu generer de reponse",
    "l'information demandee", "aucune donnee", "ne comporte pas",
    "ne mentionne pas", "is not present", "not mentioned",
    "no information", "not available in the provided",
    "n'est pas indique", "pas indique dans",
    # Étape 33 : formulations vues en direct le 4 décembre 2026
    # (batterie Q9/Q13) — le refus partait AVEC ses sources.
    "ne comporte aucune", "ne figurent pas", "ne figure pas",
    "aucune information", "aucune mention",
    "le contexte ne contient pas", "ne contient pas l'information",
    "pas disponible dans le contexte",
)


def _is_refusal(text: str) -> bool:
    folded = _fold(text or "")
    return any(marker in folded for marker in _REFUSAL_MARKERS)


def _resolve_sector(question: str, sector: str | None) -> str | None:
    """Étape 28 — question thématique (« Parle-moi des banques ») :
    si un mot distinctif d'un secteur du corpus apparaît dans la
    question, la recherche est filtrée sur ce secteur au lieu de
    pêcher dans tout le corpus. Les secteurs viennent des
    métadonnées réelles ; un mot doit appartenir à UN seul
    secteur pour compter."""
    if sector:
        return sector
    meta = _get_scraper_meta()
    sectors = {m.get("sector") for m in meta.values() if m.get("sector")}
    q_tokens = set(_fold(question).split())
    owners: dict[str, set[str]] = {}
    for name in sectors:
        for token in re.split(r"[_\s\-]+", _fold(name)):
            if len(token) >= 4:
                owners.setdefault(token, set()).add(name)
    for token in q_tokens:
        if token in owners and len(owners[token]) == 1:
            return next(iter(owners[token]))
    return None


def _corpus_years(meta) -> list[str]:
    """Étape 71 : les années du corpus qui comptent — celles
    avec au moins 5 rapports. Une ligne égarée (le « Taqa
    2026 » suspect, un seul rapport) ne doit pas déplacer la
    frontière du corpus : avant, le refus d'année future
    annonçait « les rapports disponibles s'arrêtent à 2026 »
    alors que le corpus réel s'arrête à 2025 (revérifié en
    direct le 16 décembre)."""
    from collections import Counter

    counts = Counter(
        str(m.get("year")) for m in meta.values() if m.get("year")
    )
    solid = sorted(y for y, n in counts.items() if n >= 5)
    return solid or sorted(counts)


# Mots capitalisés qui ne sont pas des sociétés : débuts de
# phrase, noms communs du domaine, sigles d'indicateurs, mois.
_UNKNOWN_STOP = {
    "quel", "quelle", "quels", "quelles", "qui", "donne", "donner",
    "comment", "pourquoi", "quand", "combien", "explique", "resume",
    "decris", "analyse", "affiche", "calcule", "estime", "cite",
    "nomme", "dis", "montre", "presente", "compare", "comparer",
    "parle", "liste",
    "merci", "bonjour", "societe", "groupe", "banque", "capital",
    "holding", "maroc", "bourse", "casablanca", "rapport", "annuel",
    "exercice", "etat", "bilan", "cpc", "flux", "bfr", "rn", "ca",
    "pnb", "ebe", "rex", "resultat", "chiffre", "affaires", "total",
    "actif", "passif", "mad", "dirhams", "millions", "milliards",
    "janvier", "fevrier", "mars", "avril", "mai", "juin", "juillet",
    "aout", "septembre", "octobre", "novembre", "decembre",
}


def _named_unknown_company(question: str) -> str | None:
    """Étape 71 : le nom propre inconnu nommé dans la question,
    ou None. Un mot capitalisé (ou en capitales) qui n'est ni
    une société du corpus, ni un mot d'indicateur, ni un mot
    courant — « GOOGLE », « Apple », « Tesla ». Sans ce
    contrôle, « résultat net de GOOGLE en 2024 » partait dans
    la recherche libre : 21 secondes, puis un refus citant
    OCP, BALIMA et IMMORENTE (revérifié en direct)."""
    global _COMPANY_INDEX
    if _COMPANY_INDEX is None:
        _COMPANY_INDEX = _build_company_index()
    from extraction.vocabulary import normalize_metric_name

    for raw in re.findall(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ0-9&.-]*", question):
        if len(raw) < 3 or not raw[0].isupper():
            continue
        folded = _fold(raw).strip(" .-")
        if not folded or folded in _UNKNOWN_STOP:
            continue
        if folded.split("-")[0] in _UNKNOWN_STOP:
            continue
        if folded in _COMPANY_INDEX:
            continue
        if normalize_metric_name(raw):
            continue
        return raw.strip(" .-")
    return None


# Mots qui occupent la place de l'indicateur ou de la
# grammaire dans une question télégraphique — jamais une
# société inconnue.
def _registry_words() -> set:
    from extraction.registry import FIELDS

    return {
        tok
        for field in FIELDS.values()
        for alias in field.aliases_question + (field.label_fr,)
        for tok in re.findall(r"[a-z0-9]+", _fold(alias))
    }


_TERSE_KNOWN_WORDS = _UNKNOWN_STOP | {
    "et", "en", "de", "du", "des", "la", "le", "les", "au", "aux",
    "pour", "par", "sur", "dans", "quel", "quelle", "est", "sont",
    "the", "of", "in", "for", "show", "me", "give", "what", "is",
    "marge", "nette", "brute", "exploitation", "roe", "roa", "roi",
    "levier", "endettement", "dividende", "dividendes", "dividend",
    "dps", "capitaux", "propres", "tresorerie", "dette", "capital",
    "social", "revenue", "income", "equity", "assets", "sheet",
    "balance", "statement", "cash", "flow", "net", "gross",
    "margin", "operating", "action", "annee", "exercice",
    # Étape 82 : les mots des champs du gabarit banque
    # (dépôts, crédits, coût, risque, provisions…) sont des
    # mots d'indicateur, jamais des sociétés inconnues. La
    # liste vient du registre : un champ ajouté y entre seul.
} | _registry_words()


def _terse_unknown_company(question: str) -> str | None:
    """Étape 80 : la société inconnue en MINUSCULES. La
    détection de l'Étape 71 exigeait une majuscule : « rn
    tesla 2024 » (batterie du 16 décembre) partait dans la
    recherche libre. Dans la forme télégraphique d'Omar
    (info + société + année), un mot inconnu à la place de
    la société EST une société inconnue. Même lecture pour
    « … de tesla en 2024 » dans une phrase complète. Les
    mots d'indicateur, sigles et mots-outils sont exclus ;
    une société connue anywhere annule (comparaison)."""
    global _COMPANY_INDEX
    if _COMPANY_INDEX is None:
        _COMPANY_INDEX = _build_company_index()
    if _resolve_company(question, None) is not None:
        return None
    folded = _fold(question)
    tokens = re.findall(r"[a-z][a-z0-9&.-]*", folded)
    year = _resolve_year(question, None)
    if year is None:
        return None
    from extraction.vocabulary import (
        normalize_metric_name_fuzzy as normalize_metric_name,
    )
    from api.ratios import _detect_bfr, _detect_ratio

    has_request = (
        normalize_metric_name(question) is not None
        or _detect_ratio(question) is not None
        or _detect_bfr(question)
        or detect_statement_kind(question) is not None
        or detect_dividend(question)
        # Étape 90 : « bilan microsoft 2024 » en minuscules.
        or any(re.search(rf"\b{w}\b", folded)
               for w in ("bilan", "cpc", "flux"))
    )
    if not has_request:
        return None
    candidates = []
    if len(tokens) <= 6:
        candidates = tokens
    else:
        # Phrase complète : le mot juste après « de » quand
        # une année suit (« résultat net de tesla en 2024 »).
        for i, tok in enumerate(tokens[:-1]):
            if tok == "de":
                candidates.append(tokens[i + 1])
    for tok in candidates:
        tok = tok.strip(" .-")
        if len(tok) < 3 or tok.isdigit():
            continue
        if tok in _TERSE_KNOWN_WORDS or tok in _COMPANY_INDEX:
            continue
        if tok.split("-")[0] in _TERSE_KNOWN_WORDS:
            continue
        return tok
    return None


def _unknown_company_answer(question: str):
    """Étape 71 : la société nommée n'est pas dans le corpus —
    réponse immédiate et honnête, sans recherche ni modèle.
    Ne se déclenche que si aucune société connue n'est écrite
    dans la question (une comparaison avec une société connue
    suit son chemin normal) et si la question porte un
    indicateur ou la forme télégraphique.

    Étape 81 : les sociétés hors périmètre CONNUES (OCP,
    Banque Populaire, Marjane — api/company_aliases.py)
    reçoivent leur réponse préparée, y compris pour une
    question de cotation sans indicateur (« wach ocp
    cotée ? »)."""
    from extraction.vocabulary import (
        normalize_metric_name_fuzzy as normalize_metric_name,
    )

    terse = len(question.split()) <= 6 and _resolve_year(question, None) is not None
    # Étape 90 : « Quel est le bilan de Microsoft en 2024 ? »
    # (8 mots, aucun marqueur de demande) échappait à la porte :
    # detect_statement_kind exige un marqueur sur les questions
    # longues. Un mot d'état nommé, ou un nom propre inconnu
    # avec une année, EST une demande de chiffre.
    folded_q = _fold(question)
    statement_word = any(
        re.search(rf"\b{w}\b", folded_q)
        for w in ("bilan", "cpc", "flux", "compte de produits",
                  "compte de resultat", "etat financier")
    )
    has_request = (
        normalize_metric_name(question) is not None
        or terse
        or detect_dividend(question)
        or detect_statement_kind(question) is not None
        or statement_word
        or (_named_unknown_company(question) is not None
            and _resolve_year(question, None) is not None)
    )
    from api.company_aliases import boundary_match

    # Étape 81 suite : la frontière se vérifie AVANT la société
    # connue — OCP est dans le corpus (émetteur obligataire
    # AMMC) mais n'est pas cotée en actions : « wach ocp
    # cotée ? » doit recevoir la réponse préparée, tandis
    # qu'une question de chiffre suit le chemin normal.
    boundary = boundary_match(question)
    known = _resolve_company(question, None) is not None
    if boundary is not None:
        listing_words = (
            "cotee", "cote", "bourse", "action", "actions",
            "investir", "investissement", "acheter", "nchri",
        )
        folded = _fold(question)
        listing_q = any(
            re.search(rf"\b{w}\b", folded) for w in listing_words
        )
        if listing_q or (has_request and not known):
            return (
                f"**{boundary.alias.upper() if len(boundary.alias) <= 4 else boundary.alias.title()}** : "
                f"{boundary.note_fr}. Posez-moi une question sur "
                f"une société cotée — par exemple : « Quel est le "
                f"résultat net de COSUMAR en 2024 ? »"
            ), []
    if known:
        return None
    unknown = _named_unknown_company(question) or _terse_unknown_company(question)
    if unknown is None:
        return None
    if not has_request:
        return None
    meta = _get_scraper_meta()
    companies = {
        m.get("company_normalized")
        for m in meta.values() if m.get("company_normalized")
    }
    text = (
        f"**{unknown}** ne fait pas partie des {len(companies)} "
        f"sociétés cotées à la Bourse de Casablanca couvertes par "
        f"AnnualEdge : je ne peux donc pas donner ses chiffres. "
        f"Posez-moi une question sur une société cotée — par "
        f"exemple : « Quel est le résultat net de COSUMAR en "
        f"2024 ? »"
    )
    return text, []


# Les adjectifs de secteur que les utilisateurs tapent, vers le
# nom du secteur dans le registre (le registre dit « Banques »,
# la question dit « bancaire »).
_SECTOR_ADJECTIVES = {
    "bancaire": "Banques",
    "bancaires": "Banques",
    "minier": "Mines",
    "miniere": "Mines",
    "miniers": "Mines",
    "agroalimentaire": "Agro alimentaire",
    # Étape 80 : pluriels et féminins — « entreprises
    # agroalimentaires » ratait la liste (batterie).
    "agroalimentaires": "Agro alimentaire",
    "minieres": "Mines",
    "immobilieres": "Sociétés immobilières et hôtelières",
    "hotelieres": "Sociétés immobilières et hôtelières",
    "hoteliere": "Sociétés immobilières et hôtelières",
    "metallurgiques": "Industrie métallurgique",
    "assurances": "Assurances et Courtage",
    "telecom": "Télécommunications et nouvelles technologies",
    "telecoms": "Télécommunications et nouvelles technologies",
    "immobilier": "Sociétés immobilières et hôtelières",
    "immobiliere": "Sociétés immobilières et hôtelières",
    "hotelier": "Sociétés immobilières et hôtelières",
    "metallurgie": "Industrie métallurgique",
    "metallurgique": "Industrie métallurgique",
    "assurance": "Assurances et Courtage",
}


def _sector_listing_answer(question: str):
    """Étape 71 : « Quelles sont les entreprises du secteur
    bancaire ? » — la liste vient du registre des rapports
    indexés, pas d'extraits au hasard (avant : le modèle
    citait trois rapports et composait la liste). Ne se
    déclenche que sur une vraie demande de liste ; une
    question thématique (« parle-moi des banques ») garde son
    chemin de recherche filtrée."""
    folded = _fold(question)
    # Étape 80 : « entreprises agroalimentaires » est une
    # demande de liste même sans « du secteur » — le mot
    # entreprises/sociétés + un adjectif de secteur suffit.
    # « parle-moi des banques » (thématique) ne porte ni l'un
    # ni l'autre : son chemin de recherche est préservé.
    tokens = [t.split("'")[-1].strip("?.,") for t in folded.split()]
    listing = any(w in folded for w in (
        "quelles", "liste", "entreprises du", "societes du",
        "entreprises dans", "societes dans", "qui sont les",
    )) or (
        any(t in ("entreprises", "societes") for t in tokens)
        and any(t in _SECTOR_ADJECTIVES for t in tokens)
    )
    if not listing:
        return None
    meta = _get_scraper_meta()
    sectors = {m.get("sector") for m in meta.values() if m.get("sector")}
    sector = None
    for token in folded.split():
        token = token.split("'")[-1].strip("?.,")
        if token in _SECTOR_ADJECTIVES and _SECTOR_ADJECTIVES[token] in sectors:
            sector = _SECTOR_ADJECTIVES[token]
            break
    if sector is None:
        sector = _resolve_sector(question, None)
    if sector is None or sector not in sectors:
        return None
    companies: dict[str, set[str]] = {}
    for m in meta.values():
        if m.get("sector") == sector and m.get("company"):
            companies.setdefault(m["company"], set()).add(str(m.get("year")))
    if not companies:
        return None
    lines = [f"### Sociétés du secteur {sector} ({len(companies)})", ""]
    for name in sorted(companies):
        years = sorted(y for y in companies[name] if y and y != "None")
        span = (
            f"{years[0]}–{years[-1]}" if len(years) > 1
            else (years[0] if years else "")
        )
        lines.append(f"- **{name}**" + (f" — rapports {span}" if span else ""))
    lines += ["", "Liste issue du registre des rapports indexés (AMMC)."]
    return "\n".join(lines), []


def _verified_hits(collection, question, rapport, company, year, sector):
    """Étape 27 — vérification avant refus (demande d'Omar, 4
    décembre 2026) : avant de répondre « pas trouvé », on
    revérifie si la question peut être répondue. Premier essai
    avec les filtres résolus ; si rien ET qu'aucune société n'est
    résolue (question thématique), second essai sans aucun
    filtre. Si une société est résolue, l'échelle de secours de
    l'Étape 23 a déjà tout essayé dans retrieve()."""
    hits = retrieve(
        collection, question, rapport=rapport, company=company,
        year=year, sector=sector,
    )
    if not hits and not company:
        hits = retrieve(collection, question)
    return hits


def _no_hit_guidance(company: str | None) -> str:
    """Le refus honnête et utile, à la place de la phrase sèche
    « L'information demandée n'est pas présente » : ce qui EXISTE
    réellement pour la société (années du corpus) et un exemple
    de question à laquelle la plateforme sait répondre."""
    meta = _get_scraper_meta()
    if company:
        rows = [
            m for m in meta.values()
            if m.get("company_normalized") == company
        ]
        if rows:
            name = rows[0].get("company") or company
            years = sorted(
                {str(m.get("year")) for m in rows if m.get("year")}
            )
            if years:
                span = (
                    years[0] if len(years) == 1
                    else f"{years[0]} à {years[-1]}"
                )
                return (
                    f"Je n'ai rien trouvé pour cette question dans "
                    f"les rapports de {name}. Les rapports "
                    f"disponibles pour {name} couvrent {span}. "
                    f"Essayez par exemple : « Quel est le chiffre "
                    f"d'affaires de {name} en {years[-1]} ? » ou "
                    "demandez un tableau complet : bilan, compte de "
                    "produits et charges, ou flux de trésorerie."
                )
    companies = {
        m.get("company_normalized")
        for m in meta.values() if m.get("company_normalized")
    }
    years = _corpus_years(meta)
    span = (
        f"{years[0]} à {years[-1]}" if len(years) > 1
        else (years[0] if years else "")
    )
    return (
        "Je n'ai rien trouvé pour cette question dans les rapports "
        f"disponibles ({len(companies)} sociétés, {span}). "
        "Précisez une société, un indicateur et une année — par "
        "exemple : « Quel est le résultat net de COSUMAR en 2021 ? »"
    )


def answer_stream(
    question: str,
    history: list[dict],
    rapport: str | None = None,
    company: str | None = None,
    year: str | None = None,
    sector: str | None = None,
):
    # Couche conversation (Étape 20) d'abord : salutations, aide
    # et garde-fous sont répondus localement, sans recherche.
    conv = _conversation_reply(question, history)
    if conv is not None:
        yield (conv, [])
        return

    # Étape 80 : les définitions (« c'est quoi le BFR ? »)
    # viennent du glossaire, jamais de la recherche — une
    # définition ne dépend d'aucun rapport (batterie : 0/4).
    glossary = _glossary_reply(question, history)
    if glossary is not None:
        yield glossary
        return

    # Mode tableau d'abord : un état complet demandé nommément est
    # servi depuis PostgreSQL, sans le modèle (voir le point 5).
    eff_company, eff_year, eff_metric = _effective_context(question, company, year, history)
    # Étape 71 : la liste d'un secteur et la société inconnue
    # nommée sont répondues depuis le registre, immédiatement —
    # jamais par la recherche libre et le modèle.
    registry = _sector_listing_answer(question) or _unknown_company_answer(question)
    if registry is not None:
        yield registry
        return
    # Étape 80 : un suivi nu (« 2023 », « et lesieur ? »)
    # reprend le cadre de la dernière question (état, ratio,
    # dividende…) — voir _followup_question.
    eff_question = _followup_question(question, history)
    # Étape 92 : une comparaison de deux sociétés ne passe
    # pas par le tableau d'une seule.
    table = None if _is_comparison_question(eff_question) else \
        statement_answer(eff_question, eff_company, eff_year)
    if table is not None:
        yield table
        return

    # Réponses directes (Étape 22) : une comparaison de deux
    # sociétés, ou un chiffre simple, lus dans la base structurée
    # — exacts, avec leur page, sans passer par le modèle.
    # Étape 26 d'abord : un ratio (marge nette, ROE…) est CALCULÉ
    # par le programme à partir de deux chiffres de la base —
    # jamais par le modèle. Étape 36 : la comparaison de ratios.
    # Étape 35 : si un ÉTAT est demandé mais absent de la base
    # (table is None), on ne sert pas un chiffre simple à la
    # place — le guide honnête plus bas répondra.
    # Étape 90 Phase 4 : intentions humaines (jugement,
    # classement, secteur, darija, frontières) — déterministe,
    # après le mode tableau, avant la chaîne directe.
    human = human_answer(
        eff_question, eff_company, eff_year,
        named_companies=_companies_in(eff_question))
    if human is not None:
        yield human
        return
    if detect_statement_kind(eff_question) is not None and table is None:
        direct = None
    else:
        direct = dividend_answer(
            eff_question, eff_company, eff_year
        ) or ratio_comparison_answer(
            eff_question, eff_year
        ) or interpretation_answer(
            eff_question, eff_company, eff_year, metric_hint=eff_metric
        ) or ratio_answer(
            eff_question, eff_company, eff_year
        ) or bfr_answer(
            eff_question, eff_company, eff_year
        ) or presentation_answer(
            eff_question, eff_company, eff_year
        ) or comparison_answer(eff_question, eff_year) or metric_answer(
            eff_question, eff_company, eff_year, metric_hint=eff_metric
        )
    if direct is not None:
        yield direct
        return

    collection = load_store()
    if collection is None:
        yield ("Index introuvable. Lancez d'abord : python main.py index", [])
        return

    effective_year = eff_year
    effective_company = eff_company
    effective_sector = sector if effective_company else _resolve_sector(question, sector)
    hits = _verified_hits(collection, question, rapport, effective_company, effective_year, effective_sector)
    if not hits:
        yield (_no_hit_guidance(effective_company), [])
        return

    sources = _sources(hits)
    client = OpenAI(api_key=LLM_API_KEY, base_url=LLM_BASE_URL, timeout=180.0)
    messages = build_messages(question, hits, history)
    try:
        reply = _completion_text(client, messages)
        if not reply.strip():
            yield ("Le modèle n'a pas pu générer de réponse pour cette question.", [])
            return
        # Étape 28 : un refus ne porte pas de sources.
        yield (_dedup(reply), [] if _is_refusal(reply) else sources)
    except Exception as exc:
        yield (_offline_answer(hits, exc), sources)


def answer_stream_tokens(
    question: str,
    history: list[dict],
    rapport: str | None = None,
    company: str | None = None,
    year: str | None = None,
    sector: str | None = None,
):
    """La version mot à mot : rend (morceau de texte, sources).
    Les sources sont None pendant le flux, et arrivent avec
    l'événement final — c'est elle qui fait l'effet « écrit en
    direct » sur le site."""
    # Couche conversation (Étape 20) d'abord, comme dans
    # answer_stream : réponse locale, aucune source.
    conv = _conversation_reply(question, history)
    if conv is not None:
        yield (conv, None)
        yield ("", [])
        return

    # Étape 80 : glossaire, comme dans answer_stream.
    glossary = _glossary_reply(question, history)
    if glossary is not None:
        text, sources = glossary
        yield (text, None)
        yield ("", sources)
        return

    # Mode tableau d'abord, comme dans answer_stream : le tableau
    # part en un seul morceau, puis les sources ferment le flux.
    eff_company, eff_year, eff_metric = _effective_context(question, company, year, history)
    # Étape 71 : même porte registre que la version simple.
    registry = _sector_listing_answer(question) or _unknown_company_answer(question)
    if registry is not None:
        text, sources = registry
        yield (text, None)
        yield ("", sources)
        return
    # Étape 80 : cadre de suivi, comme dans answer_stream.
    eff_question = _followup_question(question, history)
    # Étape 92 : une comparaison de deux sociétés ne passe
    # pas par le tableau d'une seule.
    table = None if _is_comparison_question(eff_question) else \
        statement_answer(eff_question, eff_company, eff_year)
    if table is not None:
        text, sources = table
        yield (text, None)
        yield ("", sources)
        return

    # Réponses directes (Étape 22), comme dans answer_stream.
    # Étape 26 : les ratios d'abord, comme dans answer_stream.
    # Étapes 35/36 : comme dans answer_stream.
    # Étape 90 Phase 4 : intentions humaines, comme dans
    # answer_stream.
    human = human_answer(
        eff_question, eff_company, eff_year,
        named_companies=_companies_in(eff_question))
    if human is not None:
        text, sources = human
        yield (text, None)
        yield ("", sources)
        return
    if detect_statement_kind(eff_question) is not None and table is None:
        direct = None
    else:
        direct = dividend_answer(
            eff_question, eff_company, eff_year
        ) or ratio_comparison_answer(
            eff_question, eff_year
        ) or interpretation_answer(
            eff_question, eff_company, eff_year, metric_hint=eff_metric
        ) or ratio_answer(
            eff_question, eff_company, eff_year
        ) or bfr_answer(
            eff_question, eff_company, eff_year
        ) or presentation_answer(
            eff_question, eff_company, eff_year
        ) or comparison_answer(eff_question, eff_year) or metric_answer(
            eff_question, eff_company, eff_year, metric_hint=eff_metric
        )
    if direct is not None:
        text, sources = direct
        yield (text, None)
        yield ("", sources)
        return

    collection = load_store()
    if collection is None:
        yield ("Index introuvable. Lancez d'abord : python main.py index", [])
        return

    effective_year = eff_year
    effective_company = eff_company
    effective_sector = sector if effective_company else _resolve_sector(question, sector)
    hits = _verified_hits(collection, question, rapport, effective_company, effective_year, effective_sector)
    if not hits:
        yield (_no_hit_guidance(effective_company), [])
        return

    sources = _sources(hits)
    client = OpenAI(api_key=LLM_API_KEY, base_url=LLM_BASE_URL, timeout=180.0)
    messages = build_messages(question, hits, history)
    try:
        full = yield from _stream_with_retry(client, messages)
        if not full.strip():
            yield ("Le modèle n'a pas pu générer de réponse pour cette question.", [])
        else:
            # Étape 28 : un refus ne porte pas de sources.
            yield ("", [] if _is_refusal(full) else sources)
    except Exception as exc:
        yield (_offline_answer(hits, exc), sources)


def _completion_text(client, messages) -> str:
    """Étape 53 — l'appel au modèle, avec UNE relance si la
    réponse revient VIDE.

    Cas réel (6 décembre 2026) : « presente moi cosumar en
    2024 » a échoué deux fois de suite avec « Le modèle n'a
    pas pu générer de réponse », alors que l'API répondait —
    le contenu revenait vide. Le modèle utilisé est un
    modèle de RAISONNEMENT : ses jetons de raisonnement
    interne comptent dans le même budget que la réponse
    (600 jetons) ; sur les questions dont le contexte
    récupéré est lourd, le raisonnement peut tout consommer
    et il ne reste rien à afficher. La relance part avec un
    budget doublé (1 200) : le raisonnement a la place de
    finir ET de répondre. Une seule relance — au-delà, on
    affiche l'échec comme avant."""
    for max_tokens in (600, 1200):
        response = client.chat.completions.create(
            model=LLM_MODEL, messages=messages,
            temperature=0.2, max_tokens=max_tokens,
        )
        if not response.choices or not response.choices[0].message:
            continue
        content = response.choices[0].message.content or ""
        if content.strip():
            return content
    return ""


def _stream_attempt(client, messages, max_tokens: int):
    """Un essai de flux : rend les morceaux (texte, None) au
    fil de l'eau et RETOURNE le texte complet assemblé."""
    stream = client.chat.completions.create(
        model=LLM_MODEL, messages=messages, temperature=0.2,
        max_tokens=max_tokens, stream=True,
    )
    full = ""
    for chunk in stream:
        delta = chunk.choices[0].delta.content if chunk.choices else None
        if delta:
            full += delta
            yield (delta, None)
    return full


def _stream_with_retry(client, messages):
    """Étape 53 — le flux du modèle, avec la même relance à
    budget doublé que _completion_text si le premier essai
    ne rend RIEN (aucun morceau n'a été émis : on peut
    repartir sans que l'utilisateur ait rien vu)."""
    full = yield from _stream_attempt(client, messages, 600)
    if not full.strip():
        full = yield from _stream_attempt(client, messages, 1200)
    return full


def _dedup(text: str) -> str:
    half = len(text) // 2
    if half >= 20 and text[:half] and text == text[:half] * 2:
        return text[:half]
    return text


def _offline_answer(hits: list[dict], exc: Exception) -> str:
    """Étape 85 — le modèle est injoignable ou saturé
    (rate-limit Groq vu en batterie Étape 83 : 18 réponses
    étaient des dumps bruts d'extraits collés, illisibles et
    trompeurs). On ne sert JAMAIS les chunks bruts : un
    message propre, en français, qui dit ce qui s'est passé,
    invite à réessayer, et propose une question précise que
    la base structurée sait traiter sans le modèle. Les
    sources récupérées restent attachées par l'appelant."""
    return (
        "**Le service de réponse est momentanément saturé.**\n\n"
        "Votre question a bien été reçue et les rapports "
        "pertinents ont été retrouvés (sources ci-dessous), "
        "mais le modèle qui rédige la réponse ne répond pas "
        "pour le moment. Réessayez dans une minute.\n\n"
        "En attendant, les questions chiffrées précises "
        "fonctionnent sans le modèle — par exemple : "
        "« chiffre d'affaires COSUMAR 2024 », "
        "« dividende IAM 2024 » ou « bilan ATW 2024 »."
    )

# Note V2 : l'ancien bloc de lancement direct importait un module
# « main » de la racine qui n'existe plus dans le projet ; ce fichier
# est une bibliothèque, utilisée par api/main.py.

    run_chat()