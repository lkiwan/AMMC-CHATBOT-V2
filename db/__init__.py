"""Le paquet db : les tables (models) et la connexion (session),
ré-exportés ici pour des imports courts — `from db import Company, get_db`.

Note V2 : l'ancien __init__ oubliait User et ChatHistory (ajoutés
plus tard au projet sans mettre le fichier à jour) ; ils sont là.
"""
from .models import (
    BalanceSheet,
    Base,
    CashFlow,
    ChatHistory,
    Company,
    ExtractionError,
    ExtractionJob,
    FinancialMetric,
    FinancialRatio,
    IncomeStatement,
    Report,
    ReportSection,
    Shareholder,
    User,
)
from .session import SessionLocal, engine, get_db

__all__ = [
    "Base", "Company", "Report", "ReportSection", "FinancialMetric",
    "IncomeStatement", "BalanceSheet", "CashFlow", "FinancialRatio",
    "Shareholder", "ExtractionJob", "ExtractionError",
    "User", "ChatHistory",
    "engine", "SessionLocal", "get_db",
]
