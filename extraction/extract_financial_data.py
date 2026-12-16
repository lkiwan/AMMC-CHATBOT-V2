# L'outil d'extraction financière en masse : il lance
# l'extracteur (extraction/financial_extractor.py) sur les
# rapports et écrit les résultats dans PostgreSQL. C'est LUI
# qui transmet le seuil de confiance de config.py (0,4).

"""
Run FinancialExtractor on all PDFs and persist results to PostgreSQL.

Idempotent: skips reports already extracted (status=completed).
Run: python scripts/extract_financial_data.py [--force] [--company SLUG] [--limit N]
"""
from __future__ import annotations

import argparse
import logging
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional



sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config import EXTRACTION_CONFIDENCE_THRESHOLD, EXTRACTION_DEBUG
from db.models import (
    BalanceSheet, CashFlow, Company, DividendEvent,
    ExtractionError, FinancialMetric, IncomeStatement, Report,
    SharesOutstanding,
)
from db.session import check_connection, get_db
from extraction.confidence import is_plausible_magnitude
from extraction.financial_extractor import ExtractionResult, FinancialExtractor
from extraction.vocabulary import value_to_mad

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger(__name__)


def _merge_statement(existing, fields: dict, stmt) -> None:
    """Met à jour un état déjà en base avec une nouvelle extraction.

    Règle de fusion : une valeur nouvelle NON VIDE remplace
    l'ancienne ; une valeur vide n'efface jamais ce qui existe.
    Avant ce correctif, un état écrit une première fois n'était
    JAMAIS mis à jour : la ré-extraction de COSUMAR 2021 laissait
    en base l'ancien flux d'exploitation faux (la capacité
    d'autofinancement, 1 353,9) alors que le document donne
    2 073,2 — et les indicateurs, eux, étaient bien corrigés.
    """
    columns = existing.__table__.columns
    for name, value in fields.items():
        # Étape 75 : un zéro fantôme (cellule vide lue 0) ne
        # remplace jamais une vraie valeur déjà en base —
        # 0,0 n'est pas None, il passait la garde ci-dessous.
        if value == 0 and getattr(existing, name, None):
            continue
        if value is not None and name in columns:
            setattr(existing, name, value)
    if stmt.unit:
        existing.unit = stmt.unit
    if stmt.source_page:
        existing.source_page = stmt.source_page
    existing.confidence = stmt.confidence


