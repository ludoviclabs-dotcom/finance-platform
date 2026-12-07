"""
build.py — calcul du paquet de cas figé, sans Excel ni base de données.

Chaîne : fichiers d'entrée validés (`models.py`) → moteurs purs existants
(`procurement.compute_line` pour les catégories 1 et 2, `scope2.calculate` pour
le Scope 2 dual) et extraits (`ghg_activity` pour le Scope 1 et le reste du
Scope 3) → lignes arrondies au kgCO2e → sous-totaux → scopes → totaux
location-based et market-based → intensités → empreintes SHA-256.

Règle d'arrondi unique : chaque ligne est arrondie au kgCO2e (0,001 tCO2e,
demi-supérieur) ; tout agrégat est la somme EXACTE (décimale) des lignes
arrondies. Les bouclages sont donc vrais par construction, et les tests les
vérifient quand même.
"""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Iterable

from demo.case_pack import canonical
from demo.case_pack.models import (
    ActivityFile,
    FactorsFile,
    Methodology,
    Organisation,
    ProductsFile,
)
from services.calculations import ghg_activity as ga
from services.calculations import procurement as proc
from services.calculations import scope2 as s2

PACK_FORMAT = "carbonco-case-pack/1"
INPUT_FILES = ("organisation.json", "methodology.json", "factors.json", "activity.json", "products.json")
RESULTS_FILE = "results.json"
MANIFEST_FILE = "manifest.json"

_T = Decimal("0.001")
_ZERO = Decimal("0")
_MONTHS = 12


class PackError(Exception):
    """Paquet invalide : référence cassée, facteur manquant, incohérence."""


def _t(kg: float) -> Decimal:
    """kgCO2e brut → tCO2e arrondi au kg (demi-supérieur)."""
    return (Decimal(repr(kg)) / Decimal(1000)).quantize(_T, rounding=ROUND_HALF_UP)


def _t_from_t(tco2e: float) -> Decimal:
    return Decimal(repr(tco2e)).quantize(_T, rounding=ROUND_HALF_UP)


def _dsum(values: Iterable[float]) -> Decimal:
    """Somme décimale exacte de valeurs saisies (évite le bruit binaire)."""
    return sum((Decimal(repr(v)) for v in values), Decimal(0))


def _f(d: Decimal) -> float | int:
    """Décimal → nombre JSON (entier si la valeur est entière)."""
    return int(d) if d == d.to_integral_value() else float(d)


# --------------------------------------------------------------------------- #
# Chargement
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Pack:
    directory: Path
    raw: dict[str, Any]
    organisation: Organisation
    methodology: Methodology
    factors: FactorsFile
    activity: ActivityFile
    products: ProductsFile


def load_pack(directory: Path) -> Pack:
    raw: dict[str, Any] = {}
    for name in INPUT_FILES:
        path = directory / name
        if not path.exists():
            raise PackError(f"fichier d'entrée absent : {path}")
        raw[name] = json.loads(path.read_text(encoding="utf-8"))
    pack = Pack(
        directory=directory,
        raw=raw,
        organisation=Organisation.model_validate(raw["organisation.json"]),
        methodology=Methodology.model_validate(raw["methodology.json"]),
        factors=FactorsFile.model_validate(raw["factors.json"]),
        activity=ActivityFile.model_validate(raw["activity.json"]),
        products=ProductsFile.model_validate(raw["products.json"]),
    )
    _check_references(pack)
    return pack


