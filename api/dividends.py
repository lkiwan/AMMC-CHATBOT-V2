"""Étape 80 — la couche dividende.

La batterie du 16 décembre 2026 : dividende 0/12. Aucun
indicateur dividende n'existait dans le vocabulaire, donc
« dividende cosumar 2024 » partait dans la recherche et le
modèle refusait, alors que les rapports impriment le
dividende par action et le total versé.

Le contrat, comme partout : la couche reconnaît la demande
(« dividende », « dps », « dividend », faute comprise) et
répond depuis la base structurée — le dividende par action
d'abord (le chiffre de l'actionnaire), le total versé
ensuite — ou rend une absence honnête qui nomme les années
disponibles. Jamais un chiffre inventé, jamais le refus du
modèle sur des extraits.
"""
from __future__ import annotations

import difflib
import re

from api import direct_answers as da

_WORDS = ("dividende", "dividendes", "dividend", "dividends")


def detect_dividend(question: str) -> bool:
    """La question parle-t-elle de dividende ? Mot entier pour
    « dps », tolérance aux fautes pour les formes longues
    (« dividande iam 2024 », batterie du 16 décembre) —
    questions seulement, jamais les libellés extraits."""
    folded = da._fold(question)
    tokens = re.findall(r"[a-z]+", folded)
    if "dps" in tokens:
        return True
    for token in tokens:
        if token in _WORDS:
            return True
        if len(token) >= 7 and difflib.SequenceMatcher(
            None, token, "dividende"
        ).ratio() >= 0.82:
            return True
    return False


def _wants_per_share(question: str) -> bool:
    folded = da._fold(question)
    return (
        "par action" in folded
        or "per share" in folded
        or re.search(r"\bdps\b", folded) is not None
    )


def _render(company, row, source, per_share: bool) -> str:
    if per_share:
        unit = da._UNIT_LABELS.get(row.unit, row.unit or "MAD")
        return (
            f"**Dividende par action — {company.name} ({row.year}) : "
            f"{da._fmt(row.value)} {unit}**\n\n"
            f"Chiffre extrait du rapport annuel (p.{source['page']}) — "
            f"base structurée, recopié sans calcul du modèle."
        )
    # Le total versé est une SORTIE d'argent : le tableau de
    # flux l'imprime souvent en négatif. On affiche le montant
    # versé, en positif, en le disant.
    value = abs(float(row.value))
    if not row.unit:
        amount = f"{da._fmt(value)} (unité non précisée dans le tableau source)"
    else:
        amount = f"{da._fmt(value)} {da._UNIT_LABELS.get(row.unit, row.unit)}"
    return (
        f"**Dividendes versés (total) — {company.name} ({row.year}) : "
        f"{amount}**\n\n"
        f"Chiffre extrait du rapport annuel (p.{source['page']}) — "
        f"base structurée, recopié sans calcul du modèle."
    )


_SOURCE_LABELS = {
    "ago": "résolution d'affectation du résultat (AGO)",
    "rapport_gestion": "rapport de gestion / rapport annuel",
    "variations_cp": "variations des capitaux propres",
    "flux": "tableau de flux de trésorerie",
    "detachement": "avis de détachement",
}


def _events(db, company):
    """Événements dividende de la société, par exercice :
    {exercice: meilleur événement} (confiance, puis DPS)."""
    from db.models import DividendEvent

    try:
        rows = (
            db.query(DividendEvent)
            .filter_by(company_id=company.id)
            .all()
        )
    except Exception:
        db.rollback()
        return {}
    best = {}
    for row in rows:
        rank = (row.confidence or 0, row.dps_mad is not None,
                row.total_mad is not None)
        current = best.get(row.fiscal_year)
        if current is None or rank > current[0]:
            best[row.fiscal_year] = (rank, row)
    return {year: row for year, (_rank, row) in best.items()}


