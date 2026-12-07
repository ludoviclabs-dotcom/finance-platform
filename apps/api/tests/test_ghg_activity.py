"""
Tests des moteurs purs Scope 1 / Scope 3 hors catégorie 1 (ghg_activity.py).

Facteurs de test synthétiques : ces tests vérifient l'arithmétique et les
garde-fous, pas les valeurs de la Base Empreinte.
"""

from __future__ import annotations

import pytest

from services.calculations import CalculationError
from services.calculations import ghg_activity as ga

GAS = ga.EmissionFactor(id="T-GAS", value=0.2, per_unit="kWh_PCS")
DIESEL = ga.EmissionFactor(id="T-DIESEL", value=2.5, per_unit="L")
TRUCK = ga.EmissionFactor(id="T-TRUCK", value=0.1, per_unit="t.km")
WASTE = ga.EmissionFactor(id="T-WASTE", value=400, per_unit="t")
CAR = ga.EmissionFactor(id="T-CAR", value=0.2, per_unit="p.km")
BUS = ga.EmissionFactor(id="T-BUS", value=0.05, per_unit="p.km")
EOL = ga.EmissionFactor(id="T-EOL", value=30, per_unit="t")
ELEC = ga.EmissionFactor(id="T-ELEC", value=0.05, per_unit="kWh")


def test_stationary_combustion_multiplies_quantity_by_factor():
    e = ga.stationary_combustion(1000, "kWh_PCS", GAS)
    assert e.kgco2e == pytest.approx(200)
    assert e.factor_id == "T-GAS"
    assert e.activity_unit == "kWh_PCS"


def test_conversion_within_same_energy_basis():
    assert ga.stationary_combustion(1, "MWh_PCS", GAS).kgco2e == pytest.approx(200)


def test_pcs_and_plain_kwh_are_not_mixed():
    with pytest.raises(CalculationError):
        ga.stationary_combustion(1000, "kWh", GAS)


def test_cross_dimension_conversion_is_refused():
    with pytest.raises(CalculationError):
        ga.mobile_combustion(1000, "kg", DIESEL)


def test_negative_quantity_is_refused():
    with pytest.raises(CalculationError):
        ga.mobile_combustion(-1, "L", DIESEL)


def test_volume_conversion():
    assert ga.mobile_combustion(1, "m3", DIESEL).kgco2e == pytest.approx(2500)


def test_blend_gwp_r410a_ar6():
    # R-410A = 50 % HFC-32 (PRG 771) + 50 % HFC-125 (PRG 3 740), GIEC AR6
    assert ga.blend_gwp([(0.5, 771), (0.5, 3740)]) == pytest.approx(2255.5)


def test_blend_fractions_must_sum_to_one():
    with pytest.raises(CalculationError):
        ga.blend_gwp([(0.5, 771), (0.4, 3740)])


def test_fugitive_recharge_method():
    e = ga.fugitive_emissions(10, 2255.5, "GWP-R410A", "R-410A")
    assert e.kgco2e == pytest.approx(22555)
    assert "recharges" in e.note


def test_freight_tkm():
    e = ga.freight(20, 500, TRUCK)
    assert e.activity_value == pytest.approx(10_000)
    assert e.activity_unit == "t.km"
    assert e.kgco2e == pytest.approx(1000)


def test_waste_in_tonnes():
    assert ga.waste_treatment(2.5, WASTE).kgco2e == pytest.approx(1000)


def test_commuting_reconstruction_and_active_mode():
    modes = ga.commuting(100, 200, 10, {"voiture": 0.6, "bus": 0.3, "velo": 0.1},
                         {"voiture": CAR, "bus": BUS, "velo": None})
    by = {m.mode: m for m in modes}
    # 100 pers × 200 j × 2 × 10 km = 400 000 p.km
    assert by["voiture"].passenger_km == pytest.approx(240_000)
    assert by["voiture"].emission.kgco2e == pytest.approx(48_000)
    assert by["bus"].emission.kgco2e == pytest.approx(6_000)
    assert by["velo"].emission is None
    assert sum(m.passenger_km for m in modes) == pytest.approx(400_000)


def test_commuting_split_must_sum_to_one():
    with pytest.raises(CalculationError):
        ga.commuting(10, 10, 10, {"voiture": 0.5}, {"voiture": CAR})


def test_commuting_mode_without_declared_factor_is_refused():
    with pytest.raises(CalculationError):
        ga.commuting(10, 10, 10, {"voiture": 1.0}, {})


def test_end_of_life_mass_from_units():
    e = ga.end_of_life(1000, 2.0, EOL)
    assert e.activity_value == pytest.approx(2000)
    assert e.kgco2e == pytest.approx(60)


def test_use_phase_losses_only_count_motor_losses():
    # 100 000 km × 1 kWh/km = 100 000 kWh délivrés ; η = 0,8 → pertes 25 000 kWh
    assert ga.use_phase_losses_kwh(10_000, 10, 1.0, 0.8) == pytest.approx(25_000)


def test_use_phase_efficiency_bounds():
    with pytest.raises(CalculationError):
        ga.use_phase_losses_kwh(1, 1, 1, 0)


def test_apply_factor_is_deterministic():
    a = ga.energy_upstream(123.456, "MWh", ELEC)
    b = ga.energy_upstream(123.456, "MWh", ELEC)
    assert a == b