def _check_references(pack: Pack) -> None:
    factor_ids = {f.id for f in pack.factors.factors} | {b.id for b in pack.factors.gwp_blends}
    entities = {e.key for e in pack.organisation.entities}
    sites = {s.key for s in pack.organisation.sites}
    years = {pack.organisation.reporting_year, pack.organisation.base_year}
    partners = {p.key for p in pack.organisation.value_chain_partners}
    errors: list[str] = []

    def need_factor(owner: str, fid: str | None) -> None:
        if fid is not None and fid not in factor_ids:
            errors.append(f"{owner} : facteur inconnu {fid}")

    for blend in pack.factors.gwp_blends:
        for comp in blend.components:
            need_factor(blend.id, comp.gwp_factor)

    a = pack.activity
    all_lines: list[Any] = [*a.fuel, *a.energy, *a.refrigerants, *a.purchases, *a.transport,
                            *a.waste, *a.travel, *a.commuting]
    ids = [line.id for line in all_lines]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        errors.append(f"identifiants de ligne dupliqués : {dupes}")
    for line in all_lines:
        if line.entity not in entities:
            errors.append(f"{line.id} : entité inconnue {line.entity}")
        if line.year not in years:
            errors.append(f"{line.id} : exercice {line.year} hors périmètre {sorted(years)}")
        site = getattr(line, "site", None)
        if site is not None and site not in sites:
            errors.append(f"{line.id} : site inconnu {site}")
    for line in a.fuel:
        need_factor(line.id, line.combustion_factor)
        need_factor(line.id, line.upstream_factor)
    for line in a.energy:
        for fid in (line.combustion_factor, line.upstream_factor, line.location_factor,
                    line.residual_mix_factor):
            need_factor(line.id, fid)
        if line.carrier == "electricity" and line.location_factor is None:
            errors.append(f"{line.id} : électricité sans facteur location-based")
        if line.carrier == "natural_gas" and line.combustion_factor is None:
            errors.append(f"{line.id} : gaz sans facteur de combustion")
    for line in a.refrigerants:
        need_factor(line.id, line.gwp_ref)
    for line in a.purchases:
        need_factor(line.id, line.physical_factor)
        need_factor(line.id, line.spend_factor)
        if line.physical_factor is None and line.spend_factor is None:
            errors.append(f"{line.id} : achat sans aucun facteur")
        if line.supplier is not None and line.supplier not in partners:
            errors.append(f"{line.id} : fournisseur inconnu {line.supplier}")
    for line in [*a.transport, *a.waste, *a.travel]:
        need_factor(line.id, line.factor)
    for line in a.commuting:
        for fid in line.mode_factors.values():
            need_factor(line.id, fid)
    energy_keys = {(e.site, e.year, e.carrier) for e in a.energy}
    for contract in a.contracts:
        for site in contract.allocations:
            if (site, contract.year, "electricity") not in energy_keys:
                errors.append(f"{contract.id} : allocation sur un site sans électricité ({site})")
    for product in pack.products.products:
        if product.entity not in entities:
            errors.append(f"produit {product.key} : entité inconnue {product.entity}")
        for mat in product.bom:
            need_factor(f"produit {product.key}", mat.end_of_life_factor)
        for y in years:
            if str(y) not in product.units_sold:
                errors.append(f"produit {product.key} : volume {y} absent")
    product_keys = {p.key for p in pack.products.products}
    for memo in pack.products.use_phase_memo:
        need_factor(f"cat. 11 {memo.product}", memo.electricity_factor)
        if memo.product not in product_keys:
            errors.append(f"cat. 11 : produit inconnu {memo.product}")
    if errors:
        raise PackError("paquet invalide :\n  - " + "\n  - ".join(errors))


# --------------------------------------------------------------------------- #
# Calcul
# --------------------------------------------------------------------------- #
class _Ledger:
    """Collecte des lignes de résultat d'un exercice."""

    def __init__(self) -> None:
        self.lines: list[dict[str, Any]] = []

    def add(
        self,
        *,
        line_id: str,
        scope: int,
        category: str,
        entity: str,
        site: str | None,
        label: str,
        tco2e: Decimal,
        activity_value: float,
        activity_unit: str,
        factor_id: str | None,
        factor_value: float | None,
        factor_unit: str | None,
        method: str,
        data_status: str,
        evidence: dict[str, str] | None,
        basis: str | None = None,
        detail: str | None = None,
        source_line: str | None = None,
    ) -> None:
        self.lines.append({
            "id": line_id,
            "scope": scope,
            "category": category,
            "basis": basis,
            "entity": entity,
            "site": site,
            "label": label,
            "activity": {"value": activity_value, "unit": activity_unit, "detail": detail},
            "factor": None if factor_id is None else {
                "id": factor_id, "value": factor_value, "unit": factor_unit,
            },
            "method": method,
            "tco2e": _f(tco2e),
            "data_status": data_status,
            "evidence": evidence,
            "source_line": source_line,
        })


def _ef(pack: Pack, fid: str) -> ga.EmissionFactor:
    f = next(x for x in pack.factors.factors if x.id == fid)
    return ga.EmissionFactor(id=f.id, value=f.value, per_unit=f.per_unit,
                             version=f.source.version, source=f.source.name)


