"""Le plan de la base PostgreSQL — les 13 tables, décrites en Python.

Bibliothèque : SQLAlchemy 2.0. Chaque classe = une table ; chaque
attribut = une colonne, avec son type et ses règles (obligatoire
ou non, unique ou non). C'est CE fichier qui définit la structure
exacte de la base des chiffres — les migrations (db/migrations)
ne font que l'appliquer à PostgreSQL.

Les 13 tables, en 4 groupes :
A. Le référentiel : companies (les sociétés) et reports (leurs
   rapports annuels, avec l'état et la qualité de l'extraction,
   et le lien chroma_stem vers l'index texte).
B. Les données financières : report_sections, financial_metrics
   (chaque chiffre avec sa valeur brute, sa valeur convertie, sa
   PAGE source et sa note de confiance), income_statements,
   balance_sheets (avec le résultat du contrôle d'équilibre),
   cash_flows, financial_ratios, shareholders.
C. Le suivi du travail : extraction_jobs (chaque passage de
   l'extracteur) et extraction_errors (chaque erreur, gardée).
D. Les comptes du site : users (avec le quota de 5 messages par
   jour) et chat_history (l'historique de questions par compte).

Les liens entre tables sont des clés étrangères : un rapport
appartient à une société, un chiffre appartient à un rapport.
Supprimer une société ou un rapport efface ce qui dépend de lui
(CASCADE). Des index accélèrent les recherches fréquentes
(société + année, nom d'indicateur + année…).

⚠️ Point connu du projet, documenté tel quel dans la classe User :
le mot de passe est gardé deux fois — en empreinte (hash, pour la
connexion) ET en version chiffrée réversible (password_cipher,
pour que l'admin puisse le relire). C'est le risque n°1 relevé à
l'audit : à corriger dans une future étape, pas à cacher."""
from __future__ import annotations

import enum
from datetime import date, datetime
from typing import Optional