def persist_result(db, report: Report, result: ExtractionResult,
                   replace: bool = False) -> None:
    """Write extracted data to PostgreSQL (metrics + statements).

    replace=True (--force) : l'ancienne extraction du rapport est
    d'abord effacée, puis la nouvelle est écrite — voir Étape 30
    plus bas."""

    # Update report status
    report.extraction_status  = result.extraction_status
    report.extraction_quality = result.extraction_quality
    if result.file_hash and not report.file_hash:
        report.file_hash = result.file_hash
    if result.page_count and not report.page_count:
        report.page_count = result.page_count

    company_id = report.company_id

    # Garde-fou textes trop longs (ajouté le 2026-12-03) : les colonnes
    # metric_name (300), raw_value (200) et unit (50) sont bornées.
    # Quand pdfplumber colle un paragraphe entier dans la case
    # « libellé », l'insertion dépassait la borne et PostgreSQL
    # annulait TOUT le rapport (StringDataRightTruncation) — c'était
    # la cause unique des 14 derniers rapports en échec. On tronque
    # le texte de provenance ; le nom normalisé, lui, est court par
    # construction et n'est jamais touché.
    def _trunc(s, n):
        return s[:n] if isinstance(s, str) and len(s) > n else s

    # Garde-fou valeurs monstres (ajouté le 2026-12-02) : les colonnes
    # NUMERIC(20, 4) refusent toute valeur ≥ 10^16, et le critère
    # « plausible » de la confiance (borne 10^15) n'est qu'un signal
    # doux — un monstre gardait une note de 0,85 et passait le seuil.
    # Résultat : 62 rapports entiers perdus pour UN chiffre absurde
    # (NumericValueOutOfRange, transaction annulée). Ici, on écarte
    # le chiffre monstre, jamais le rapport.
    # Étape 75 : la borne est maintenant en MAD, unité comprise
    # (5 000 milliards, comme l'Étape 74) — la borne brute
    # 10^15 laissait passer les nombres collés en KMAD/MMAD,
    # qui étaient stockés puis servis.
    def _safe(v, unit=None):
        if v is not None and not is_plausible_magnitude(v, unit):
            return None
        return v

    # Étape 30 (2026-12-04) : en mode replace, on efface d'abord
    # TOUT ce que l'ancienne extraction de CE rapport avait écrit
    # (indicateurs + les 3 états). Sans cela, deux pièges
    # gardaient les erreurs pour toujours : (1) une ligne n'était
    # remplacée que par une ligne PLUS confiante — les fausses
    # lignes « % » à confiance 1,00 de l'Étape 29 battaient les
    # lignes justes à 0,85 ; (2) une ligne absente de la nouvelle
    # extraction (le faux « résultat net » ESG de CIH) n'était
    # jamais supprimée. Le mode normal (sans --force) garde
    # l'ancien comportement de fusion prudente.
    if replace:
        db.query(FinancialMetric).filter_by(report_id=report.id).delete()
        for _model in (IncomeStatement, BalanceSheet, CashFlow):
            db.query(_model).filter_by(report_id=report.id).delete()
        # Étape 82 : les événements dividende sourcés par ce
        # rapport sont régénérés aussi (pas d'accumulation).
        db.query(DividendEvent).filter_by(report_id=report.id).delete()
        db.flush()

    # ── Financial metrics ─────────────────────────────────────────────────────
    for m in result.metrics:
        # Étape 76 : un zéro n'est jamais stocké. Une cellule
        # vide ou une sous-ligne à 0 (« Capitaux propres
        # assimilés (B) ») devenait un zéro fantôme en
        # concurrence avec la vraie ligne (69 mesurés le
        # 16 décembre) ; un vrai 0 pour un poste clé est
        # indiscernable d'une absence — l'absence honnête
        # répondra.
        if m.value == 0:
            continue
        if m.value is not None and not is_plausible_magnitude(
                m.value, m.unit):
            logger.warning(
                "Valeur monstre ignorée (rapport %s, %s, %s) : %s %s",
                report.id, m.normalized_name, m.year, m.value, m.unit,
            )
            continue
        # Étape 81 : la clé porte le scope — consolidé et
        # social du même champ coexistent, chacun sa ligne.
        scope = getattr(m, "scope", None) or "inconnu"
        existing = (
            db.query(FinancialMetric)
            .filter_by(
                report_id              = report.id,
                normalized_metric_name = m.normalized_name,
                year                   = m.year,
                scope                  = scope,
            )
            .first()
        )
        if existing:
            # Étape 30 : une ligne stockée avec l'unité « % » est
            # toujours fausse pour un montant (Étape 29) — elle
            # est remplacée quelle que soit sa confiance, même
            # hors mode replace.
            # Étape 75, même famille : un zéro fantôme stocké
            # est remplacé par toute vraie valeur, et un zéro
            # nouveau ne remplace jamais une vraie valeur.
            if m.value == 0 and existing.value:
                continue
            if (m.confidence > existing.confidence
                    or (existing.unit or "") == "%"
                    or (not existing.value and m.value)):
                existing.raw_value         = _trunc(m.raw_value, 200)
                existing.value             = m.value
                existing.unit              = _trunc(m.unit, 50)
                existing.confidence        = m.confidence
                existing.validation_warning = m.validation_warning
                # Étape 81 : provenance à jour avec la valeur.
                existing.framework  = getattr(m, "framework", None)
                existing.value_mad  = value_to_mad(m.value, m.unit)
                existing.unit_source = None if m.unit else "inconnue"
                existing.parent_field = getattr(m, "parent_field", None)
                existing.quarantined = bool(
                    getattr(m, "quarantined", False))
                existing.quarantine_reason = getattr(
                    m, "quarantine_reason", None)
            continue

        db.add(FinancialMetric(
            company_id             = company_id,
            report_id              = report.id,
            year                   = m.year,
            metric_name            = _trunc(m.metric_name, 300),
            normalized_metric_name = m.normalized_name,
            metric_category        = m.metric_category,
            statement_type         = m.statement_type,
            raw_value              = _trunc(m.raw_value, 200),
            value                  = m.value,
            unit                   = _trunc(m.unit, 50),
            currency               = m.currency,
            # Étape 81 (Phase 0) : scope persisté, cadre quand
            # connu, valeur MAD convertie une fois ici.
            scope                  = scope,
            framework              = getattr(m, "framework", None),
            value_mad              = value_to_mad(m.value, m.unit),
            unit_source            = None if m.unit else "inconnue",
            source_page            = m.source_page,
            source_text            = m.source_text,
            confidence             = m.confidence,
            extraction_method      = m.extraction_method,
            validation_warning     = m.validation_warning,
            parent_field           = getattr(m, "parent_field", None),
            quarantined            = bool(
                getattr(m, "quarantined", False)),
            quarantine_reason      = getattr(
                m, "quarantine_reason", None),
        ))

    # ── Dividendes et actions (Étape 82, Phase 2) ─────────────
    for event in getattr(result, "dividend_events", []) or []:
        fiscal_year = event.fiscal_year
        if fiscal_year is None:
            # Proposition lue dans le rapport N = exercice N ;
            # versement pendant N = exercice N-1.
            fiscal_year = (
                report.year - 1 if event.paid_in_report_year
                else report.year
            )
        existing_event = (
            db.query(DividendEvent)
            .filter_by(company_id=company_id,
                       fiscal_year=fiscal_year,
                       source_kind=event.source_kind)
            .first()
        )
        if existing_event is None:
            db.add(DividendEvent(
                company_id=company_id,
                fiscal_year=fiscal_year,
                dps_mad=event.dps_mad,
                total_mad=event.total_mad,
                payment_date=event.payment_date,
                detachment_date=event.detachment_date,
                source_kind=event.source_kind,
                source_page=event.source_page,
                report_id=report.id,
                confidence=event.confidence,
            ))
        elif event.confidence >= (existing_event.confidence or 0):
            for attr in ("dps_mad", "total_mad", "payment_date",
                         "detachment_date", "source_page"):
                value = getattr(event, attr)
                if value is not None:
                    setattr(existing_event, attr, value)
            existing_event.report_id = report.id
            existing_event.confidence = event.confidence

    shares = getattr(result, "shares", None)
    if shares is not None:
        existing_shares = (
            db.query(SharesOutstanding)
            .filter_by(company_id=company_id, year=report.year)
            .first()
        )
        if existing_shares is None:
            db.add(SharesOutstanding(
                company_id=company_id,
                year=report.year,
                shares_end=shares.shares_end,
                shares_weighted_avg=shares.shares_weighted_avg,
                treasury_shares=shares.treasury_shares,
                nominal_mad=shares.nominal_mad,
                source_page=shares.source_page,
                report_id=report.id,
                confidence=shares.confidence,
            ))
        else:
            for attr in ("shares_end", "shares_weighted_avg",
                         "treasury_shares", "nominal_mad",
                         "source_page"):
                value = getattr(shares, attr)
                if value is not None and (
                        getattr(existing_shares, attr) is None
                        or shares.confidence
                        >= (existing_shares.confidence or 0)):
                    setattr(existing_shares, attr, value)
            existing_shares.report_id = report.id
            existing_shares.confidence = max(
                existing_shares.confidence or 0, shares.confidence)


    # ── Structured statements ─────────────────────────────────────────────────
    # Le schéma impose UN état par rapport (report_id unique dans
    # income_statements, balance_sheets et cash_flows) : on ne persiste
    # que l'état de l'année du rapport lui-même. L'année comparative
    # (N-1, présente dans les tableaux) aura son propre état quand le
    # rapport de cette année-là sera traité ; ses chiffres restent de
    # toute façon conservés dans financial_metrics, qui accepte toutes
    # les années. Sans ce filtre, l'insertion du 2e état violait la
    # contrainte d'unicité et faisait tout échouer (constaté le
    # 2026-12-02 sur COSUMAR 2021 : états 2021 + 2020 pour un rapport).
    for key, stmt in result.statements.items():
        year = stmt.year
        if year != report.year:
            continue
        # Même garde-fou que pour les indicateurs : un champ monstre
        # devient None au lieu de faire échouer tout l'état.
        f    = {k: (_safe(v, stmt.unit)
                    if isinstance(v, (int, float)) else v)
                for k, v in stmt.fields.items()}

        if stmt.statement_type == "income_statement":
            existing = db.query(IncomeStatement).filter_by(
                company_id=company_id, report_id=report.id, year=year
            ).first()
            if existing:
                _merge_statement(existing, f, stmt)
            else:
                db.add(IncomeStatement(
                    company_id             = company_id,
                    report_id              = report.id,
                    year                   = year,
                    revenue                = f.get("revenue"),
                    net_banking_income     = f.get("net_banking_income"),
                    gross_profit           = f.get("gross_profit"),
                    operating_income       = f.get("operating_income"),
                    ebitda                 = f.get("ebitda"),
                    finance_result         = f.get("finance_result"),
                    profit_before_tax      = f.get("profit_before_tax"),
                    income_tax             = f.get("income_tax"),
                    net_income             = f.get("net_income"),
                    net_income_group_share = f.get("net_income_group_share"),
                    minority_interests     = f.get("minority_interests"),
                    currency               = stmt.currency,
                    unit                   = stmt.unit,
                    source_page            = stmt.source_page,
                    confidence             = stmt.confidence,
                ))

        elif stmt.statement_type == "balance_sheet":
            existing = db.query(BalanceSheet).filter_by(
                company_id=company_id, report_id=report.id, year=year
            ).first()
            if existing:
                _merge_statement(existing, f, stmt)
                from extraction.validator import validate_balance_sheet
                val = validate_balance_sheet(
                    existing.total_assets,
                    existing.total_liabilities,
                    existing.equity,
                )
                existing.balance_check_passed    = val.passed
                existing.balance_discrepancy_pct = val.discrepancy_pct
            else:
                from extraction.validator import validate_balance_sheet
                val = validate_balance_sheet(
                    f.get("total_assets"),
                    f.get("total_liabilities"),
                    f.get("equity"),
                )
                db.add(BalanceSheet(
                    company_id               = company_id,
                    report_id                = report.id,
                    year                     = year,
                    total_assets             = f.get("total_assets"),
                    current_assets           = f.get("current_assets"),
                    non_current_assets       = f.get("non_current_assets"),
                    cash                     = f.get("cash"),
                    receivables              = f.get("receivables"),
                    inventory                = f.get("inventory"),
                    total_liabilities        = f.get("total_liabilities"),
                    current_liabilities      = f.get("current_liabilities"),
                    non_current_liabilities  = f.get("non_current_liabilities"),
                    debt                     = f.get("debt"),
                    equity                   = f.get("equity"),
                    balance_check_passed     = val.passed,
                    balance_discrepancy_pct  = val.discrepancy_pct,
                    currency                 = stmt.currency,
                    unit                     = stmt.unit,
                    source_page              = stmt.source_page,
                    confidence               = stmt.confidence,
                ))

        elif stmt.statement_type == "cash_flow":
            existing = db.query(CashFlow).filter_by(
                company_id=company_id, report_id=report.id, year=year
            ).first()
            if existing:
                _merge_statement(existing, f, stmt)
            else:
                db.add(CashFlow(
                    company_id           = company_id,
                    report_id            = report.id,
                    year                 = year,
                    operating_cash_flow  = f.get("operating_cash_flow"),
                    investing_cash_flow  = f.get("investing_cash_flow"),
                    financing_cash_flow  = f.get("financing_cash_flow"),
                    capex                = f.get("capex"),
                    free_cash_flow       = f.get("free_cash_flow"),
                    net_change_in_cash   = f.get("net_change_in_cash"),
                    currency             = stmt.currency,
                    unit                 = stmt.unit,
                    source_page          = stmt.source_page,
                    confidence           = stmt.confidence,
                ))


