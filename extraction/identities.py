"""Les identités de contrôle — la porte de qualité par état
(Étape 82, Phase 1 du plan gabarits).

Pourquoi : passer de 31 à ~60 champs par société sans
contrôle, c'est multiplier les erreurs silencieuses. Un état
financier BOUCLE : le total de l'actif égale le total du
passif, le PNB moins les charges donne le RBE, le résultat
net se partage entre groupe et minoritaires. Si les chiffres
extraits ne bouclent pas, une ligne est mal mappée ou une
unité est fausse — on met l'état en QUARANTAINE : stocké,
marqué avec la raison, jamais servi en déterministe, jamais
« réparé » pour faire boucler.

Tolérance : 0,5 % (arrondis d'impression) ou 2 unités
d'arrondi de l'état, le plus grand des deux. Une identité
dont un ingrédient manque ou a une unité inconnue n'est pas
jugée (pas d'échec, pas de succès : on ne sait pas).

Les identités sont groupées par (scope, cadre, année) : un
bilan consolidé et un bilan social du même rapport sont deux
états, jugés séparément.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .vocabulary import value_to_mad

_TOLERANCE = 0.005  # 0,5 %


@dataclass
class IdentityResult:
    name: str
    scope: str
    framework: str | None
    year: int
    passed: bool | None  # None = non jugeable (ingrédient absent)
    discrepancy_pct: float | None = None
    detail: str = ""


@dataclass
class IdentityReport:
    results: list[IdentityResult] = field(default_factory=list)

    @property
    def failures(self) -> list[IdentityResult]:
        return [r for r in self.results if r.passed is False]

    def counts(self) -> dict[str, dict[str, int]]:
        """{identité: {passed, failed, skipped}} — le rapport
        de la porte diagnostic après ré-extraction."""
        out: dict[str, dict[str, int]] = {}
        for r in self.results:
            bucket = out.setdefault(
                r.name, {"passed": 0, "failed": 0, "skipped": 0})
            if r.passed is True:
                bucket["passed"] += 1
            elif r.passed is False:
                bucket["failed"] += 1
            else:
                bucket["skipped"] += 1
        return out


def _close(a: float, b: float, rounding_mad: float = 0.0) -> bool:
    tol = max(_TOLERANCE * max(abs(a), abs(b)), rounding_mad)
    return abs(a - b) <= tol


def _pct(a: float, b: float) -> float:
    base = max(abs(a), abs(b))
    return round(abs(a - b) / base * 100, 3) if base else 0.0


def check_identities(metrics) -> IdentityReport:
    """Juge les identités sur une liste d'ExtractedMetric et
    marque la quarantaine en place (m.quarantined,
    m.quarantine_reason). Rend le rapport complet.

    Quarantaine = toutes les lignes de l'état fautif
    (même scope/cadre/année, même famille d'état : bilan ou
    CPC), pas seulement les ingrédients de l'identité : si
    le bilan ne boucle pas, aucune de ses lignes n'est
    servable en confiance."""
    groups: dict[tuple, dict[str, object]] = {}
    for m in metrics:
        key = (getattr(m, "scope", "inconnu") or "inconnu",
               getattr(m, "framework", None), m.year)
        groups.setdefault(key, {})[m.normalized_name] = m

    report = IdentityReport()

    def mad(group, name):
        m = group.get(name)
        if m is None or m.value is None:
            return None
        return value_to_mad(m.value, m.unit)

    def rounding(group, *names):
        # 2 unités d'arrondi de l'état, en MAD.
        for name in names:
            m = group.get(name)
            if m is not None and m.unit:
                converted = value_to_mad(2.0, m.unit)
                if converted:
                    return converted
        return 0.0

    def judge(name, key, group, family, left, right, detail):
        scope, framework, year = key
        if left is None or right is None:
            report.results.append(IdentityResult(
                name, scope, framework, year, None,
                detail="ingrédient absent ou unité inconnue"))
            return
        passed = _close(left, right, rounding(group, *detail[1]))
        result = IdentityResult(
            name, scope, framework, year, passed,
            discrepancy_pct=_pct(left, right),
            detail=detail[0])
        report.results.append(result)
        if not passed:
            reason = (
                f"identité {name} cassée ({scope}, {year}) : "
                f"{detail[0]} — écart "
                f"{result.discrepancy_pct} %"
            )
            for m in group.values():
                if _family(m) == family:
                    m.quarantined = True
                    m.quarantine_reason = (
                        f"{m.quarantine_reason} ; {reason}"
                        if getattr(m, "quarantine_reason", None)
                        else reason
                    )

    for key, group in sorted(groups.items(),
                             key=lambda kv: (str(kv[0][0]),
                                             str(kv[0][1]),
                                             kv[0][2])):
        # Bilan : actif = passif. Le « total du passif »
        # imprimé inclut les capitaux propres (présentation
        # marocaine) ; certaines extractions stockent le
        # passif hors CP — les deux lectures sont acceptées,
        # une seule doit boucler.
        assets = mad(group, "total_assets")
        liab = mad(group, "total_liabilities")
        equity = mad(group, "equity")
        if assets is not None and liab is not None:
            if _close(assets, liab, rounding(group, "total_assets")):
                judge("actif_egal_passif", key, group, "bilan",
                      assets, liab,
                      ("total actif = total passif",
                       ("total_assets", "total_liabilities")))
            elif equity is not None:
                judge("actif_egal_passif", key, group, "bilan",
                      assets, liab + equity,
                      ("total actif = passif + capitaux propres",
                       ("total_assets", "total_liabilities")))
            else:
                judge("actif_egal_passif", key, group, "bilan",
                      assets, liab,
                      ("total actif = total passif",
                       ("total_assets", "total_liabilities")))
        else:
            judge("actif_egal_passif", key, group, "bilan",
                  assets, liab,
                  ("total actif = total passif",
                   ("total_assets", "total_liabilities")))

        # CPC bancaire : PNB − charges générales − dotations
        # = RBE (charges stockées en magnitude positive).
        pnb = mad(group, "net_banking_income")
        charges = mad(group, "general_operating_expenses")
        dotations = mad(group, "depreciation_amortization")
        rbe = mad(group, "gross_operating_income")
        if None not in (pnb, charges, rbe):
            judge("pnb_charges_rbe", key, group, "cpc",
                  pnb - abs(charges) - abs(dotations or 0.0), rbe,
                  ("PNB − charges générales − dotations = RBE",
                   ("net_banking_income",
                    "gross_operating_income")))
        else:
            judge("pnb_charges_rbe", key, group, "cpc",
                  None, None, ("PNB − charges = RBE", ()))

        # CPC bancaire : RBE − coût du risque ≈ résultat
        # d'exploitation (d'autres lignes mineures peuvent
        # s'intercaler selon les banques : tolérance élargie
        # à 2 % pour cette identité).
        cost = mad(group, "cost_of_risk")
        operating = mad(group, "operating_income")
        if None not in (rbe, cost, operating):
            left = rbe - abs(cost)
            scope, framework, year = key
            passed = abs(left - operating) <= max(
                0.02 * max(abs(left), abs(operating)),
                rounding(group, "gross_operating_income"))
            result = IdentityResult(
                "rbe_cout_risque_exploitation", scope, framework,
                year, passed,
                discrepancy_pct=_pct(left, operating),
                detail="RBE − coût du risque = résultat "
                       "d'exploitation")
            report.results.append(result)
            if not passed:
                _quarantine(group, "cpc", result)
        else:
            judge("rbe_cout_risque_exploitation", key, group,
                  "cpc", None, None,
                  ("RBE − coût du risque = exploitation", ()))

        # Résultat net = part du groupe + minoritaires.
        rn = mad(group, "net_income")
        rnpg = mad(group, "net_income_group_share")
        minorities = mad(group, "minority_interests")
        if None not in (rn, rnpg, minorities):
            judge("rn_rnpg_minoritaires", key, group, "cpc",
                  rn, rnpg + minorities,
                  ("RN = RNPG + minoritaires",
                   ("net_income", "net_income_group_share")))
        else:
            judge("rn_rnpg_minoritaires", key, group, "cpc",
                  None, None, ("RN = RNPG + minoritaires", ()))

    return report


def _family(metric) -> str:
    """bilan ou cpc — la famille d'état d'une ligne, pour
    quarantainer l'état entier, pas le rapport entier."""
    stmt = getattr(metric, "statement_type", "") or ""
    if stmt == "balance_sheet":
        return "bilan"
    if stmt == "income_statement":
        return "cpc"
    return stmt


def _quarantine(group, family, result: IdentityResult) -> None:
    reason = (
        f"identité {result.name} cassée "
        f"({result.scope}, {result.year}) : {result.detail} "
        f"— écart {result.discrepancy_pct} %"
    )
    for m in group.values():
        if _family(m) == family:
            m.quarantined = True
            m.quarantine_reason = (
                f"{m.quarantine_reason} ; {reason}"
                if getattr(m, "quarantine_reason", None)
                else reason
            )