def _render_event(company, event, per_share: bool) -> str:
    parts = []
    if event.dps_mad is not None:
        parts.append(
            f"**Dividende par action — {company.name} "
            f"(exercice {event.fiscal_year}) : "
            f"{da._fmt(event.dps_mad)} MAD par action**")
    if event.total_mad is not None:
        human = da.format_mad_human(float(event.total_mad))
        total = da._fmt(event.total_mad)
        parts.append(
            f"**Dividende total — {company.name} "
            f"(exercice {event.fiscal_year}) : {total} MAD"
            + (f" ({human})" if human else "") + "**")
    if per_share and event.dps_mad is None and parts:
        parts.insert(0, "Le dividende par action n'est pas "
                        "dans la base ; voici le total :")
    notes = []
    if event.payment_date:
        notes.append(
            f"payé le {event.payment_date.strftime('%d/%m/%Y')}")
    if event.detachment_date:
        notes.append(
            "détachement le "
            + event.detachment_date.strftime("%d/%m/%Y"))
    source_label = _SOURCE_LABELS.get(
        event.source_kind, event.source_kind)
    notes.append(f"source : {source_label}"
                 + (f" (p.{event.source_page})"
                    if event.source_page else ""))
    return "\n\n".join(parts) + "\n\n" + (
        "Exercice d'origine " + str(event.fiscal_year)
        + " ; " + " ; ".join(notes)
        + ". Chiffres extraits des rapports annuels — base "
          "structurée, recopiés sans calcul du modèle.")


def _event_source(db, company, event) -> dict:
    from db.models import Report

    report = None
    if event.report_id:
        report = db.query(Report).filter(
            Report.id == event.report_id).first()
    year = report.year if report else event.fiscal_year
    stem = (
        report.chroma_stem if report and report.chroma_stem
        else f"{company.normalized_name}_{year}")
    page = event.source_page or 1
    return {
        "label": f"{company.name} ({event.fiscal_year}), p.{page}",
        "page": page,
        "report": stem,
        "year": str(event.fiscal_year),
        "url": da._pdf_url(stem),
    }


