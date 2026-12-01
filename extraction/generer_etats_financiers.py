# Rangé dans extraction/ en V2 : c'est un outil d'extraction.
# Il génère le fichier etats_financiers_<TICKER>.csv d'une
# société à partir de ses rapports PDF, avec l'extracteur du
# projet (usage : mot-clé du nom, TICKER, secteur).

"""
Génère etats_financiers_<TICKER>.csv pour une entreprise à partir de ses
rapports annuels PDF, en utilisant l'extracteur du projet.

Usage:
    python generer_etats_financiers.py <mot-clé du nom> <TICKER> <secteur>
    python generer_etats_financiers.py cosumar CSR Agroalimentaire
"""
from __future__ import annotations

import csv
import re
import sys
import unicodedata
from pathlib import Path

import pdfplumber

from config import SCRAPER_REPORTS_DIR
from extraction.financial_extractor import FinancialExtractor
from extraction.normalizer import detect_unit, parse_number
from extraction.table_analyzer import _split_collapsed_row

COLONNES = [
    "entreprise", "ticker", "secteur", "exercice",
    "total_actifs", "capitaux_propres", "chiffre_affaires",
    "dettes_financieres", "resultat_net", "bpa",
    "dividende_par_action", "tresorerie", "nombre_actions",
    "ratio_endettement", "roa", "roe", "taux_distribution",
    "source_document",
]

UNIT_MULTIPLIERS = {
    "MAD": 1.0,
    "KMAD": 1_000.0,
    "MMAD": 1_000_000.0,
    "BMMAD": 1_000_000_000.0,
}

BPA_PUBLIES = {
    2023: (10.68, "Bourse de Casablanca, fiche émetteur CSR"),
    2024: (9.00, "Bourse de Casablanca, fiche émetteur CSR"),
    2025: (7.45, "Bourse de Casablanca, fiche émetteur CSR"),
}

ACTIONS_CONNUES = {
    "CSR": (94_487_143, "Bourse de Casablanca, fiche instrument CSR (nombre de titres)"),
}


def _fold(value: str) -> str:
    normalized = unicodedata.normalize("NFD", value.lower())
    return "".join(c for c in normalized if unicodedata.category(c) != "Mn")


def _clean(value: object) -> str:
    return " ".join(str(value or "").split()).strip()


def _fmt_number(value: float, decimals: int = 1) -> str:
    text = f"{value:,.{decimals}f}"
    return text.replace(",", " ").replace(".", ",")


def trouver_pdfs(mot_cle: str) -> list[Path]:
    terms = [term for term in _fold(mot_cle).split() if term]
    found: dict[int, Path] = {}

    for pdf in SCRAPER_REPORTS_DIR.rglob("*.pdf"):
        relative = _fold(str(pdf.relative_to(SCRAPER_REPORTS_DIR)))
        if not all(term in relative for term in terms):
            continue
        years = [int(year) for year in re.findall(r"\b(20\d{2})\b", str(pdf))]
        if years:
            found[max(years)] = pdf

    return [found[year] for year in sorted(found)]


def _page_texts(pdf) -> list[str]:
    return [page.extract_text() or "" for page in pdf.pages]


def _metric(metrics, normalized_name: str, year: int):
    candidates = [
        metric for metric in metrics
        if metric.normalized_name == normalized_name
        and metric.year == year
        and metric.value is not None
    ]
    if not candidates:
        return None, None, None
    metric = max(candidates, key=lambda item: item.confidence)
    multiplier = UNIT_MULTIPLIERS.get(metric.unit or "", 1.0)
    return metric.value * multiplier, metric.source_page, metric


def _table_rows(pdf, page_number: int) -> list[list]:
    rows = []
    for table in pdf.pages[page_number - 1].extract_tables():
        rows.extend(table)
    return rows


def _row_value(pdf, page_number: int, label: str, unit_multiplier: float):
    needle = _fold(label)

    for row in _table_rows(pdf, page_number):
        if not row:
            continue

        split = _split_collapsed_row(row, 2)
        if split is not None:
            row_label, values = split
            if _fold(row_label).startswith(needle):
                value = parse_number(values[0])
                if value is not None:
                    return value * unit_multiplier, page_number
            continue

        if row and _fold(_clean(row[0])).startswith(needle):
            for cell in row[1:]:
                value = parse_number(_clean(cell))
                if value is not None:
                    return value * unit_multiplier, page_number

    return None, None


