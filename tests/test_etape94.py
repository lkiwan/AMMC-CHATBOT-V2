"""Étape 94 — cause racine des signes impossibles.

L'audit Étape 93 a compté 682 lignes négatives interdites
en base (immobilisations corporelles 83, dette 70,
trésorerie 64, incorporelles 64, crédits clientèle 41,
produits non courants 41, produits financiers 38, stocks
37, provisions bancaires 33…). Le serving les bloque ;
ici on ferme la source à l'extraction :

1. un libellé de MOUVEMENT (variation, augmentation,
   remboursement, flux, Δ…) ne remplit jamais un poste de
   bilan — la variation de trésorerie est remappée sur son
   vrai champ (cas OCP −8,1 milliards en trésorerie) ;
2. amortissements/dépréciations cumulés et valeur brute ne
   remplissent pas les postes nets d'actif ;
3. une ligne « charges… » ne remplit pas un champ produits
   (et inversement), en libellé comme en colonne ;
4. les lignes de l'état de variation des capitaux propres
   ne remplissent pas les capitaux propres, et au serving
   des capitaux propres négatifs dérisoires devant le total
   de l'actif sont suspects (ATW −317 840 KMAD) pendant que
   les négatifs cohérents (société en difficulté) restent
   servis ;
5. dotations/reprises de provisions (flux) ne remplissent
   pas le stock de provisions.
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

import api.direct_answers as da
import api.statement_tables as st
from db.models import Base, Company, FinancialMetric, Report
from extraction.financial_extractor import (
    ExtractedMetric, FinancialExtractor,
    _BANK_ALLOWED_FIELDS, _IFRS_IND_ALLOWED_FIELDS,
    _PCG_ALLOWED_FIELDS,
)
from extraction.table_analyzer import analyze_table
from extraction.vocabulary import normalize_metric_name as nmn

BANK = _BANK_ALLOWED_FIELDS
PCG = _PCG_ALLOWED_FIELDS
IFRS = _IFRS_IND_ALLOWED_FIELDS


# ── 1. Mouvement vs stock ───────────────────────────────────

def test_variation_ne_remplit_pas_le_stock():
    # Lignes du tableau de flux (BFR) et des annexes : le
    # libellé contient le poste, mais dit un mouvement.
    assert nmn("Variation des stocks", allowed=PCG) is None
    assert nmn("Variation des créances clients",
               allowed=IFRS) is None
    assert nmn("Variation des dettes fournisseurs",
               allowed=PCG) is None
    assert nmn("Variation des dépôts de la clientèle",
               allowed=BANK) is None
    assert nmn("Variation des crédits et créances sur la "
               "clientèle", allowed=BANK) is None
    assert nmn("Augmentation des créances clients",
               allowed=IFRS) is None
    assert nmn("Diminution des dettes financières") is None
    assert nmn("Δ Stocks", allowed=PCG) is None
    assert nmn("Écart de trésorerie") is None
    # Les stocks eux-mêmes restent reconnus.
    assert nmn("Stocks et en-cours", allowed=PCG) == "inventory"
    assert nmn("Dettes envers la clientèle",
               allowed=BANK) == "customer_deposits"
    assert nmn("Créances clients et comptes rattachés",
               allowed=IFRS) == "trade_receivables"


def test_variation_tresorerie_remappee_sur_son_champ():
    # Cas OCP : −8 121 627 596 MAD stockés en trésorerie,
    # c'était la variation de l'exercice.
    assert nmn("Diminution de la trésorerie et équivalents "
               "de trésorerie") == "net_change_in_cash"
    assert nmn("Variation de la trésorerie") == \
        "net_change_in_cash"
    assert nmn("Trésorerie et équivalents de trésorerie") \
        == "cash"


def test_variation_legitime_des_champs_flux():
    # La variation des stocks de PRODUITS est une ligne du
    # CPC PCG, pas un mouvement de bilan.
    assert nmn("Variation des stocks de produits",
               allowed=PCG) == "inventory_variation_products"
    assert nmn("Variation de valeur des écarts d'acquisition",
               allowed=BANK) == "goodwill_value_change"


def test_flux_et_verbes_de_mouvement():
    assert nmn("Remboursements d'emprunts") is None
    assert nmn("Émissions d'emprunts obligataires") is None
    assert nmn("Mouvements des capitaux propres") is None
    assert nmn("Flux net de trésorerie") is None
    assert nmn("Dettes financières") == "debt"
    # L'acquisition d'immobilisations reste le capex (flux).
    assert nmn("Acquisition d'immobilisations corporelles "
               "et incorporelles") == "capex"
    # Le goodwill porte le mot acquisition mais c'est un stock.
    assert nmn("Écarts d'acquisition", allowed=BANK) == "goodwill"
    assert nmn("Écarts de conversion actif",
               allowed=PCG) == "conversion_differences_assets"


def test_colonne_variation_ne_lie_pas_une_annee():
    # Colonne variation avec années dans l'en-tête : elle ne
    # doit ni être lue comme 2024 ni faire rejeter le tableau.
    table = [
        ["", "2024", "2023", "Variation 2024/2023"],
        ["Stocks et en-cours", "2 974,2", "2 800,0", "-174,2"],
        ["Créances clients", "1 203,6", "1 100,0", "-103,6"],
        ["Trésorerie actif", "500,0", "450,0", "-50,0"],
    ]
    cells = analyze_table(table, 10, allowed_fields=PCG).metrics
    by = {(c.normalized_name, c.year): c.parsed.value
          for c in cells}
    assert by[("inventory", 2024)] == 2974.2
    assert by[("inventory", 2023)] == 2800.0
    assert all(v > 0 for v in by.values())


# ── 2. Amortissements / dépréciations / brut vs net ────────

def test_contra_actif_ne_remplit_pas_le_poste_net():
    assert nmn("Amortissements des immobilisations "
               "corporelles", allowed=PCG) is None
    assert nmn("Amortissements cumulés des immobilisations "
               "incorporelles", allowed=IFRS) is None
    assert nmn("Dépréciations des stocks", allowed=PCG) is None
    assert nmn("Dépréciations des créances clients",
               allowed=IFRS) is None
    assert nmn("Pertes de valeur sur crédits et créances "
               "sur la clientèle", allowed=BANK) is None
    assert nmn("Immobilisations corporelles brutes",
               allowed=PCG) is None
    assert nmn("Valeur brute des immobilisations "
               "incorporelles", allowed=IFRS) is None
    # Le poste net reste reconnu, dit comme tel ou non.
    assert nmn("Immobilisations corporelles nettes",
               allowed=PCG) == "tangible_fixed_assets"
    assert nmn("Immobilisations incorporelles",
               allowed=IFRS) == "intangible_fixed_assets"


def test_bilan_pcg_brut_amort_net_lu_en_net():
    # Le bilan PCG imprime Brut | Amort. & Prov. | Net N |
    # Net N-1 : seules les colonnes Net sont des stocks
    # d'année. Avant : tableau rejeté, ou colonne
    # amortissements (négative) liée à l'année.
    table = [
        ["ACTIF", "Brut", "Amort. & Prov.",
         "Net 31/12/2024", "Net 31/12/2023"],
        ["Immobilisations incorporelles", "1 000,0",
         "(400,0)", "600,0", "550,0"],
        ["Immobilisations corporelles", "5 000,0",
         "(2 000,0)", "3 000,0", "2 800,0"],
        ["Stocks et en-cours", "2 974,2", "(100,0)",
         "2 874,2", "2 700,0"],
        ["Trésorerie actif", "500,0", "", "500,0", "450,0"],
    ]
    cells = analyze_table(table, 12, allowed_fields=PCG).metrics
    by = {(c.normalized_name, c.year): c.parsed.value
          for c in cells}
    assert by[("tangible_fixed_assets", 2024)] == 3000.0
    assert by[("tangible_fixed_assets", 2023)] == 2800.0
    assert by[("intangible_fixed_assets", 2024)] == 600.0
    assert by[("inventory", 2024)] == 2874.2
    assert all(v > 0 for v in by.values())


# ── 3. Charges vs produits ──────────────────────────────────

def test_charges_ne_remplissent_pas_les_produits():
    assert nmn("Charges non courantes",
               allowed=PCG) == "noncurrent_expenses"
    assert nmn("Produits non courants",
               allowed=PCG) == "noncurrent_income"
    assert nmn("Charges financières",
               allowed=PCG) == "financial_expenses"
    assert nmn("Produits financiers",
               allowed=PCG) == "financial_income"
    # Libellé mixte tombé sur un champ produits : refusé.
    assert nmn("Autres charges et produits non courants",
               allowed=PCG) is None
    # « Produits vendus » sont des biens, pas des produits
    # du CPC : le coût des ventes reste une charge (Étape 86).
    assert nmn("Coût des produits vendus",
               allowed=IFRS) == "cost_of_sales"
    # Le solde net porte légitimement les deux mots.
    assert nmn("Autres produits et charges opérationnels",
               allowed=IFRS) == "other_operating_net"


def test_colonnes_produits_charges():
    # CPC à colonnes Produits/Charges : la colonne charges
    # ne remplit pas le champ produits de la ligne.
    table = [
        ["", "Produits 2024", "Charges 2024"],
        ["Produits non courants", "120,0", "(145,3)"],
        ["Produits financiers", "80,0", "(95,0)"],
        ["Résultat net", "850,3", ""],
    ]
    cells = analyze_table(table, 14, allowed_fields=PCG).metrics
    by = {c.normalized_name: c.parsed.value for c in cells}
    assert by["noncurrent_income"] == 120.0
    assert by["financial_income"] == 80.0
    assert all(v > 0 for v in by.values())


# ── 4. Capitaux propres ─────────────────────────────────────

def test_lignes_variation_capitaux_propres():
    assert nmn("Variation des capitaux propres") is None
    assert nmn("État de variation des capitaux propres") is None
    assert nmn("Affectation du résultat") is None
    assert nmn("Augmentation du capital social") is None
    assert nmn("Capitaux propres") == "equity"
    assert nmn("Capital social") == "share_capital"


@pytest.fixture()
def db94():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    comp = Company(name="ATW", normalized_name="atw",
                   sector="Banques")
    db.add(comp)
    db.flush()
    report = Report(company_id=comp.id, year=2024,
                    chroma_stem="atw_2024")
    db.add(report)
    db.flush()
    db.commit()
    yield db, comp, report
    db.close()


def _add(db, comp, report, metric, value, year=2024,
         unit="KMAD", scope="consolide", confidence=0.95):
    from extraction.vocabulary import value_to_mad
    db.add(FinancialMetric(
        company_id=comp.id, report_id=report.id, year=year,
        metric_name=metric, normalized_metric_name=metric,
        value=value, unit=unit, source_page=20,
        value_mad=value_to_mad(value, unit),
        scope=scope, framework="ifrs_banque",
        confidence=confidence, metric_category="template"))
    db.commit()


def test_equity_negatif_derisoire_suspect(db94):
    # Forme ATW 2023 : −317 840 KMAD face à un bilan de
    # ~600 milliards — une ligne de variation, pas le stock.
    db, comp, report = db94
    _add(db, comp, report, "total_assets", 600_000_000)
    _add(db, comp, report, "equity", -317_840)
    assert da._best_rows(db, comp, "equity") == {}


def test_equity_negatif_coherent_servi(db94):
    # Société en difficulté : capitaux propres négatifs
    # pesant une fraction visible du bilan — servis.
    db, comp, report = db94
    _add(db, comp, report, "total_assets", 3_000_000)
    _add(db, comp, report, "equity", -935_321)
    row = da._best_rows(db, comp, "equity")[2024]
    assert float(row.value) == -935_321


def test_equity_positif_bat_negatif_meme_scope(db94):
    db, comp, report = db94
    _add(db, comp, report, "total_assets", 600_000_000)
    _add(db, comp, report, "equity", -317_840,
         confidence=1.0)
    _add(db, comp, report, "equity", 59_792_421,
         confidence=0.85)
    row = da._best_rows(db, comp, "equity")[2024]
    assert float(row.value) == 59_792_421


def test_equity_negatif_sans_total_actif_servi(db94):
    # Pas d'ancre : on ne juge pas, on sert ce qui est stocké.
    db, comp, report = db94
    _add(db, comp, report, "equity", -50_000)
    assert float(
        da._best_rows(db, comp, "equity")[2024].value) == -50_000


def test_bilan_large_equity_suspect_retire(db94):
    from db.models import BalanceSheet
    db, comp, report = db94
    statement = BalanceSheet(
        report_id=report.id, company_id=comp.id, year=2024,
        unit="KMAD", total_assets=600_000_000,
        total_liabilities=600_000_000,
        current_assets=100_000_000, inventory=1_000_000,
        equity=-317_840, cash=5_000_000)
    db.add(statement)
    db.commit()
    spec = next(s for s in st._STATEMENTS
                if s["kind"] == "bilan")
    got = st._render_report(spec, comp, report, db)
    assert got is not None
    assert "Capitaux propres" not in got[0]


# ── 5. Provisions : flux vs stock ───────────────────────────

def test_dotations_reprises_ne_remplissent_pas_le_stock():
    assert nmn("Dotations aux provisions pour risques et "
               "charges", allowed=BANK) is None
    assert nmn("Reprises de provisions", allowed=BANK) is None
    assert nmn("Utilisations de provisions",
               allowed=BANK) is None
    assert nmn("Dotations aux provisions durables pour "
               "risques et charges", allowed=PCG) is None
    # Le stock, lui, reste reconnu sous ses libellés.
    assert nmn("Provisions", allowed=BANK) == "bank_provisions"
    assert nmn("Provisions pour risques et charges",
               allowed=PCG) == "provisions_noncurrent"
    assert nmn("Autres provisions pour risques et charges",
               allowed=PCG) == "provisions_current"


# ── Arbitrage extraction : le signe impossible ne gagne pas ─

def _extracted(name, value, confidence=0.95):
    return ExtractedMetric(
        metric_name=name, normalized_name=name,
        metric_category="template",
        statement_type="balance_sheet", year=2024,
        raw_value=str(value), value=value, unit="MMAD",
        scope="consolide", confidence=confidence)


def test_dedupe_negatif_interdit_perd():
    # La ligne d'annexe négative à confiance 1,00 ne doit
    # plus écraser le vrai poste positif du bilan.
    extractor = FinancialExtractor()
    kept = extractor._deduplicate([
        _extracted("tangible_fixed_assets", -2000.0, 1.0),
        _extracted("tangible_fixed_assets", 3000.0, 0.85),
    ])
    assert [m.value for m in kept] == [3000.0]
    kept = extractor._deduplicate([
        _extracted("equity", -317.84, 1.0),
        _extracted("equity", 59_792.0, 0.85),
    ])
    assert [m.value for m in kept] == [59_792.0]
    # Sans concurrent positif, le négatif survit (quarantaine
    # de signe ensuite, jamais retourné en silence).
    kept = extractor._deduplicate([
        _extracted("tangible_fixed_assets", -2000.0, 1.0),
    ])
    assert [m.value for m in kept] == [-2000.0]
