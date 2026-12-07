"""
ghg_activity.py — moteurs PURS « donnée d'activité × facteur » pour le Scope 1
et les catégories Scope 3 hors catégorie 1 (PR 1 du paquet de cas).

Jusqu'ici ces postes n'étaient calculés que dans le classeur
`CarbonCo_Calcul_Carbone_v2.xlsx`. Ce module en extrait la logique en fonctions
Python pures — aucune I/O, aucune base, aucune horloge, aucun aléa — pour qu'un
bilan soit reproductible sans Excel et testable ligne à ligne.

Principes (mêmes contrats que `procurement.py` et `scope2.py`) :

* **Une émission = une quantité × un facteur, avec sa trace.** Chaque fonction
  renvoie un `Emission` qui conserve la quantité, l'unité, le facteur retenu et
  la conversion appliquée. Aucune valeur n'est produite sans facteur.
* **Unités explicites.** Une quantité dont l'unité ne correspond pas à celle du
  facteur n'est convertie que dans une même dimension (kWh ↔ MWh, kg ↔ t,
  L ↔ m³) ; sinon `CalculationError` — jamais un rapprochement « au mieux ».
* **Valeurs brutes.** Les fonctions renvoient des kgCO2e non arrondis (à
  9 décimales près, pour neutraliser le bruit binaire). L'arrondi de
  présentation appartient à l'appelant.

Postes couverts :

* Scope 1 — combustion fixe (1A), combustion mobile (1B), fugitives (1D), avec le
  PRG d'un mélange frigorigène recalculé depuis ses composants ;
* Scope 3 — cat. 3 (amont de l'énergie), 4 et 9 (fret en t.km), 5 (déchets),
  6 (déplacements), 7 (domicile-travail par enquête), 12 (fin de vie des
  produits vendus) et l'information complémentaire de la cat. 11 (pertes en
  usage d'un produit intermédiaire consommateur d'électricité).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from services.calculations import CalculationError

_ROUNDING = 9

#: Méthode versionnée (contrats §4 : pas de calcul sans méthode).
METHODOLOGY_CODE = "CC-GHG-ACTIVITY"
METHODOLOGY_VERSION = "1.0.0"

# Conversions intra-dimension (vers l'unité de base de chaque dimension).
_DIMENSIONS: dict[str, dict[str, float]] = {
    "energy": {"kwh": 1.0, "mwh": 1000.0, "gwh": 1_000_000.0, "kwh_pcs": 1.0, "mwh_pcs": 1000.0},
    "mass": {"kg": 1.0, "t": 1000.0, "tonne": 1000.0},
    "volume": {"l": 1.0, "litre": 1.0, "m3": 1000.0},
    "distance": {"km": 1.0},
    "freight": {"t.km": 1.0, "tkm": 1.0},
    "passenger": {"p.km": 1.0, "pkm": 1.0, "passager.km": 1.0},
    "count": {"unit": 1.0, "nuitee": 1.0},
}

# Familles d'énergie qui ne se mélangent pas : un kWh PCS (gaz, pouvoir
# calorifique supérieur) n'est pas un kWh PCI ni un kWh électrique.
_ENERGY_FAMILY = {"kwh": "plain", "mwh": "plain", "gwh": "plain", "kwh_pcs": "pcs", "mwh_pcs": "pcs"}


def _norm(unit: str) -> str:
    return unit.strip().lower().replace(" ", "").replace("é", "e").replace("³", "3")


@dataclass(frozen=True)
class EmissionFactor:
    """Facteur figé du paquet : kgCO2e par `per_unit`."""

    id: str
    value: float
    per_unit: str
    version: str = ""
    source: str = ""


@dataclass(frozen=True)
class Emission:
    """Résultat d'un calcul élémentaire, avec sa trace complète."""

    kgco2e: float
    activity_value: float
    activity_unit: str
    factor_id: str | None
    factor_value: float | None
    factor_unit: str | None
    converted_value: float
    note: str = ""