def _gwp(pack: Pack, ref: str) -> tuple[float, str]:
    for blend in pack.factors.gwp_blends:
        if blend.id == ref:
            comps = [(c.mass_fraction, _factor(pack, c.gwp_factor).value) for c in blend.components]
            return ga.blend_gwp(comps), blend.label
    f = _factor(pack, ref)
    return f.value, f.label


def _factor(pack: Pack, fid: str):
    return next(x for x in pack.factors.factors if x.id == fid)


def _ev(line: Any) -> dict[str, str]:
    return {"type": line.evidence.type, "reference": line.evidence.reference}


def _compute_year(pack: Pack, year: int) -> dict[str, Any]:
    a = pack.activity
    ledger = _Ledger()
    monthly: dict[str, list[Decimal]] = {
        "scope1_natural_gas": [_ZERO] * _MONTHS,
        "scope2_location": [_ZERO] * _MONTHS,
        "scope2_market": [_ZERO] * _MONTHS,
    }
    monthly_energy: dict[str, list[Decimal]] = {
        "natural_gas_mwh_pcs": [_ZERO] * _MONTHS,
        "electricity_mwh": [_ZERO] * _MONTHS,
    }

    # ── Scope 1 — 1A combustion fixe (gaz, relevés mensuels) + cat. 3 amont ──
    for line in (x for x in a.energy if x.year == year and x.carrier == "natural_gas"):
        comb, up = _ef(pack, line.combustion_factor), _ef(pack, line.upstream_factor)
        total_comb = _ZERO
        total_up = _ZERO
        for m, qty in enumerate(line.months):
            e = ga.stationary_combustion(qty, line.unit, comb)
            t = _t(e.kgco2e)
            total_comb += t
            monthly["scope1_natural_gas"][m] += t
            monthly_energy["natural_gas_mwh_pcs"][m] += Decimal(repr(qty)) / 1000
            total_up += _t(ga.energy_upstream(qty, line.unit, up).kgco2e)
        annual = _f(_dsum(line.months))
        ledger.add(line_id=line.id, scope=1, category="1A", entity=line.entity, site=line.site,
                   label=line.label, tco2e=total_comb, activity_value=annual,
                   activity_unit=line.unit, factor_id=comb.id, factor_value=comb.value,
                   factor_unit=f"kgCO2e/{comb.per_unit}", method="activity_x_factor",
                   data_status=line.data_status, evidence=_ev(line),
                   detail="somme de 12 relevés mensuels")
        ledger.add(line_id=f"{line.id}-AMONT", scope=3, category="3", entity=line.entity,
                   site=line.site, label=f"Amont — {line.label}", tco2e=total_up,
                   activity_value=annual, activity_unit=line.unit, factor_id=up.id,
                   factor_value=up.value, factor_unit=f"kgCO2e/{up.per_unit}",
                   method="activity_x_factor", data_status=line.data_status,
                   evidence=_ev(line), source_line=line.id)

    # ── Scope 1 — 1B combustion mobile + cat. 3 amont ──
    for line in (x for x in a.fuel if x.year == year):
        comb, up = _ef(pack, line.combustion_factor), _ef(pack, line.upstream_factor)
        e = ga.mobile_combustion(line.quantity, line.unit, comb) if line.bege_post == "1B" \
            else ga.stationary_combustion(line.quantity, line.unit, comb)
        ledger.add(line_id=line.id, scope=1, category=line.bege_post, entity=line.entity,
                   site=line.site, label=line.label, tco2e=_t(e.kgco2e),
                   activity_value=line.quantity, activity_unit=line.unit, factor_id=comb.id,
                   factor_value=comb.value, factor_unit=e.factor_unit,
                   method="activity_x_factor", data_status=line.data_status, evidence=_ev(line))
        u = ga.energy_upstream(line.quantity, line.unit, up)
        ledger.add(line_id=f"{line.id}-AMONT", scope=3, category="3", entity=line.entity,
                   site=line.site, label=f"Amont — {line.label}", tco2e=_t(u.kgco2e),
                   activity_value=line.quantity, activity_unit=line.unit, factor_id=up.id,
                   factor_value=up.value, factor_unit=u.factor_unit, method="activity_x_factor",
                   data_status=line.data_status, evidence=_ev(line), source_line=line.id)

    # ── Scope 1 — 1D fugitives ──
    for line in (x for x in a.refrigerants if x.year == year):
        gwp, gas_label = _gwp(pack, line.gwp_ref)
        e = ga.fugitive_emissions(line.quantity_kg, gwp, line.gwp_ref, gas_label)
        ledger.add(line_id=line.id, scope=1, category="1D", entity=line.entity, site=line.site,
                   label=line.label, tco2e=_t(e.kgco2e), activity_value=line.quantity_kg,
                   activity_unit="kg", factor_id=line.gwp_ref, factor_value=gwp,
                   factor_unit="kgCO2e/kg", method="recharge_method",
                   data_status=line.data_status, evidence=_ev(line), detail=e.note)

    # ── Scope 2 dual (moteur scope2.py) + cat. 3 amont de l'électricité ──
    scope2_summary = _scope2(pack, year, ledger, monthly, monthly_energy)

    # ── Scope 3 cat. 1 et 2 (moteur procurement.py) ──
    _purchases(pack, year, ledger)

    # ── Scope 3 cat. 4 et 9 (fret) ──
    for line in (x for x in a.transport if x.year == year):
        f = _ef(pack, line.factor)
        e = ga.freight(line.mass_t, line.distance_km, f)
        ledger.add(line_id=line.id, scope=3, category=str(line.category), entity=line.entity,
                   site=None, label=line.label, tco2e=_t(e.kgco2e),
                   activity_value=e.activity_value, activity_unit="t.km", factor_id=f.id,
                   factor_value=f.value, factor_unit=e.factor_unit, method="activity_x_factor",
                   data_status=line.data_status, evidence=_ev(line),
                   detail=f"{e.note} — payé par {'le groupe' if line.paid_by == 'company' else 'le client'}")

    # ── Scope 3 cat. 5 (déchets) ──
    for line in (x for x in a.waste if x.year == year):
        f = _ef(pack, line.factor)
        e = ga.waste_treatment(line.mass_t, f)
        ledger.add(line_id=line.id, scope=3, category="5", entity=line.entity, site=line.site,
                   label=line.label, tco2e=_t(e.kgco2e), activity_value=line.mass_t,
                   activity_unit="t", factor_id=f.id, factor_value=f.value,
                   factor_unit=e.factor_unit, method="activity_x_factor",
                   data_status=line.data_status, evidence=_ev(line), detail=line.treatment)

    # ── Scope 3 cat. 6 (déplacements professionnels) ──
    for line in (x for x in a.travel if x.year == year):
        f = _ef(pack, line.factor)
        e = ga.business_travel(line.quantity, line.unit, f)
        ledger.add(line_id=line.id, scope=3, category="6", entity=line.entity, site=None,
                   label=line.label, tco2e=_t(e.kgco2e), activity_value=line.quantity,
                   activity_unit=line.unit, factor_id=f.id, factor_value=f.value,
                   factor_unit=e.factor_unit, method="activity_x_factor",
                   data_status=line.data_status, evidence=_ev(line))

    # ── Scope 3 cat. 7 (domicile-travail, par enquête) ──
    for line in (x for x in a.commuting if x.year == year):
        factors = {m: (None if fid is None else _ef(pack, fid)) for m, fid in line.mode_factors.items()}
        for mode in ga.commuting(line.employees, line.days_on_site, line.one_way_km,
                                 line.modal_split, factors):
            em = mode.emission
            ledger.add(line_id=f"{line.id}-{mode.mode.upper()}", scope=3, category="7",
                       entity=line.entity, site=line.site, label=f"{line.label} — {mode.mode}",
                       tco2e=_ZERO if em is None else _t(em.kgco2e),
                       activity_value=mode.passenger_km, activity_unit="p.km",
                       factor_id=None if em is None else em.factor_id,
                       factor_value=None if em is None else em.factor_value,
                       factor_unit=None if em is None else em.factor_unit,
                       method="survey_reconstruction" if em else "active_mode_zero",
                       data_status=line.data_status, evidence=_ev(line), source_line=line.id,
                       detail=(f"{line.employees} pers. × {line.days_on_site} j × 2 × "
                               f"{line.one_way_km:g} km × {mode.share:g}"))

    # ── Scope 3 cat. 12 (fin de vie des produits vendus) ──
    for product in pack.products.products:
        units = product.units_sold[str(year)]
        for mat in product.bom:
            f = _ef(pack, mat.end_of_life_factor)
            e = ga.end_of_life(units, mat.kg_per_unit, f)
            ledger.add(line_id=f"S3C12-{year}-{product.key}-{mat.material}", scope=3,
                       category="12", entity=product.entity, site=None,
                       label=f"Fin de vie — {product.label} — {mat.material}",
                       tco2e=_t(e.kgco2e), activity_value=e.activity_value,
                       activity_unit="kg", factor_id=f.id, factor_value=f.value,
                       factor_unit=e.factor_unit, method="activity_x_factor",
                       data_status="estimated", evidence=None, detail=e.note)

    # ── Catégorie 11 : information complémentaire HORS total ──
    memo = []
    for m in pack.products.use_phase_memo:
        product = next(p for p in pack.products.products if p.key == m.product)
        units = product.units_sold[str(year)]
        kwh_per_unit = ga.use_phase_losses_kwh(m.vehicle_km_per_year, m.lifetime_years,
                                               m.traction_energy_kwh_per_km, m.motor_efficiency)
        f = _ef(pack, m.electricity_factor)
        e = ga.apply_factor(round(kwh_per_unit * units, 9), "kWh", f)
        memo.append({
            "category": 11,
            "product": product.key,
            "included_in_total": False,
            "kwh_losses_per_unit": kwh_per_unit,
            "units_sold": units,
            "factor": {"id": f.id, "value": f.value, "unit": e.factor_unit},
            "tco2e": _f(_t(e.kgco2e)),
            "rationale": m.rationale,
        })

    return _aggregate(pack, year, ledger.lines, monthly, monthly_energy, scope2_summary, memo)


