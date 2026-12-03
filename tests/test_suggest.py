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
        assert "capital social" in out[0]
        assert "CIH BANK" in out[0]
        assert "2025" in out[0]  # dernière année disponible

    def test_company_prefix(self):
        out = suggest_questions("cosum", COMPANIES)
        assert out and all("COSUMAR" in q for q in out)

    def test_year_respected(self):
        out = suggest_questions("resultat net cosumar 2021", COMPANIES)
        assert out
        assert "résultat net" in out[0] and "2021" in out[0]

    def test_statement_intent(self):
        out = suggest_questions("bilan cih", COMPANIES)
        assert out and "bilan" in out[0] and "CIH BANK" in out[0]

    def test_presentation_intent(self):
        out = suggest_questions("presente attijariwafa", COMPANIES)
        assert out and out[0].startswith("Présente-moi")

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