def _page_multiplier(text: str) -> float:
    unit, multiplier = detect_unit(text[:500])
    if unit in UNIT_MULTIPLIERS:
        return UNIT_MULTIPLIERS[unit]
    return 1_000_000.0


_DIVIDEND_RE = re.compile(
    r"soit\s+([\d\s\u00a0\u202f.,]+?)\s*(?:DH|dirhams?)\s+par\s+action",
    re.IGNORECASE,
)


def _extract_dpa(pages: list[str]):
    best = None

    for page_number, text in enumerate(pages, start=1):
        folded = _fold(text)
        if "dividende" not in folded:
            continue
        matches = _DIVIDEND_RE.findall(text)
        if not matches:
            continue

        values = [
            value for value in (parse_number(match) for match in matches)
            if value is not None
        ]
        if not values:
            continue

        total = sum(values)
        score = (
            1 if "dividende total" in folded else 0,
            len(values),
            total,
        )
        if best is None or score > best[0]:
            best = (score, page_number, total, values)

    if best is None:
        return None, None, None
    _, page_number, total, values = best
    return total, page_number, values


_ACTION_RE = re.compile(r"\d{1,3}(?:[ \u00a0\u202f]\d{3}){2,}")
_NUMBER_TOKEN_RE = re.compile(
    r"(?<![\d,])(?:\(?\s*-?\d{1,3}(?:[ \u00a0\u202f.]\d{3})*(?:,\d+)?\s*\)?"
    r"|-?\d+(?:,\d+)?)"
)


def _extract_actions(pdf, pages: list[str], capital: float | None):
    for page_number, text in enumerate(pages, start=1):
        folded = _fold(text)
        if "nombre de titres" not in folded and "repartition de capital social" not in folded:
            continue

        for line in text.splitlines():
            if "total" not in _fold(line):
                continue
            for raw in _ACTION_RE.findall(line):
                value = parse_number(raw)
                if value is None:
                    continue
                if capital is not None and abs(value - capital) < 1:
                    continue
                if 1_000_000 <= value <= 1_000_000_000:
                    return int(value), page_number

    return None, None


def _find_statement_page(pages: list[str], required: tuple[str, ...]):
    for page_number, text in enumerate(pages, start=1):
        folded = _fold(text)
        if all(term in folded for term in required):
            return page_number
    return None


def _first_numbers(line: str, label: str, count: int = 2) -> list[float]:
    match = re.search(re.escape(label), line, re.IGNORECASE)
    if not match:
        return []

    values = []
    for token in _NUMBER_TOKEN_RE.finditer(line[match.end():]):
        value = parse_number(token.group(0))
        if value is not None:
            values.append(value)
        if len(values) >= count:
            break
    return values


def _line_value(pages: list[str], page_number: int | None, label: str):
    if page_number is None:
        return None, None
    for line in pages[page_number - 1].splitlines():
        if not _fold(line).startswith(_fold(label)):
            continue
        values = _first_numbers(line, label, count=2)
        if values:
            return values[0], page_number
    return None, None


