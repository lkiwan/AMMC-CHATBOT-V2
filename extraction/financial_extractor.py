"""Le chef d'orchestre des chiffres — extraire les indicateurs
d'un rapport PDF, proprement et avec preuves.

Il assemble tous les fichiers précédents, dans l'ordre :
1. Empreinte SHA-256 du fichier (savoir exactement ce qu'on a lu).
2. Détecteur OCR : PDF en image -> on s'arrête, statut ocr_required.
3. Page par page (pdfplumber) : l'unité de la page est lue dans
   son en-tête, chaque tableau passe dans table_analyzer.
4. Chaque valeur reçoit sa note (confidence.calculate_confidence) ;
   SOUS LE SEUIL, elle est écartée — c'est ici que le seuil
   s'applique pour de vrai. Le seuil vient de config.py
   (EXTRACTION_CONFIDENCE_THRESHOLD = 0,4) via le script qui lance
   l'extraction ; la classe seule, sans réglage, prendrait 0,3.
5. Dédoublonnage : si le même indicateur apparaît deux fois
   (résumé + état détaillé), on garde la meilleure note.
6. Les indicateurs sont regroupés en états (résultat / bilan /
   flux, par année) et chaque état passe au validateur comptable ;
   ses avertissements sont gardés dans le résultat.
7. Note de qualité du rapport entier : confiance moyenne des
   chiffres (60 %) + couverture — combien d'indicateurs distincts,
   10 = plein (40 %).

Le résultat (ExtractionResult) dit tout : le statut (completed,
partial, failed, ocr_required), les indicateurs avec valeur,
unité, PAGE source et note, les états, les erreurs, la durée.
Une page qui casse n'arrête pas le rapport : son erreur est notée
et le travail continue sur les autres pages."""
from __future__ import annotations

import hashlib
import logging
import re
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import pdfplumber

from .confidence import calculate_confidence
from .normalizer import detect_unit, parse_value_with_unit
from .ocr_detector import needs_ocr
from .table_analyzer import MetricCell, analyze_table
from .validator import (
    validate_balance_sheet, validate_income_statement,
    validate_year,
)
from .vocabulary import _fold, normalize_metric_name

logger = logging.getLogger(__name__)


# ── Result types ──────────────────────────────────────────────────────────────

@dataclass
class ExtractedMetric:
    metric_name: str
    normalized_name: str
    metric_category: str
    statement_type: str
    year: int
    raw_value: str
    value: Optional[float]
    unit: Optional[str]
    currency: str = "MAD"
    source_page: Optional[int] = None
    source_section: Optional[str] = None
    source_text: Optional[str] = None
    confidence: float = 0.5
    extraction_method: str = "table"
    validation_warning: Optional[str] = None


