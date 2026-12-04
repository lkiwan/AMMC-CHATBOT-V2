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


class TestEtape32:
    """Audit du 4 décembre 2026 : faux positifs et trous du
    vocabulaire, prouvés un par un avant correction."""

    def test_total_actif_circulant_is_current(self):
        assert nmn(
            "Total de l'actif circulant") == "current_assets"

    def test_tresorerie_passif_is_not_cash(self):
        assert nmn("Trésorerie passif") is None
        assert nmn("Trésorerie actif") == "cash"

    def test_creances_actif_circulant_is_receivables(self):
        assert nmn(
            "Créances de l'actif circulant") == "receivables"

    def test_autres_produits_is_not_revenue(self):
        assert nmn(
            "Autres produits d'exploitation") is None

    def test_flux_label_is_not_cash(self):
        assert nmn("Flux net de trésorerie") is None
        assert nmn(
            "Flux net de trésorerie liés aux activités "
            "opérationnelles") == "operating_cash_flow"
        assert nmn(
            "Trésorerie de clôture") == "cash"

    def test_total_bilan_banks(self):
        assert nmn("Total bilan") == "total_assets"
        assert nmn(
            "Total bilan passif") == "total_liabilities"

    def test_dettes_financement(self):
        assert nmn(
            "Dettes de financement") == "debt"

    def test_dettes_passif_circulant(self):
        assert nmn(
            "Dettes du passif circulant") == "current_liabilities"
        assert nmn(
            "Total du passif circulant") == "current_liabilities"
        assert nmn(
            "Total du passif") == "total_liabilities"

    def test_valeurs_en_caisse(self):
        assert nmn(
            "Valeurs en caisse, banques centrales") == "cash"
