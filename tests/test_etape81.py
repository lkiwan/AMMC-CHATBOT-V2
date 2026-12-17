"""Étape 81 — Phase 0 du plan gabarits (fondations).

- Le scope n'était pas persisté (booléen en mémoire) :
  impossible d'auditer un mélange consolidé/social.
- value_mad convertie une fois à l'écriture, mêmes facteurs
  extraction/serving.
- Registre des 31 champs : une vérité, alias extraction et
  question séparés, miroir base synchronisable.
- Alias sociétés : bmce → Bank of Africa, ocp → frontière
  honnête préparée, wafa ≠ attijariwafa.
- Picker scope-aware sans régression sur les lignes
  héritées 'inconnu' (données live actuelles).
"""

import sys
import types as _types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

for _name in ("chromadb", "openai", "pytesseract"):
    if _name not in sys.modules:
        _stub = _types.ModuleType(_name)
        _stub.__getattr__ = lambda _attr: object
        sys.modules[_name] = _stub

import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

import api.chat as chat
import api.direct_answers as da
from db.models import (
    Base, Company, CompanyAlias, FieldRegistry, FinancialMetric, Report,
)
from extraction.registry import FIELDS, REGISTRY_VERSION, sync_field_registry
from extraction.vocabulary import METRIC_ALIASES, UNIT_TO_MAD, value_to_mad

_META = {
    "cosumar_2024": {
        "company": "COSUMAR", "company_normalized": "cosumar",
        "sector": "Agro alimentaire", "year": "2024",
    },
    "bank_of_africa_2024": {
        "company": "BANK OF AFRICA",
        "company_normalized": "bank_of_africa",
        "sector": "Banques", "year": "2024",
    },
    "attijariwafa_bank_2024": {
        "company": "ATTIJARIWAFA BANK",
        "company_normalized": "attijariwafa_bank",
        "sector": "Banques", "year": "2024",
    },
    "wafa_assurance_2024": {
        "company": "WAFA ASSURANCE",
        "company_normalized": "wafa_assurance",
        "sector": "Assurances et Courtage", "year": "2024",
    },
}


def _setup_meta(monkeypatch):
    monkeypatch.setattr(chat, "_scraper_meta", _META)
    monkeypatch.setattr(chat, "_COMPANY_INDEX", None)


