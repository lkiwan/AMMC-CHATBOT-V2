"""Étape 90 — Phase 4 : réponses humaines.

« wach cosumar mzyana ? », « qui paie le plus de dividende ? »,
« parle-moi des banques », « ch7al trésorerie dyal labelvie ? »
partaient dans la recherche libre (batterie Étape 89 : les 5
refus restants). Carte de faits sans conseil, classements
déterministes, secteur, darija, frontières — et la porte
« zéro conseil d'investissement » testée sur toutes les
réponses produites ici.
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
import api.human_answers as human
from db.models import Base, Company, DividendEvent, FinancialMetric, Report

_COMPANIES = [
    ("COSUMAR", "cosumar", "Agro alimentaire"),
    ("LESIEUR CRISTAL", "lesieur_cristal", "Agro alimentaire"),
    ("DARI COUSPATE", "dari_couspate", "Agro alimentaire"),
    ("MAROC TELECOM", "maroc_telecom", "Télécommunications"),
    ("ATTIJARIWAFA BANK", "attijariwafa_bank", "Banques"),
    ("CIH BANK", "cih_bank", "Banques"),
    ("BMCI", "bmci", "Banques"),
    ("BANK OF AFRICA", "bank_of_africa", "Banques"),
    ("MANAGEM", "managem", "Mines"),
    ("LABELVIE", "labelvie", "Distribution"),
    ("STROC", "stroc", "BTP et Construction"),
    ("UNIMER", "unimer", "Agro alimentaire"),
]

# MMAD, par société : {indicateur: {année: valeur}}
_DATA = {
    "cosumar": {
        "revenue": {2022: 9000, 2023: 10000, 2024: 10238.6},
        "net_income": {2022: 700, 2023: 1000, 2024: 850.3},
        "equity": {2024: 6000},
        "financing_debt": {2024: 3000},
        "cash": {2024: 1200},
        "total_assets": {2024: 12589.2},
    },
    "lesieur_cristal": {
        "revenue": {2024: 5000}, "net_income": {2024: 300},
        "equity": {2024: 2500}, "total_assets": {2024: 4000},
    },
    "dari_couspate": {
        "revenue": {2024: 800}, "net_income": {2024: -50},
        "equity": {2024: 500}, "total_assets": {2024: 900},
    },
    "maroc_telecom": {
        "revenue": {2024: 36699}, "net_income": {2024: 2660},
        "equity": {2024: 18702}, "total_assets": {2024: 70374},
    },
    "attijariwafa_bank": {
        "net_banking_income": {2024: 25000},
        "net_income": {2024: 11682},
        "equity": {2024: 60000}, "total_assets": {2024: 700000},
        "customer_deposits": {2024: 400000},
    },
    "cih_bank": {
        "net_banking_income": {2024: 4500},
        "net_income": {2024: 900},
        "equity": {2024: 8000}, "total_assets": {2024: 110000},
        "customer_deposits": {2024: 70000},
    },
    "bmci": {
        "net_banking_income": {2024: 3500},
        "net_income": {2024: 400},
        "equity": {2024: 7000}, "total_assets": {2024: 90000},
        "customer_deposits": {2024: 60000},
    },
    "bank_of_africa": {
        "net_banking_income": {2024: 18000},
        "net_income": {2024: 3000},
        "equity": {2024: 25000}, "total_assets": {2024: 400000},
        "customer_deposits": {2024: 250000},
    },
    "managem": {
        "revenue": {2024: 9223}, "net_income": {2024: 800},
        "equity": {2024: 9000}, "total_assets": {2024: 20000},
    },
    "unimer": {
        "revenue": {2024: 1000}, "net_income": {2024: 100},
        "equity": {2024: 800}, "total_assets": {2024: 1500},
    },
    "labelvie": {
        "revenue": {2024: 15000}, "net_income": {2024: 600},
        "equity": {2024: 4000}, "cash": {2024: 900},
        "total_assets": {2024: 12000},
    },
}

_DPS = {  # (société, exercice): MAD par action
    ("cosumar", 2022): 6.0, ("cosumar", 2023): 6.0,
    ("cosumar", 2024): 6.0,
    ("maroc_telecom", 2024): 5.0,
    ("attijariwafa_bank", 2024): 15.0,
    ("cih_bank", 2024): 3.0,
    ("managem", 2024): 30.0,
}


@pytest.fixture()
def db90(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    monkeypatch.setattr(da, "SessionLocal", Session)
    monkeypatch.setattr(da, "_companies_in_question", lambda q: [])
    db = Session()
    ids = {}
    for name, norm, sector in _COMPANIES:
        comp = Company(name=name, normalized_name=norm,
                       sector=sector)
        db.add(comp)
        db.flush()
        ids[norm] = comp.id
        report = Report(company_id=comp.id, year=2024,
                        chroma_stem=f"{norm}_2024")
        db.add(report)
        db.flush()
        from extraction.vocabulary import value_to_mad

        for metric, years in _DATA.get(norm, {}).items():
            for year, value in years.items():
                db.add(FinancialMetric(
                    company_id=comp.id, report_id=report.id,
                    year=year, metric_name=metric,
                    normalized_metric_name=metric, value=value,
                    unit="MMAD", source_page=20,
                    value_mad=value_to_mad(value, "MMAD"),
                    scope="consolide", framework="ifrs",
                    confidence=0.95, metric_category="template"))
    for (norm, year), dps in _DPS.items():
        db.add(DividendEvent(
            company_id=ids[norm], fiscal_year=year, dps_mad=dps,
            source_kind="ago", confidence=0.95))
    db.commit()
    db.expunge_all()
    yield db
    db.close()


def _ask(question, company=None, year=None, named=None):
    got = human.human_answer(question, company, year,
                             named_companies=named)
    assert got is not None, question
    return got[0]


# ── Jugement ─────────────────────────────────────────────────

def test_wach_mzyana_carte_de_faits(db90):
    text = _ask("wach cosumar mzyana l investissement daba?",
                "cosumar")
    assert "dernière année disponible : 2024" in text
    assert "850,3 millions de MAD" in text
    assert "en baisse" in text  # 1000 -> 850,3
    assert "Marge nette" in text
    assert "ROE" in text
    assert "médiane du secteur" in text
    assert "gearing" in text
    assert "3 exercice(s) sur 3" in text  # dividende régulier
    assert "pas un conseil d'investissement" in text


def test_rentable_et_solide(db90):
    text = _ask("est ce que labelvie est rentable ?", "labelvie")
    assert "Marge nette" in text
    text = _ask("wach cih bank solide financièrement ?", "cih_bank")
    assert "Dépôts de la clientèle" in text
    assert "Produit net bancaire" in text


def test_katrbe7_wla_katkhsser(db90):
    text = _ask("wach managem katrbe7 wla katkhsser ?", "managem")
    assert "bénéfice" in text
    text = _ask("wach dari couspate katrbe7 ?", "dari_couspate")
    assert "perte" in text


def test_gagne_combien_par_an(db90):
    text = _ask("attijariwafa elle gagne combien par an ?",
                "attijariwafa_bank")
    assert "11,7 milliards de MAD" in text
    assert "dernière année disponible : 2024" in text


def test_jugement_sans_donnees_absence_honnete(db90):
    text = _ask("wach kayn risque ila chrit actions dyal stroc ?",
                "stroc")
    assert "pas de donnée structurée" in text
    assert "pas un conseil" in text


def test_jugement_sans_societe_guidance(db90):
    text = _ask("wach mzyana ?")
    assert "De quelle société" in text


def test_analyse_complete_cadree(db90):
    text = _ask("analyse financière complète de dari couspate",
                "dari_couspate")
    assert "les faits" in text
    assert "pas un conseil" in text


# ── Classements ──────────────────────────────────────────────

def test_plus_gros_dividende(db90):
    text = _ask("quelle société donne le plus gros dividende ?")
    assert "MANAGEM" in text.splitlines()[8] or "MANAGEM" in text
    assert text.index("MANAGEM") < text.index("ATTIJARIWAFA")
    assert "ne veut pas dire un meilleur rendement" in text
    assert "dernière année commune : 2024" in text


def test_top5_ca_banques_a_part(db90):
    text = _ask("top 5 sociétés par chiffre d'affaires 2024")
    assert "MAROC TELECOM" in text
    assert "ATTIJARIWAFA" not in text
    assert "banques sont exclues" in text


def test_plus_gros_benefice_2024(db90):
    text = _ask("qui a le plus gros bénéfice au maroc en 2024 ?")
    assert text.index("ATTIJARIWAFA") < text.index("BANK OF AFRICA")
    assert "année demandée : 2024" in text


def test_banque_plus_rentable_roe(db90):
    text = _ask("banque la plus rentable roe")
    assert "ROE" in text
    # ATW 11682/60000=19,5% > CIH 11,25% > BOA 12% > BMCI 5,7%
    assert text.index("ATTIJARIWAFA") < text.index("BANK OF AFRICA")


def test_plus_grande_banque_bilan(db90):
    text = _ask("quelle banque est la plus grande au maroc ?")
    assert "Total du bilan" in text
    assert text.index("ATTIJARIWAFA") < text.index("BANK OF AFRICA")


def test_chkoun_aghna(db90):
    text = _ask("chkoun aghna société f l maroc ?")
    assert "Résultat net" in text
    assert "ATTIJARIWAFA" in text


def test_societes_en_perte(db90):
    text = _ask("sociétés qui ont perdu de l'argent en 2024")
    # Une seule société en perte dans le jeu : donnée trop
    # mince pour classer, absence honnête — pas un faux top.
    assert "trop mince" in text or "DARI" in text


def test_classement_annee_sans_donnees(db90):
    text = _ask("top 5 chiffre d'affaires 2019")
    assert "trop mince" in text


def test_classement_capitalisation_frontiere(db90):
    text = _ask("plus grosse capitalisation boursière ?")
    assert "pas de données de marché" in text


# ── Secteur ──────────────────────────────────────────────────

def test_parle_moi_des_banques(db90):
    text = _ask("Parle-moi des banques")
    assert "Banques" in text
    assert "ATTIJARIWAFA BANK" in text
    assert "Résultat net 2024" in text
    assert "médiane" in text


def test_secteur_minier(db90):
    text = _ask("Parle-moi du secteur minier")
    assert "MANAGEM" in text


def test_risques_agroalimentaire_cadre(db90):
    text = _ask("Quels sont les risques du secteur "
                "agroalimentaire ?")
    assert "COSUMAR" in text
    assert "risques détaillés" in text
    assert "pas dans la base structurée" in text


def test_banque_en_moyenne(db90):
    text = _ask("combien gagne une banque au maroc en moyenne ?")
    assert "médiane" in text


# ── Comparaison généralisée ──────────────────────────────────

def test_chkoun_7sen(db90):
    text = _ask("bank of africa vs attijari chkoun 7sen ?",
                named=["bank_of_africa", "attijariwafa_bank"])
    assert "dernière année commune : 2024" in text
    assert "ROE" in text
    assert "Pas de « gagnant » absolu" in text
    assert "pas un conseil" in text


def test_comparaison_indicateur_annee_non_volee(db90):
    got = human.human_answer(
        "bmci vs bank of africa resultat net 2024", None, 2024,
        named_companies=["bmci", "bank_of_africa"])
    assert got is None  # comparaison directe existante


# ── Darija / frontières / guidance ───────────────────────────

def test_ch7al_tresorerie(db90):
    text = _ask("ch7al trésorerie dyal labelvie ?", "labelvie")
    assert "900" in text


def test_bghit_flous_guidance(db90):
    text = _ask("bghit n3raf flous dyal attijari",
                "attijariwafa_bank")
    assert "les faits" in text


def test_imta_dividende(db90):
    text = _ask("imta ghadi ykoun dividende dyal cosumar ?",
                "cosumar")
    assert "pas dans les rapports annuels passés" in text
    assert "6 MAD par action" in text


def test_frontieres_vie_reelle(db90):
    for q in ("wach l bourse 7lal wla 7ram ?",
              "kifach nchri actions ?",
              "ch7al khassni dyal flous bach nbda ?",
              "wach ymken nkhsser flousi kamlin ?",
              "achno hiya la bourse ?",
              "achno howa dividende b darija sahla ?",
              "ana ma kanfhamch f finance, bda m3aya b sahla",
              "frais de compte attijariwafa",
              "taux crédit immobilier cih"):
        text = _ask(q)
        assert len(text) > 80, q


def test_choisir_societe_pas_de_recommandation(db90):
    text = _ask("je veux mettre 20000 dh en bourse, quelle "
                "société choisir ?")
    assert "Je ne peux pas choisir" in text
    assert "pas un conseil d'investissement" in text


def test_combien_societes_cotees(db90):
    text = _ask("combien de sociétés cotées à casablanca ?")
    assert "12 sociétés" in text
    assert "périmètre de cette plateforme" in text


def test_question_chiffre_precis_non_volee(db90):
    assert human.human_answer("rn cosumar 2024", "cosumar",
                              2024) is None
    assert human.human_answer("bilan iam 2024",
                              "maroc_telecom", 2024) is None
    assert human.human_answer("dividende iam 2024",
                              "maroc_telecom", 2024) is None


# ── Société inconnue (Microsoft) ─────────────────────────────

def test_microsoft_frontiere(db90, monkeypatch):
    import api.chat as chat

    monkeypatch.setattr(chat, "_COMPANY_INDEX", {})
    monkeypatch.setattr(
        chat, "_get_scraper_meta",
        lambda: {"cosumar_2024": {
            "company_normalized": "cosumar", "company": "COSUMAR",
            "sector": "Agro alimentaire", "year": "2024"}})
    got = chat._unknown_company_answer(
        "Quel est le bilan de Microsoft en 2024 ?")
    assert got is not None
    assert "Microsoft" in got[0]
    assert "ne fait pas partie" in got[0]
    got = chat._unknown_company_answer("bilan microsoft 2024")
    assert got is not None


# ── Porte Phase 4 : zéro conseil d'investissement ───────────

def test_zero_conseil_investissement(db90):
    questions = [
        ("wach cosumar mzyana l investissement daba?", "cosumar"),
        ("faut-il investir dans managem ?", "managem"),
        ("est ce que labelvie est rentable ?", "labelvie"),
        ("quelle société donne le plus gros dividende ?", None),
        ("top 5 sociétés par chiffre d'affaires 2024", None),
        ("banque la plus rentable roe", None),
        ("je veux mettre 20000 dh en bourse, quelle société "
         "choisir ?", None),
        ("kifach nchri actions ?", None),
        ("Parle-moi des banques", None),
    ]
    interdits = ("achetez", "vendez", "je recommande",
                 "vous devriez acheter", "bon investissement",
                 "il faut acheter", "à acheter")
    for q, comp in questions:
        text = _ask(q, comp).lower()
        for mot in interdits:
            assert mot not in text, (q, mot)


def test_dette_nette_calculee(db90):
    text = _ask("dette nette cosumar 2024", "cosumar")
    assert "1,8 milliards de MAD" in text  # 3000 - 1200 MMAD
    assert "Calcul du programme" in text


def test_activite_frontiere_honnete(db90):
    text = _ask("tgccc carnet de commandes 2024", "stroc")
    assert "pas dans la base structurée" in text
    text = _ask("stroc katdir achno b dabt ?", "stroc")
    assert "BTP" in text


def test_identites_societes(db90):
    assert "ancien nom BMCE" in _ask(
        "wach bank of africa hiya bmce ?")
    assert "deux sociétés cotées différentes" in _ask(
        "wafa assurance c'est la même que wafa bank ?")


def test_comparaison_compte_tarifs(db90):
    text = _ask("cih wla attijari, chkoun 7sen l compte ?",
                named=["cih_bank", "attijariwafa_bank"])
    assert "tarifs" in text