def _scope2(pack, year, ledger, monthly, monthly_energy) -> dict[str, Any]:
    a = pack.activity
    lines = [x for x in a.energy if x.year == year and x.carrier == "electricity"]
    sites = {s.key: s for s in pack.organisation.sites}
    contracts = [c for c in a.contracts if c.year == year]

    candidates: list[s2.FactorCandidate] = []
    seen: set[tuple[str, str]] = set()
    ef_ids: dict[str, int] = {}

    def candidate(fid: str, basis: str, zone: str) -> None:
        if (fid, zone) in seen:
            return
        seen.add((fid, zone))
        f = _factor(pack, fid)
        ef_ids.setdefault(fid, len(ef_ids) + 1)
        candidates.append(s2.FactorCandidate(
            ef_id=ef_ids[fid], ef_code=f.id, ef_version=f.source.version,
            factor_value=f.value, factor_unit=f.per_unit, basis=basis, carrier="electricity",
            geography_code=zone, source_release_id=ef_ids[fid], label=f.label,
        ))

    activities: list[s2.ActivityInput] = []
    index: dict[int, tuple[Any, int]] = {}
    instrument_ids = {c.id: n + 1 for n, c in enumerate(contracts)}
    alloc_counter = 0
    for line in lines:
        zone = sites[line.site].grid_zone
        candidate(line.location_factor, "location", zone)
        if line.residual_mix_factor:
            candidate(line.residual_mix_factor, "residual_mix", zone)
        covering = [c for c in contracts if line.site in c.allocations]
        site_alloc_left = {c.id: Decimal(repr(c.allocations[line.site])) for c in covering}
        for m, mwh in enumerate(line.months):
            act_id = len(activities) + 1
            index[act_id] = (line, m)
            allocs = []
            for c in covering:
                # Allocation mensuelle au fil de l'eau : chaque mois consomme le
                # reliquat de la quantité allouée au site, sans jamais dépasser
                # la consommation du mois.
                take = min(Decimal(repr(mwh)), site_alloc_left[c.id])
                if take > 0:
                    alloc_counter += 1
                    site_alloc_left[c.id] -= take
                    allocs.append(s2.AllocationInput(
                        allocation_id=alloc_counter, instrument_id=instrument_ids[c.id],
                        instrument_type=c.instrument_type, allocated_mwh=float(take),
                        carrier="electricity", valid_from=date(year, 1, 1),
                        valid_to=date(year, 12, 31), instrument_volume_mwh=c.volume_mwh,
                        geography_code=c.country, certificate_artifact_id=instrument_ids[c.id],
                        reference=c.certificate_reference,
                    ))
            activities.append(s2.ActivityInput(
                activity_id=act_id, carrier="electricity", quantity=mwh, unit="MWh",
                period_start=date(year, m + 1, 1),
                period_end=date(year, m + 1, 28),
                geography_code=zone, data_status=line.data_status, review_status="approved",
                allocations=tuple(allocs),
            ))
        for c in covering:
            if site_alloc_left[c.id] != 0:
                raise PackError(f"{c.id} : allocation {line.site} supérieure à la consommation")

    for c in contracts:
        if Decimal(repr(sum(c.allocations.values()))) > Decimal(repr(c.volume_mwh)):
            raise PackError(f"{c.id} : allocations supérieures au volume de l'instrument")

    methodology = s2.Methodology(
        allow_market_fallback=True,
        fallback_note=pack.methodology.scope2_market_fallback_note,
    )
    result = s2.calculate(activities, candidates, methodology=methodology)
    if result.missing_factors:
        raise PackError("Scope 2 incomplet : " + "; ".join(m.message for m in result.missing_factors))

    # Agrégation par site × base × segment, à partir des lignes mensuelles arrondies.
    agg: dict[tuple[str, str, str], dict[str, Any]] = {}
    for lr in result.lines:
        line, m = index[lr.energy_activity_id]
        t = _t_from_t(lr.result_tco2e)
        key = (line.id, lr.basis, lr.segment)
        slot = agg.setdefault(key, {"line": line, "t": _ZERO, "mwh": Decimal(0), "sel": lr.selection})
        slot["t"] += t
        slot["mwh"] += Decimal(repr(lr.activity_mwh))
        monthly["scope2_location" if lr.basis == "location" else "scope2_market"][m] += t
    for line in lines:
        for m, mwh in enumerate(line.months):
            monthly_energy["electricity_mwh"][m] += Decimal(repr(mwh))

    for (line_id, basis, segment), slot in sorted(agg.items()):
        line, sel = slot["line"], slot["sel"]
        suffix = {"total": "LB", "covered": "MB-GO", "uncovered": "MB-RES"}[segment]
        if sel.factor_basis == "documented_fallback":
            suffix = "MB-REPLI"
        ledger.add(
            line_id=f"{line_id}-{suffix}", scope=2, category="2", basis=basis,
            entity=line.entity, site=line.site,
            label=f"{line.label} — {'location-based' if basis == 'location' else 'market-based'}",
            tco2e=slot["t"], activity_value=float(slot["mwh"]), activity_unit="MWh",
            factor_id=sel.ef_code if sel.ef_code else None,
            factor_value=None if sel.ef_code is None else _factor(pack, sel.ef_code).value,
            factor_unit=None if sel.ef_code is None else f"kgCO2e/{_factor(pack, sel.ef_code).per_unit}",
            method=sel.level, data_status=sel.data_quality if sel.data_quality != "inferred" else "estimated",
            evidence=_ev(line),
            detail=(_contract_detail(contracts, sel.instrument_id, instrument_ids)
                    if segment == "covered" else sel.fallback_reason or sel.reason),
        )

    # Amont de l'électricité (cat. 3) sur la consommation totale.
    for line in lines:
        up = _ef(pack, line.upstream_factor)
        total = _ZERO
        for mwh in line.months:
            total += _t(ga.energy_upstream(mwh, "MWh", up).kgco2e)
        ledger.add(line_id=f"{line.id}-AMONT", scope=3, category="3", entity=line.entity,
                   site=line.site, label=f"Amont et pertes réseau — {line.label}", tco2e=total,
                   activity_value=_f(_dsum(line.months)), activity_unit="MWh", factor_id=up.id,
                   factor_value=up.value, factor_unit=f"kgCO2e/{up.per_unit}",
                   method="activity_x_factor", data_status=line.data_status,
                   evidence=_ev(line), source_line=line.id)

    return {
        "consumption_mwh": _f(Decimal(repr(result.total_consumption_mwh)).quantize(Decimal("0.001"))),
        "contractual_coverage_mwh": _f(Decimal(repr(result.contractual_coverage_mwh)).quantize(Decimal("0.001"))),
        "contractual_coverage_pct": result.contractual_coverage_pct,
        "residual_mix_used": result.residual_mix_used,
        "documented_fallback_used": any(
            lr.selection.factor_basis == "documented_fallback" for lr in result.lines
        ),
        "engine": {"code": methodology.code, "version": methodology.version},
    }


