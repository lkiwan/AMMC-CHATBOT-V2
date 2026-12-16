"""Le calcul du score de confiance — la note de chaque chiffre.

Chaque indicateur extrait reçoit une note entre 0 et 1, calculée
en additionnant 7 facteurs, chacun avec son poids :

  libellé clair (reconnu par le dictionnaire) ... 0,25
  année présente et raisonnable (1990-2030) ...... 0,20
  unité présente ................................. 0,15
  valeur lue dans un tableau ..................... 0,15
  valeur plausible (pas un monstre de lecture) ... 0,15
  pas de conflit de note de bas de page .......... 0,05
  cohérent avec le contexte ...................... 0,05
                                              total 1,00

C'est CETTE note qui est comparée au seuil de 0,4
(EXTRACTION_CONFIDENCE_THRESHOLD dans config.py) : en dessous,
le chiffre n'est pas rangé dans la base.

Deux facteurs sont toujours vrais dans le code actuel
(no_footnote_conflict, consistent_with_context) : ils sont prévus
pour des contrôles futurs, pas encore branchés."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass
class ConfidenceFactors:
    has_clear_label: bool = False
    has_year: bool = False
    has_unit: bool = False
    from_table: bool = False
    value_plausible: bool = False
    no_footnote_conflict: bool = True
    consistent_with_context: bool = True

    # Weights for each factor
    _WEIGHTS = {
        "has_clear_label":         0.25,
        "has_year":                0.20,
        "has_unit":                0.15,
        "from_table":              0.15,
        "value_plausible":         0.15,
        "no_footnote_conflict":    0.05,
        "consistent_with_context": 0.05,
    }

    def score(self) -> float:
        total = sum(
            self._WEIGHTS[k] * int(getattr(self, k))
            for k in self._WEIGHTS
        )
        return round(min(1.0, max(0.0, total)), 4)


def calculate_confidence(
    metric_name: Optional[str],
    year: Optional[int],
    value: Optional[float],
    unit: Optional[str],
    from_table: bool,
    source_text: Optional[str] = None,
) -> float:
    """Calcule la note d'un indicateur extrait, entre 0 et 1.
    Plus la note est haute, plus le chiffre est digne de confiance.
    Elle remplit les 7 facteurs d'après ce qu'on sait du chiffre :
    son nom, son année, sa valeur, son unité, et s'il vient
    d'un tableau."""
    factors = ConfidenceFactors(
        has_clear_label=bool(metric_name and len(metric_name) >= 3),
        has_year=year is not None and 1990 <= year <= 2030,
        has_unit=unit is not None,
        from_table=from_table,
        value_plausible=_is_plausible(value, unit),
        no_footnote_conflict=True,
        consistent_with_context=True,
    )
    return factors.score()


# Étape 75 : la plausibilité se juge en DIRHAMS, unité
# comprise — même borne que la garde d'affichage de
# l'Étape 74 (api/direct_answers._MAX_PLAUSIBLE_MAD) : aucun
# montant d'une société cotée à Casablanca n'approche
# 5 000 milliards de MAD (le plus gros bilan, Attijariwafa,
# ≈ 700 milliards). Avant, la borne portait sur la valeur
# BRUTE (10^15) : le nombre collé d'IAM (8 219 028 622 430
# milliers de MAD, soit 8,2 × 10^15 MAD) passait dessous et
# recevait une confiance de 1,00.
MAX_PLAUSIBLE_MAD = 5e12

_UNIT_MULTIPLIERS = {
    "MAD": 1.0,
    "KMAD": 1_000.0,
    "MMAD": 1_000_000.0,
    "BMMAD": 1_000_000_000.0,
}


def is_plausible_magnitude(
    value: Optional[float], unit: Optional[str]
) -> bool:
    """La magnitude, convertie en MAD, peut-elle être le
    montant d'une société cotée ? Unité inconnue : le
    multiplicateur vaut au moins 1, donc une valeur brute
    au-delà de la borne est impossible dans toutes les
    unités. C'est la garde DURE, appliquée à l'extraction et
    à l'écriture en base — la confiance seule ne suffit pas
    (perdre le facteur « plausible » ne coûte que 0,15)."""
    if value is None:
        return False
    multiplier = _UNIT_MULTIPLIERS.get((unit or "").strip().upper(), 1.0)
    return abs(value) * multiplier <= MAX_PLAUSIBLE_MAD


def _is_plausible(
    value: Optional[float], unit: Optional[str] = None
) -> bool:
    """Contrôle de plausibilité élémentaire : pas de valeur =
    non ; magnitude impossible en MAD (nombre collé) = non ;
    zéro exact = non plus — Étape 75 : dans les rapports, une
    cellule vide ou un tiret lus comme 0 (« zéros fantômes » :
    equity = 0, net_income = 0 en concurrence avec les vraies
    lignes) sont bien plus fréquents qu'un montant total
    exactement nul. Le zéro n'est pas rejeté pour autant : il
    perd seulement le facteur « plausible » (0,15), ce qui le
    fait passer derrière toute vraie ligne concurrente."""
    if value is None or value == 0:
        return False
    return is_plausible_magnitude(value, unit)
