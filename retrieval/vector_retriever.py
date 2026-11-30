"""Le chercheur VECTEUR — interroger ChromaDB par le sens.

Honnêteté de structure : la vraie fonction de recherche dans
ChromaDB (retrieve) vit dans le module du chat (api/chat.py,
étape 7) — c'est là qu'elle a toujours été. Ce fichier est
l'ADAPTATEUR propre autour d'elle :
- il l'appelle avec les filtres (société, année, secteur) et le
  nombre de passages voulu (top_k, 8 par défaut ici) ;
- il NORMALISE ce qu'elle rend : quoi qu'elle rende (dicts ou
  simples textes), la sortie est toujours une liste de passages
  au même format {text, source, company, year, page, score} ;
- il sait FORMATER les passages en texte prêt pour le modèle
  (as_text) : « --- Passage 1 [SOCIÉTÉ ANNÉE · p.X] --- » suivi
  du texte — c'est ce format que le modèle lira, avec la source
  visible pour pouvoir la citer ;
- si la recherche casse, il rend un résultat vide AVEC l'erreur,
  jamais une exception qui planterait le chat.

L'import de api.chat est fait DANS la méthode (import paresseux) :
le module retrieval peut être chargé sans charger tout le chat."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger(__name__)


@dataclass
class VectorResult:
    chunks: list[dict]      # [{text, source, company, year, page, score}]
    query: str
    error: Optional[str] = None

    @property
    def is_empty(self) -> bool:
        return len(self.chunks) == 0

    def as_text(self, max_chunks: int = 5) -> str:
        """Formate les N meilleurs passages en texte pour le modèle,
        chacun avec son étiquette de source. Aucun passage ->
        un message clair entre crochets, pas un vide."""
        if self.is_empty:
            return "[No relevant document passages found.]"
        lines: list[str] = []
        for i, chunk in enumerate(self.chunks[:max_chunks], 1):
            company = chunk.get("company", "")
            year    = chunk.get("year", "")
            page    = chunk.get("page", "")
            source  = chunk.get("source", "")
            label   = f"[{company} {year} · p.{page}]" if company else f"[{source}]"
            lines.append(f"--- Passage {i} {label} ---")
            lines.append(chunk.get("text", ""))
        return "\n\n".join(lines)


class VectorRetriever:
    """Cherche les passages dans ChromaDB (voir l'en-tête du fichier)."""

    def retrieve(
        self,
        question: str,
        *,
        company: Optional[str] = None,
        year: Optional[int] = None,
        sector: Optional[str] = None,
        top_k: int = 8,
    ) -> VectorResult:
        """Lance la recherche par le sens et rend les passages
        normalisés. Filtres optionnels : société, année, secteur."""
        try:
            # Correction V2 (voir api/chat.py) : la vraie retrieve()
            # prend la collection en premier et le nombre de
            # résultats en « k » — l'ancien adaptateur l'appelait
            # avec une autre signature, ce qui faisait échouer la
            # branche vecteur en silence (erreur capturée plus bas).
            from api.chat import load_store, retrieve as _retrieve
            collection = load_store()
            if collection is None:
                return VectorResult(chunks=[], query=question, error="Index introuvable")
            raw_results = _retrieve(
                collection,
                question,
                k=top_k,
                company=company,
                year=str(year) if year else None,
                sector=sector,
            )
            chunks = self._normalize(raw_results)
            return VectorResult(chunks=chunks, query=question)

        except Exception as exc:
            logger.error("Vector retrieval failed: %s", exc)
            return VectorResult(chunks=[], query=question, error=str(exc))

    # ── Private ───────────────────────────────────────────────────────────────

    def _normalize(self, raw: list) -> list[dict]:
        """Met au même format tout ce que retrieve() peut rendre."""
        results: list[dict] = []

        if not raw:
            return results

        # Handle list of dicts (already normalized form)
        if isinstance(raw[0], dict):
            for item in raw:
                results.append({
                    "text":    item.get("text", item.get("document", "")),
                    "source":  item.get("source", ""),
                    "company": item.get("company", ""),
                    "year":    item.get("year", ""),
                    "page":    item.get("page", ""),
                    "score":   item.get("score", item.get("distance", 0.0)),
                })
            return results

        # Handle list of strings
        for item in raw:
            results.append({
                "text":    str(item),
                "source":  "",
                "company": "",
                "year":    "",
                "page":    "",
                "score":   0.0,
            })
        return results