def _contract_detail(contracts, instrument_id, instrument_ids) -> str:
    contract = next(c for c in contracts if instrument_ids[c.id] == instrument_id)
    return (f"{contract.instrument_type} {contract.technology} ({contract.country}) — "
            f"{contract.certificate_reference}")


def _purchases(pack: Pack, year: int, ledger: _Ledger) -> None:
    for n, line in enumerate(x for x in pack.activity.purchases if x.year == year):
        def cand(fid: str | None) -> proc.FactorCandidate | None:
            if fid is None:
                return None
            f = _factor(pack, fid)
            return proc.FactorCandidate(factor_id=f.id, factor_version=f.source.version,
                                        factor_kgco2e=f.value, unit=f.per_unit,
                                        source=f.source.name)
        comp = proc.compute_line(
            proc.LineInput(line_id=n + 1, quantity=line.quantity, unit=line.unit,
                           spend_amount=line.spend_eur, currency="EUR"),
            proc.LineContext(physical_factor=cand(line.physical_factor),
                             spend_factor=cand(line.spend_factor)),
        )
        if comp.result_tco2e is None:
            raise PackError(f"{line.id} : ligne d'achat non résolue ({comp.fallback_reason})")
        f = _factor(pack, comp.factor_id)
        ledger.add(line_id=line.id, scope=3, category=str(line.category), entity=line.entity,
                   site=None, label=line.label, tco2e=_t_from_t(comp.result_tco2e),
                   activity_value=comp.activity_value, activity_unit=comp.activity_unit,
                   factor_id=f.id, factor_value=f.value, factor_unit=f"kgCO2e/{f.per_unit}",
                   method=comp.calculation_method, data_status=line.data_status,
                   evidence=_ev(line),
                   detail=(f"fournisseur {line.supplier} — " if line.supplier else "")
                   + (comp.conversion_note or ""))


