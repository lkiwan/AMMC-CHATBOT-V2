# Ce que ce fichier vérifie : les alias très courts ne capturent
# plus les mots qui les contiennent. Le cas réel : l'alias « is »
# (impôt sur les sociétés) se trouvait dans amortISsements,
# provISions, immobilISations — sur COSUMAR 2022 (p.90), la ligne
# « Dotations aux amortissements et provisions » était rangée en
# income_tax. Correctif : alias « is » retiré, et les sigles de
# 3 lettres ou moins (PNB, EBE, REX…) ne comptent que comme mot
# entier.

"""
Unit tests for extraction.vocabulary — short-alias poisoning guard.
"""
from extraction.vocabulary import normalize_metric_name


class TestShortAliasPoison:
    def test_dotations_are_not_income_tax(self):
        assert normalize_metric_name(
            "Dotations aux amortissements et provisions, pertes de valeur"
        ) != "income_tax"

    def test_immobilisations_are_not_income_tax(self):
        assert normalize_metric_name(
            "Immobilisations corporelles"
        ) != "income_tax"

    def test_real_tax_labels_still_match(self):
        assert normalize_metric_name(
            "Impôt sur les sociétés"
        ) == "income_tax"
        assert normalize_metric_name(
            "Impôts sur le résultat"
        ) == "income_tax"

    def test_acronyms_match_as_whole_words(self):
        assert normalize_metric_name("EBE") == "ebitda"
        assert normalize_metric_name(
            "Produit net bancaire (PNB)"
        ) == "net_banking_income"

    def test_acronym_inside_a_word_does_not_match(self):
        # « ebe » dans « debe… » ne doit pas créer un EBITDA.
        assert normalize_metric_name(
            "Débentures convertibles"
        ) != "ebitda"