def convert(value: float, from_unit: str, to_unit: str) -> float:
    """Convertit `value` de `from_unit` vers `to_unit` dans une même dimension."""
    src, dst = _norm(from_unit), _norm(to_unit)
    if src == dst:
        return value
    for table in _DIMENSIONS.values():
        if src in table and dst in table:
            if src in _ENERGY_FAMILY and _ENERGY_FAMILY[src] != _ENERGY_FAMILY.get(dst):
                break
            return round(value * table[src] / table[dst], _ROUNDING)
    raise CalculationError(
        f"Unités non convertibles : « {from_unit} » vers « {to_unit} » "
        "(dimensions ou bases énergétiques différentes)."
    )


def apply_factor(value: float, unit: str, factor: EmissionFactor, note: str = "") -> Emission:
    """Quantité × facteur, après conversion explicite vers l'unité du facteur."""
    if value < 0:
        raise CalculationError(f"Quantité négative interdite ({value} {unit}).")
    converted = convert(value, unit, factor.per_unit)
    return Emission(
        kgco2e=round(converted * factor.value, _ROUNDING),
        activity_value=value,
        activity_unit=unit,
        factor_id=factor.id,
        factor_value=factor.value,
        factor_unit=f"kgCO2e/{factor.per_unit}",
        converted_value=converted,
        note=note,
    )


# --------------------------------------------------------------------------- #
# Scope 1
# --------------------------------------------------------------------------- #
def stationary_combustion(quantity: float, unit: str, factor: EmissionFactor) -> Emission:
    """Poste 1A — combustion fixe (chaudières, fours) : part combustion seule.
    L'amont du combustible relève de la catégorie 3 du Scope 3."""
    return apply_factor(quantity, unit, factor, "combustion fixe — part combustion")


def mobile_combustion(quantity: float, unit: str, factor: EmissionFactor) -> Emission:
    """Poste 1B — combustion mobile (flotte, engins) : part combustion seule."""
    return apply_factor(quantity, unit, factor, "combustion mobile — part combustion")


def blend_gwp(components: list[tuple[float, float]]) -> float:
    """PRG d'un mélange = Σ (fraction massique × PRG du composant).

    `components` : liste de (fraction massique, PRG 100 ans). Les fractions
    doivent sommer à 1 — un mélange incomplet est une erreur, pas une
    approximation."""
    total = sum(f for f, _ in components)
    if abs(total - 1.0) > 1e-9:
        raise CalculationError(f"Fractions massiques du mélange = {total}, attendu 1.")
    return round(sum(f * gwp for f, gwp in components), _ROUNDING)


def fugitive_emissions(recharged_kg: float, gwp: float, gas_id: str, gas_label: str) -> Emission:
    """Poste 1D — émissions fugitives par la méthode des recharges : la masse
    rechargée en maintenance est réputée avoir fui (hypothèse conservatrice)."""
    if recharged_kg < 0:
        raise CalculationError("Masse de fluide rechargée négative.")
    return Emission(
        kgco2e=round(recharged_kg * gwp, _ROUNDING),
        activity_value=recharged_kg,
        activity_unit="kg",
        factor_id=gas_id,
        factor_value=gwp,
        factor_unit="kgCO2e/kg",
        converted_value=recharged_kg,
        note=f"méthode des recharges — {gas_label}, PRG 100 ans {gwp:g}",
    )


# --------------------------------------------------------------------------- #
# Scope 3 hors catégorie 1
# --------------------------------------------------------------------------- #
def energy_upstream(quantity: float, unit: str, factor: EmissionFactor) -> Emission:
    """Catégorie 3 — émissions amont d'une énergie consommée (extraction,
    raffinage, transport, pertes en ligne), sur la même quantité que le
    Scope 1 ou 2 correspondant."""
    return apply_factor(quantity, unit, factor, "amont de l'énergie (catégorie 3)")


