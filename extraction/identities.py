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

from .registry import NEVER_NEGATIVE, sign_convention_of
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


def check_signs(metrics) -> int:
    """Étape 93 : quarantaine de signe. Une valeur négative
    sur un champ « positif » (CA, total actif, dépôts…) ou
    « magnitude » (charge stockée en positif) est une erreur
    de lecture ou une convention non appliquée. On stocke
    marqué (quarantaine, raison « signe: … »), jamais servi,
    et on ne RETOURNE JAMAIS le signe en silence : les
    parenthèses d'un état ne veulent pas dire la même chose
    partout (charge au CPC, sortie au flux, variation en
    annexe). Les champs signés (résultats, flux, capitaux
    propres…) ne sont pas touchés. Rend le nombre marqué."""
    marked = 0
    for m in metrics:
        if m.value is None or float(m.value) >= 0:
            continue
        if m.normalized_name not in NEVER_NEGATIVE:
            continue
        reason = (
            f"signe: {m.normalized_name} négatif "
            f"({m.value} {m.unit or 'unité inconnue'}) alors que "
            f"la convention du champ est "
            f"« {sign_convention_of(m.normalized_name)} »"
        )
        m.quarantined = True
        m.quarantine_reason = (
            f"{m.quarantine_reason} ; {reason}"
            if getattr(m, "quarantine_reason", None) else reason
        )
        marked += 1
    return marked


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

        # ── Étape 85 : identités PCG / IFRS industriel ──────
        # Même sémantique Étape 83 : ingrédients seuls en
        # quarantaine, le chiffre-titre (CA, RN, résultat
        # d'exploitation) n'est pas incriminé par la cascade,
        # scope inconnu jamais jugé (dans judge), sémantique
        # ambiguë non jugée. Chaque identité n'est jugée que
        # si TOUS ses ingrédients imprimés sont présents :
        # une ligne absente (R&D non publiée…) = non jugeable,
        # jamais un échec.
        framework = key[1]

        def cascade(name, ingredients, left, right, detail,
                    tolerance=None):
            if left is None or right is None:
                judge(name, key, group, ingredients, None, None,
                      (detail, ()))
            else:
                judge(name, key, group, ingredients, left, right,
                      (detail, ingredients),
                      tolerance=tolerance)

        def total_of(*names):
            values = [mad(group, n) for n in names]
            if any(v is None for v in values):
                return None
            return sum(values)

        # PCG bilan en masses : immobilisé + circulant (hors
        # trésorerie) + trésorerie-actif = total actif. Gate :
        # cadre PCG, ou champ PCG spécifique présent — en IFRS
        # l'actif courant INCLUT la trésorerie, l'identité y
        # serait fausse par construction.
        pcg_evidence = framework == "pcg" or any(
            n in group for n in (
                "permanent_financing", "cash_overdrafts",
                "quasi_equity", "non_value_fixed_assets"))
        if pcg_evidence:
            masses_actif = total_of(
                "non_current_assets", "current_assets", "cash")
            cascade(
                "pcg_masses_actif",
                ("non_current_assets", "current_assets", "cash"),
                masses_actif, assets,
                "actif immobilisé + circulant + trésorerie-actif "
                "= total actif")
            masses_passif = total_of(
                "permanent_financing", "current_liabilities",
                "cash_overdrafts")
            cascade(
                "pcg_masses_passif",
                ("permanent_financing", "current_liabilities",
                 "cash_overdrafts"),
                masses_passif, liab,
                "financement permanent + passif circulant + "
                "trésorerie-passif = total passif")
            # CPC PCG : la cascade normée.
            prod_exp = mad(group, "operating_revenue_total")
            charges_exp = mad(group, "operating_expenses_total")
            cascade(
                "pcg_produits_charges_exploitation",
                ("operating_revenue_total",
                 "operating_expenses_total"),
                (prod_exp - abs(charges_exp)
                 if None not in (prod_exp, charges_exp) else None),
                operating,
                "produits − charges d'exploitation = résultat "
                "d'exploitation")
            finance = mad(group, "finance_result")
            courant = mad(group, "current_result")
            cascade(
                "pcg_exploitation_financier_courant",
                ("finance_result", "current_result"),
                (operating + finance
                 if None not in (operating, finance) else None),
                courant,
                "résultat d'exploitation + financier = courant")
            non_courant = mad(group, "noncurrent_result")
            avant_impot = mad(group, "profit_before_tax")
            cascade(
                "pcg_courant_non_courant",
                ("noncurrent_result", "profit_before_tax"),
                (courant + non_courant
                 if None not in (courant, non_courant) else None),
                avant_impot,
                "courant + non courant = avant impôt")
            impot = mad(group, "income_tax")
            cascade(
                "pcg_avant_impot_rn",
                ("income_tax",),
                (avant_impot - impot
                 if None not in (avant_impot, impot) else None),
                rn,
                "avant impôt − impôt = résultat net")

        # IFRS industriel : masses courant/non courant (gate
        # cadre ou champ IFRS spécifique : en PCG l'actif
        # circulant exclut la trésorerie, non courant +
        # courant n'y boucle pas).
        ifrs_evidence = framework in ("ifrs_industriel", "ifrs") \
            or any(n in group for n in (
                "cost_of_sales", "current_operating_income",
                "right_of_use_assets", "net_finance_cost"))
        if ifrs_evidence and framework != "pcg":
            masses = total_of("non_current_assets",
                              "current_assets")
            cascade(
                "ifrs_masses_actif",
                ("non_current_assets", "current_assets"),
                masses, assets,
                "actifs non courants + courants = total actif")
            # CPC par fonction.
            ca = mad(group, "revenue")
            cout_ventes = mad(group, "cost_of_sales")
            marge = mad(group, "gross_profit")
            cascade(
                "ifrs_ca_cout_marge",
                ("cost_of_sales", "gross_profit"),
                (ca - abs(cout_ventes)
                 if None not in (ca, cout_ventes) else None),
                marge,
                "CA − coût des ventes = marge brute")
            commerciales = mad(group, "selling_expenses")
            admin = mad(group, "admin_expenses")
            rd = mad(group, "rd_expenses")
            autres_op = mad(group, "other_operating_net")
            courant_op = mad(group, "current_operating_income")
            cascade(
                "ifrs_marge_charges_courant",
                ("selling_expenses", "admin_expenses",
                 "rd_expenses", "other_operating_net",
                 "current_operating_income"),
                (marge - abs(commerciales) - abs(admin)
                 - abs(rd) + autres_op
                 if None not in (marge, commerciales, admin, rd,
                                 autres_op) else None),
                courant_op,
                "marge brute − commerciales − admin − R&D "
                "+ autres opérationnels = résultat "
                "opérationnel courant")
            autres_nc = mad(group, "other_noncurrent_net")
            cascade(
                "ifrs_courant_non_courant_operationnel",
                ("other_noncurrent_net",),
                (courant_op + autres_nc
                 if None not in (courant_op, autres_nc)
                 else None),
                operating,
                "opérationnel courant + autres non courants "
                "= résultat opérationnel")
            cout_endettement = mad(group, "net_finance_cost")
            autres_fin = mad(group, "other_financial_net")
            quote_part = mad(group, "equity_method_income")
            avant_impot = mad(group, "profit_before_tax")
            cascade(
                "ifrs_operationnel_avant_impot",
                ("net_finance_cost", "other_financial_net",
                 "equity_method_income"),
                (operating - abs(cout_endettement) + autres_fin
                 + quote_part
                 if None not in (operating, cout_endettement,
                                 autres_fin, quote_part)
                 else None),
                avant_impot,
                "opérationnel − coût de l'endettement + autres "
                "financiers + quote-part = avant impôt")
            impot = mad(group, "income_tax")
            cascade(
                "ifrs_avant_impot_rn",
                ("income_tax",),
                (avant_impot - impot
                 if None not in (avant_impot, impot) else None),
                rn,
                "avant impôt − impôt = résultat net")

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
