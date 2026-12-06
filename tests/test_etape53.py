# Ce que ce fichier vérifie : l'Étape 53, née de l'échec en
# direct du 6 décembre 2026 sur « presente moi cosumar en
# 2024 ».
# 1. La route « présentation » (api/presentation.py) : les
#    chiffres clés d'une société pour une année, servis
#    depuis la base structurée — plus jamais le modèle qui
#    cousait des nombres faux depuis une infographie.
# 2. La relance sur réponse vide (api/chat.py) : le modèle
#    de raisonnement peut consommer ses 600 jetons en
#    raisonnement interne et rendre un contenu vide ; la
#    relance à 1 200 jetons doit récupérer la réponse.

import sys
import types


# chromadb, pytesseract et openai ne sont pas installés dans
# l'environnement de test : de faux modules suffisent.
class _Stub(types.ModuleType):
    def __getattr__(self, name):
        return object


for _name in ("chromadb", "pytesseract", "openai"):
    sys.modules.setdefault(_name, _Stub(_name))

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import api.chat as chat
import api.presentation as pres
from db.models import Base, Company, FinancialMetric, Report


def _metric(company, report, year, normalized, value, unit, conf=0.9):
    return FinancialMetric(
        company_id=company.id,
        report_id=report.id,
        year=year,
        metric_name=normalized,
        normalized_metric_name=normalized,
        value=value,
        unit=unit,
        confidence=conf,
        source_page=88,
    )


@pytest.fixture()
def pres_db(monkeypatch):
    """Un COSUMAR de test : 2024 complet (5 chiffres clés),
    2023 pauvre (2 chiffres) — et une société presque vide."""
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    db = factory()
    cosumar = Company(name="COSUMAR TEST", normalized_name="cosumar_test",
                      sector="Agro alimentaire")
    vide = Company(name="VIDE TEST", normalized_name="vide_test",
                   sector="Divers")
    db.add_all([cosumar, vide])
    db.flush()
    r24 = Report(company_id=cosumar.id, year=2024,
                 chroma_stem="cosumar_test_2024")
    r23 = Report(company_id=cosumar.id, year=2023,
                 chroma_stem="cosumar_test_2023")
    rv = Report(company_id=vide.id, year=2024, chroma_stem="vide_test_2024")
    db.add_all([r24, r23, rv])
    db.flush()
    db.add_all([
        _metric(cosumar, r24, 2024, "revenue", 11900.0, "MMAD"),
        _metric(cosumar, r24, 2024, "operating_income", 1800.0, "MMAD"),
        _metric(cosumar, r24, 2024, "net_income", 850.4, "MMAD"),
        _metric(cosumar, r24, 2024, "total_equity", 6500.0, "MMAD"),
        _metric(cosumar, r24, 2024, "total_assets", 21000.0, "MMAD"),
        _metric(cosumar, r23, 2023, "revenue", 10432.9, "MMAD"),
        _metric(cosumar, r23, 2023, "net_income", 826.2, "MMAD"),
        _metric(vide, rv, 2024, "revenue", 10.0, "MMAD"),
        _metric(vide, rv, 2024, "net_income", 1.0, "MMAD"),
    ])
    db.commit()
    db.close()
    monkeypatch.setattr(pres, "SessionLocal", factory)
    return factory


class TestPresentation:
    def test_presentation_complete_depuis_la_base(self, pres_db):
        result = pres.presentation_answer(
            "Presente moi COSUMAR en 2024", "cosumar_test", "2024")
        assert result is not None
        text, sources = result
        assert "Présentation — COSUMAR TEST — exercice 2024" in text
        assert "Agro alimentaire" in text
        assert "11 900" in text          # le chiffre d'affaires
        assert "850,4" in text           # le résultat net
        assert len(sources) == 5         # une source par chiffre

    def test_indicateur_nomme_pas_une_presentation(self, pres_db):
        # Un indicateur précis est demandé : les autres
        # couches répondent, pas la présentation.
        assert pres.presentation_answer(
            "Présente-moi le chiffre d'affaires de COSUMAR",
            "cosumar_test", "2024") is None

    def test_annee_pauvre_bascule_sur_la_plus_complete(self, pres_db):
        result = pres.presentation_answer(
            "Presente moi COSUMAR en 2023", "cosumar_test", "2023")
        assert result is not None
        text, _sources = result
        assert "exercice 2024" in text
        assert "⚠" in text and "2023" in text

    def test_sans_marqueur_rien(self, pres_db):
        assert pres.presentation_answer(
            "Quel est le résultat net de COSUMAR en 2024 ?",
            "cosumar_test", "2024") is None

    def test_societe_presque_vide_abstention(self, pres_db):
        assert pres.presentation_answer(
            "Presente moi VIDE en 2024", "vide_test", "2024") is None


class _FakeCompletions:
    """Un faux client modèle : rend les contenus de la liste,
    dans l'ordre, et note le budget de chaque appel."""

    def __init__(self, contents):
        self._contents = list(contents)
        self.budgets = []

    def create(self, model=None, messages=None, temperature=None,
               max_tokens=None, stream=False):
        self.budgets.append(max_tokens)
        content = self._contents.pop(0)
        message = types.SimpleNamespace(content=content)
        choice = types.SimpleNamespace(message=message)
        return types.SimpleNamespace(choices=[choice])


def _client(completions):
    return types.SimpleNamespace(
        chat=types.SimpleNamespace(completions=completions))


class TestRelanceReponseVide:
    def test_vide_puis_reponse_relance_a_1200(self):
        fake = _FakeCompletions(["", "Réponse utile."])
        assert chat._completion_text(_client(fake), []) == "Réponse utile."
        assert fake.budgets == [600, 1200]

    def test_reponse_directe_un_seul_appel(self):
        fake = _FakeCompletions(["Direct."])
        assert chat._completion_text(_client(fake), []) == "Direct."
        assert fake.budgets == [600]

    def test_deux_vides_echec_franc(self):
        fake = _FakeCompletions(["", ""])
        assert chat._completion_text(_client(fake), []) == ""
        assert fake.budgets == [600, 1200]


class _FakeStreamCompletions:
    """La version flux : chaque appel rend les morceaux de
    la liste (une liste vide = un flux qui ne dit rien)."""

    def __init__(self, streams):
        self._streams = list(streams)
        self.budgets = []

    def create(self, model=None, messages=None, temperature=None,
               max_tokens=None, stream=False):
        self.budgets.append(max_tokens)
        morceaux = self._streams.pop(0)
        return [
            types.SimpleNamespace(choices=[
                types.SimpleNamespace(
                    delta=types.SimpleNamespace(content=m))])
            for m in morceaux
        ]


def _collect(gen):
    morceaux, full = [], None
    while True:
        try:
            morceaux.append(next(gen))
        except StopIteration as stop:
            full = stop.value
            break
    return morceaux, full


class TestRelanceFlux:
    def test_flux_vide_puis_morceaux(self):
        fake = _FakeStreamCompletions([[], ["Bon", "jour"]])
        morceaux, full = _collect(chat._stream_with_retry(_client(fake), []))
        assert morceaux == [("Bon", None), ("jour", None)]
        assert full == "Bonjour"
        assert fake.budgets == [600, 1200]

    def test_flux_direct_un_seul_appel(self):
        fake = _FakeStreamCompletions([["Salut"]])
        morceaux, full = _collect(chat._stream_with_retry(_client(fake), []))
        assert morceaux == [("Salut", None)]
        assert full == "Salut"
        assert fake.budgets == [600]
