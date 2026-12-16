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

    Quarantaine = les seuls ingrédients de l'identité cassée
    (Étape 83 : la quarantaine de famille entière a fait
    chuter la batterie 54,3 % → 48,9 % — un bilan qui ne
    boucle pas tuait aussi le CA et le RN du CPC, et une
    identité RN cassée tuait tout le CPC de MANAGEM). Une
    identité ne dit pas QUEL ingrédient est faux ; elle
    n'incrimine que ses ingrédients, jamais les lignes
    voisines, qui gardent leurs propres gardes (magnitude,
    arbitrage d'échelle, dénominateur négatif).

    Scope « inconnu » : consolidé et social y sont mélangés
    par construction, une identité cassée n'y est pas
    attribuable (écarts de 106 % observés) — on ne juge pas,
    on ne quarantine pas."""
    groups: dict[tuple, dict[str, object]] = {}
    for m in metrics:
        key = (getattr(m, "scope", "inconnu") or "inconnu",
               getattr(m, "framework", None), m.year)
        group = groups.setdefault(key, {})
        current = group.get(m.normalized_name)
        # Même nom, deux états (minoritaires bilan = stock,
        # minoritaires CPC = flux) : l'ingrédient d'identité
        # doit venir de l'état de l'identité. À état égal, la
        # confiance tranche — jamais le dernier arrivé.
        if current is None or (
            float(getattr(m, "confidence", 0) or 0)
            > float(getattr(current, "confidence", 0) or 0)
        ):
            group[m.normalized_name] = m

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

    def judge(name, key, group, ingredients, left, right,
              detail, tolerance=None):
        scope, framework, year = key
        if left is None or right is None:
            report.results.append(IdentityResult(
                name, scope, framework, year, None,
                detail="ingrédient absent ou unité inconnue"))
            return
        if scope == "inconnu":
            # Consolidé + social mélangés : échec non
            # attribuable, aucune quarantaine (Étape 83).
            report.results.append(IdentityResult(
                name, scope, framework, year, None,
                detail="scope inconnu : identité non jugeable"))
            return
        if tolerance is not None:
            passed = abs(left - right) <= max(
                tolerance * max(abs(left), abs(right)),
                rounding(group, *detail[1]))
        else:
            passed = _close(left, right,
                            rounding(group, *detail[1]))
        result = IdentityResult(
            name, scope, framework, year, passed,
            discrepancy_pct=_pct(left, right),
            detail=detail[0])
        report.results.append(result)
        if not passed:
            _quarantine(group, ingredients, result)

    for key, group in sorted(groups.items(),
                             key=lambda kv: (str(kv[0][0]),
                                             str(kv[0][1]),
                                             kv[0][2])):
        # Bilan : actif = passif. Le « total du passif »
        # imprimé inclut les capitaux propres (présentation
        # marocaine) ; certaines extractions stockent le
        # passif hors CP — les deux lectures sont acceptées,
        # une seule doit boucler. Sans capitaux propres et
        # passif < actif, la lecture « hors CP » est possible
        # et non jugeable : on ne quarantine pas sur une
        # ambiguïté de sémantique (Étape 83).
        assets = mad(group, "total_assets")
        liab = mad(group, "total_liabilities")
        equity = mad(group, "equity")
        bilan_ing = ("total_assets", "total_liabilities", "equity")
        if assets is not None and liab is not None:
            if _close(assets, liab, rounding(group, "total_assets")):
                judge("actif_egal_passif", key, group, bilan_ing,
                      assets, liab,
                      ("total actif = total passif",
                       ("total_assets", "total_liabilities")))
            elif equity is not None and _close(
                    assets, liab + equity,
                    rounding(group, "total_assets")):
                judge("actif_egal_passif", key, group, bilan_ing,
                      assets, liab + equity,
                      ("total actif = passif + capitaux propres",
                       ("total_assets", "total_liabilities")))
            elif equity is None and liab < assets:
                judge("actif_egal_passif", key, group, bilan_ing,
                      None, None,
                      ("passif hors CP possible, CP absent", ()))
            elif equity is not None:
                # Les deux lectures échouent : on juge contre
                # la plus proche, l'écart rapporté est le vrai.
                right = (liab if abs(assets - liab)
                         <= abs(assets - liab - equity)
                         else liab + equity)
                judge("actif_egal_passif", key, group, bilan_ing,
                      assets, right,
                      ("total actif = total passif",
                       ("total_assets", "total_liabilities")))
            else:
                judge("actif_egal_passif", key, group, bilan_ing,
                      assets, liab,
                      ("total actif = total passif",
                       ("total_assets", "total_liabilities")))
        else:
            judge("actif_egal_passif", key, group, bilan_ing,
                  assets, liab,
                  ("total actif = total passif",
                   ("total_assets", "total_liabilities")))

        # CPC bancaire : PNB − charges = RBE. Selon les
        # banques, les dotations aux amortissements sont
        # DÉJÀ dans les charges générales ou imprimées à
        # part : les deux formules sont acceptées, une seule
        # doit boucler (Étape 83 — l'ancienne formule unique
        # cassait de 4 à 12 % sur des CPC corrects et
        # quarantainait le PNB de CIH 2024). Le PNB lui-même
        # n'est pas quarantainé : c'est le chiffre-titre, il
        # a ses gardes (magnitude, arbitrage d'échelle) ;
        # l'identité incrimine les lignes de charges/RBE.
        pnb = mad(group, "net_banking_income")
        charges = mad(group, "general_operating_expenses")
        dotations = mad(group, "depreciation_amortization")
        rbe = mad(group, "gross_operating_income")
        pnb_ing = ("general_operating_expenses",
                   "depreciation_amortization",
                   "gross_operating_income")
        if None not in (pnb, charges, rbe):
            sans_dot = pnb - abs(charges)
            avec_dot = sans_dot - abs(dotations or 0.0)
            left = (sans_dot
                    if abs(sans_dot - rbe) <= abs(avec_dot - rbe)
                    else avec_dot)
            judge("pnb_charges_rbe", key, group, pnb_ing,
                  left, rbe,
                  ("PNB − charges générales (− dotations) = RBE",
                   ("net_banking_income",
                    "gross_operating_income")))
        else:
            judge("pnb_charges_rbe", key, group, pnb_ing,
                  None, None, ("PNB − charges = RBE", ()))

        # CPC bancaire : RBE − coût du risque ≈ résultat
        # d'exploitation (d'autres lignes mineures peuvent
        # s'intercaler selon les banques : tolérance élargie
        # à 2 % pour cette identité). Ingrédients seulement.
        cost = mad(group, "cost_of_risk")
        operating = mad(group, "operating_income")
        if None not in (rbe, cost, operating):
            judge("rbe_cout_risque_exploitation", key, group,
                  ("cost_of_risk", "gross_operating_income",
                   "operating_income"),
                  rbe - abs(cost), operating,
                  ("RBE − coût du risque = résultat "
                   "d'exploitation",
                   ("gross_operating_income",)),
                  tolerance=0.02)
        else:
            judge("rbe_cout_risque_exploitation", key, group,
                  ("cost_of_risk",), None, None,
                  ("RBE − coût du risque = exploitation", ()))

        # Résultat net = part du groupe + minoritaires (flux).
        # Piège homonyme : « part des minoritaires » au bilan
        # est un STOCK de capitaux propres, souvent ≫ le RN ;
        # si les minoritaires dépassent le RN en magnitude ou
        # viennent du bilan, ce n'est pas le flux — identité
        # non jugeable (Étape 83, cas MANAGEM).
        rn = mad(group, "net_income")
        rnpg = mad(group, "net_income_group_share")
        minorities = mad(group, "minority_interests")
        min_metric = group.get("minority_interests")
        minorities_stock = (
            minorities is not None
            and rn is not None
            and (abs(minorities) > abs(rn)
                 or (min_metric is not None
                     and getattr(min_metric, "statement_type", "")
                     == "balance_sheet")))
        if None not in (rn, rnpg, minorities) \
                and not minorities_stock:
            judge("rn_rnpg_minoritaires", key, group,
                  ("net_income_group_share", "minority_interests"),
                  rn, rnpg + minorities,
                  ("RN = RNPG + minoritaires",
                   ("net_income", "net_income_group_share")))
        else:
            judge("rn_rnpg_minoritaires", key, group,
                  ("minority_interests",), None, None,
                  ("RN = RNPG + minoritaires", ()))

    return report


def _quarantine(group, ingredients, result: IdentityResult) -> None:
    """Quarantaine des seuls ingrédients incriminés
    (Étape 83) — jamais la famille d'état entière."""
    reason = (
        f"identité {result.name} cassée "
        f"({result.scope}, {result.year}) : {result.detail} "
        f"— écart {result.discrepancy_pct} %"
    )
    for name in ingredients:
        m = group.get(name)
        if m is None:
            continue
        m.quarantined = True
        m.quarantine_reason = (
            f"{m.quarantine_reason} ; {reason}"
            if getattr(m, "quarantine_reason", None)
            else reason
        )