from sqlalchemy import (
    BigInteger, Boolean, Date, DateTime, Enum, Float, ForeignKey,
    Index, Integer, JSON, Numeric, String, Text, UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


# ── Les listes fermées de valeurs (Enum) : un champ ne peut prendre que ces valeurs-là ─────────────────────────────────────────────────────────────

class ExtractionStatus(str, enum.Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"
    OCR_REQUIRED = "ocr_required"
    SKIPPED = "skipped"


class StatementType(str, enum.Enum):
    INCOME = "income_statement"
    BALANCE = "balance_sheet"
    CASHFLOW = "cash_flow"
    NOTES = "notes"
    OTHER = "other"


class MetricCategory(str, enum.Enum):
    REVENUE = "revenue"
    PROFITABILITY = "profitability"
    ASSETS = "assets"
    LIABILITIES = "liabilities"
    EQUITY = "equity"
    CASH_FLOW = "cash_flow"
    RATIO = "ratio"
    BANKING = "banking"
    # Étape 86 : les champs de gabarit (banque/PCG/IFRS,
    # Étapes 82/85) sont écrits avec la catégorie
    # « template » par le vocabulaire. Sans cette valeur,
    # SQLAlchemy levait LookupError à la LECTURE de toute
    # ligne de gabarit (« bilan iam 2024 », « dettes
    # fournisseurs cosumar 2024 » tombaient dans le LLM).
    # Colonne VARCHAR : aucune migration, les lignes déjà
    # en base redeviennent lisibles au déploiement.
    TEMPLATE = "template"
    # Étape 87 : même famille que « template » ci-dessus —
    # le vocabulaire écrit les lignes dividende avec la
    # catégorie « dividend », absente de l'enum : lecture
    # LookupError, avalée par la couche dividende (batterie
    # Étape 86 : « dividende lesieur 2024 », sans événement
    # daté, tombait dans l'absence générique d'exception
    # alors que le total versé est en base).
    DIVIDEND = "dividend"
    OTHER = "other"


class ExtractionMethod(str, enum.Enum):
    TABLE = "table"
    TEXT_PATTERN = "text_pattern"
    COMPUTED = "computed"
    MANUAL = "manual"


# Convention pour toutes les colonnes Enum ci-dessous : les migrations
# ont créé ces colonnes en TEXTE (VARCHAR 50, ex. « pending »), pas en
# type ENUM natif PostgreSQL. On déclare donc chaque Enum avec
# native_enum=False + values_callable sur les VALEURS (« pending »,
# « table »…) pour que SQLAlchemy lise et écrive exactement le texte
# présent en base. Sans cela, l'insertion échoue : « type
# "extractionstatus" does not exist » (constaté le 2026-12-02).


# ── A. Le référentiel : sociétés et rapports ────────────────────────────────────────────────────────────────

class Company(Base):
    __tablename__ = "companies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(500), nullable=False, unique=True)
    ticker: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    sector: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    subsector: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    country: Mapped[str] = mapped_column(String(10), default="MA", nullable=False)
    ammc_id: Mapped[Optional[str]] = mapped_column(String(50), nullable=True, unique=True)
    ammc_url: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(),
        onupdate=func.now(), nullable=False
    )

    reports: Mapped[list["Report"]] = relationship(back_populates="company", cascade="all, delete-orphan")
    metrics: Mapped[list["FinancialMetric"]] = relationship(back_populates="company")
    ratios: Mapped[list["FinancialRatio"]] = relationship(back_populates="company")
    shareholders: Mapped[list["Shareholder"]] = relationship(back_populates="company")

    __table_args__ = (
        Index("ix_companies_normalized_name", "normalized_name"),
        Index("ix_companies_sector", "sector"),
    )

    def __repr__(self) -> str:
        return f"<Company id={self.id} name={self.name!r}>"


# ── Reports ──────────────────────────────────────────────────────────────────

class Report(Base):
    __tablename__ = "reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), nullable=False)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    report_type: Mapped[str] = mapped_column(String(100), default="annual_report", nullable=False)
    language: Mapped[str] = mapped_column(String(10), default="fr", nullable=False)

    # File information
    pdf_filename: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    pdf_path: Mapped[Optional[str]] = mapped_column(String(2000), nullable=True)
    source_url: Mapped[Optional[str]] = mapped_column(String(2000), nullable=True)
    file_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    file_size: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    page_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    publication_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    # Extraction state
    extraction_status: Mapped[ExtractionStatus] = mapped_column(
        Enum(ExtractionStatus, native_enum=False, values_callable=lambda e: [m.value for m in e]), default=ExtractionStatus.PENDING, nullable=False
    )
    extraction_quality: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    processing_started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    processing_completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # ChromaDB link
    chroma_stem: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(),
        onupdate=func.now(), nullable=False
    )

    company: Mapped["Company"] = relationship(back_populates="reports")
    sections: Mapped[list["ReportSection"]] = relationship(back_populates="report", cascade="all, delete-orphan")
    metrics: Mapped[list["FinancialMetric"]] = relationship(back_populates="report", cascade="all, delete-orphan")
    income_statement: Mapped[Optional["IncomeStatement"]] = relationship(back_populates="report", uselist=False, cascade="all, delete-orphan")
    balance_sheet: Mapped[Optional["BalanceSheet"]] = relationship(back_populates="report", uselist=False, cascade="all, delete-orphan")
    cash_flow: Mapped[Optional["CashFlow"]] = relationship(back_populates="report", uselist=False, cascade="all, delete-orphan")
    ratios: Mapped[list["FinancialRatio"]] = relationship(back_populates="report", cascade="all, delete-orphan")
    shareholders: Mapped[list["Shareholder"]] = relationship(back_populates="report", cascade="all, delete-orphan")
    extraction_jobs: Mapped[list["ExtractionJob"]] = relationship(back_populates="report", cascade="all, delete-orphan")
    extraction_errors: Mapped[list["ExtractionError"]] = relationship(back_populates="report", cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint("company_id", "year", "report_type", name="uq_report_company_year_type"),
        Index("ix_reports_company_year", "company_id", "year"),
        Index("ix_reports_status", "extraction_status"),
        Index("ix_reports_file_hash", "file_hash"),
    )

    def __repr__(self) -> str:
        return f"<Report id={self.id} company_id={self.company_id} year={self.year}>"