def freight(mass_t: float, distance_km: float, factor: EmissionFactor) -> Emission:
    """Catégories 4 et 9 — fret : t.km = masse transportée × distance."""
    if mass_t < 0 or distance_km < 0:
        raise CalculationError("Masse ou distance de fret négative.")
    tkm = round(mass_t * distance_km, _ROUNDING)
    emission = apply_factor(tkm, "t.km", factor)
    return Emission(
        kgco2e=emission.kgco2e,
        activity_value=tkm,
        activity_unit="t.km",
        factor_id=factor.id,
        factor_value=factor.value,
        factor_unit=emission.factor_unit,
        converted_value=emission.converted_value,
        note=f"{mass_t:g} t × {distance_km:g} km",
    )


def waste_treatment(mass_t: float, factor: EmissionFactor) -> Emission:
    """Catégorie 5 — déchets générés : masse × facteur de la filière."""
    return apply_factor(mass_t, "t", factor, "déchets — filière de traitement")


def business_travel(quantity: float, unit: str, factor: EmissionFactor) -> Emission:
    """Catégorie 6 — déplacements professionnels (p.km, km, nuitées)."""
    return apply_factor(quantity, unit, factor, "déplacements professionnels")


@dataclass(frozen=True)
class CommutingMode:
    mode: str
    share: float
    passenger_km: float
    emission: Emission | None


def commuting(
    employees: int,
    days_on_site: int,
    one_way_km: float,
    modal_split: Mapping[str, float],
    mode_factors: Mapping[str, EmissionFactor | None],
) -> list[CommutingMode]:
    """Catégorie 7 — domicile-travail reconstitué depuis une enquête :
    p.km(mode) = effectif × jours sur site × 2 × distance aller × part modale.

    Un mode sans facteur (`None`) est un mode actif (marche, vélo) : il est
    conservé dans la trace avec ses p.km, sans émission."""
    total_share = sum(modal_split.values())
    if abs(total_share - 1.0) > 1e-9:
        raise CalculationError(f"Parts modales = {total_share}, attendu 1.")
    out: list[CommutingMode] = []
    for mode in sorted(modal_split):
        share = modal_split[mode]
        if mode not in mode_factors:
            raise CalculationError(f"Mode « {mode} » sans facteur déclaré.")
        pkm = round(employees * days_on_site * 2 * one_way_km * share, _ROUNDING)
        factor = mode_factors[mode]
        emission = None if factor is None else apply_factor(
            pkm, "p.km", factor, f"domicile-travail — {mode}"
        )
        out.append(CommutingMode(mode=mode, share=share, passenger_km=pkm, emission=emission))
    return out


def end_of_life(units_sold: int, kg_per_unit: float, factor: EmissionFactor) -> Emission:
    """Catégorie 12 — fin de vie des produits vendus : masse de matière mise
    sur le marché × facteur de fin de vie de la matière."""
    if units_sold < 0 or kg_per_unit < 0:
        raise CalculationError("Volume ou masse unitaire négatif.")
    mass_kg = round(units_sold * kg_per_unit, _ROUNDING)
    emission = apply_factor(mass_kg, "kg", factor)
    return Emission(
        kgco2e=emission.kgco2e,
        activity_value=mass_kg,
        activity_unit="kg",
        factor_id=factor.id,
        factor_value=factor.value,
        factor_unit=emission.factor_unit,
        converted_value=emission.converted_value,
        note=f"{units_sold} unités × {kg_per_unit:g} kg",
    )


def use_phase_losses_kwh(
    vehicle_km_per_year: float,
    lifetime_years: float,
    traction_energy_kwh_per_km: float,
    motor_efficiency: float,
) -> float:
    """Catégorie 11 (information complémentaire) — énergie perdue par UN moteur
    sur sa durée de vie : énergie mécanique délivrée × (1 − η) / η.

    Seules les pertes imputables au moteur sont comptées, pas l'énergie de
    traction du véhicule (qui relève du constructeur)."""
    if not 0 < motor_efficiency <= 1:
        raise CalculationError("Rendement moteur hors de ]0 ; 1].")
    delivered = vehicle_km_per_year * lifetime_years * traction_energy_kwh_per_km
    return round(delivered * (1 - motor_efficiency) / motor_efficiency, _ROUNDING)
