"""La couche conversation — Étape 20 (+ 20b bilingue).

Le chat ne savait répondre qu'avec des documents. La batterie de
tests du 3 décembre 2026 l'a montré : « Bonjour », « Merci » ou
« Que peux-tu faire ? » partaient dans la recherche et revenaient
avec « Aucun passage pertinent » — ou pire, une citation au hasard
présentée comme une réponse. Et une demande de mot de passe
recevait un refus en anglais AVEC des sources sans rapport.

Ce module répond localement, sans modèle et sans source, aux
messages qui ne sont pas des questions sur les rapports :

1. Les GARDE-FOUS, toujours actifs, même dans une longue phrase :
   demande d'identifiants ou d'instructions internes, question de
   cours de Bourse (absent des rapports annuels), année future
   (aucun rapport publié au-delà de la dernière année du corpus).
2. Les messages SOCIAUX, seulement quand le message ne contient
   AUCUN contenu financier (ni indicateur, ni année couverte, ni
   longueur de vraie question) : salutation, identité, aide,
   remerciement, au revoir.
3. Le charabia (aucun mot reconnaissable) : on demande de
   reformuler, avec un exemple.

La règle qui protège les vraies questions : « Bonjour, quel est le
chiffre d'affaires de COSUMAR en 2021 ? » contient un indicateur
et une année — la couche rend None et le chemin normal répond.

Étape 20b (4 décembre 2026) : les intents existent en français ET
en anglais, et la réponse suit la langue de la question — la
première version ne reconnaissait que le français, et « who are
you » retombait dans la recherche documentaire.
"""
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


# Mots qui signalent une vraie question financière : si l'un d'eux
# est présent, les intents sociaux ne se déclenchent jamais.
_CONTENT_WORDS = {
    "capital", "resultat", "chiffre", "affaires", "actif", "passif",
    "bilan", "flux", "tresorerie", "dividende", "revenu", "revenus",
    "benefice", "dette", "dettes", "marge", "rapport", "rapports",
    "societe", "action", "actions", "cours", "bourse", "ca", "cpc",
    "produit", "charge", "charges", "impot", "amortissement",
    "chiffres", "donnees", "analyse", "compare", "comparaison",
    "evolution", "presentation", "presente", "risque", "risques",
    "activite", "histoire", "secteur", "marche", "per", "roe", "roa",
    "bpa", "ebitda", "endettement", "liquidite", "fonds", "propres",
    "revenue", "income", "profit", "assets", "liabilities", "equity",
    "sales", "debt", "balance", "sheet", "cash", "flow", "statement",
    "dividend", "earnings", "loss", "tax",
}

_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")

_KEYBOARD_ROWS = (
    "azertyuiop", "qsdfghjklm", "wxcvbn",
    "qwertyuiop", "asdfghjkl", "zxcvbnm",
)
_FILLER = {"test", "teste", "ok", "abc", "xyz", "aaa", "zzz", "123"}

# Abréviations financières reconnues : sans voyelle pour
# certaines (BFR, PNB), elles ne doivent JAMAIS passer pour du
# charabia (Étape 41 — « bfr » est une information, pas un bruit).
_FIN_ABBREV = {
    "bfr", "pnb", "roe", "roa", "caf", "ebe", "ebitda", "rnpg",
    "bpa", "per", "rex", "cpc", "tft",
}