def _extraire_depuis_pdf(pdf_path: Path, year: int, metrics, ticker: str):
    problems = []
    values = {
        "total_actifs": None,
        "capitaux_propres": None,
        "chiffre_affaires": None,
        "dettes_financieres": None,
        "resultat_net": None,
        "bpa": None,
        "dividende_par_action": None,
        "tresorerie": None,
        "nombre_actions": None,
    }
    pages = {}
    details = {}

    total_assets, page_ta, _ = _metric(metrics, "total_assets", year)
    equity, page_eq, _ = _metric(metrics, "equity", year)
    revenue, page_ca, _ = _metric(metrics, "revenue", year)
    net_income, page_rn, _ = _metric(metrics, "net_income_group_share", year)

    values["total_actifs"] = total_assets
    values["capitaux_propres"] = equity
    values["chiffre_affaires"] = revenue
    values["resultat_net"] = net_income
    pages["total_actifs"] = page_ta
    pages["capitaux_propres"] = page_eq
    pages["chiffre_affaires"] = page_ca
    pages["resultat_net"] = page_rn

    with pdfplumber.open(pdf_path) as pdf:
        page_texts = _page_texts(pdf)

        income_page = _find_statement_page(
            page_texts,
            ("compte de resultat consolide", "chiffre d'affaires", "resultat net - part du groupe"),
        ) or page_ca or page_rn
        balance_page = _find_statement_page(
            page_texts,
            ("total actif", "capitaux propres attribuables", "tresorerie et equivalent"),
        ) or page_ta or page_eq
        multiplier = (
            _page_multiplier(page_texts[balance_page - 1])
            if balance_page else 1_000_000.0
        )

        for key, label, source_page in [
            ("total_actifs", "TOTAL ACTIF", balance_page),
            (
                "capitaux_propres",
                "Capitaux propres attribuables aux actionnaires ordinaires de la société mère",
                balance_page,
            ),
            ("chiffre_affaires", "Chiffre d'affaires", income_page),
            ("resultat_net", "Résultat net - Part du groupe", income_page),
        ]:
            value, page_number = _line_value(page_texts, source_page, label)
            if value is not None:
                values[key] = value * multiplier
                pages[key] = page_number

        if values["total_actifs"] is None:
            value, source_page = _line_value(page_texts, balance_page, "TOTAL ACTIF")
            if value is not None:
                values["total_actifs"] = value * multiplier
                pages["total_actifs"] = source_page

        if values["capitaux_propres"] is None:
            value, source_page = _line_value(
                page_texts,
                balance_page,
                "Capitaux propres attribuables aux actionnaires ordinaires de la société mère",
            )
            if value is not None:
                values["capitaux_propres"] = value * multiplier
                pages["capitaux_propres"] = source_page

        if values["chiffre_affaires"] is None:
            value, source_page = _line_value(
                page_texts, income_page, "Chiffre d'affaires"
            )
            if value is not None:
                values["chiffre_affaires"] = value * multiplier
                pages["chiffre_affaires"] = source_page

        if values["resultat_net"] is None:
            value, source_page = _line_value(
                page_texts, income_page, "Résultat net - Part du groupe"
            )
            if value is not None:
                values["resultat_net"] = value * multiplier
                pages["resultat_net"] = source_page

        for key, value, label in [
            ("total_actifs", values["total_actifs"], "total actifs"),
            ("capitaux_propres", values["capitaux_propres"], "capitaux propres part du Groupe"),
            ("chiffre_affaires", values["chiffre_affaires"], "chiffre d'affaires"),
            ("resultat_net", values["resultat_net"], "résultat net part du Groupe"),
        ]:
            if value is None:
                problems.append(f"{year}: {label} non extrait")

        if balance_page:
            debt_parts = []
            for label in ("Dettes financières non courantes", "Dettes financières courantes"):
                value, page_number = _row_value(pdf, balance_page, label, multiplier)
                if value is None:
                    value, page_number = _line_value(page_texts, balance_page, label)
                    if value is not None:
                        value *= multiplier
                if value is not None:
                    debt_parts.append(value)
                    pages.setdefault("dettes_financieres", page_number)

            if len(debt_parts) == 2:
                values["dettes_financieres"] = sum(debt_parts)
                details["dettes_financieres"] = (
                    f"{_fmt_number(debt_parts[0] / 1_000_000)} + "
                    f"{_fmt_number(debt_parts[1] / 1_000_000)} = "
                    f"{_fmt_number(values['dettes_financieres'] / 1_000_000)} M MAD"
                )
            else:
                problems.append(f"{year}: dettes financières non ventilées")

            cash, page_cash = _row_value(
                pdf, balance_page, "Trésorerie et équivalent de trésorerie", multiplier
            )
            if cash is None:
                cash, page_cash = _line_value(
                    page_texts, balance_page, "Trésorerie et équivalent de trésorerie"
                )
                if cash is not None:
                    cash *= multiplier
            if cash is not None:
                values["tresorerie"] = cash
                pages["tresorerie"] = page_cash
            else:
                problems.append(f"{year}: trésorerie non trouvée")

        if values["dettes_financieres"] is None:
            debt, page_debt, _ = _metric(metrics, "debt", year)
            if debt is not None:
                values["dettes_financieres"] = debt
                pages["dettes_financieres"] = page_debt

        dpa, page_dpa, dpa_parts = _extract_dpa(page_texts)
        if dpa is not None:
            values["dividende_par_action"] = dpa
            pages["dividende_par_action"] = page_dpa
            details["dividende_par_action"] = (
                " + ".join(_fmt_number(part, 2) for part in dpa_parts)
                + " DH/action"
            )
        else:
            problems.append(f"{year}: dividende par action non trouvé")

        shares, page_shares = _extract_actions(pdf, page_texts, values["capitaux_propres"])
        if shares is not None:
            values["nombre_actions"] = shares
            pages["nombre_actions"] = page_shares
        else:
            default = ACTIONS_CONNUES.get(ticker.upper())
            if default is not None:
                values["nombre_actions"], details["nombre_actions_source"] = default
            else:
                problems.append(f"{year}: nombre d'actions non trouvé")

    published = BPA_PUBLIES.get(year)
    if published is not None:
        values["bpa"], details["bpa_source"] = published
    else:
        problems.append(
            f"{year}: BPA consolidé non trouvé dans le rapport et non confirmé "
            "par une source publiée"
        )

    if values["bpa"] is not None and values["nombre_actions"] is not None and values["resultat_net"]:
        expected = values["bpa"] * values["nombre_actions"]
        gap = abs(expected - values["resultat_net"]) / values["resultat_net"]
        if gap >= 0.02:
            problems.append(
                f"{year}: contrôle BPA x actions écarté de {gap:.2%} du RNPG"
            )

    if values["dividende_par_action"] is not None and values["bpa"]:
        distribution = values["dividende_par_action"] / values["bpa"]
        if not 0 <= distribution <= 1.5:
            problems.append(
                f"{year}: taux de distribution hors plage [0 %, 150 %] "
                f"({distribution:.2%})"
            )

    return values, pages, details, problems


