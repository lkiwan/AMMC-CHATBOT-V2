"""Le paquet retrieval : le routeur et les trois chercheurs,
ré-exportés pour des imports courts."""
from .hybrid_retriever import HybridRetriever
from .router import QueryRouter, QueryType, classify_query
from .sql_retriever import SQLRetriever
from .vector_retriever import VectorRetriever

__all__ = [
    "QueryRouter", "QueryType", "classify_query",
    "SQLRetriever", "VectorRetriever", "HybridRetriever",
]