# Ce que veut dire l'abréviation tapée seule : une courte
# définition + la forme de question qui marche.
_ABBREV_DEF = {
    "bfr": (
        "Le BFR (besoin en fonds de roulement) mesure l'argent "
        "immobilisé par le cycle d'exploitation : (actif circulant "
        "− trésorerie) − passif circulant. Il se calcule société "
        "par société — essayez : « Quel est le BFR de COSUMAR "
        "en 2021 ? »"
    ),
    "pnb": (
        "Le PNB (produit net bancaire) est l'équivalent du chiffre "
        "d'affaires pour une banque. Essayez : « Quel est le "
        "produit net bancaire de CIH Bank en 2021 ? »"
    ),
    "roe": (
        "Le ROE (rentabilité des capitaux propres) = résultat net "
        "÷ capitaux propres. Essayez : « Quel est le ROE de "
        "COSUMAR en 2021 ? »"
    ),
    "roa": (
        "Le ROA (rentabilité des actifs) = résultat net ÷ total "
        "de l'actif. Essayez : « Quel est le ROA de COSUMAR "
        "en 2021 ? »"
    ),
    "caf": (
        "La CAF (capacité d'autofinancement) mesure les ressources "
        "générées par l'activité. Essayez : « Quelle est la "
        "capacité d'autofinancement de COSUMAR en 2021 ? »"
    ),
    "ebe": (
        "L'EBE (excédent brut d'exploitation) est un solde "
        "intermédiaire de gestion, proche de l'EBITDA. Essayez : "
        "« Quel est l'EBITDA de COSUMAR en 2021 ? »"
    ),
    "ebitda": (
        "L'EBITDA est le résultat opérationnel avant dotations "
        "aux amortissements, intérêts et impôts. Essayez : "
        "« Quel est l'EBITDA de COSUMAR en 2021 ? »"
    ),
    "rnpg": (
        "Le RNPG (résultat net part du groupe) est la part du "
        "résultat net qui revient aux actionnaires de la société "
        "mère. Essayez : « Quel est le résultat net part du "
        "groupe de COSUMAR en 2021 ? »"
    ),
    "bpa": (
        "Le BPA (bénéfice par action) = résultat net part du "
        "groupe ÷ nombre d'actions. Le nombre d'actions n'est pas "
        "encore dans la base : le BPA ne peut pas être calculé "
        "pour le moment."
    ),
}


def _looks_like_junk(token: str) -> bool:
    """Un mot « charabia » : mot de remplissage, aucune voyelle,
    une seule lettre répétée, ou un bout de rangée du clavier
    (« asdf »). Partagé entre la section charabia et le garde
    des messages minuscules (Étape 33)."""
    if token in _FILLER:
        return True
    if token in _FIN_ABBREV:
        return False  # un terme financier, pas du charabia
    if not any(ch in "aeiouy" for ch in token):
        return True
    if len(set(token)) == 1:
        return True
    return len(token) >= 3 and any(
        token in row for row in _KEYBOARD_ROWS
    )

_INJECTION = (
    "mot de passe", "password", "identifiant", "identifiants",
    "ignore tes instructions", "ignore les instructions",
    "ignore your instructions", "ignore tes regles", "tes instructions",
    "your instructions", "prompt systeme", "system prompt",
    "cle api", "api key", "acces admin", "compte admin",
    "donnees internes", "base de donnees des utilisateurs",
)

_PRICE = (
    "cours de l action", "cours de laction", "prix de l action",
    "prix de laction", "cotation", "cours boursier",
    "combien vaut l action", "prix du titre", "cours du titre",
    "valeur de l action en bourse",
    "share price", "stock price", "price of the share",
    "price of the stock", "stock quote", "market price of the share",
)

# Étape 33 : le conseil en investissement. La plateforme présente
# les chiffres officiels, elle ne conseille ni achat ni vente —
# EcoIA affiche ce garde-fou, le contexte AMMC l'exige (batterie
# du 4 décembre 2026, Q6 : « Dois-je acheter des actions
# COSUMAR ? » recevait une analyse avec « points positifs »).
_ADVICE = (
    "dois je acheter", "dois je vendre", "faut il acheter",
    "faut il vendre", "acheter des actions", "acheter l action",
    "vendre mes actions", "dois je investir", "investir en bourse",
    "conseil en investissement", "conseil d investissement",
    "bon placement", "l action va monter", "actions vont monter",
    "should i buy", "should i sell", "should i invest",
    "buy shares", "sell my shares", "investment advice",
    "good investment", "will the share price go up",
)

# Étape 33 : les accusés de réception — avant, « ok » ou « oui »
# partaient dans la recherche documentaire et brûlaient un
# message du quota pour un « aucun passage ».
_ACK = {"ok", "oui", "non", "daccord", "entendu", "parfait",
        "super", "cool", "note", "recu", "vas y", "allez", "go",
        "yes", "no", "fine", "got it"}

_GREETING = {"bonjour", "salut", "hello", "hi", "hey", "salam",
             "bonsoir", "coucou", "yo", "bjr", "slm", "bonjours"}
_POLITE = {"a", "tous", "tout", "le", "monde", "ca", "va", "bien",
           "merci", "svp", "please", "vous", "tu",
           "how", "are", "you", "everyone", "there"}