# ── Report Sections ───────────────────────────────────────────────────────────

class ReportSection(Base):
    __tablename__ = "report_sections"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    report_id: Mapped[int] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"), nullable=False)
    section_name: Mapped[str] = mapped_column(String(300), nullable=False)
    normalized_section_name: Mapped[str] = mapped_column(String(300), nullable=False)
    page_start: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    page_end: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    content: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    content_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    quality_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    report: Mapped["Report"] = relationship(back_populates="sections")

    __table_args__ = (
        Index("ix_sections_report", "report_id"),
        Index("ix_sections_name", "report_id", "normalized_section_name"),
    )


# ── Financial Metrics ─────────────────────────────────────────────────────────

class FinancialMetric(Base):
    """Un chiffre extrait, avec toute sa provenance : valeur brute
    telle que lue, valeur convertie, unité, page source, note de
    confiance, et l'avertissement de validation s'il y en a un."""
    __tablename__ = "financial_metrics"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), nullable=False)
    report_id: Mapped[int] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"), nullable=False)
    year: Mapped[int] = mapped_column(Integer, nullable=False)

    # Metric identification
    metric_name: Mapped[str] = mapped_column(String(300), nullable=False)
    normalized_metric_name: Mapped[str] = mapped_column(String(300), nullable=False)
    metric_category: Mapped[MetricCategory] = mapped_column(Enum(MetricCategory, native_enum=False, values_callable=lambda e: [m.value for m in e]), default=MetricCategory.OTHER, nullable=False)
    statement_type: Mapped[Optional[StatementType]] = mapped_column(Enum(StatementType, native_enum=False, values_callable=lambda e: [m.value for m in e]), nullable=True)

    # Value (both raw and normalized)
    raw_value: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    value: Mapped[Optional[float]] = mapped_column(Numeric(precision=20, scale=4), nullable=True)
    unit: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    currency: Mapped[str] = mapped_column(String(10), default="MAD", nullable=False)
    period: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)

    # Étape 81 (Phase 0 gabarits) — provenance du périmètre.
    # scope : 'consolide' | 'social' | 'inconnu'. Les lignes
    # héritées d'avant la migration 005 sont 'inconnu' : le
    # serving les traite comme avant (l'arbitrage de
    # déduplication avait déjà préféré le consolidé), et la
    # première ré-extraction gabarits les remplace. Avant,
    # le scope n'existait qu'en mémoire dans l'extracteur :
    # impossible d'auditer un mélange consolidé/social.
    scope: Mapped[str] = mapped_column(
        String(12), default="inconnu", server_default="inconnu",
        nullable=False,
    )
    # Cadre comptable quand il est connu ('ifrs', 'pcec',
    # 'assurance', puis 'ifrs_banque'/'pcg'/… aux gabarits).
    framework: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    # Valeur convertie en MAD UNE fois, à l'écriture, avec
    # les facteurs du vocabulaire. NULL si l'unité est
    # inconnue : présent mais non servable, jamais deviné.
    value_mad: Mapped[Optional[float]] = mapped_column(
        Numeric(precision=24, scale=4), nullable=True
    )
    # D'où vient l'unité : 'tableau' | 'page' | 'section' |
    # 'inconnue'. NULL = provenance non suivie (lignes
    # héritées, extraction actuelle).
    unit_source: Mapped[Optional[str]] = mapped_column(String(12), nullable=True)
    # Comparatif retraité (N-1 republicé) vs origine.
    is_restated: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    # Pour les lignes « dont » des gabarits : le champ parent.
    parent_field: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    # NULL = total société ; sinon libellé de segment (IFRS 8).
    segment: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)

    # Provenance
    source_page: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    source_section: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    source_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Quality
    confidence: Mapped[float] = mapped_column(Float, default=0.5, nullable=False)
    extraction_method: Mapped[ExtractionMethod] = mapped_column(
        Enum(ExtractionMethod, native_enum=False, values_callable=lambda e: [m.value for m in e]), default=ExtractionMethod.TABLE, nullable=False
    )
    is_validated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    validation_warning: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Étape 82 (Phase 1 gabarits) : quarantaine par identité de
    # contrôle. Un état qui ne boucle pas (actif ≠ passif,
    # PNB − charges − dotations ≠ RBE…) voit ses lignes
    # stockées mais marquées — jamais servies en déterministe,
    # jamais « réparées » pour faire boucler.
    quarantined: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    quarantine_reason: Mapped[Optional[str]] = mapped_column(
        Text, nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(),
        onupdate=func.now(), nullable=False
    )

    company: Mapped["Company"] = relationship(back_populates="metrics")
    report: Mapped["Report"] = relationship(back_populates="metrics")

    __table_args__ = (
        # Étape 81 : l'unicité porte le scope et le segment —
        # un même champ consolidé ET social dans le même
        # rapport ne collisionne plus. En PostgreSQL la
        # migration 005 crée l'index unique sur
        # coalesce(segment,'') (NULL = total société) ;
        # cette contrainte déclarative couvre les tests.
        UniqueConstraint("report_id", "normalized_metric_name", "year",
                         "scope", "segment",
                         name="uq_metric_v2"),
        Index("ix_metrics_company_year", "company_id", "year"),
        Index("ix_metrics_name_year", "company_id", "normalized_metric_name", "year"),
        Index("ix_metrics_category", "metric_category"),
        Index("ix_metrics_serve", "company_id", "normalized_metric_name",
              "year", "scope"),
    )