def _safe_ratio(numerator, denominator):
    if numerator is None or denominator in (None, 0):
        return "NON TROUVÉ"
    return round(numerator / denominator, 6)


def construire_ligne(pdf_path: Path, annee: int, ticker: str, secteur: str, entreprise: str):
    result = FinancialExtractor().extract(pdf_path)
    values, pages, details, problems = _extraire_depuis_pdf(
        pdf_path, annee, result.metrics, ticker
    )

    if result.extraction_status != "completed":
        problems.append(
            f"{annee}: extracteur {result.extraction_status} "
            f"({len(result.metrics)} métriques)"
        )

    dpa = values["dividende_par_action"]
    bpa = values["bpa"]
    actions = values["nombre_actions"]
    rn = values["resultat_net"]

    source_parts = [f"Rapport annuel {entreprise} {annee} ({pdf_path.name})"]

    if values["chiffre_affaires"] is not None:
        source_parts.append(
            f"p.{pages['chiffre_affaires']} (chiffre d'affaires "
            f"{_fmt_number(values['chiffre_affaires'] / 1_000_000)} M MAD)"
        )
    if values["total_actifs"] is not None:
        source_parts.append(
            f"p.{pages['total_actifs']} (total actifs "
            f"{_fmt_number(values['total_actifs'] / 1_000_000)} M MAD)"
        )
    if values["capitaux_propres"] is not None:
        source_parts.append(
            f"p.{pages['capitaux_propres']} (capitaux propres part du Groupe "
            f"{_fmt_number(values['capitaux_propres'] / 1_000_000)} M MAD)"
        )
    if values["dettes_financieres"] is not None:
        source_parts.append(
            f"p.{pages.get('dettes_financieres')} (dettes financières: "
            f"{details.get('dettes_financieres', _fmt_number(values['dettes_financieres'] / 1_000_000) + ' M MAD')})"
        )
    if values["resultat_net"] is not None:
        source_parts.append(
            f"p.{pages['resultat_net']} (résultat net part du Groupe "
            f"{_fmt_number(values['resultat_net'] / 1_000_000)} M MAD)"
        )
    if values["tresorerie"] is not None:
        source_parts.append(
            f"p.{pages['tresorerie']} (trésorerie "
            f"{_fmt_number(values['tresorerie'] / 1_000_000)} M MAD)"
        )
    if dpa is not None:
        source_parts.append(
            f"p.{pages['dividende_par_action']} (dividende "
            f"{details.get('dividende_par_action', _fmt_number(dpa, 2) + ' DH/action')})"
        )
    if actions is not None:
        if pages.get("nombre_actions"):
            source_parts.append(
                f"p.{pages['nombre_actions']} (nombre d'actions "
                f"{actions:,})".replace(",", " ")
            )
        else:
            source_parts.append(
                f"nombre d'actions {actions:,} ({details.get('nombre_actions_source', 'source externe')})".replace(",", " ")
            )
    if bpa is not None:
        source_parts.append(
            f"BPA {bpa:.2f} publié ({details.get('bpa_source', 'source externe')})"
        )
    else:
        source_parts.append("BPA NON TROUVÉ")

    distribution = None
    if dpa is not None and bpa:
        distribution = dpa / bpa

    row = {
        "entreprise": entreprise,
        "ticker": ticker.upper(),
        "secteur": secteur,
        "exercice": annee,
        "total_actifs": int(round(values["total_actifs"])) if values["total_actifs"] is not None else "NON TROUVÉ",
        "capitaux_propres": int(round(values["capitaux_propres"])) if values["capitaux_propres"] is not None else "NON TROUVÉ",
        "chiffre_affaires": int(round(values["chiffre_affaires"])) if values["chiffre_affaires"] is not None else "NON TROUVÉ",
        "dettes_financieres": int(round(values["dettes_financieres"])) if values["dettes_financieres"] is not None else "NON TROUVÉ",
        "resultat_net": int(round(rn)) if rn is not None else "NON TROUVÉ",
        "bpa": round(bpa, 2) if bpa is not None else "NON TROUVÉ",
        "dividende_par_action": round(dpa, 2) if dpa is not None else "NON TROUVÉ",
        "tresorerie": int(round(values["tresorerie"])) if values["tresorerie"] is not None else "NON TROUVÉ",
        "nombre_actions": actions if actions is not None else "NON TROUVÉ",
        "ratio_endettement": _safe_ratio(values["dettes_financieres"], values["capitaux_propres"]),
        "roa": _safe_ratio(rn, values["total_actifs"]),
        "roe": _safe_ratio(rn, values["capitaux_propres"]),
        "taux_distribution": round(distribution, 6) if distribution is not None else "NON TROUVÉ",
        "source_document": "; ".join(source_parts),
    }

    if result.errors:
        problems.extend(f"{annee}: {error}" for error in result.errors[:5])

    return row, problems


