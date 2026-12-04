# Ce que ce fichier vérifie : le suggesteur intelligent construit
# des questions complètes et répondables à partir de la frappe —
# société devinée (mot exact, début de mot, faute proche),
# indicateur deviné, année respectée ou dernière disponible.
# Et le nouvel indicateur « capital social » du vocabulaire.

"""
Unit tests for api.suggest and the share_capital vocabulary entry.
"""
from api.suggest import suggest_questions
from extraction.vocabulary import normalize_metric_name

COMPANIES = [
    {"company": "CIH BANK", "company_normalized": "cih_bank",
     "sector": "Banques", "years": ["2025", "2024", "2021"]},
    {"company": "COSUMAR", "company_normalized": "cosumar",
     "sector": "Agroalimentaire", "years": ["2025", "2021"]},
    {"company": "ARADEI CAPITAL", "company_normalized": "aradei_capital",
     "sector": "Immobilier", "years": ["2021"]},
    {"company": "CDG CAPITAL", "company_normalized": "cdg_capital",
     "sector": "Finance", "years": ["2021"]},
    {"company": "ATTIJARIWAFA BANK", "company_normalized": "attijariwafa_bank",
     "sector": "Banques", "years": ["2025", "2021"]},
]


class TestSuggest:
    def test_company_and_metric_fragment(self):
        out = suggest_questions("quel est le cap de cih", COMPANIES)
        assert out
        # La question canonique complète est dans la liste…
        assert any(
            "capital social" in q and "CIH BANK" in q and "2025" in q
            for q in out
        )
        # …et la première est la continuation du texte tapé.
        assert out[0].lower().startswith("quel est le cap")
        assert "capital social" in out[0]

    def test_company_prefix(self):
        out = suggest_questions("cosum", COMPANIES)
        assert out and all("COSUMAR" in q for q in out)

    def test_year_respected(self):
        out = suggest_questions("resultat net cosumar 2021", COMPANIES)
        assert out
        assert "résultat net" in out[0] and "2021" in out[0]

    def test_statement_intent(self):
        out = suggest_questions("bilan cih", COMPANIES)
        assert any("bilan" in q and "CIH BANK" in q for q in out)

    def test_presentation_intent(self):
        out = suggest_questions("presente attijariwafa", COMPANIES)
        assert any(q.startswith("Présente-moi") for q in out)

    def test_bank_company_only_suggests_pnb_first(self):
        out = suggest_questions("cih", COMPANIES)
        assert out and "produit net bancaire" in out[0]

    def test_metric_without_company(self):
        out = suggest_questions("capital social", COMPANIES)
        assert out and all("capital social" in q for q in out)

    def test_focus_company_and_year_win(self):
        # Société sélectionnée dans la barre latérale : même si le
        # texte nomme COSUMAR, les suggestions ne parlent que de
        # CIH, et de l'année sélectionnée (2021).
        out = suggest_questions(
            "capital cosumar",
            COMPANIES,
            focus_company="cih_bank",
            focus_year="2021",
        )
        assert out
        assert all("CIH BANK" in q for q in out)
        assert all("2021" in q for q in out)

    def test_random_pool_is_deterministic_with_seed(self):
        import random

        a = suggest_questions("capital social", COMPANIES, rng=random.Random(42))
        b = suggest_questions("capital social", COMPANIES, rng=random.Random(42))
        assert a == b
        assert len(a) == 3  # trois sociétés tirées au hasard


class TestContinuation:
    """La première suggestion continue le texte tapé, elle ne le
    remplace pas par une autre question."""

    def test_continuation_completes_metric_company_year(self):
        out = suggest_questions("quel est le capital de cih en", COMPANIES)
        assert out
        first = out[0].lower()
        assert first.startswith("quel est le capital")
        assert "capital social" in first
        assert "2025" in first and first.rstrip().endswith("?")

    def test_continuation_finishes_truncated_word(self):
        out = suggest_questions("donne moi le bilan de cosum", COMPANIES)
        assert out
        assert "cosumar" in out[0].lower()
        assert "2025" in out[0]

    def test_continuation_with_focus_company(self):
        out = suggest_questions(
            "quel est le capital en",
            COMPANIES,
            focus_company="cih_bank",
            focus_year="2021",
        )
        assert out
        first = out[0]
        assert "CIH BANK" in first and "2021" in first
        assert "en de" not in first  # ordre naturel conservé

    def test_gibberish_and_short_input(self):
        assert suggest_questions("zz", COMPANIES) == []
        assert suggest_questions("c", COMPANIES) == []
        assert suggest_questions("", COMPANIES) == []


class TestShareCapitalVocabulary:
    def test_capital_social_label(self):
        assert normalize_metric_name("Capital social") == "share_capital"

    def test_capital_social_full_label(self):
        assert (
            normalize_metric_name("Capital social ou personnel")
            == "share_capital"
        )