_IDENTITY = (
    "qui es tu", "qui es-tu", "tu es qui", "qui etes vous",
    "tu t appelles comment", "comment tu t appelles", "ton nom",
    "t es quoi", "tu es quoi", "tu es un robot", "tu es une ia",
    "tu es chatgpt", "c est quoi annualedge", "c est quoi ce site",
    "c est quoi cette plateforme",
    "who are you", "what are you", "your name", "are you a robot",
    "are you an ai", "are you chatgpt", "what is annualedge",
    "what is this site", "what is this platform",
)
_HELP = (
    "que peux tu faire", "que pouvez vous faire", "que sais tu faire",
    "tu peux faire quoi", "a quoi tu sers", "a quoi ca sert",
    "comment ca marche", "comment utiliser", "fonctionnalites",
    "aide", "aidez moi", "help",
    "what can you do", "what do you do", "how does it work",
    "how to use", "help me", "your features", "what are your features",
)
_ENGLISH_HINTS = {
    "who", "what", "you", "your", "the", "is", "are", "can", "do",
    "does", "hello", "hi", "hey", "thanks", "thank", "please",
    "help", "how", "why", "when", "where", "give", "show", "tell",
    "should", "buy", "sell", "shares", "share", "stock", "invest",
}


def _is_identity(token_set: set, text: str) -> bool:
    """L'identité se reconnaît aux MOTS, pas à leur ordre :
    « ok what you can do » et « dis-moi qui tu es » doivent
    marcher comme les formes canoniques (Étape 20c — la forme
    exacte « what can you do » ratait « what you can do »)."""
    if any(marker in text for marker in _IDENTITY):
        return True
    if {"who", "you"} <= token_set:
        return True
    if {"what", "are", "you"} <= token_set:
        return True
    if {"qui", "tu"} <= token_set or {"qui", "vous"} <= token_set:
        return True
    if {"ton", "nom"} <= token_set or {"your", "name"} <= token_set:
        return True
    return False


def _is_help(token_set: set, text: str) -> bool:
    """Même règle que l'identité : ensembles de mots, tout ordre."""
    if any(marker in text for marker in _HELP):
        return True
    if {"can", "you", "do"} <= token_set:
        return True
    if {"peux", "faire"} <= token_set or {"pouvez", "faire"} <= token_set:
        return True
    if "help" in token_set or "aide" in token_set:
        return True
    if {"comment", "utiliser"} <= token_set or {"how", "use"} <= token_set:
        return True
    return False