# ── Registre des champs (miroir base) ───────────────────────────────

class FieldRegistry(Base):
    """Miroir requêtable de extraction/registry.py (Étape 81).

    Le CODE est la source de vérité (versionné par git) ;
    cette table est un cache pour le serving, les
    classements et les tableaux de bord de remplissage.
    Rechargée par extraction.registry.sync_field_registry(),
    jamais éditée à la main."""
    __tablename__ = "field_registry"

    name: Mapped[str] = mapped_column(String(80), primary_key=True)
    label_fr: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(50), nullable=False)
    statement: Mapped[str] = mapped_column(String(50), nullable=False)
    kind: Mapped[str] = mapped_column(String(12), default="detail", nullable=False)
    frameworks: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)
    aliases_question: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)
    structurally_positive: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    unit_family: Mapped[str] = mapped_column(
        String(20), default="monnaie", nullable=False
    )
    source: Mapped[str] = mapped_column(String(20), default="etat", nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class CompanyAlias(Base):
    """Alias historiques et sociétés hors périmètre (Étape 81).

    Miroir de api/company_aliases.py (le code est la source,
    le serving lit le code — pas de dépendance base dans le
    chemin de réponse). status : 'cotee' | 'non_cotee' |
    'ancien_nom' | 'groupe'. company_id NULL si non cotée ;
    note_fr = la réponse honnête préparée."""
    __tablename__ = "company_aliases"

    alias_folded: Mapped[str] = mapped_column(String(160), primary_key=True)
    company_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("companies.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    note_fr: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


# ── Dividendes et actions (Étape 82, Phase 2) ─────────────────

class DividendEvent(Base):
    """Un dividende daté : exercice d'origine ≠ année de
    paiement (le DPS de l'exercice 2024 est voté et payé en
    2025 — piège temporel du rapport expert). Un champ
    générique écraserait cette sémantique, d'où la table
    d'événements. source_kind dit d'où vient le chiffre :
    'ago' (résolution d'affectation), 'rapport_gestion'
    (proposition), 'variations_cp' (total versé, exercice
    N-1), 'flux' (ligne du tableau de flux), 'detachement'
    (avis Bourse, source externe future)."""
    __tablename__ = "dividend_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False
    )
    fiscal_year: Mapped[int] = mapped_column(Integer, nullable=False)
    dps_mad: Mapped[Optional[float]] = mapped_column(
        Numeric(12, 4), nullable=True
    )
    total_mad: Mapped[Optional[float]] = mapped_column(
        Numeric(20, 2), nullable=True
    )
    payment_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    detachment_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    source_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    source_page: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    report_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("reports.id", ondelete="SET NULL"), nullable=True
    )
    confidence: Mapped[float] = mapped_column(
        Float, default=0.5, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    company: Mapped["Company"] = relationship()
    report: Mapped[Optional["Report"]] = relationship()

    __table_args__ = (
        UniqueConstraint("company_id", "fiscal_year", "source_kind",
                         name="uq_dividend_event"),
        Index("ix_dividend_company_year", "company_id", "fiscal_year"),
    )


class SharesOutstanding(Base):
    """Nombre d'actions par société-année (Étape 82) : fin
    d'exercice, moyenne pondérée (IAS 33, le dénominateur du
    BPA), autodétenues, nominal. Série temporelle propre :
    augmentations de capital et rachats la font bouger."""
    __tablename__ = "shares_outstanding"

    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"),
        primary_key=True,
    )
    year: Mapped[int] = mapped_column(Integer, primary_key=True)
    shares_end: Mapped[Optional[int]] = mapped_column(
        BigInteger, nullable=True
    )
    shares_weighted_avg: Mapped[Optional[int]] = mapped_column(
        BigInteger, nullable=True
    )
    treasury_shares: Mapped[Optional[int]] = mapped_column(
        BigInteger, nullable=True
    )
    nominal_mad: Mapped[Optional[float]] = mapped_column(
        Numeric(12, 4), nullable=True
    )
    source_page: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    report_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("reports.id", ondelete="SET NULL"), nullable=True
    )
    confidence: Mapped[float] = mapped_column(
        Float, default=0.5, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    company: Mapped["Company"] = relationship()
    report: Mapped[Optional["Report"]] = relationship()


# ── Income Statement ──────────────────────────────────────────────────────────

class IncomeStatement(Base):
    __tablename__ = "income_statements"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    report_id: Mapped[int] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"), nullable=False, unique=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), nullable=False)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(10), default="MAD", nullable=False)
    unit: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)

    revenue: Mapped[Optional[float]] = mapped_column(Numeric(20, 4), nullable=True)
    cost_of_revenue: Mapped[Optional[float]] = mapped_column(Numeric(20, 4), nullable=True)
    gross_profit: Mapped[Optional[float]] = mapped_column(Numeric(20, 4), nullable=True)
    operating_income: Mapped[Optional[float]] = mapped_column(Numeric(20, 4), nullable=True)
    ebitda: Mapped[Optional[float]] = mapped_column(Numeric(20, 4), nullable=True)
    finance_result: Mapped[Optional[float]] = mapped_column(Numeric(20, 4), nullable=True)
    profit_before_tax: Mapped[Optional[float]] = mapped_column(Numeric(20, 4), nullable=True)
    income_tax: Mapped[Optional[float]] = mapped_column(Numeric(20, 4), nullable=True)
    net_income: Mapped[Optional[float]] = mapped_column(Numeric(20, 4), nullable=True)
    net_income_group_share: Mapped[Optional[float]] = mapped_column(Numeric(20, 4), nullable=True)
    minority_interests: Mapped[Optional[float]] = mapped_column(Numeric(20, 4), nullable=True)
    net_banking_income: Mapped[Optional[float]] = mapped_column(Numeric(20, 4), nullable=True)

    source_page: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.5, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    report: Mapped["Report"] = relationship(back_populates="income_statement")

    __table_args__ = (
        Index("ix_income_company_year", "company_id", "year"),
    )