class TestAnswerableOnly:
    """Avec la liste de ce que la base contient, le suggesteur ne
    propose que des questions répondables."""

    AVAIL_METRICS = {
        ("cosumar", "revenue", "2025"),
        ("cosumar", "revenue", "2021"),
        ("cih_bank", "share_capital", "2021"),
    }

    def test_metric_year_comes_from_availability(self):
        # CIH : le capital social n'existe qu'en 2021 -> la
        # suggestion vise 2021, pas l'année la plus récente (2025).
        out = suggest_questions(
            "cap de cih", COMPANIES, available_metrics=self.AVAIL_METRICS
        )
        assert out
        assert all("2021" in q for q in out)
        assert any("capital social" in q for q in out)

    def test_unavailable_metric_is_never_suggested(self):
        # Le résultat net n'est dans aucune disponibilité.
        out = suggest_questions(
            "resultat net", COMPANIES, available_metrics=self.AVAIL_METRICS
        )
        assert out == []

    def test_random_pool_skips_unavailable_companies(self):
        import random

        out = suggest_questions(
            "chiffre d'affaires",
            COMPANIES,
            rng=random.Random(7),
            available_metrics=self.AVAIL_METRICS,
        )
        assert out
        assert all("COSUMAR" in q for q in out)

    def test_statement_availability(self):
        avail = {("cosumar", "bilan", "2021")}
        out = suggest_questions(
            "bilan cosumar", COMPANIES, available_statements=avail
        )
        assert out and all("2021" in q for q in out)
        out2 = suggest_questions(
            "bilan cih", COMPANIES, available_statements=avail
        )
        assert out2 == []


class TestEtape34YearCompletion:
    """La complétion pendant la frappe d'une année : compléter
    le jeton en cours, jamais ajouter une deuxième année
    (audit du 4 décembre 2026)."""

    AVAIL = {("cosumar", "net_income", "2021")}

    def test_partial_year_completed(self):
        out = suggest_questions(
            "quel est le resultat net de cos en 20", COMPANIES,
            available_metrics=self.AVAIL)
        assert out
        first = out[0]
        assert "en 20 de" not in first
        assert first.count("2021") == 1
        assert "COSUMAR en 2021" in first

    def test_partial_year_202(self):
        out = suggest_questions(
            "quel est le resultat net de cos en 202", COMPANIES,
            available_metrics=self.AVAIL)
        assert out
        assert "en 202 de" not in out[0]
        assert "COSUMAR en 2021" in out[0]


class TestEtape38AllCompanies:
    """Étape 38 — les suggestions doivent marcher pour TOUTES
    les sociétés (demande d'Omar, 4 décembre 2026)."""

    COMPANIES = [
        {"company": "COSUMAR", "company_normalized": "cosumar",
         "sector": "Agro", "years": ["2025", "2021"]},
        {"company": "DLM (Delattre Levivier Maroc)",
         "company_normalized": "dlm", "sector": "Industrie",
         "years": ["2020"]},
        {"company": "CENTRALE DANONE",
         "company_normalized": "centrale_danone", "sector": "Agro",
         "years": ["2025", "2021"]},
    ]

    def test_cos_is_cosumar_not_dlm(self):
        # « de » et « le » ne doivent plus marquer de points pour
        # Delattre Levivier : « cos » désigne COSUMAR.
        avail = {("dlm", "net_income", "2020"),
                 ("cosumar", "net_income", "2021")}
        out = suggest_questions(
            "quel est le resultat net de cos", self.COMPANIES,
            available_metrics=avail)
        assert out and all("DLM" not in q for q in out)
        assert any("COSUMAR" in q for q in out)

    def test_unavailable_metric_falls_back_to_available(self):
        # Centrale Danone n'a que le CA en base : taper
        # « résultat net » doit proposer le CA de Centrale,
        # pas une liste vide.
        avail = {("centrale_danone", "revenue", "2021")}
        out = suggest_questions(
            "resultat net centrale", self.COMPANIES,
            available_metrics=avail)
        assert out
        assert any("CENTRALE DANONE" in q for q in out)

    def test_no_metric_at_all_falls_back_to_presentation(self):
        out = suggest_questions(
            "resultat net danone", self.COMPANIES,
            available_metrics=set())
        assert out
        assert any("Présente-moi CENTRALE DANONE" in q for q in out)

    def test_metric_search_covers_all_companies(self):
        # L'indicateur n'existe que pour la dernière société de
        # la liste : la recherche ne doit pas s'arrêter à un
        # échantillon de 6.
        import random
        companies = [
            {"company": f"SOCIETE {i}", "company_normalized": f"societe_{i}",
             "sector": "X", "years": ["2021"]}
            for i in range(10)
        ]
        avail = {("societe_9", "net_income", "2021")}
        out = suggest_questions(
            "quel est le resultat net", companies,
            rng=random.Random(42), available_metrics=avail)
        assert any("SOCIETE 9" in q for q in out)


