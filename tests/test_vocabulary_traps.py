"""Vocabulaire : libellés pièges (batterie adverse du 3 décembre).

Chaque ligne d'un rapport doit tomber sur le BON indicateur — ou
sur aucun. Deux familles d'erreurs chassées ici :
- un morceau pris pour un total (« Immobilisations corporelles »
  n'est pas l'actif non courant) ;
- un pluriel qui casse un alias au singulier (« Charges d'impôt »
  doit être reconnu comme l'impôt).
"""

from extraction.vocabulary import normalize_metric_name as nmn


class TestTrapLabels:
    def test_component_is_not_the_total(self):
        assert nmn("Immobilisations corporelles et incorporelles") is None
        assert nmn("Produits des cessions d'immobilisations") is None
        assert nmn("Dotations aux amortissements et provisions") is None
        assert nmn("Capitalisation boursière") is None

    def test_real_totals_still_match(self):
        assert nmn("Actif immobilisé") == "non_current_assets"
        assert nmn("Total actif non courant") == "non_current_assets"
        assert nmn("TOTAL DE L'ACTIF") == "total_assets"

    def test_plural_labels(self):
        assert nmn("Charges d'impôt sur les bénéfices") == "income_tax"
        assert nmn("Impôt sur les sociétés (IS)") == "income_tax"
        assert nmn("Charges d'impôts différés") == "income_tax"

    def test_known_good_labels_unchanged(self):
        assert nmn("Résultat net part du groupe") == "net_income_group_share"
        assert nmn("Résultat net de l'ensemble consolidé") == "net_income"
        assert nmn("Capital social") == "share_capital"
        assert nmn("Trésorerie et équivalents de trésorerie") == "cash"
        assert nmn("Chiffre d'affaires consolidé") == "revenue"

    def test_share_of_is_not_the_metric(self):
        # Étape 29 — cas réel CIH (tableau ESG du rapport 2024) :
        # la part du résultat net consacrée aux œuvres sociales
        # n'est PAS le résultat net.
        assert nmn(
            "Part du résultat net de la banque consacré aux "
            "œuvres sociales (hors santé, prévoyance et retraite)"
        ) is None
        assert nmn("Pourcentage du chiffre d'affaires export") is None
        # Mais l'indicateur en tête de libellé reste reconnu.
        assert nmn("Résultat net part du groupe") == "net_income_group_share"