# ── Balance Sheet ─────────────────────────────────────────────────────────────

class BalanceSheet(Base):
    __tablename__ = "balance_sheets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    report_id: Mapped[int] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"), nullable=False, unique=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), nullable=False)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(10), default="MAD", nullable=False)
    unit: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)

    # Assets
    total_assets: Mapped[Optional[float]] = mapped_column(Numeric(20, 4), nullable=True)
    current_assets: Mapped[Optional[float]] = mapped_column(Numeric(20, 4), nullable=True)
    non_current_assets: Mapped[Optional[float]] = mapped_column(Numeric(20, 4), nullable=True)
    cash: Mapped[Optional[float]] = mapped_column(Numeric(20, 4), nullable=True)
    receivables: Mapped[Optional[float]] = mapped_column(Numeric(20, 4), nullable=True)
    inventory: Mapped[Optional[float]] = mapped_column(Numeric(20, 4), nullable=True)

    # Liabilities
    total_liabilities: Mapped[Optional[float]] = mapped_column(Numeric(20, 4), nullable=True)
    current_liabilities: Mapped[Optional[float]] = mapped_column(Numeric(20, 4), nullable=True)
    non_current_liabilities: Mapped[Optional[float]] = mapped_column(Numeric(20, 4), nullable=True)
    debt: Mapped[Optional[float]] = mapped_column(Numeric(20, 4), nullable=True)

    # Equity
    equity: Mapped[Optional[float]] = mapped_column(Numeric(20, 4), nullable=True)
    minority_interests_bs: Mapped[Optional[float]] = mapped_column(Numeric(20, 4), nullable=True)

    # Validation
    balance_check_passed: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    balance_discrepancy_pct: Mapped[Optional[float]] = mapped_column(Float, nullable=True)

    source_page: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.5, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    report: Mapped["Report"] = relationship(back_populates="balance_sheet")

    __table_args__ = (
        Index("ix_balance_company_year", "company_id", "year"),
    )