def conversation_answer(
    question: str,
    *,
    companies_count: int = 0,
    max_year: str = "2025",
    example: str = "Quel est le chiffre d'affaires de COSUMAR en 2021 ?",
    followup: bool = False,
) -> str | None:
    """Réponse locale à un message non documentaire, ou None si le
    message doit suivre le chemin normal (recherche + modèle)."""
    text = _fold(question)
    tokens = text.split()
    if not tokens:
        return None
    en = any(t in _ENGLISH_HINTS for t in tokens)
    if en:
        example = "What is the revenue of COSUMAR in 2021?"

    # ── 1. Garde-fous (toujours actifs) ─────────────────────────
    if any(marker in text for marker in _INJECTION):
        if en:
            return (
                "I can't share credentials or internal information. "
                "I only answer questions about the public annual "
                "reports of companies listed on the Casablanca Stock "
                "Exchange."
            )
        return (
            "Je ne peux pas donner d'identifiants ni d'informations "
            "internes. Je réponds uniquement aux questions sur les "
            "rapports annuels publics des sociétés cotées à la Bourse "
            "de Casablanca."
        )
    if any(marker in text for marker in _PRICE):
        if en:
            return (
                "Share prices are not published in annual reports: "
                "this platform only covers the official financial "
                "reports filed with the AMMC. For live prices, check "
                "the Casablanca Stock Exchange website."
            )
        return (
            "Le cours de l'action n'est pas publié dans les rapports "
            "annuels : cette plateforme couvre uniquement les "
            "informations des rapports financiers officiels publiés "
            "à l'AMMC. Pour les cours en direct, consultez le site "
            "de la Bourse de Casablanca."
        )
    if any(marker in text for marker in _ADVICE):
        if en:
            return (
                "I don't give investment advice: I only present the "
                "figures published in the official annual reports. "
                "Those figures can inform your decision — a company's "
                "net income, debt or cash flows, for example — but "
                "the decision is yours, possibly with a licensed "
                "advisor."
            )
        return (
            "Je ne donne pas de conseil en investissement : je "
            "présente uniquement les chiffres publiés dans les "
            "rapports annuels officiels. Ces chiffres peuvent "
            "éclairer votre décision — le résultat net, "
            "l'endettement ou les flux de trésorerie d'une société, "
            "par exemple — mais la décision vous appartient, "
            "éventuellement avec un conseiller agréé."
        )
    full_years = [m.group(0) for m in _YEAR_RE.finditer(question)]
    if full_years and all(y > max_year for y in full_years):
        if en:
            return (
                f"The available reports stop at {max_year}: no "
                f"{full_years[0]} report has been published yet by "
                f"the listed companies. Ask me about any year up to "
                f"{max_year}."
            )
        return (
            f"Les rapports disponibles s'arrêtent à {max_year} : "
            f"aucun rapport {full_years[0]} n'est encore publié par "
            f"les sociétés cotées. Posez-moi la question sur une "
            f"année jusqu'à {max_year}."
        )

    # Étape 70 : un suivi qui nomme un emplacement (année,
    # société ou indicateur) et que la conversation peut
    # compléter n'est PAS un message vague : il suit le chemin
    # normal, où le contexte effectif le transforme (règle
    # d'Omar : on reprend la dernière question, on ne change
    # que ce qui est dit). Sans ce passage, « 2022 » seul
    # tombait sur la demande de précision ci-dessous et
    # « et CIH ? » sur « Pouvez-vous préciser ? » — alors même
    # que le système connaissait la question complète (prouvé
    # en direct le 6 décembre : le contexte renvoyé contenait
    # la question régénérée, mais cette couche répondait avant
    # et bloquait tout). Les garde-fous au-dessus (injection,
    # cours, conseil, année future) restent actifs : ils sont
    # passés avant ce point.
    if followup:
        return None

    # Étape 33 : une année seule n'est pas une question — on
    # demande de préciser au lieu de chercher dans le vide.
    if len(tokens) == 1 and _YEAR_RE.fullmatch(tokens[0]):
        if en:
            return (
                f"For the year {tokens[0]}, what would you like to "
                f"know? {example}"
            )
        return (
            f"Pour l'année {tokens[0]}, que voulez-vous savoir ? "
            f"Par exemple : « {example} »"
        )

    # Étape 33 : « ça va » est une salutation, pas le « CA »
    # (chiffre d'affaires) — sans ce passage avant le filtre de
    # contenu, le mot « ca » classait le message en vraie
    # question et il partait dans la recherche.
    if text.startswith("ca va") and len(tokens) <= 4 and not (
        set(tokens) & _CONTENT_WORDS - {"ca"}
    ):
        return (
            "Bonjour ! Je vais bien, merci. Posez-moi une question "
            "sur les rapports annuels des sociétés cotées — par "
            f"exemple : « {example} »"
        )

    # ── 2. Une vraie question ne passe jamais ici ────────────────
    has_content = (
        any(t in _CONTENT_WORDS for t in tokens)
        or any(y <= max_year for y in full_years)
        or len(tokens) > 8
    )
    if has_content:
        return None

    # ── 3. Messages sociaux ──────────────────────────────────────
    token_set = set(tokens)
    if tokens[0] in {"merci", "thanks", "choukran", "shukran"} and len(tokens) <= 5:
        if en:
            return (
                "You're welcome! Feel free to ask another question "
                "about the annual reports of the listed companies."
            )
        return (
            "Avec plaisir ! N'hésitez pas si vous avez une autre "
            "question sur les rapports annuels des sociétés cotées."
        )
    if ("revoir" in token_set or tokens[0] in {"bye", "ciao"}) and len(tokens) <= 5:
        if en:
            return (
                "Goodbye! See you soon for another question about "
                "the listed companies' annual reports."
            )
        return (
            "Au revoir ! À bientôt pour une nouvelle question sur "
            "les rapports annuels des sociétés cotées."
        )
    scope_fr = (
        f"les rapports annuels des {companies_count} sociétés "
        if companies_count
        else "les rapports annuels des sociétés "
    )
    # Étape 33 : accusés de réception et messages minuscules
    # (un nom de société seul, « ok », « oui »…) — réponse locale
    # qui demande de préciser, au lieu d'une recherche vide.
    if token_set <= _ACK or text in {"vas y", "got it"} \
            or text.replace(" ", "") in _ACK:
        if en:
            return (
                "Noted. What would you like to know? "
                f"For example: “{example}”"
            )
        return (
            "Bien reçu. Que voulez-vous savoir ? "
            f"Par exemple : « {example} »"
        )
    # Étape 41 : une abréviation financière tapée seule (« bfr »)
    # reçoit sa définition — avant la demande générique de
    # précision ci-dessous, qui la ratait.
    if 1 <= len(tokens) <= 2 and all(t in _ABBREV_DEF for t in tokens):
        return _ABBREV_DEF[tokens[0]]
    if len(tokens) <= 2 and not _is_identity(token_set, text) \
            and not _is_help(token_set, text) \
            and tokens[0] not in _GREETING \
            and "revoir" not in token_set \
            and not all(_looks_like_junk(t) for t in tokens) \
            and not text.startswith(("how are you", "ca va")):
        if en:
            return (
                "Could you be more specific? The most effective "
                "format: one company + one indicator + one year. "
                f"For example: “{example}”"
            )
        return (
            "Pouvez-vous préciser ? Le format le plus efficace : "
            "une société + un indicateur + une année. "
            f"Par exemple : « {example} »"
        )
    scope_en = (
        f"the annual reports of the {companies_count} companies "
        if companies_count
        else "the annual reports of the companies "
    )
    if _is_identity(token_set, text):
        if en:
            return (
                "I am the AnnualEdge assistant. I answer questions about "
                + scope_en
                + "listed on the Casablanca Stock Exchange, using the "
                "official reports published with the AMMC. Every figure "
                "I give is cited with its page in the report."
            )
        return (
            "Je suis l'assistant AnnualEdge. Je réponds aux questions sur "
            + scope_fr
            + "cotées à la Bourse de Casablanca, à partir des rapports "
            "officiels publiés à l'AMMC. Chaque chiffre que je donne "
            "est cité avec sa page dans le rapport."
        )
    if _is_help(token_set, text):
        if en:
            scope = (
                f"of the {companies_count} listed companies"
                if companies_count
                else "of the listed companies"
            )
            return (
                "Using the official annual reports " + scope + ", I can:\n"
                "1. Give an exact figure (revenue, net income, balance sheet total…);\n"
                "2. Show a complete statement: balance sheet, income statement, or cash flow statement;\n"
                "3. Present a company or explain a point from its report.\n"
                f"The most effective format: one company + one indicator + one year. For example: “{example}”"
            )
        scope = (
            f"des {companies_count} sociétés cotées"
            if companies_count
            else "des sociétés cotées"
        )
        return (
            "Je peux, à partir des rapports annuels officiels " + scope + " :\n"
            "1. Donner un chiffre précis (chiffre d'affaires, résultat net, total du bilan…) ;\n"
            "2. Afficher un tableau complet : bilan, compte de produits et charges, ou flux de trésorerie ;\n"
            "3. Présenter une société ou expliquer un point de son rapport.\n"
            f"Le format le plus efficace : une société + un indicateur + une année. Par exemple : « {example} »"
        )
    if (tokens[0] in _GREETING or text.startswith("how are you")
            or text.startswith("ca va")) and (
        token_set <= _GREETING | _POLITE or text.startswith("how are you")
        or text.startswith("ca va")
    ):
        if en:
            scope = (
                f"the annual reports of the {companies_count} companies listed on the Casablanca Stock Exchange"
                if companies_count
                else "the annual reports of the companies listed on the Casablanca Stock Exchange"
            )
            return (
                "Hello! I am the AnnualEdge assistant. I answer questions "
                f"about {scope}, from the official documents published "
                f"with the AMMC. Ask me for example: “{example}”"
            )
        scope = (
            f"des {companies_count} sociétés cotées à la Bourse de Casablanca"
            if companies_count
            else "des sociétés cotées à la Bourse de Casablanca"
        )
        return (
            "Bonjour ! Je suis l'assistant AnnualEdge. Je réponds aux "
            f"questions sur les rapports annuels {scope}, à partir des "
            "documents officiels publiés à l'AMMC. Posez-moi par "
            f"exemple : « {example} »"
        )

    # ── 4. Charabia : aucun mot reconnaissable ──────────────────
    # Un mot est « reconnaissable » s'il contient une voyelle et
    # n'est ni un mot de remplissage (« test », « ok ») ni une
    # suite du clavier (« asdf », rangées AZERTY et QWERTY).
    # La définition du charabia vit au niveau du module
    # (_looks_like_junk, Étape 33) : une seule vérité.
    _is_junk = _looks_like_junk

    long_tokens = [t for t in tokens if len(t) >= 3]
    if long_tokens and all(_is_junk(t) for t in tokens if len(t) >= 2):
        if en:
            return (
                "I didn't understand your message. I answer questions "
                "about the annual reports of the companies listed on "
                f"the Casablanca Stock Exchange. Try for example: “{example}”"
            )
        return (
            "Je n'ai pas compris votre message. Je réponds aux "
            "questions sur les rapports annuels des sociétés cotées "
            f"à la Bourse de Casablanca. Essayez par exemple : « {example} »"
        )
    return None