def _extract_one(pdf_path_str: str):
    """Étape 78 : extraction d'UN rapport dans un processus
    ouvrier (le goulot est pdfplumber, pas la base). La
    persistance reste dans le processus principal, en série."""
    extractor = FinancialExtractor(
        confidence_threshold=EXTRACTION_CONFIDENCE_THRESHOLD,
        debug=EXTRACTION_DEBUG,
    )
    return extractor.extract(Path(pdf_path_str))


def _persist_outcome(report_id, filename, result, exc, force) -> str:
    """Écrit le résultat (ou l'erreur) d'un rapport et rend
    son statut : ok / ocr / fail."""
    if exc is not None:
        logger.error("Unhandled error for %s: %s", filename, exc)
        with get_db() as db:
            db.add(ExtractionError(
                report_id     = report_id,
                filename      = filename,
                error_type    = type(exc).__name__,
                error_message = str(exc),
                stack_trace   = "".join(
                    traceback.format_exception(
                        type(exc), exc, exc.__traceback__)),
            ))
            r = db.query(Report).get(report_id)
            r.extraction_status = "failed"
        return "fail"
    with get_db() as db:
        r = db.query(Report).get(report_id)
        persist_result(db, r, result, replace=force)
    if result.extraction_status == "ocr_required":
        return "ocr"
    if result.extraction_status in ("completed", "partial"):
        logger.info(
            "  -> %d metrics, quality=%.2f, years=%s",
            result.n_metrics, result.extraction_quality,
            result.years_covered,
        )
        return "ok"
    logger.warning("  -> failed: %s", result.errors)
    return "fail"


