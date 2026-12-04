"""Étape 23 — échelle de secours de la recherche.

Batterie du 3 décembre 2026 : « Aucun passage pertinent » pour
CIH, OCP et Maroc Telecom alors que leurs rapports sont dans le
corpus — un écart de nommage entre le fichier de morceaux et les
métadonnées suffisait à filtrer toute la société. Ces tests
vérifient la correspondance souple des noms, le rattrapage des
métadonnées dans corpus(), et le second essai sans filtre société
dans retrieve().
"""
import json
import sys
import types


class _Stub(types.ModuleType):
    def __getattr__(self, name):
        return object


for _name in ("chromadb", "openai", "pytesseract"):
    if _name not in sys.modules:
        sys.modules[_name] = _Stub(_name)

from api import chat  # noqa: E402


def test_company_matches_variants():
    assert chat._company_matches("cih_bank_2021", "cih_bank")
    assert chat._company_matches("cih_2021", "cih_bank")
    assert chat._company_matches("cosumar", "cosumar")
    assert chat._company_matches("maroc_telecom", "maroc_telecom")
    assert chat._company_matches("anything", None)  # pas de filtre
    assert not chat._company_matches("aradei_capital", "cdg_capital")
    assert not chat._company_matches("cih_bank", "cosumar")
    assert not chat._company_matches(None, "cosumar")
    assert not chat._company_matches("", "cosumar")


def test_corpus_rescues_metadata_by_slug(tmp_path, monkeypatch):
    chunks = [{
        "id": "1", "page": 17,
        "text": "Le capital social est de 2 832 473 500 dirhams.",
    }]
    (tmp_path / "cih_2021.json").write_text(
        json.dumps(chunks), encoding="utf-8"
    )
    monkeypatch.setattr(chat, "CHUNKS_DIR", tmp_path)
    monkeypatch.setattr(chat, "_corpus", None)
    monkeypatch.setattr(chat, "_scraper_meta", {
        "cih_bank_2021": {
            "company": "CIH Bank", "company_normalized": "cih_bank",
            "year": "2021", "sector": "Banques",
            "document_url": "https://www.ammc.ma/cih.pdf",
        },
    })
    result = chat.corpus()
    assert len(result) == 1
    assert result[0]["company_normalized"] == "cih_bank"
    assert result[0]["company"] == "CIH Bank"
    assert result[0]["url"] == "https://www.ammc.ma/cih.pdf"


_DOC = {
    "id": "cih_2021::1",
    "document": "Le capital social de CIH Bank est de 2 832 473 500 dirhams.",
    "meta": {
        "page": 17, "report": "cih_2021", "company": "CIH Bank",
        "company_normalized": "cih_2021",  # nommage cassé, comme en vrai
        "year": "2021", "sector": "Banques",
    },
}


def _company_filter(where):
    """Extrait la valeur du filtre company_normalized d'un where."""
    if not where:
        return None
    if "$and" in where:
        for cond in where["$and"]:
            value = _company_filter(cond)
            if value is not None:
                return value
        return None
    if "company_normalized" in where:
        return where["company_normalized"].get("$eq")
    return None


class FakeCollection:
    """Imite ChromaDB : le filtre strict par société ne matche que
    la valeur exacte stockée (« cih_2021 »), jamais « cih_bank »."""

    def query(self, query_texts, n_results, where=None, include=None):
        wanted = _company_filter(where)
        if wanted is not None and wanted != _DOC["meta"]["company_normalized"]:
            return {"ids": [[]], "distances": [[]],
                    "metadatas": [[]], "documents": [[]]}
        return {"ids": [[_DOC["id"]]], "distances": [[0.5]],
                "metadatas": [[_DOC["meta"]]], "documents": [[_DOC["document"]]]}


def test_retrieve_vector_ladder(monkeypatch):
    monkeypatch.setattr(chat, "corpus", lambda: [])
    hits = chat.retrieve(
        FakeCollection(), "Quel est le capital de CIH ?",
        company="cih_bank", year="2021",
    )
    assert len(hits) == 1
    assert hits[0]["company"] == "CIH Bank"


def test_retrieve_keyword_loose_match(monkeypatch):
    chunk = {
        "id": "1", "page": 17, "report": "cih_2021",
        "company": "CIH Bank", "company_normalized": "cih_2021",
        "year": "2021", "sector": "Banques", "url": "",
        "text": "Le capital social est de 2 832 473 500 dirhams.",
    }
    monkeypatch.setattr(chat, "corpus", lambda: [chunk])

    class EmptyCollection:
        def query(self, **kwargs):
            return {"ids": [[]], "distances": [[]],
                    "metadatas": [[]], "documents": [[]]}

    hits = chat.retrieve(
        EmptyCollection(), "Quel est le capital de CIH ?",
        company="cih_bank", year="2021",
    )
    assert len(hits) == 1


def test_retrieve_wrong_company_still_empty(monkeypatch):
    chunk = {
        "id": "1", "page": 17, "report": "cih_2021",
        "company": "CIH Bank", "company_normalized": "cih_2021",
        "year": "2021", "sector": "Banques", "url": "",
        "text": "Le capital social est de 2 832 473 500 dirhams.",
    }
    monkeypatch.setattr(chat, "corpus", lambda: [chunk])
    hits = chat.retrieve(
        FakeCollection(), "Quel est le capital de COSUMAR ?",
        company="cosumar", year="2021",
    )
    assert hits == []