class TestEtape39Detection:
    """Étape 39 — détection des sociétés à mot partagé et
    équivalent bancaire du chiffre d'affaires."""

    COMPANIES = [
        {"company": "CENTRALE DANONE",
         "company_normalized": "centrale_danone", "sector": "Agro",
         "years": ["2025", "2021"]},
        {"company": "BANQUE CENTRALE POPULAIRE",
         "company_normalized": "banque_centrale_populaire",
         "sector": "Banques", "years": ["2025", "2021"]},
        {"company": "ATTIJARIWAFA BANK",
         "company_normalized": "attijariwafa_bank",
         "sector": "Banques", "years": ["2025", "2021"]},
    ]

    def test_centrale_alone_detects_centrale_danone(self):
        # « centrale » est partagé (25 points) : avant l'Étape 39,
        # sous le seuil de 40, aucune société n'était détectée.
        # Le mot COMMENCE le nom de Centrale Danone : c'est elle
        # la principale, pas la Banque Centrale Populaire.
        avail = {("centrale_danone", "net_income", "2021"),
                 ("banque_centrale_populaire", "net_income", "2021")}
        out = suggest_questions(
            "resultat net centrale", self.COMPANIES,
            available_metrics=avail)
        assert out
        # out[0] peut être la continuation du texte tapé ; la
        # suggestion canonique doit nommer Centrale Danone, et
        # la Banque Centrale Populaire ne doit pas passer devant.
        assert any("CENTRALE DANONE" in q for q in out)
        assert not any("BANQUE CENTRALE" in q for q in out)

    def test_bank_revenue_falls_back_to_pnb(self):
        # « chiffre affaires attij » : une banque n'a pas de CA,
        # l'équivalent proposé doit être le PNB, pas les
        # capitaux propres.
        avail = {("attijariwafa_bank", "net_banking_income", "2025"),
                 ("attijariwafa_bank", "equity", "2025")}
        out = suggest_questions(
            "chiffre affaires attij", self.COMPANIES,
            available_metrics=avail)
        assert out
        assert any("produit net bancaire" in q for q in out)
        assert any("ATTIJARIWAFA" in q for q in out)


class TestEtape40TwoLetters:
    """Étape 40 — la devinette marche dès 2 lettres tapées,
    sans retomber dans le piège des mots-outils."""

    COMPANIES = [
        {"company": "COSUMAR", "company_normalized": "cosumar",
         "sector": "Agro", "years": ["2025", "2021"]},
        {"company": "CIH BANK", "company_normalized": "cih_bank",
         "sector": "Banques", "years": ["2025", "2021"]},
        {"company": "CENTRALE DANONE",
         "company_normalized": "centrale_danone", "sector": "Agro",
         "years": ["2025", "2021"]},
        {"company": "BANQUE CENTRALE POPULAIRE",
         "company_normalized": "banque_centrale_populaire",
         "sector": "Banques", "years": ["2025", "2021"]},
        {"company": "DLM (Delattre Levivier Maroc)",
         "company_normalized": "dlm", "sector": "Industrie",
         "years": ["2020"]},
    ]
    AVAIL = {("cosumar", "revenue", "2021"),
             ("cih_bank", "net_banking_income", "2021"),
             ("centrale_danone", "revenue", "2021"),
             ("banque_centrale_populaire", "net_banking_income", "2021"),
             ("dlm", "net_income", "2020")}

    def test_two_letters_cosumar(self):
        out = suggest_questions("co", self.COMPANIES,
                                available_metrics=self.AVAIL)
        assert out and any("COSUMAR" in q for q in out)

    def test_two_letters_cih(self):
        out = suggest_questions("ci", self.COMPANIES,
                                available_metrics=self.AVAIL)
        assert out and any("CIH" in q for q in out)

    def test_two_letters_centrale_is_danone(self):
        out = suggest_questions("ce", self.COMPANIES,
                                available_metrics=self.AVAIL)
        assert out and any("CENTRALE DANONE" in q for q in out)

    def test_function_words_alone_detect_nobody(self):
        # Que des mots-outils + un indicateur : aucune société
        # ne doit être DÉTECTÉE (DLM ne revient pas comme
        # société devinée — la branche aléatoire, elle, peut
        # proposer n'importe quelle société ayant l'indicateur).
        from api.suggest import _company_scores
        scores = _company_scores(
            ["quel", "est", "le", "resultat", "net", "de"],
            "quel est le resultat net de", self.COMPANIES)
        assert all(
            c["company_normalized"] != "dlm" for _, c, _ in scores)