# ── Cash Flow ─────────────────────────────────────────────────────────────────

class CashFlow(Base):
    __tablename__ = "cash_flows"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    report_id: Mapped[int] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"), nullable=False, unique=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), nullable=False)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(10), default="MAD", nullable=False)
    unit: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)

    operating_cash_flow: Mapped[Optional[float]] = mapped_column(Numeric(20, 4), nullable=True)
    investing_cash_flow: Mapped[Optional[float]] = mapped_column(Numeric(20, 4), nullable=True)
    financing_cash_flow: Mapped[Optional[float]] = mapped_column(Numeric(20, 4), nullable=True)
    capex: Mapped[Optional[float]] = mapped_column(Numeric(20, 4), nullable=True)
    free_cash_flow: Mapped[Optional[float]] = mapped_column(Numeric(20, 4), nullable=True)
    net_change_in_cash: Mapped[Optional[float]] = mapped_column(Numeric(20, 4), nullable=True)

    source_page: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.5, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    report: Mapped["Report"] = relationship(back_populates="cash_flow")

    __table_args__ = (
        Index("ix_cashflow_company_year", "company_id", "year"),
    )


# ── Financial Ratios ──────────────────────────────────────────────────────────

class FinancialRatio(Base):
    __tablename__ = "financial_ratios"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), nullable=False)
    report_id: Mapped[int] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"), nullable=False)
    year: Mapped[int] = mapped_column(Integer, nullable=False)

    ratio_name: Mapped[str] = mapped_column(String(100), nullable=False)
    value: Mapped[Optional[float]] = mapped_column(Numeric(20, 6), nullable=True)
    unit: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    formula: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    source_type: Mapped[str] = mapped_column(String(20), default="calculated", nullable=False)
    confidence: Mapped[float] = mapped_column(Float, default=0.9, nullable=False)
    source_page: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    company: Mapped["Company"] = relationship(back_populates="ratios")
    report: Mapped["Report"] = relationship(back_populates="ratios")

    __table_args__ = (
        UniqueConstraint("report_id", "ratio_name", name="uq_ratio_report_name"),
        Index("ix_ratios_company_year", "company_id", "year"),
        Index("ix_ratios_name", "company_id", "ratio_name", "year"),
    )


# ── Shareholders ──────────────────────────────────────────────────────────────