def _sum(lines: Iterable[dict[str, Any]]) -> Decimal:
    return sum((Decimal(repr(x["tco2e"])) for x in lines), _ZERO)


def _aggregate(pack, year, lines, monthly, monthly_energy, scope2_summary, memo) -> dict[str, Any]:
    s1 = [x for x in lines if x.get("scope") == 1]
    s2_lb = [x for x in lines if x.get("scope") == 2 and x.get("basis") == "location"]
    s2_mb = [x for x in lines if x.get("scope") == 2 and x.get("basis") == "market"]
    s3 = [x for x in lines if x.get("scope") == 3]

    def by(key: str, items: list[dict[str, Any]]) -> dict[str, float | int]:
        acc: dict[str, Decimal] = defaultdict(lambda: _ZERO)
        for x in items:
            acc[str(x[key])] += Decimal(repr(x["tco2e"]))
        return {k: _f(v) for k, v in sorted(acc.items())}

    scope1 = _sum(s1)
    scope2_lb = _sum(s2_lb)
    scope2_mb = _sum(s2_mb)
    scope3 = _sum(s3)
    total_lb = scope1 + scope2_lb + scope3
    total_mb = scope1 + scope2_mb + scope3

    revenue = sum(next(f for f in e.figures if f.year == year).net_revenue_eur
                  for e in pack.organisation.entities if e.consolidation == "full")
    fte = sum(Decimal(repr(next(f for f in e.figures if f.year == year).fte))
              for e in pack.organisation.entities if e.consolidation == "full")
    employees = sum(next(f for f in e.figures if f.year == year).employees_average
                    for e in pack.organisation.entities if e.consolidation == "full")
    revenue_meur = Decimal(revenue) / Decimal(1_000_000)
    q4 = Decimal("0.0001")

    entities: dict[str, dict[str, float | int]] = {}
    for e in pack.organisation.entities:
        mine = [x for x in lines if x["entity"] == e.key]
        entities[e.key] = {
            "scope1": _f(_sum(x for x in mine if x["scope"] == 1)),
            "scope2_location": _f(_sum(x for x in mine if x["scope"] == 2 and x["basis"] == "location")),
            "scope2_market": _f(_sum(x for x in mine if x["scope"] == 2 and x["basis"] == "market")),
            "scope3": _f(_sum(x for x in mine if x["scope"] == 3)),
        }

    return {
        "year": year,
        "lines": lines,
        "subtotals": {
            "scope1_by_post": by("category", s1),
            "scope2_location_by_site": by("site", s2_lb),
            "scope2_market_by_site": by("site", s2_mb),
            "scope3_by_category": by("category", s3),
        },
        "scopes": {
            "scope1": _f(scope1),
            "scope2_location": _f(scope2_lb),
            "scope2_market": _f(scope2_mb),
            "scope3": _f(scope3),
        },
        "totals": {"location_based": _f(total_lb), "market_based": _f(total_mb)},
        "by_entity": entities,
        "monthly": {k: [_f(v) for v in vals] for k, vals in monthly.items()},
        "monthly_energy": {k: [_f(v) for v in vals] for k, vals in monthly_energy.items()},
        "scope2": scope2_summary,
        "denominators": {
            "net_revenue_eur": revenue,
            "employees_average": employees,
            "fte": _f(fte),
        },
        "intensities": {
            "market_based_tco2e_per_meur": _f((total_mb / revenue_meur).quantize(q4, rounding=ROUND_HALF_UP)),
            "location_based_tco2e_per_meur": _f((total_lb / revenue_meur).quantize(q4, rounding=ROUND_HALF_UP)),
            "market_based_tco2e_per_fte": _f((total_mb / fte).quantize(q4, rounding=ROUND_HALF_UP)),
            "location_based_tco2e_per_fte": _f((total_lb / fte).quantize(q4, rounding=ROUND_HALF_UP)),
        },
        "memo": memo,
    }