def dividend_answer(question, company_normalized, year=None):
    """Le point d'entrée, appelé par api/chat.py. Rend
    (texte, sources) ou None (le chat continue)."""
    if not company_normalized or not detect_dividend(question):
        return None
    # Une question d'explication (« pourquoi le dividende
    # baisse ? ») n'est pas une demande de chiffre.
    if any(word in da._fold(question) for word in da._EXCLUDED):
        return None
    try:
        named = da._companies_in_question(question)
    except Exception:
        named = []
    if len(named) >= 2:
        return None  # comparaison : metric_answer s'en charge
    wanted = da._wanted_year(year)
    per_share = _wants_per_share(question)
    try:
        db = da.SessionLocal()
        try:
            company = (
                db.query(da.Company)
                .filter(da.Company.normalized_name == company_normalized)
                .first()
            )
            if company is None:
                # Même tolérance que les tableaux d'états :
                # underscores/espaces ignorés entre le slug du
                # chat et celui de la base.
                from api.statement_tables import _find_company

                company = _find_company(db, company_normalized)
            if company is None:
                return None
            # Étape 82 : les événements datés d'abord (exercice
            # d'origine + date de paiement), les indicateurs
            # génériques en secours.
            events = _events(db, company)
            if wanted is not None and wanted in events:
                event = events[wanted]
                return _render_event(company, event, per_share), [
                    _event_source(db, company, event)]
            if wanted is None and events:
                lines = [
                    f"### Dividende — {company.name} "
                    f"(toutes les années)",
                    "",
                    "| Exercice | Par action (MAD) | Total (MAD) |",
                    "| --- | --- | --- |",
                ]
                sources = []
                for fiscal in sorted(events):
                    event = events[fiscal]
                    lines.append(
                        f"| {fiscal} | "
                        f"{da._fmt(event.dps_mad) if event.dps_mad is not None else '—'} | "
                        f"{da._fmt(event.total_mad) if event.total_mad is not None else '—'} |")
                    src = _event_source(db, company, event)
                    if src not in sources:
                        sources.append(src)
                lines += [
                    "",
                    "Exercice d'origine (le dividende de "
                    "l'exercice N est payé en N+1). Chiffres "
                    "extraits des rapports annuels — base "
                    "structurée, recopiés sans calcul du modèle.",
                ]
                return "\n".join(lines), sources
            dps_rows = da._best_rows(db, company, "dividend_per_share")
            total_rows = da._best_rows(db, company, "dividends")
            # Le par-action d'abord si demandé (ou s'il existe),
            # sinon le total ; l'autre grandeur sert de secours
            # EN LE DISANT dans le libellé rendu.
            order = (
                (dps_rows, True), (total_rows, False)
            ) if per_share or dps_rows else (
                (total_rows, False), (dps_rows, True)
            )
            if wanted is not None:
                for rows, is_dps in order:
                    row = rows.get(wanted)
                    if row is not None:
                        source = da._source_for(db, company, row)
                        return _render(company, row, source, is_dps), [source]
                return _absent(company, wanted, dps_rows, total_rows, events)
            for rows, is_dps in order:
                if rows:
                    if len(rows) == 1:
                        row = next(iter(rows.values()))
                        source = da._source_for(db, company, row)
                        return _render(company, row, source, is_dps), [source]
                    sources = [
                        da._source_for(db, company, rows[y])
                        for y in sorted(rows)
                    ]
                    label = (
                        "Dividende par action" if is_dps
                        else "Dividendes versés (total)"
                    )
                    lines = [
                        f"### {label} — {company.name} (toutes les années)",
                        "",
                        "| Année | Montant | Unité |",
                        "| --- | --- | --- |",
                    ]
                    for y in sorted(rows):
                        r = rows[y]
                        v = r.value if is_dps else abs(float(r.value))
                        unit = (
                            da._UNIT_LABELS.get(r.unit, r.unit)
                            if r.unit else "non précisée"
                        )
                        lines.append(f"| {y} | {da._fmt(v)} | {unit} |")
                    lines += [
                        "",
                        "Chiffres extraits des rapports annuels — base "
                        "structurée, recopiés sans calcul du modèle.",
                    ]
                    return "\n".join(lines), sources
            return _absent(company, None, dps_rows, total_rows, events)
        finally:
            db.close()
    except Exception as exc:
        # Étape 83 : la couche a RECONNU une demande de
        # dividende pour une société nommée — elle ne rend
        # jamais la main au modèle (batterie Étape 82 :
        # Wafa Assurance ×3 et BMCI partis en refus LLM sur
        # une exception avalée). Absence honnête à la place.
        print(f"[dividende] indisponible ({type(exc).__name__}: {exc})")
        # Base injoignable : la recherche texte peut encore
        # répondre, on rend la main (comportement historique).
        # Toute autre exception est un défaut de données/code
        # sur une demande reconnue : absence honnête.
        if "OperationalError" in type(exc).__name__ or \
                "connection" in str(exc).lower():
            return None
        wanted = da._wanted_year(year)
        head = (
            f"**Dividende ({wanted}) : non disponible dans la "
            f"base structurée.**" if wanted is not None else
            "**Dividende : non disponible dans la base "
            "structurée.**")
        return (
            head + "\n\nLe dividende de cette société n'a pas "
            "pu être lu en base structurée pour cette année. "
            "Demandez par exemple son résultat net ou son "
            "bilan.", [])


def _absent(company, wanted, dps_rows, total_rows, events=None):
    """Absence honnête : ce qui existe est nommé (années du
    par-action et du total), jamais le refus du modèle."""
    if wanted is not None:
        head = (
            f"**Dividende — {company.name} ({wanted}) : non "
            f"disponible dans la base structurée.**"
        )
    else:
        head = (
            f"**Dividende — {company.name} : non disponible "
            f"dans la base structurée.**"
        )
    parts = []
    if events:
        parts.append(
            "Dividende connu pour les exercices : "
            + ", ".join(str(y) for y in sorted(events)) + ".")
    if dps_rows:
        parts.append(
            "Dividende par action disponible pour : "
            + ", ".join(str(y) for y in sorted(dps_rows)) + "."
        )
    if total_rows:
        parts.append(
            "Total des dividendes versés disponible pour : "
            + ", ".join(str(y) for y in sorted(total_rows)) + "."
        )
    if not parts:
        parts.append(
            "Ni le dividende par action ni le total versé "
            "n'ont encore été extraits en base structurée pour "
            "cette société (le dividende est voté en assemblée "
            "générale et souvent imprimé hors des états de "
            "synthèse)."
        )
    body = " ".join(parts)
    body += (
        " Demandez par exemple son résultat net ou son bilan, "
        "ou le dividende d'une année disponible."
    )
    return f"{head}\n\n{body}", []