def _load_checkpoint(path: Optional[str]) -> set:
    """Étape 79 : ids des rapports déjà ré-extraits lors d'une
    session précédente (un id par ligne). Fichier absent = rien
    de fait. Les lignes illisibles sont ignorées : au pire un
    rapport est refait, jamais sauté à tort."""
    done_ids = set()
    if not path:
        return done_ids
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return done_ids
    lines = text.splitlines()
    if text and not text.endswith("\n") and lines:
        # Derniere ligne sans retour a la ligne = ecriture
        # interrompue (ex. « 104 » tronque en « 10 ») : on
        # l'ignore, ce rapport sera refait.
        lines = lines[:-1]
    for line in lines:
        line = line.strip()
        if line.isdigit():
            done_ids.add(int(line))
    return done_ids


def _record_checkpoint(path: Optional[str], report_id) -> None:
    """Note un rapport comme fait, APRÈS sa persistance en base :
    si le PC s'éteint entre les deux, le rapport est simplement
    refait à la reprise — jamais perdu, jamais sauté."""
    if not path:
        return
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(f"{report_id}\n")
        fh.flush()


def run_extraction(
    force: bool = False,
    company_filter: Optional[str] = None,
    limit: Optional[int] = None,
    workers: int = 1,
    checkpoint: Optional[str] = None,
) -> None:
    if not check_connection():
        logger.error("Cannot connect to PostgreSQL — is docker compose up?")
        sys.exit(1)

    extractor = FinancialExtractor(
        confidence_threshold=EXTRACTION_CONFIDENCE_THRESHOLD,
        debug=EXTRACTION_DEBUG,
    )

    # On copie les valeurs simples (id, chemin, nom de fichier) pendant
    # que la session est ouverte : une fois le bloc « with » fermé, les
    # objets Report sont détachés de la session et lire leurs attributs
    # lève DetachedInstanceError (constaté le 2026-12-02). La boucle
    # travaille donc sur ces tuples, et chaque écriture rouvre une
    # session pour recharger le rapport par son id.
    with get_db() as db:
        q = db.query(Report)
        if not force:
            q = q.filter(Report.extraction_status.in_(["pending", "partial", "failed"]))
        if company_filter:
            q = q.join(Company).filter(Company.normalized_name == company_filter)
        if limit:
            q = q.limit(limit)
        reports = [(r.id, r.pdf_path, r.pdf_filename) for r in q.all()]

    # Étape 79 : reprise après interruption. Sans checkpoint,
    # un arrêt (PC éteint, Ctrl+C) perdait tout : --force refait
    # les 468 depuis zéro, et sans --force les rapports pas
    # encore refaits sont « completed » (ancienne extraction)
    # donc sautés avec leurs anciennes erreurs. Le checkpoint
    # distingue « refait par le nouvel moteur » du reste.
    already_done = _load_checkpoint(checkpoint)
    if already_done:
        before = len(reports)
        reports = [r for r in reports if r[0] not in already_done]
        logger.info(
            "Checkpoint %s : %d rapports deja refaits, sautes",
            checkpoint, before - len(reports))

    logger.info("Reports to process: %d", len(reports))

    job_started = datetime.now(timezone.utc)
    counts = {"ok": 0, "ocr": 0, "fail": 0}

    todo = []
    for report_id, report_path, report_filename in reports:
        pdf_path = Path(report_path) if report_path else None
        if not pdf_path or not pdf_path.exists():
            logger.warning("PDF not found: %s", report_filename)
            with get_db() as db:
                r = db.query(Report).get(report_id)
                r.extraction_status = "failed"
            counts["fail"] += 1
        else:
            todo.append((report_id, pdf_path))

    done = 0
    if workers and workers > 1:
        # Étape 78 : extraction en parallèle (468 rapports en
        # série = des heures de PC allumé ; le travail est
        # indépendant par rapport).
        from concurrent.futures import (
            ProcessPoolExecutor, as_completed)
        pool = ProcessPoolExecutor(max_workers=workers)
        try:
            futures = {
                pool.submit(_extract_one, str(pdf_path)):
                    (report_id, pdf_path.name)
                for report_id, pdf_path in todo
            }
            for future in as_completed(futures):
                report_id, filename = futures[future]
                done += 1
                logger.info("[%d/%d] %s", done, len(todo), filename)
                try:
                    outcome = _persist_outcome(
                        report_id, filename, future.result(),
                        None, force)
                except Exception as exc:
                    outcome = _persist_outcome(
                        report_id, filename, None, exc, force)
                counts[outcome] += 1
                if outcome in ("ok", "ocr"):
                    _record_checkpoint(checkpoint, report_id)
        except KeyboardInterrupt:
            # Sans ceci, le « with » du pool attendait la fin des
            # 468 taches en file : Ctrl+C ne stoppait rien.
            pool.shutdown(wait=False, cancel_futures=True)
            logger.warning(
                "Interrompu apres %d/%d rapports. Relancer la "
                "meme commande pour reprendre (checkpoint).",
                done, len(todo))
            raise
        else:
            pool.shutdown(wait=True)
    else:
        for report_id, pdf_path in todo:
            done += 1
            logger.info("[%d/%d] Extracting: %s",
                        done, len(todo), pdf_path.name)
            try:
                outcome = _persist_outcome(
                    report_id, pdf_path.name,
                    extractor.extract(pdf_path), None, force)
            except Exception as exc:
                outcome = _persist_outcome(
                    report_id, pdf_path.name, None, exc, force)
            counts[outcome] += 1
            if outcome in ("ok", "ocr"):
                _record_checkpoint(checkpoint, report_id)

    n_ok, n_ocr, n_fail = counts["ok"], counts["ocr"], counts["fail"]

    duration = (datetime.now(timezone.utc) - job_started).total_seconds()

    logger.info(
        "Extraction complete: ok=%d, ocr_required=%d, failed=%d in %.0fs",
        n_ok, n_ocr, n_fail, duration,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract financial data from PDFs → PostgreSQL")
    parser.add_argument("--force",   action="store_true",
                        help="Re-extract even already-completed reports")
    parser.add_argument("--company", metavar="SLUG",
                        help="Only process one company (normalized_name)")
    parser.add_argument("--limit",   type=int, metavar="N",
                        help="Process at most N reports")
    parser.add_argument("--workers", type=int, metavar="N", default=1,
                        help="Parallel extraction processes")
    parser.add_argument("--checkpoint", metavar="PATH", default=None,
                        help="File recording finished report ids; "
                             "rerunning the same command resumes "
                             "where it stopped")
    args = parser.parse_args()
    run_extraction(force=args.force, company_filter=args.company,
                   limit=args.limit, workers=args.workers,
                   checkpoint=args.checkpoint)


if __name__ == "__main__":
    main()
