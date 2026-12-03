# Ce que ce fichier vérifie : les libellés du tableau de flux de
# trésorerie au modèle CNC marocain (comptes consolidés) sont bien
# reconnus par le vocabulaire — avant cet ajout, un rapport comme
# COSUMAR 2021 ne produisait AUCUN état de flux en base, parce que
# ses libellés (« Flux nets de trésorerie liés aux activités
# opérationnelles ») ne contenaient aucun alias connu.

"""
Unit tests for extraction.vocabulary — Moroccan CNC cash-flow labels.
"""
from extraction.vocabulary import normalize_metric_name


class TestCashFlowLabels:
    def test_operating_cnc(self):
        assert normalize_metric_name(
            "Flux nets de trésorerie liés aux activités opérationnelles"
        ) == "operating_cash_flow"

    def test_investing_cnc(self):
        assert normalize_metric_name(
            "Flux nets de trésorerie liés aux activités d'investissement"
        ) == "investing_cash_flow"

    def test_financing_cnc(self):
        assert normalize_metric_name(
            "Flux nets de trésorerie liés aux activités de financement"
        ) == "financing_cash_flow"

    def test_net_change_cnc(self):
        assert normalize_metric_name(
            "Augmentation (diminution) nette de la trésorerie et équivalents de trésorerie"
        ) == "net_change_in_cash"

    def test_net_change_notes_table(self):
        assert normalize_metric_name(
            "Variation de la trésorerie et équivalents de trésorerie"
        ) == "net_change_in_cash"

    def test_textbook_labels_still_work(self):
        assert normalize_metric_name(
            "Flux de trésorerie d'exploitation"
        ) == "operating_cash_flow"