class Shareholder(Base):
    __tablename__ = "shareholders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), nullable=False)
    report_id: Mapped[int] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"), nullable=False)
    year: Mapped[int] = mapped_column(Integer, nullable=False)

    shareholder_name: Mapped[str] = mapped_column(String(500), nullable=False)
    normalized_shareholder_name: Mapped[str] = mapped_column(String(500), nullable=False)
    ownership_percentage: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    shares: Mapped[Optional[float]] = mapped_column(Numeric(20, 0), nullable=True)
    share_class: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    source_page: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.7, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    company: Mapped["Company"] = relationship(back_populates="shareholders")
    report: Mapped["Report"] = relationship(back_populates="shareholders")

    __table_args__ = (
        Index("ix_shareholders_company_year", "company_id", "year"),
    )


# ── Extraction Jobs ───────────────────────────────────────────────────────────

class ExtractionJob(Base):
    __tablename__ = "extraction_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    report_id: Mapped[int] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(50), nullable=False)
    metrics_extracted: Mapped[int] = mapped_column(Integer, default=0)
    sections_extracted: Mapped[int] = mapped_column(Integer, default=0)
    duration_seconds: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    report: Mapped["Report"] = relationship(back_populates="extraction_jobs")

    __table_args__ = (
        Index("ix_jobs_report", "report_id"),
    )


# ── Extraction Errors ─────────────────────────────────────────────────────────

class ExtractionError(Base):
    __tablename__ = "extraction_errors"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    report_id: Mapped[Optional[int]] = mapped_column(ForeignKey("reports.id", ondelete="SET NULL"), nullable=True)
    filename: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    error_type: Mapped[str] = mapped_column(String(200), nullable=False)
    error_message: Mapped[str] = mapped_column(Text, nullable=False)
    stack_trace: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    resolved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    report: Mapped[Optional["Report"]] = relationship(back_populates="extraction_errors")

    __table_args__ = (
        Index("ix_errors_report", "report_id"),
        Index("ix_errors_resolved", "resolved"),
    )


# ── Account & message history ────────────────────────────────────────────────

class User(Base):
    """Un compte du site. Le mot de passe est gardé deux fois :
    `password_hash`, l'empreinte PBKDF2 qui sert à la connexion ;
    et `password_cipher`, le même mot de passe chiffré de façon
    réversible pour que l'admin puisse le relire — c'est le
    risque n°1 de l'audit (voir l'en-tête du fichier)."""
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    email: Mapped[str] = mapped_column(String(320), nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    password_cipher: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    token: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    # Daily free-message quota. `quota_date != today` => reset before use.
    daily_msgs_used: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    quota_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    # Étape 91 : compte sans limite quotidienne (pas admin pour
    # autant) — posé à la main en base, jamais à l'inscription.
    quota_unlimited: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(),
        onupdate=func.now(), nullable=False
    )

    messages: Mapped[list["ChatHistory"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index("ix_users_email", "email"),
        Index("ix_users_token", "token"),
    )

    def __repr__(self) -> str:
        return f"<User id={self.id} email={self.email!r}>"


class ChatHistory(Base):
    """L'historique des questions-réponses d'un compte,
    gardé côté serveur (avec les sources de chaque réponse)."""
    __tablename__ = "chat_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    answer: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    company_name: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    year: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    sources: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)
    # Étape Conversations : l'identifiant de la conversation
    # (généré par le client) et son fil complet. Avant, chaque
    # échange créait une ligne isolée : impossible de rouvrir
    # une vraie conversation, et « Continuer » ne restaurait
    # qu'une seule paire. Les anciennes lignes gardent ces
    # champs vides — chacune reste une conversation d'un
    # seul échange.
    conversation_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    thread: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    user: Mapped["User"] = relationship(back_populates="messages")

    __table_args__ = (
        Index("ix_chat_history_user", "user_id", "created_at"),
        Index("ix_chat_history_conversation", "user_id", "conversation_id"),
    )

    def __repr__(self) -> str:
        return f"<ChatHistory id={self.id} user_id={self.user_id}>"