def compute(pack: Pack) -> dict[str, Any]:
    org = pack.organisation
    years = sorted({org.base_year, org.reporting_year})
    return {
        "format": PACK_FORMAT,
        "group_key": org.group_key,
        "reporting_year": org.reporting_year,
        "base_year": org.base_year,
        "scope2_headline": pack.methodology.scope2_headline,
        "engines": {
            "ghg_activity": {"code": ga.METHODOLOGY_CODE, "version": ga.METHODOLOGY_VERSION},
            "procurement": {"code": "CC-PROCUREMENT-CASCADE", "version": "rank-1-to-5"},
            "scope2": {"code": s2.DEFAULT_METHODOLOGY.code, "version": s2.DEFAULT_METHODOLOGY.version},
        },
        "years": {str(y): _compute_year(pack, y) for y in years},
    }


# --------------------------------------------------------------------------- #
# Manifeste et écriture
# --------------------------------------------------------------------------- #
def manifest_for(pack: Pack, results: dict[str, Any]) -> dict[str, Any]:
    inputs = {name: canonical.sha256_canonical(pack.raw[name]) for name in INPUT_FILES}
    outputs = {RESULTS_FILE: canonical.sha256_canonical(results)}
    return {
        "format": PACK_FORMAT,
        "group_key": pack.organisation.group_key,
        "synthetic": True,
        "hash_algorithm": "sha256 over canonical JSON (sorted keys, JS number format)",
        "inputs": inputs,
        "outputs": outputs,
        "fingerprint": canonical.sha256_canonical({"inputs": inputs, "outputs": outputs}),
    }


def front_bundle(pack: Pack, results: dict[str, Any], manifest: dict[str, Any]) -> dict[str, Any]:
    """Paquet servi au front : sections recopiées telles quelles, avec le
    manifeste qui permet au front de recalculer leurs empreintes."""
    return {
        "manifest": manifest,
        "organisation": pack.raw["organisation.json"],
        "methodology": pack.raw["methodology.json"],
        "factors": pack.raw["factors.json"],
        "products": pack.raw["products.json"],
        "results": results,
    }


def render(pack: Pack) -> dict[str, str]:
    """Contenu texte attendu des fichiers générés (déterministe)."""
    results = compute(pack)
    manifest = manifest_for(pack, results)
    return {
        RESULTS_FILE: canonical.dump_pretty(results),
        MANIFEST_FILE: canonical.dump_pretty(manifest),
        "__front__": canonical.dump_pretty(front_bundle(pack, results, manifest)),
    }
