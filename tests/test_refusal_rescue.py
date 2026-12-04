"""Étape 27 — vérification avant refus.

Demande d'Omar (4 décembre 2026) : quand la réponse allait être
« L'information demandée n'est pas présente », la plateforme doit
d'abord VÉRIFIER si la question peut être répondue autrement ;
sinon, elle dit ce qui existe réellement (années disponibles
pour la société) et donne un exemple de question répondable —
jamais la phrase sèche seule.
"""
import sys
import types


class _Stub(types.ModuleType):
    def __getattr__(self, name):
        return object


for _name in ("chromadb", "openai", "pytesseract"):
    if _name not in sys.modules:
        sys.modules[_name] = _Stub(_name)

from api import chat  # noqa: E402

_META = {
    "cosumar_2021": {"company": "COSUMAR", "company_normalized": "cosumar",
                     "year": "2021", "document_url": ""},
    "cosumar_2025": {"company": "COSUMAR", "company_normalized": "cosumar",
                     "year": "2025", "document_url": ""},
    "cih_bank_2021": {"company": "CIH Bank", "company_normalized": "cih_bank",
                      "year": "2021", "document_url": ""},
}


class EmptyCollection:
    def query(self, **kwargs):
        return {"ids": [[]], "distances": [[]],
                "metadatas": [[]], "documents": [[]]}


def _setup(monkeypatch):
    monkeypatch.setattr(chat, "_scraper_meta", _META)
    monkeypatch.setattr(chat, "_corpus", [])
    monkeypatch.setattr(chat, "load_store", lambda: EmptyCollection())
    monkeypatch.setattr(chat, "statement_answer", lambda *a, **k: None)
    monkeypatch.setattr(chat, "comparison_answer", lambda *a, **k: None)
    monkeypatch.setattr(chat, "metric_answer", lambda *a, **k: None)


def _ask(question, **kwargs):
    return "".join(
        text for text, _src in chat.answer_stream(question, [], **kwargs)
    )


def test_guidance_names_company_years(monkeypatch):
    _setup(monkeypatch)
    answer = _ask("Quel est le dividende exceptionnel de COSUMAR en 2021 ?")
    assert "COSUMAR" in answer
    assert "2021 à 2025" in answer
    assert "chiffre d'affaires de COSUMAR en 2025" in answer
    assert "pas présente" not in answer


def test_guidance_without_company(monkeypatch):
    _setup(monkeypatch)
    answer = _ask("Parle-moi des sukuks souverains")
    assert "2 sociétés" in answer
    assert "2021 à 2025" in answer


def test_loose_retry_when_no_company(monkeypatch):
    # Question thématique sans société : le premier essai filtré
    # (secteur) ne trouve rien, le second sans filtres répond.
    _setup(monkeypatch)
    calls = []

    def fake_retrieve(collection, question, **kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            return []
        return [{
            "text": "Le secteur bancaire marocain affiche une "
                    "croissance régulière des dépôts.",
            "page": 5, "report": "cih_bank_2021",
            "company": "CIH Bank", "year": "2021",
            "sector": "Banques", "url": "",
        }]

    monkeypatch.setattr(chat, "retrieve", fake_retrieve)

    class _BoomCompletions:
        def create(self, **kwargs):
            raise RuntimeError("modèle éteint")

    class _FakeClient:
        def __init__(self, **kwargs):
            self.chat = types.SimpleNamespace(
                completions=_BoomCompletions())

    monkeypatch.setattr(chat, "OpenAI", _FakeClient)
    monkeypatch.setattr(chat, "_offline_answer",
                        lambda hits, exc: "RÉPONSE-SECOURS")
    answer = _ask("Comment évoluent les dépôts bancaires ?",
                  sector="Banques")
    assert len(calls) == 2
    assert calls[1] == {}
    assert "RÉPONSE-SECOURS" in answer


def test_no_loose_retry_when_company_resolved(monkeypatch):
    # Une société est résolue : retrieve() a déjà tout essayé
    # (Étape 23) — pas de second essai hors sujet.
    _setup(monkeypatch)
    calls = []

    def fake_retrieve(collection, question, **kwargs):
        calls.append(kwargs)
        return []

    monkeypatch.setattr(chat, "retrieve", fake_retrieve)
    answer = _ask("Quel est le dividende exceptionnel de COSUMAR en 2021 ?")
    assert len(calls) == 1
    assert "COSUMAR" in answer
