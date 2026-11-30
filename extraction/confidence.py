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
        value_plausible=_is_plausible(value),
        no_footnote_conflict=True,
        consistent_with_context=True,
    )
    return factors.score()


def _is_plausible(value: Optional[float]) -> bool:
    """Contrôle de plausibilité élémentaire : pas de valeur =
    non ; une valeur au-delà de 1 000 000 de milliards est
    forcément une erreur de lecture = non ; zéro est accepté
    (un résultat net peut valoir zéro)."""
    if value is None:
        return False
    # Reject extreme outliers that are likely parsing errors
    if abs(value) > 1e15:
        return False
    # A value of exactly 0 is allowed (can be zero net income, etc.)
    return True