@pytest.fixture()
def db81(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    monkeypatch.setattr(da, "SessionLocal", Session)
    db = Session()
    company = Company(name="COSUMAR", normalized_name="cosumar")
    db.add(company)
    db.flush()
    report = Report(company_id=company.id, year=2024)
    db.add(report)
    db.commit()
    yield db, company, report
    db.close()


def _metric(company, report, year=2024, name="net_income", value=850.3,
            unit="MMAD", confidence=0.95, **kw):
    return FinancialMetric(
        company_id=company.id, report_id=report.id, year=year,
        metric_name=name, normalized_metric_name=name,
        value=value, unit=unit, confidence=confidence,
        source_page=24, **kw,
    )


# ── Schéma ────────────────────────────────────────────────────

def test_migration_columns_exist_on_model(db81):
    db, _c, _r = db81
    cols = {c["name"] for c in inspect(db.bind).get_columns("financial_metrics")}
    assert {"scope", "framework", "value_mad", "unit_source",
            "is_restated", "parent_field", "segment"} <= cols
    tables = set(inspect(db.bind).get_table_names())
    assert {"field_registry", "company_aliases"} <= tables


def test_legacy_row_defaults_to_inconnu(db81):
    db, company, report = db81
    row = _metric(company, report)
    db.add(row)
    db.commit()
    db.refresh(row)
    assert row.scope == "inconnu"
    assert row.is_restated is False
    assert row.value_mad is None  # pas encore convertie : lecture en secours


# ── Unités partagées ──────────────────────────────────────────

def test_unit_factors_single_truth():
    assert UNIT_TO_MAD == {
        "MAD": 1.0, "KMAD": 1_000.0,
        "MMAD": 1_000_000.0, "BMMAD": 1_000_000_000.0,
    }
    assert da._UNIT_TO_MAD is UNIT_TO_MAD
    assert value_to_mad(36_699, "MMAD") == 36_699_000_000
    assert value_to_mad(100, None) is None
    assert value_to_mad(100, "%") is None
    assert value_to_mad(None, "MAD") is None


def test_row_mad_prefers_stored_value_mad(db81):
    db, company, report = db81
    row = _metric(company, report, value=850.3, unit="MMAD",
                  value_mad=850_300_000)
    assert da.row_mad(row) == 850_300_000
    legacy = _metric(company, report, value=850.3, unit="MMAD")
    assert da.row_mad(legacy) == pytest.approx(850_300_000)


def test_human_units():
    assert da.format_mad_human(11_682_774_000) == "≈ 11,7 milliards de MAD"
    assert da.format_mad_human(850_300_000) is None
    assert da.format_mad_human(None) is None


# ── Registre des champs ───────────────────────────────────────

def test_registry_covers_31_fields():
    # Étape 82 : le registre a grandi (gabarit banque) ; les
    # 31 champs d'origine y sont toujours, noms inchangés.
    assert set(METRIC_ALIASES) <= set(FIELDS)
    for name, f in FIELDS.items():
        assert f.label_fr and f.label_fr != name
        assert f.category != "other" or name in (
            "dividend_per_share", "dividends")
        if name in METRIC_ALIASES:
            # Étape 85 : les alias de gabarit PCG/IFRS
            # s'ajoutent aux alias communs, sans les retirer.
            assert set(METRIC_ALIASES[name]) <= set(f.aliases_extract)
        assert f.aliases_question, name
    assert FIELDS["dividend_per_share"].unit_family == "par_action"
    assert REGISTRY_VERSION >= 1


def test_registry_positive_set_matches_serving():
    from extraction.registry import STRUCTURALLY_POSITIVE

    assert set(STRUCTURALLY_POSITIVE) == da._POSITIVE_METRICS
    for name in STRUCTURALLY_POSITIVE:
        assert FIELDS[name].structurally_positive


def test_sync_field_registry(db81):
    db, _c, _r = db81
    assert sync_field_registry(db) == len(FIELDS)
    db.commit()
    rows = db.query(FieldRegistry).all()
    assert len(rows) == len(FIELDS)
    rn = db.query(FieldRegistry).filter_by(name="net_income").one()
    assert rn.label_fr == "Résultat net"
    assert "rn" in rn.aliases_question
    # Idempotent : deuxième synchro, même compte.
    assert sync_field_registry(db) == len(FIELDS)
    db.commit()
    assert db.query(FieldRegistry).count() == len(FIELDS)


# ── Persistance scope / value_mad ─────────────────────────────

def test_persist_writes_scope_framework_value_mad(db81):
    from extraction.extract_financial_data import persist_result
    from extraction.financial_extractor import (
        ExtractedMetric, ExtractionResult,
    )

    db, company, report = db81
    result = ExtractionResult(
        pdf_path="x.pdf", file_hash="", page_count=10,
        ocr_required=False, ocr_reason="",
        extraction_status="completed",
        metrics=[
            ExtractedMetric(
                metric_name="Chiffre d'affaires",
                normalized_name="revenue",
                metric_category="revenue",
                statement_type="income_statement",
                year=2024, raw_value="36 699", value=36_699.0,
                unit="MMAD", confidence=0.95, source_page=24,
                consolidated=True, scope="consolide",
                framework="ifrs",
            ),
            ExtractedMetric(
                metric_name="Chiffre d'affaires",
                normalized_name="revenue",
                metric_category="revenue",
                statement_type="income_statement",
                year=2024, raw_value="18 391", value=18_391.0,
                unit="MMAD", confidence=0.95, source_page=78,
                consolidated=False, scope="social",
                framework="ifrs",
            ),
            ExtractedMetric(
                metric_name="Résultat net",
                normalized_name="net_income",
                metric_category="profitability",
                statement_type="income_statement",
                year=2024, raw_value="850", value=850.0,
                unit=None, confidence=0.9, source_page=25,
            ),
        ],
    )
    persist_result(db, report, result)
    db.commit()
    rows = db.query(FinancialMetric).all()
    assert len(rows) == 3  # consolidé ET social coexistent
    by_scope = {r.scope: r for r in rows
                if r.normalized_metric_name == "revenue"}
    assert float(by_scope["consolide"].value_mad) == 36_699_000_000
    assert by_scope["consolide"].framework == "ifrs"
    assert float(by_scope["social"].value) == 18_391.0
    rn = [r for r in rows if r.normalized_metric_name == "net_income"][0]
    assert rn.scope == "inconnu"
    assert rn.value_mad is None
    assert rn.unit_source == "inconnue"


# ── Picker scope-aware, sans régression ───────────────────────

def test_picker_prefers_consolide_then_inconnu_then_social(db81):
    db, company, report = db81
    db.add_all([
        _metric(company, report, name="revenue", value=100.0,
                scope="social", confidence=0.99),
        _metric(company, report, name="revenue", value=200.0,
                scope="inconnu", confidence=0.90),
        _metric(company, report, name="revenue", value=300.0,
                scope="consolide", confidence=0.80),
    ])
    db.commit()
    best = da._best_rows(db, company, "revenue")
    assert float(best[2024].value) == 300.0


def test_picker_unknown_scope_unchanged(db81):
    """Données live actuelles : toutes 'inconnu' — le choix
    reste confiance d'abord, comme avant l'Étape 81."""
    db, company, report = db81
    db.add_all([
        _metric(company, report, name="revenue", value=100.0,
                confidence=0.80),
        _metric(company, report, name="revenue", value=200.0,
                confidence=0.95),
    ])
    db.commit()
    # Même clé d'unicité (rapport, champ, année, scope) :
    # en base réelle une seule ligne existe par rapport ;
    # ici on vérifie le rang directement.
    rows = db.query(FinancialMetric).all()
    ranked = sorted(rows, key=lambda r: da._row_rank(db, r))
    assert float(ranked[-1].value) == 200.0


def test_social_only_is_served_and_labelled(db81):
    db, company, report = db81
    db.add(_metric(company, report, name="revenue", value=18_391.0,
                   scope="social"))
    db.commit()
    best = da._best_rows(db, company, "revenue")
    text = da._render_single(company, best[2024], {"page": 78})
    assert "comptes sociaux" in text


def test_render_single_human_parenthetical(db81):
    db, company, report = db81
    row = _metric(company, report, name="net_income",
                  value=11_682_774.0, unit="KMAD",
                  value_mad=11_682_774_000)
    text = da._render_single(company, row, {"page": 10})
    assert "11 682 774 milliers de MAD (≈ 11,7 milliards de MAD)" in text


# ── Alias sociétés / frontières ───────────────────────────────

def test_bmce_resolves_to_bank_of_africa(monkeypatch):
    _setup_meta(monkeypatch)
    assert chat._resolve_company("rn bmce 2024", None) == "bank_of_africa"
    assert chat._resolve_company("boa 2024", None) == "bank_of_africa"
    assert chat._resolve_company("attijari 2024", None) == "attijariwafa_bank"


def test_wafa_is_not_attijariwafa(monkeypatch):
    _setup_meta(monkeypatch)
    assert chat._resolve_company("dividende wafa 2024", None) == "wafa_assurance"


def test_ocp_boundary_answer(monkeypatch):
    _setup_meta(monkeypatch)
    answer = chat._unknown_company_answer("rn ocp 2024")
    assert answer is not None
    assert "n'est pas cotée" in answer[0]
    # Question de cotation sans indicateur : frontière aussi.
    answer = chat._unknown_company_answer("wach ocp cotée ?")
    assert answer is not None
    assert "pas d'actions OCP" in answer[0]


def test_banque_populaire_boundary(monkeypatch):
    _setup_meta(monkeypatch)
    answer = chat._unknown_company_answer(
        "résultat net de la banque populaire en 2024")
    assert answer is not None
    assert "n'est pas coté" in answer[0]


def test_known_company_not_boundary(monkeypatch):
    _setup_meta(monkeypatch)
    assert chat._unknown_company_answer("rn cosumar 2024") is None
    assert chat._unknown_company_answer("rn bmce 2024") is None


def test_sync_company_aliases(db81):
    from api.company_aliases import ALIASES, sync_company_aliases

    db, company, _r = db81
    n = sync_company_aliases(db, {"cosumar": company.id})
    db.commit()
    assert n == len(ALIASES)
    ocp = db.query(CompanyAlias).filter_by(alias_folded="ocp").one()
    assert ocp.status == "non_cotee" and ocp.company_id is None
    bmce = db.query(CompanyAlias).filter_by(alias_folded="bmce").one()
    assert bmce.status == "ancien_nom"


def test_ocp_listing_question_boundary_even_if_in_corpus(monkeypatch):
    """OCP est dans le corpus (obligataire) mais non cotée en
    actions : la question de cotation reçoit la frontière."""
    import api.chat as chat
    monkeypatch.setattr(chat, "_resolve_company", lambda q, s: "ocp")
    ans = chat._unknown_company_answer(
        "wach ocp cotée ? bghit nchri actions ocp")
    assert ans is not None
    assert "OCP" in ans[0]
    # question de chiffre : chemin normal (pas de frontière)
    assert chat._unknown_company_answer("rn ocp 2024") is None