@dataclass
class ExtractedStatement:
    statement_type: str    # income_statement | balance_sheet | cash_flow
    year: int
    unit: Optional[str]
    currency: str = "MAD"
    source_page: Optional[int] = None
    confidence: float = 0.5
    fields: dict[str, Optional[float]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


@dataclass
class ExtractionResult:
    pdf_path: str
    file_hash: str
    page_count: int
    ocr_required: bool
    ocr_reason: str
    extraction_status: str    # completed | partial | failed | ocr_required
    metrics: list[ExtractedMetric] = field(default_factory=list)
    statements: dict[str, ExtractedStatement] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    duration_seconds: float = 0.0
    extraction_quality: float = 0.0

    @property
    def n_metrics(self) -> int:
        return len(self.metrics)

    @property
    def years_covered(self) -> list[int]:
        return sorted({m.year for m in self.metrics}, reverse=True)


# ── Extractor ─────────────────────────────────────────────────────────────────

# Étape 45 : titres qui signalent une page d'ÉTAT financier
# (bilan, compte de résultat, flux). Le repli « texte » ne sert
# que sur ces pages : sur une page de commentaire (rapport
# d'activité), la lecture par alignement attache des nombres
# du texte à des libellés voisins — cas réel COSUMAR 2022
# p.73 : un faux « chiffre d'affaires » de 9 037 (des tonnes
# de production) battait le vrai 10 432,9 du compte de
# résultat. Titres en texte PLIÉ (sans accents, minuscules).
_STATEMENT_PAGE_MARKERS = (
    "compte de resultat",
    "compte de produits et charges",
    "tableau de flux",
    "tableau des flux",
    "bilan consolide",
    "bilan social",
    "etat de synthese",
    "etats de synthese",
)


def _is_statement_page(page_text: str) -> bool:
    """La page porte-t-elle le titre d'un état financier ?
    « bilan » seul est trop vague (on le trouve dans le texte
    courant) : on exige les formes composées ci-dessus, ou le
    mot « bilan » dans les 300 premiers caractères (l'en-tête
    de la page)."""
    if not page_text:
        return False
    folded = _fold(page_text)
    if any(marker in folded for marker in _STATEMENT_PAGE_MARKERS):
        return True
    return "bilan" in _fold(page_text[:300])


def _is_spread_page(page) -> bool:
    """Étape 48 : la page est-elle une DOUBLE PAGE (deux pages
    A4 côte à côte dans une seule page PDF, format A3
    paysage) ? Sur ces pages, la lecture par alignement
    mélange les colonnes des deux pages : cas réel MANAGEM
    2023 — le « chiffre d'affaires » servi (312,3) était en
    fait la valeur 2022 des « Participations dans les
    entreprises associées » du bilan d'en face, le vrai CA
    (7 507,6) étant sur la même feuille. Le repli texte est
    donc interdit sur ces pages (la lecture par halves —
    découper la feuille en deux — est le chantier dédié qui
    récupérera ces états proprement). Signature : largeur
    >= 1000 pt et rapport largeur/hauteur d'une feuille A3
    paysage (~1,41)."""
    try:
        w = float(getattr(page, "width", 0) or 0)
        h = float(getattr(page, "height", 0) or 0)
    except (TypeError, ValueError):
        return False
    if w < 1000 or h <= 0:
        return False
    return 1.35 < (w / h) < 1.48


class FinancialExtractor:
    """Extrait les données financières structurées d'un rapport PDF.
    confidence_threshold : le seuil de rejet (voir l'en-tête).
    debug : si vrai, journalise les chiffres écartés par le seuil."""

    def __init__(
        self,
        confidence_threshold: float = 0.3,
        debug: bool = False,
    ) -> None:
        self.confidence_threshold = confidence_threshold
        self.debug = debug

    def extract(self, pdf_path: Path) -> ExtractionResult:
        """Lance l'extraction complète d'un PDF.
        Rend toujours un ExtractionResult, même en cas d'échec —
        l'échec est décrit dedans, jamais une exception perdue."""
        start = time.time()
        path_str = str(pdf_path)

        file_hash = self._hash_file(pdf_path)
        if not pdf_path.exists():
            return ExtractionResult(
                pdf_path=path_str,
                file_hash="",
                page_count=0,
                ocr_required=False,
                ocr_reason="File not found",
                extraction_status="failed",
                errors=["File not found"],
            )

        # OCR detection
        ocr_req, ocr_reason = needs_ocr(pdf_path)
        if ocr_req:
            logger.warning("OCR required for %s: %s", pdf_path.name, ocr_reason)
            return ExtractionResult(
                pdf_path=path_str,
                file_hash=file_hash,
                page_count=0,
                ocr_required=True,
                ocr_reason=ocr_reason,
                extraction_status="ocr_required",
            )

        metrics: list[ExtractedMetric] = []
        errors: list[str] = []
        page_count = 0

        try:
            with pdfplumber.open(pdf_path) as pdf:
                page_count = len(pdf.pages)
                logger.info("Extracting %s (%d pages)", pdf_path.name, page_count)

                for page_idx, page in enumerate(pdf.pages, start=1):
                    try:
                        page_metrics = self._process_page(page, page_idx)
                        metrics.extend(page_metrics)
                    except Exception as exc:
                        msg = f"Page {page_idx}: {type(exc).__name__}: {exc}"
                        logger.debug(msg)
                        errors.append(msg)

        except Exception as exc:
            logger.error("Failed to open %s: %s", pdf_path.name, exc)
            return ExtractionResult(
                pdf_path=path_str,
                file_hash=file_hash,
                page_count=page_count,
                ocr_required=False,
                ocr_reason="",
                extraction_status="failed",
                errors=[f"{type(exc).__name__}: {exc}"],
            )

        # Deduplicate: keep highest-confidence metric per (normalized_name, year)
        metrics = self._deduplicate(metrics)

        # Étape 29 : aucun indicateur du vocabulaire n'est un
        # pourcentage — ce sont tous des montants. Une ligne
        # stockée avec l'unité « % » est donc toujours une erreur
        # de lecture (tableau de ratios ou d'indicateurs ESG lu
        # comme un tableau d'argent) : on la jette AVANT de
        # construire les états, plutôt que de la laisser passer
        # pour un vrai montant (cas réel : CIH, « part du
        # résultat net consacrée aux œuvres sociales »).
        kept: list[ExtractedMetric] = []
        for m in metrics:
            if (m.unit or "").strip() == "%":
                logger.warning(
                    "Étape 29 : ligne rejetée (unité %%) : %s %s = %s (p.%s)",
                    m.normalized_name, m.year, m.value, m.source_page,
                )
                continue
            kept.append(m)
        metrics = kept

        # Build structured statements
        statements = self._build_statements(metrics)

        # Quality score
        quality = self._compute_quality(metrics, page_count)

        status = "completed"
        if not metrics:
            status = "partial" if not errors else "failed"
        elif errors:
            status = "partial"

        duration = time.time() - start
        logger.info(
            "Extracted %d metrics from %s in %.1fs (quality=%.2f)",
            len(metrics), pdf_path.name, duration, quality
        )

        return ExtractionResult(
            pdf_path=path_str,
            file_hash=file_hash,
            page_count=page_count,
            ocr_required=False,
            ocr_reason="",
            extraction_status=status,
            metrics=metrics,
            statements=statements,
            errors=errors,
            duration_seconds=duration,
            extraction_quality=quality,
        )

    # ── Private helpers ───────────────────────────────────────────────────

    def _process_page(self, page, page_idx: int) -> list[ExtractedMetric]:
        """Extrait les indicateurs d'UNE page : unité de page,
        tableaux analysés, note par valeur, seuil appliqué."""
        results: list[ExtractedMetric] = []

        # Detect page-level unit from header text (first 200 chars)
        page_text = page.extract_text() or ""
        header_text = page_text[:300]
        context_unit, _ = detect_unit(header_text)
        # Étape 29 : l'unité de page ne sert qu'à donner l'ÉCHELLE
        # des tableaux d'argent de la page (milliers, millions…).
        # Un « % » lu dans les premiers caractères ne doit jamais
        # devenir l'unité de toute la page : cas réel CIH 2021
        # p.28 — la page contient AUSSI le tableau « périmètre de
        # consolidation » dont les colonnes « % intérêts /
        # % contrôle » empoisonnaient le tableau sectoriel voisin
        # (résultat net stocké avec l'unité « % », confiance 1,00).
        if context_unit not in ("MAD", "KMAD", "MMAD", "BMMAD"):
            context_unit = None

        tables = page.extract_tables()
        results = self._metrics_from_tables(
            tables, page_idx, page_text, context_unit, "table")
        if not results and _is_statement_page(page_text) \
                and not _is_spread_page(page):
            # Étape 45 : la page n'a donné AUCUN indicateur avec
            # la stratégie « lignes » — cas réel : le compte de
            # résultat consolidé IFRS de COSUMAR 2022 (p.88), sans
            # grille dessinée exploitable, lu à 0 indicateur
            # alors que la page porte le chiffre d'affaires
            # (10 432,9). On réessaie avec la stratégie « texte »
            # (alignement des mots) : elle ne sert QUE sur les
            # pages à zéro — jamais elle ne remplace une lecture
            # qui marche — et ses lignes passent les mêmes gardes
            # (vocabulaire, confiance, valeurs monstres).
            try:
                text_tables = page.extract_tables(table_settings={
                    "vertical_strategy": "text",
                    "horizontal_strategy": "text",
                })
            except Exception:
                text_tables = None
            if text_tables:
                fallback = self._metrics_from_tables(
                    text_tables, page_idx, page_text, context_unit,
                    "text_pattern")
                # Garde-fou densité : un vrai état donne une
                # famille de chiffres, pas un nombre isolé.
                if len(fallback) >= 3:
                    results = fallback
        return results

    def _metrics_from_tables(self, tables, page_idx, page_text,
                             context_unit, method):
        """Analyse une liste de tableaux d'une page et renvoie
        les indicateurs qui passent le seuil de confiance."""
        results: list[ExtractedMetric] = []
        if not tables:
            return results

        for table in tables:
            if not table or len(table) < 2:
                continue

            analysis = analyze_table(table, page=page_idx, context_unit=context_unit)
            if not analysis.metrics:
                continue

            for cell in analysis.metrics:
                if cell.parsed.value is None:
                    continue

                conf = calculate_confidence(
                    metric_name=cell.normalized_name,
                    year=cell.year,
                    value=cell.parsed.value,
                    unit=cell.parsed.unit,
                    from_table=True,
                )

                if conf < self.confidence_threshold:
                    if self.debug:
                        logger.debug(
                            "Skipping low-confidence: %s %d = %s (conf=%.2f)",
                            cell.normalized_name, cell.year, cell.raw_value, conf
                        )
                    continue

                # Source context: first 200 chars of page text as context
                source_snippet = page_text[:200].replace("\n", " ") if page_text else None

                results.append(ExtractedMetric(
                    metric_name=cell.metric_name,
                    normalized_name=cell.normalized_name,
                    metric_category=cell.metric_category,
                    statement_type=cell.statement_type,
                    year=cell.year,
                    raw_value=cell.raw_value,
                    value=cell.parsed.value,
                    unit=cell.parsed.unit or analysis.unit,
                    currency="MAD",
                    source_page=page_idx,
                    source_text=source_snippet,
                    confidence=conf,
                    extraction_method=method,
                ))

        return results

    def _deduplicate(self, metrics: list[ExtractedMetric]) -> list[ExtractedMetric]:
        """Dédoublonne : pour un même (indicateur, année, état),
        seule la lecture avec la meilleure note survit."""
        best: dict[tuple[str, int, str], ExtractedMetric] = {}
        for m in metrics:
            key = (m.normalized_name, m.year, m.statement_type)
            existing = best.get(key)
            if existing is None or m.confidence > existing.confidence:
                best[key] = m
        return list(best.values())

    def _build_statements(
        self, metrics: list[ExtractedMetric]
    ) -> dict[str, ExtractedStatement]:
        """Regroupe les indicateurs en états structurés
        (résultat / bilan / flux, par année) et fait passer
        chaque état au validateur comptable."""
        statements: dict[str, ExtractedStatement] = {}

        # Group by (statement_type, year)
        groups: dict[tuple[str, int], list[ExtractedMetric]] = {}
        for m in metrics:
            key = (m.statement_type, m.year)
            groups.setdefault(key, []).append(m)

        # Map normalized_name → statement field name
        _FIELD_MAP = {
            # Income statement
            "revenue":               "revenue",
            "net_banking_income":    "net_banking_income",
            "gross_profit":          "gross_profit",
            "operating_income":      "operating_income",
            "ebitda":                "ebitda",
            "finance_result":        "finance_result",
            "profit_before_tax":     "profit_before_tax",
            "income_tax":            "income_tax",
            "net_income":            "net_income",
            "net_income_group_share":"net_income_group_share",
            "minority_interests":    "minority_interests",
            # Balance sheet
            "total_assets":          "total_assets",
            "current_assets":        "current_assets",
            "non_current_assets":    "non_current_assets",
            "cash":                  "cash",
            "receivables":           "receivables",
            "inventory":             "inventory",
            "total_liabilities":     "total_liabilities",
            "current_liabilities":   "current_liabilities",
            "non_current_liabilities":"non_current_liabilities",
            "debt":                  "debt",
            "equity":                "equity",
            # Cash flow
            "operating_cash_flow":   "operating_cash_flow",
            "investing_cash_flow":   "investing_cash_flow",
            "financing_cash_flow":   "financing_cash_flow",
            "capex":                 "capex",
            "free_cash_flow":        "free_cash_flow",
            "net_change_in_cash":    "net_change_in_cash",
        }

        for (stmt_type, year), group in groups.items():
            key = f"{stmt_type}_{year}"
            unit = next((m.unit for m in group if m.unit), None)
            avg_conf = sum(m.confidence for m in group) / len(group)
            source_page = min((m.source_page for m in group if m.source_page), default=None)

            fields: dict[str, Optional[float]] = {}
            for m in group:
                field_name = _FIELD_MAP.get(m.normalized_name)
                if field_name:
                    fields[field_name] = m.value

            stmt = ExtractedStatement(
                statement_type=stmt_type,
                year=year,
                unit=unit,
                source_page=source_page,
                confidence=avg_conf,
                fields=fields,
            )

            # Validation
            if stmt_type == "balance_sheet":
                val = validate_balance_sheet(
                    fields.get("total_assets"),
                    fields.get("total_liabilities"),
                    fields.get("equity"),
                )
                stmt.warnings = val.warnings

            elif stmt_type == "income_statement":
                val = validate_income_statement(
                    fields.get("revenue") or fields.get("net_banking_income"),
                    fields.get("net_income"),
                    fields.get("gross_profit"),
                )
                stmt.warnings = val.warnings

            statements[key] = stmt

        return statements

    def _compute_quality(self, metrics: list[ExtractedMetric], page_count: int) -> float:
        """Note de qualité du rapport entier, entre 0 et 1 :
        confiance moyenne (60 %) + couverture (40 %)."""
        if not metrics:
            return 0.0
        avg_conf = sum(m.confidence for m in metrics) / len(metrics)
        n_distinct = len({m.normalized_name for m in metrics})
        coverage = min(1.0, n_distinct / 10)   # 10 distinct metrics → full coverage
        return round((avg_conf * 0.6 + coverage * 0.4), 4)

    @staticmethod
    def _hash_file(path: Path) -> str:
        if not path.exists():
            return ""
        sha = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                sha.update(chunk)
        return sha.hexdigest()