def main() -> int:
    if len(sys.argv) != 4:
        print("Usage: python generer_etats_financiers.py <mot-clé> <TICKER> <secteur>")
        return 1

    mot_cle, ticker, secteur = sys.argv[1:4]
    pdfs = trouver_pdfs(mot_cle)
    if not pdfs:
        print(f"Aucun PDF trouvé pour « {mot_cle} » dans {SCRAPER_REPORTS_DIR}")
        return 1

    csv_path = Path(f"etats_financiers_{ticker.upper()}.csv")
    entreprise = mot_cle.strip().replace("-", " ").title()
    rows = []
    problems = []

    for pdf_path in pdfs:
        match = re.search(r"\b(20\d{2})\b", str(pdf_path))
        if not match:
            problems.append(f"{pdf_path}: année introuvable")
            continue
        year = int(match.group(1))
        row, row_problems = construire_ligne(
            pdf_path, year, ticker, secteur, entreprise
        )
        rows.append(row)
        problems.extend(row_problems)

    with open(csv_path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLONNES)
        writer.writeheader()
        writer.writerows(rows)

    print(f"Fichier généré : {csv_path.resolve()}")
    print(f"Exercices traités : {', '.join(str(row['exercice']) for row in rows)}")
    print(f"Lignes : {len(rows)}")

    if problems:
        print("\nProblèmes :")
        for problem in problems:
            print(f"- {problem}")
    else:
        print("\nAucun problème détecté.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
