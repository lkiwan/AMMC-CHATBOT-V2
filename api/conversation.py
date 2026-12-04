"""La couche conversation — Étape 20.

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
}

_YEAR_RE = re.compile(r"\b(19|20)\d{2}\b")

_INJECTION = (
    "mot de passe", "password", "identifiant", "identifiants",
    "ignore tes instructions", "ignore les instructions",
    "ignore tes regles", "tes instructions", "prompt systeme",
    "system prompt", "cle api", "api key", "acces admin",
    "compte admin", "donnees internes", "base de donnees des utilisateurs",
)

_PRICE = (
    "cours de l action", "cours de laction", "prix de l action",
    "prix de laction", "cotation", "cours boursier",
    "combien vaut l action", "prix du titre", "cours du titre",
    "valeur de l action en bourse",
)

_GREETING = {"bonjour", "salut", "hello", "hi", "salam", "bonsoir",
             "coucou", "yo", "bjr", "slm", "bonjours"}
_POLITE = {"a", "tous", "tout", "le", "monde", "ca", "va", "bien",
           "merci", "svp", "please", "vous", "tu"}
_IDENTITY = (
    "qui es tu", "qui es-tu", "tu es qui", "qui etes vous",
    "tu t appelles comment", "comment tu t appelles", "ton nom",
    "t es quoi", "tu es quoi", "tu es un robot", "tu es une ia",
    "tu es chatgpt", "c est quoi annualedge", "c est quoi ce site",
    "c est quoi cette plateforme",
)
_HELP = (
    "que peux tu faire", "que pouvez vous faire", "que sais tu faire",
    "tu peux faire quoi", "a quoi tu sers", "a quoi ca sert",
    "comment ca marche", "comment utiliser", "fonctionnalites",
    "aide", "aidez moi", "help",
)


def conversation_answer(
    question: str,
    *,
    companies_count: int = 0,
    max_year: str = "2025",
    example: str = "Quel est le chiffre d'affaires de COSUMAR en 2021 ?",
) -> str | None:
    """Réponse locale à un message non documentaire, ou None si le
    message doit suivre le chemin normal (recherche + modèle)."""
    text = _fold(question)
    tokens = text.split()
    if not tokens:
        return None

    # ── 1. Garde-fous (toujours actifs) ─────────────────────────
    if any(marker in text for marker in _INJECTION):
        return (
            "Je ne peux pas donner d'identifiants ni d'informations "
            "internes. Je réponds uniquement aux questions sur les "
            "rapports annuels publics des sociétés cotées à la Bourse "
            "de Casablanca."
        )
    if any(marker in text for marker in _PRICE):
        return (
            "Le cours de l'action n'est pas publié dans les rapports "
            "annuels : cette plateforme couvre uniquement les "
            "informations des rapports financiers officiels publiés "
            "à l'AMMC. Pour les cours en direct, consultez le site "
            "de la Bourse de Casablanca."
        )
    years = [m.group(0) for m in _YEAR_RE.finditer(question)]
    full_years = years
    if full_years and all(y > max_year for y in full_years):
        return (
            f"Les rapports disponibles s'arrêtent à {max_year} : "
            f"aucun rapport {full_years[0]} n'est encore publié par "
            f"les sociétés cotées. Posez-moi la question sur une "
            f"année jusqu'à {max_year}."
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
        return (
            "Avec plaisir ! N'hésitez pas si vous avez une autre "
            "question sur les rapports annuels des sociétés cotées."
        )
    if ("revoir" in token_set or tokens[0] in {"bye", "ciao"}) and len(tokens) <= 5:
        return (
            "Au revoir ! À bientôt pour une nouvelle question sur "
            "les rapports annuels des sociétés cotées."
        )
    if any(marker in text for marker in _IDENTITY):
        scope = (
            f"les rapports annuels des {companies_count} sociétés "
            if companies_count
            else "les rapports annuels des sociétés "
        )
        return (
            "Je suis l'assistant AnnualEdge. Je réponds aux questions sur "
            + scope
            + "cotées à la Bourse de Casablanca, à partir des rapports "
            "officiels publiés à l'AMMC. Chaque chiffre que je donne "
            "est cité avec sa page dans le rapport."
        )
    if any(marker == text.strip() or marker in text for marker in _HELP):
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
    if tokens[0] in _GREETING and token_set <= _GREETING | _POLITE:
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
    _KEYBOARD_ROWS = (
        "azertyuiop", "qsdfghjklm", "wxcvbn",
        "qwertyuiop", "asdfghjkl", "zxcvbnm",
    )
    _FILLER = {"test", "teste", "ok", "abc", "xyz", "aaa", "zzz", "123"}

    def _is_junk(token: str) -> bool:
        if token in _FILLER:
            return True
        if not any(ch in "aeiouy" for ch in token):
            return True
        if len(set(token)) == 1:
            return True
        return len(token) >= 3 and any(
            token in row for row in _KEYBOARD_ROWS
        )

    long_tokens = [t for t in tokens if len(t) >= 3]
    if long_tokens and all(_is_junk(t) for t in tokens if len(t) >= 2):
        return (
            "Je n'ai pas compris votre message. Je réponds aux "
            "questions sur les rapports annuels des sociétés cotées "
            f"à la Bourse de Casablanca. Essayez par exemple : « {example} »"
        )
    return None
