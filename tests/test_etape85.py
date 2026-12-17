"""Étape 85 — Phase 3 (gabarits PCG social + IFRS industriel)
+ correctifs batterie Étape 83/84.

- Registre : 59 champs de plus (151), gabarits pcg (67 lignes)
  et ifrs_industriel (61) en ordre d'impression.
- Matching contraint par cadre : homonymes PCG (trésorerie-
  passif, capitaux propres assimilés, ventes de marchandises)
  et IFRS (coût des ventes…) ; hors gabarit, inchangé ; pas
  de PNB hors banque, EBE ≠ EBITDA.
- Identités de cascade + masses, sémantique Étape 83
  (ingrédients seuls, scope inconnu jamais jugé).
- Ratios débloqués : rotation/délais, liquidité, autonomie,
  gearing (≠ levier).
- Rendu bilan/CPC dans l'ordre du gabarit dès 4 champs
  spécifiques, repli tables larges.
- Modèle injoignable/saturé : message propre, jamais de
  dump d'extraits bruts.
- Garde anti-colonne-comparative adjacente (bug Étape 84,
  données pas encore ré-extraites), valeurs égales légitimes
  protégées.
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
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import api.chat as chat
import api.direct_answers as da
import api.ratios as ratios
import api.statement_tables as statement_tables
from db.models import Base, CashFlow, Company, FinancialMetric, Report
from extraction.financial_extractor import (
    ExtractedMetric, _is_ifrs_ind_statement_page,
    _is_pcg_statement_page,
)
from extraction.identities import check_identities
from extraction.registry import (
    FIELDS, IFRS_IND_TEMPLATE, PCG_TEMPLATE, REGISTRY_VERSION,
    TEMPLATES,
)
from extraction.table_analyzer import analyze_table
from extraction.vocabulary import (
    IFRS_IND_METRIC_ALIASES, PCG_METRIC_ALIASES,
    normalize_metric_name, normalize_metric_name_fuzzy,
)


@pytest.fixture()
def db85(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    monkeypatch.setattr(da, "SessionLocal", Session)
    monkeypatch.setattr(statement_tables, "SessionLocal", Session)
    db = Session()
    company = Company(name="COSUMAR", normalized_name="cosumar",
                      sector="Agroalimentaire")
    db.add(company)
    db.flush()
    report = Report(company_id=company.id, year=2024,
                    chroma_stem="cosumar_2024")
    db.add(report)
    db.commit()
    yield db, company, report
    db.close()


def _metric(company, report, name, value, year=2024, unit="MMAD",
            **kw):
    from extraction.vocabulary import value_to_mad

    kw.setdefault("scope", "consolide")
    kw.setdefault("framework", "pcg")
    kw.setdefault("confidence", 0.95)
    return FinancialMetric(
        company_id=company.id, report_id=report.id, year=year,
        metric_name=name, normalized_metric_name=name,
        value=value, unit=unit, source_page=30,
        value_mad=value_to_mad(value, unit), **kw,
    )


# ── 1. Registre ──────────────────────────────────────────────

def test_registry_pcg_ifrs_fields_complete():
    assert REGISTRY_VERSION == 3
    assert len(FIELDS) == 151
    assert len(PCG_TEMPLATE) == 67
    assert len(IFRS_IND_TEMPLATE) == 61
    assert TEMPLATES["pcg"] == PCG_TEMPLATE
    assert TEMPLATES["ifrs_industriel"] == IFRS_IND_TEMPLATE
    for template in TEMPLATES.values():
        for name in template:
            assert name in FIELDS, name
    for name, field in FIELDS.items():
        assert field.label_fr and field.label_fr != name, name
        assert field.aliases_question, name
        if field.parent_field:
            assert field.parent_field in FIELDS, name
    # Pas de PNB dans les gabarits industriels, pas de CA banque.
    assert "net_banking_income" not in PCG_TEMPLATE
    assert "net_banking_income" not in IFRS_IND_TEMPLATE
    # EBE est son champ, pas un alias EBITDA.
    assert "ebe" in FIELDS
    assert "ebe" not in FIELDS["ebitda"].aliases_question


# ── 2. Matching contraint ────────────────────────────────────

def test_constrained_matching_pcg_homonyms():
    pcg = set(PCG_TEMPLATE) | set(PCG_METRIC_ALIASES)
    # Hors gabarit : inchangé, les homonymes ne mappent rien
    # (ou le générique historique).
    assert normalize_metric_name("Trésorerie – passif") is None
    assert normalize_metric_name(
        "Capitaux propres assimilés") is None
    assert normalize_metric_name("Ventes de marchandises") is None
    assert normalize_metric_name(
        "Autres produits d'exploitation") is None
    # Dans un état PCG : mapping gabarit précis.
    cases = {
        "Trésorerie – passif": "cash_overdrafts",
        "Trésorerie – actif": "cash",
        "Capitaux propres assimilés": "quasi_equity",
        "Capitaux propres et assimilés": "equity",
        "Ventes de marchandises": "sales_merchandise",
        "Ventes de biens et services produits":
            "sales_goods_services",
        "Autres produits d'exploitation": "other_operating_income",
        "Produits d'exploitation": "operating_revenue_total",
        "Charges d'exploitation": "operating_expenses_total",
        "Dettes de financement": "financing_debt",
        "Clients et comptes rattachés": "trade_receivables",
        "Fournisseurs et comptes rattachés": "trade_payables",
        "Résultat courant avant impôts": "current_result",
        "Excédent brut d'exploitation": "ebe",
        "Financement permanent": "permanent_financing",
        "Provisions durables pour risques et charges":
            "provisions_noncurrent",
        "Chiffre d'affaires": "revenue",
    }
    for label, expected in cases.items():
        assert normalize_metric_name(label, allowed=pcg) == expected, label
    # Pas de PNB dans un CPC PCG.
    assert normalize_metric_name(
        "Produit net bancaire", allowed=pcg) is None


def test_constrained_matching_ifrs_industriel():
    ifrs = set(IFRS_IND_TEMPLATE) | set(IFRS_IND_METRIC_ALIASES)
    cases = {
        "Coût des ventes": "cost_of_sales",
        "Résultat opérationnel courant":
            "current_operating_income",
        "Actifs non courants": "non_current_assets",
        "Passifs courants": "current_liabilities",
        "Dettes fournisseurs": "trade_payables",
        "Autres produits et charges opérationnels":
            "other_operating_net",
        "Coût de l'endettement financier net": "net_finance_cost",
        "Droits d'utilisation": "right_of_use_assets",
        "Dettes locatives non courantes":
            "lease_liabilities_noncurrent",
    }
    for label, expected in cases.items():
        assert normalize_metric_name(label, allowed=ifrs) == expected, label
    assert normalize_metric_name(
        "Produit net bancaire", allowed=ifrs) is None


def test_page_detection_markers():
    pcg_page = ("BILAN Actif immobilisé Actif circulant "
                "Financement permanent Trésorerie – passif")
    assert _is_pcg_statement_page(pcg_page)
    assert not _is_ifrs_ind_statement_page(pcg_page)
    ifrs_page = ("Actifs non courants Actifs courants "
                 "Passifs non courants Coût des ventes")
    assert _is_ifrs_ind_statement_page(ifrs_page)
    assert not _is_pcg_statement_page(ifrs_page)
    # Un seul marqueur ne dit pas le cadre.
    assert not _is_pcg_statement_page("Stocks et créances")


def test_pcg_table_charges_en_magnitude():
    table = [
        ["COMPTE DE PRODUITS ET CHARGES", "2024", "2023"],
        ["Ventes de marchandises", "1 000,0", "900,0"],
        ["Produits d'exploitation", "10 500,0", "9 500,0"],
        ["Achats revendus de marchandises", "-800,0", "-700,0"],
        ["Charges de personnel", "-1 200,0", "-1 100,0"],
        ["Charges d'exploitation", "9 000,0", "8 200,0"],
        ["Résultat d'exploitation", "1 500,0", "1 300,0"],
        ["Résultat courant", "1 400,0", "1 200,0"],
        ["Résultat net", "1 000,0", "850,0"],
    ]
    pcg = set(PCG_TEMPLATE) | set(PCG_METRIC_ALIASES)
    cells = analyze_table(table, 40, allowed_fields=pcg).metrics
    by_name = {c.normalized_name: c for c in cells if c.year == 2024}
    assert by_name["sales_merchandise"].parsed.value == 1000.0
    # Charge imprimée en négatif : stockée en magnitude.
    assert by_name["merchandise_purchases_resold"].parsed.value == 800.0
    assert by_name["personnel_expenses"].parsed.value == 1200.0
    assert by_name["operating_revenue_total"].parsed.value == 10500.0
    assert by_name["current_result"].parsed.value == 1400.0


def test_ifrs_table_cout_des_ventes_magnitude():
    table = [
        ["COMPTE DE RESULTAT", "2024"],
        ["Chiffre d'affaires", "10 000,0"],
        ["Coût des ventes", "-6 000,0"],
        ["Marge brute", "4 000,0"],
        ["Charges commerciales", "-800,0"],
        ["Frais généraux et administratifs", "-700,0"],
        ["Résultat opérationnel courant", "2 500,0"],
    ]
    ifrs = set(IFRS_IND_TEMPLATE) | set(IFRS_IND_METRIC_ALIASES)
    cells = analyze_table(table, 41, allowed_fields=ifrs).metrics
    by_name = {c.normalized_name: c for c in cells}
    assert by_name["cost_of_sales"].parsed.value == 6000.0
    assert by_name["gross_profit"].parsed.value == 4000.0
    assert by_name["current_operating_income"].parsed.value == 2500.0


# ── 3. Identités ─────────────────────────────────────────────

def _extracted(name, value, scope="social", framework="pcg",
               statement="balance_sheet", year=2024):
    return ExtractedMetric(
        metric_name=name, normalized_name=name,
        metric_category="template", statement_type=statement,
        year=year, raw_value=str(value), value=value,
        unit="MMAD", confidence=0.95, scope=scope,
        framework=framework,
    )


def _pcg_metrics(produits=10500.0):
    return [
        _extracted("non_current_assets", 6000.0),
        _extracted("current_assets", 3500.0),
        _extracted("cash", 500.0),
        _extracted("total_assets", 10000.0),
        _extracted("permanent_financing", 7000.0),
        _extracted("current_liabilities", 2500.0),
        _extracted("cash_overdrafts", 500.0),
        _extracted("total_liabilities", 10000.0),
        _extracted("operating_revenue_total", produits,
                   statement="income_statement"),
        _extracted("operating_expenses_total", 9000.0,
                   statement="income_statement"),
        _extracted("operating_income", 1500.0,
                   statement="income_statement"),
        _extracted("finance_result", -100.0,
                   statement="income_statement"),
        _extracted("current_result", 1400.0,
                   statement="income_statement"),
        _extracted("noncurrent_result", -50.0,
                   statement="income_statement"),
        _extracted("profit_before_tax", 1350.0,
                   statement="income_statement"),
        _extracted("income_tax", 350.0,
                   statement="income_statement"),
        _extracted("net_income", 1000.0,
                   statement="income_statement"),
        _extracted("revenue", 10000.0,
                   statement="income_statement"),
    ]


def test_identities_pcg_cascade_boucle():
    metrics = _pcg_metrics()
    report = check_identities(metrics)
    assert not report.failures
    assert not any(m.quarantined for m in metrics)
    names = {r.name for r in report.results if r.passed}
    assert "pcg_masses_actif" in names
    assert "pcg_masses_passif" in names
    assert "pcg_produits_charges_exploitation" in names
    assert "pcg_courant_non_courant" in names


def test_identities_pcg_casse_ingredients_seuls():
    # Produits faux : seuls produits/charges sont incriminés,
    # le résultat d'exploitation et le CA restent servables.
    metrics = _pcg_metrics(produits=20000.0)
    report = check_identities(metrics)
    assert report.failures
    by_name = {m.normalized_name: m for m in metrics}
    assert by_name["operating_revenue_total"].quarantined
    assert by_name["operating_expenses_total"].quarantined
    assert not by_name["operating_income"].quarantined
    assert not by_name["revenue"].quarantined
    assert not by_name["net_income"].quarantined


def test_identities_scope_inconnu_jamais_juge():
    metrics = _pcg_metrics(produits=20000.0)
    for m in metrics:
        m.scope = "inconnu"
    report = check_identities(metrics)
    assert not report.failures
    assert not any(m.quarantined for m in metrics)


def test_identities_ifrs_cascade():
    def m(name, value):
        return _extracted(name, value, scope="consolide",
                          framework="ifrs_industriel",
                          statement="income_statement")

    metrics = [
        m("revenue", 10000.0), m("cost_of_sales", 6000.0),
        m("gross_profit", 4000.0), m("selling_expenses", 800.0),
        m("admin_expenses", 700.0), m("rd_expenses", 100.0),
        m("other_operating_net", -100.0),
        m("current_operating_income", 2300.0),
        m("other_noncurrent_net", -300.0),
        m("operating_income", 2000.0),
        m("net_finance_cost", 200.0),
        m("other_financial_net", 50.0),
        m("equity_method_income", 50.0),
        m("profit_before_tax", 1900.0),
        m("income_tax", 400.0), m("net_income", 1500.0),
    ]
    report = check_identities(metrics)
    assert not report.failures
    # Coût des ventes faux : ingrédients seuls, CA protégé.
    metrics[1].value = 9000.0
    report = check_identities(metrics)
    assert report.failures
    by_name = {x.normalized_name: x for x in metrics}
    assert by_name["cost_of_sales"].quarantined
    assert not by_name["revenue"].quarantined


def test_identities_ingredient_absent_non_juge():
    # Pas de R&D publiée : la cascade marge→courant n'est pas
    # jugée (pas un échec), les autres identités le sont.
    def m(name, value):
        return _extracted(name, value, scope="consolide",
                          framework="ifrs_industriel",
                          statement="income_statement")

    metrics = [
        m("revenue", 10000.0), m("cost_of_sales", 6000.0),
        m("gross_profit", 4000.0), m("selling_expenses", 800.0),
        m("admin_expenses", 700.0),
        m("current_operating_income", 2500.0),
    ]
    report = check_identities(metrics)
    cascade = [r for r in report.results
               if r.name == "ifrs_marge_charges_courant"]
    assert cascade and cascade[0].passed is None
    assert not report.failures


# ── 4. Ratios débloqués ──────────────────────────────────────

def _seed_ratios(db, company, report):
    values = {
        "revenue": 10000.0, "inventory": 1000.0,
        "trade_receivables": 2000.0, "trade_payables": 900.0,
        "merchandise_purchases_resold": 3000.0,
        "materials_consumed": 2000.0,
        "other_external_expenses": 1000.0,
        "current_assets": 5000.0, "current_liabilities": 2500.0,
        "equity": 4000.0, "total_assets": 10000.0,
        "total_liabilities": 10000.0, "financing_debt": 2000.0,
        "gross_profit": 4000.0,
    }
    for name, value in values.items():
        db.add(_metric(company, report, name, value))
    db.commit()


def test_ratios_rotation_delais_liquidite(db85):
    db, company, report = db85
    _seed_ratios(db, company, report)
    cases = {
        "délai de rotation des stocks cosumar 2024": "36,5 jours",
        "rotation des stocks cosumar 2024": "10×",
        "délai clients cosumar 2024": "73 jours",
        "rotation des créances cosumar 2024": "5×",
        # Achats PCG = 3000+2000+1000 : 900/6000×365.
        "délai fournisseurs cosumar 2024": "54,8 jours",
        "liquidité générale cosumar 2024": "2×",
        "liquidité réduite cosumar 2024": "1,6×",
        "autonomie financière cosumar 2024": "40 %",
        "marge brute cosumar 2024": "40 %",
    }
    for question, expected in cases.items():
        got = ratios.ratio_answer(question, "cosumar", 2024)
        assert got is not None, question
        assert expected in got[0], (question, got[0])


def test_gearing_distinct_du_levier(db85):
    db, company, report = db85
    _seed_ratios(db, company, report)
    gearing = ratios.ratio_answer("gearing cosumar 2024",
                                  "cosumar", 2024)
    assert gearing is not None and "0,5×" in gearing[0]
    levier = ratios.ratio_answer("levier cosumar 2024",
                                 "cosumar", 2024)
    assert levier is not None and "2,5×" in levier[0]


def test_ratio_absence_honnete_et_denominateur_negatif(db85):
    db, company, report = db85
    # Aucun ingrédient : absence honnête déterministe.
    got = ratios.ratio_answer("liquidité générale cosumar 2024",
                              "cosumar", 2024)
    assert got is not None
    assert "non calculable" in got[0]
    # Dénominateur négatif : jamais un ratio servi.
    db.add(_metric(company, report, "current_assets", 5000.0))
    db.add(_metric(company, report, "current_liabilities", -2500.0))
    db.commit()
    got = ratios.ratio_answer("liquidité générale cosumar 2024",
                              "cosumar", 2024)
    assert got is not None
    assert "non calculable" in got[0]


# ── 5. Serving champs + rendu gabarit ────────────────────────

def test_question_aliases_nouveaux_champs():
    cases = {
        "ebe cosumar 2024": "ebe",
        "caf cosumar 2024": "caf",
        "dettes fournisseurs cosumar 2024": "trade_payables",
        "coût des ventes cosumar 2024": "cost_of_sales",
        "charges de personnel cosumar 2024": "personnel_expenses",
        "valeur ajoutée cosumar 2024": "value_added",
        "trésorerie passif cosumar 2024": "cash_overdrafts",
        "résultat courant cosumar 2024": "current_result",
    }
    for question, expected in cases.items():
        assert normalize_metric_name_fuzzy(question) == expected, question


def test_serving_champ_pcg_et_absence_honnete(db85):
    db, company, report = db85
    db.add(_metric(company, report, "trade_payables", 900.0))
    db.commit()
    got = da.metric_answer("dettes fournisseurs cosumar 2024",
                           "cosumar", 2024)
    assert got is not None and "900" in got[0]
    # Champ reconnu, aucune donnée : absence honnête, pas None.
    got = da.metric_answer("ebe cosumar 2024", "cosumar", 2024)
    assert got is not None
    assert "pas de donnée structurée" in got[0]


def test_rendu_bilan_gabarit_pcg_ordre(db85):
    db, company, report = db85
    values = {
        "tangible_fixed_assets": 5000.0,
        "inventory": 1000.0, "trade_receivables": 2000.0,
        "cash": 500.0, "total_assets": 10000.0,
        "permanent_financing": 7000.0, "equity": 4000.0,
        "financing_debt": 2000.0,
        "provisions_noncurrent": 300.0,
        "current_liabilities": 2500.0, "trade_payables": 900.0,
        "cash_overdrafts": 500.0, "total_liabilities": 10000.0,
    }
    for name, value in values.items():
        db.add(_metric(company, report, name, value))
    db.commit()
    got = statement_tables.statement_answer(
        "bilan cosumar 2024", "cosumar", 2024)
    assert got is not None
    text = got[0]
    assert "gabarit PCG" in text
    # Ordre d'impression : actif, puis financement permanent
    # avant les dettes fournisseurs, trésorerie-passif en fin.
    assert text.index("Immobilisations corporelles") \
        < text.index("Stocks") \
        < text.index("Financement permanent") \
        < text.index("Dettes fournisseurs") \
        < text.index("Trésorerie – passif")


def test_rendu_cpc_gabarit_ifrs(db85):
    db, company, report = db85
    values = {
        "revenue": 10000.0, "cost_of_sales": 6000.0,
        "gross_profit": 4000.0, "selling_expenses": 800.0,
        "admin_expenses": 700.0,
        "current_operating_income": 2500.0,
        "operating_income": 2500.0, "net_income": 1800.0,
    }
    for name, value in values.items():
        db.add(_metric(company, report, name, value,
                       framework="ifrs_industriel"))
    db.commit()
    got = statement_tables.statement_answer(
        "cpc cosumar 2024", "cosumar", 2024)
    assert got is not None
    text = got[0]
    assert "gabarit IFRS industriel" in text
    assert text.index("Coût des ventes") \
        < text.index("Marge brute") \
        < text.index("Charges commerciales")


# ── 6. Modèle injoignable : jamais de dump brut ──────────────

def test_offline_answer_message_propre():
    hits = [{
        "report": "cosumar_2024", "page": 12,
        "text": "EXTRAIT BRUT SECRET " * 40,
    }]
    text = chat._offline_answer(
        hits, RuntimeError("RateLimitError: 429"))
    assert "EXTRAIT BRUT" not in text
    assert "RateLimitError" not in text
    assert "429" not in text
    assert "saturé" in text
    assert "Réessayez" in text
    # Suggestion de question précise sans modèle.
    assert "chiffre d'affaires COSUMAR 2024" in text


# ── 7. Garde anti-colonne-comparative (Étape 84) ─────────────

def test_wrong_year_metric_demoted(db85):
    """Cas COSUMAR flux 2021 : la valeur 2020 (679,6) étiquetée
    2021, la vraie 2021 (2 073,2) en colonne comparative du
    rapport 2022 — la garde sert la vraie."""
    db, company, report24 = db85
    reports = {}
    for year in (2020, 2021, 2022):
        r = Report(company_id=company.id, year=year,
                   chroma_stem=f"cosumar_{year}")
        db.add(r)
        db.flush()
        reports[year] = r
    db.add(_metric(company, reports[2020],
                   "operating_cash_flow", 679.6, year=2020))
    # Fausse 2021 (recopie 2020), confiance haute, rapport 2021.
    db.add(_metric(company, reports[2021],
                   "operating_cash_flow", 679.6, year=2021,
                   confidence=0.95))
    # Vraie 2021, comparative du rapport 2022, confiance moindre.
    db.add(_metric(company, reports[2022],
                   "operating_cash_flow", 2073.2, year=2021,
                   confidence=0.85))
    db.commit()
    best = da._best_rows(db, company, "operating_cash_flow")
    assert float(best[2021].value) == 2073.2
    assert float(best[2020].value) == 679.6


def test_wrong_year_legitimate_equal_kept(db85):
    """Égalité adjacente sans candidate différente : vraie
    valeur stable, on ne touche à rien. Capital social :
    exempté même avec candidate différente."""
    db, company, report = db85
    for year in (2023, 2024):
        db.add(_metric(company, report, "inventory", 1000.0,
                       year=year))
    db.add(_metric(company, report, "share_capital", 100.0,
                   year=2023))
    db.add(_metric(company, report, "share_capital", 100.0,
                   year=2024, confidence=0.95))
    db.add(_metric(company, report, "share_capital", 120.0,
                   year=2024, confidence=0.85, scope="social"))
    db.commit()
    best = da._best_rows(db, company, "inventory")
    assert float(best[2024].value) == 1000.0
    best = da._best_rows(db, company, "share_capital")
    assert float(best[2024].value) == 100.0


def _seed_flux(db, company, year, **fields):
    report = Report(company_id=company.id, year=year,
                    chroma_stem=f"cosumar_{year}")
    db.add(report)
    db.flush()
    db.add(CashFlow(report_id=report.id, company_id=company.id,
                    year=year, unit="MMAD", source_page=84,
                    confidence=1.0, **fields))
    db.commit()
    return report


def test_wrong_year_wide_statement_suppressed(db85):
    """État large 2021 = recopie intégrale de 2020 : supprimé,
    absence honnête plutôt que colonne comparative servie."""
    db, company, _report = db85
    fields = dict(operating_cash_flow=679.6,
                  investing_cash_flow=-484.8,
                  financing_cash_flow=-775.4, capex=-464.9,
                  net_change_in_cash=-580.7)
    _seed_flux(db, company, 2020, **fields)
    _seed_flux(db, company, 2021, **fields)
    got = statement_tables.statement_answer(
        "flux cosumar 2021", "cosumar", 2021)
    assert got is not None
    assert "679,6" not in got[0]
    assert "non disponible" in got[0]


def test_wide_statement_legitimate_equals_served(db85):
    """3 lignes égales mais 3 différentes : état légitime,
    servi normalement."""
    db, company, _report = db85
    _seed_flux(db, company, 2020,
               operating_cash_flow=679.6,
               investing_cash_flow=-484.8,
               financing_cash_flow=-775.4, capex=-464.9,
               free_cash_flow=214.7, net_change_in_cash=-580.7)
    _seed_flux(db, company, 2021,
               operating_cash_flow=2073.2,
               investing_cash_flow=-484.8,
               financing_cash_flow=-649.5, capex=-464.9,
               free_cash_flow=214.7, net_change_in_cash=1152.0)
    got = statement_tables.statement_answer(
        "flux cosumar 2021", "cosumar", 2021)
    assert got is not None
    assert "2 073,2" in got[0]


def test_line_reader_colonnes_entieres_fusionnees():
    """Bilans PCG en KMAD sans décimales : les deux colonnes
    groupées fusionnent en un nombre — séparation si unique,
    ligne sautée si ambiguë."""
    from extraction.financial_extractor import (
        FinancialExtractor, _PCG_ALLOWED_FIELDS,
        _split_merged_values,
    )

    assert _split_merged_values("1 000 000 900 000", 2) == [
        "1 000 000", "900 000"]
    assert _split_merged_values("100 200 300 400", 2) is None

    ext = FinancialExtractor()
    page = (
        "BILAN SOCIAL\n"
        "(en milliers de dirhams) 31/12/2024 31/12/2023\n"
        "Stocks 1 000 000 900 000\n"
        "Trésorerie – actif 500 000 400 000\n"
        "Fournisseurs et comptes rattachés 900 000 850 000\n"
        "Total général actif 10 000 000 9 500 000\n"
    )
    rows = ext._metrics_from_lines(
        page, 12, "KMAD", True,
        allowed_fields=_PCG_ALLOWED_FIELDS)
    by_key = {(r.normalized_name, r.year): r.value for r in rows}
    assert by_key[("inventory", 2024)] == 1000000.0
    assert by_key[("inventory", 2023)] == 900000.0
    assert by_key[("cash", 2024)] == 500000.0
    assert by_key[("trade_payables", 2024)] == 900000.0
