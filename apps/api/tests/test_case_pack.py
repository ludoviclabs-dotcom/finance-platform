"""
Tests bloquants du paquet de cas « Groupe Asterion » (PR 1).

Ils portent sur le paquet VERSIONNÉ : si une entrée change sans que le paquet
soit régénéré, ou si un chiffre ne boucle plus, la CI échoue.

  * reproductibilité : le build relu depuis les entrées = fichiers versionnés ;
  * empreintes : SHA-256 du manifeste = recalcul (insensible aux CRLF) ;
  * bouclages : lignes → sous-totaux → scopes → totaux LB et MB, 12 mois = année ;
  * intensités recalculées depuis le CA net et les ETP ;
  * cohérence réglementaire : seuils Omnibus, plafond chaîne de valeur ;
  * cohérence physique : bilans matière, ratios achats / CA, masse d'aimants ;
  * traçabilité : chaque ligne a un facteur sourcé, daté, avec unité.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from demo.case_pack import canonical
from demo.case_pack.build import (
    INPUT_FILES,
    MANIFEST_FILE,
    RESULTS_FILE,
    load_pack,
    render,
)

API_ROOT = Path(__file__).resolve().parents[1]
PACK_DIR = API_ROOT / "demo" / "scenarios" / "groupe-asterion-v1"
FRONT_FILE = API_ROOT.parent / "carbon" / "data" / "case-pack" / "groupe-asterion-v1.json"


def _read(path: Path):
    # Lecture tolérante aux fins de ligne Windows : on compare des contenus JSON.
    return json.loads(path.read_text(encoding="utf-8").replace("\r\n", "\n"))


@pytest.fixture(scope="module")
def pack():
    return load_pack(PACK_DIR)


@pytest.fixture(scope="module")
def results():
    return _read(PACK_DIR / RESULTS_FILE)


@pytest.fixture(scope="module")
def manifest():
    return _read(PACK_DIR / MANIFEST_FILE)


def D(x) -> Decimal:
    return Decimal(repr(x))


def _years(results):
    return list(results["years"].values())


# --------------------------------------------------------------------------- #
# Reproductibilité et empreintes
# --------------------------------------------------------------------------- #
def test_versioned_files_match_a_fresh_build(pack):
    rendered = render(pack)
    assert _read(PACK_DIR / RESULTS_FILE) == json.loads(rendered[RESULTS_FILE]), \
        "results.json périmé : lancer python scripts/build_case_pack.py"
    assert _read(PACK_DIR / MANIFEST_FILE) == json.loads(rendered[MANIFEST_FILE])
    assert _read(FRONT_FILE) == json.loads(rendered["__front__"])


def test_manifest_hashes_inputs_and_outputs(manifest, results):
    for name in INPUT_FILES:
        assert manifest["inputs"][name] == canonical.sha256_canonical(_read(PACK_DIR / name)), name
    assert manifest["outputs"][RESULTS_FILE] == canonical.sha256_canonical(results)
    assert manifest["fingerprint"] == canonical.sha256_canonical(
        {"inputs": manifest["inputs"], "outputs": manifest["outputs"]}
    )


def test_hash_is_insensitive_to_crlf_and_indentation(tmp_path):
    raw = (PACK_DIR / "organisation.json").read_text(encoding="utf-8")
    crlf = tmp_path / "org.json"
    crlf.write_bytes(raw.replace("\n", "\r\n").encode("utf-8"))
    assert canonical.sha256_canonical(_read(crlf)) == canonical.sha256_canonical(json.loads(raw))
    compact = json.dumps(json.loads(raw), separators=(",", ":"), ensure_ascii=False)
    assert canonical.sha256_canonical(json.loads(compact)) == canonical.sha256_canonical(json.loads(raw))


def test_front_bundle_embeds_the_same_sections(manifest, results):
    bundle = _read(FRONT_FILE)
    assert bundle["manifest"] == manifest
    assert bundle["results"] == results
    for section, name in (("organisation", "organisation.json"), ("methodology", "methodology.json"),
                          ("factors", "factors.json"), ("products", "products.json")):
        assert canonical.sha256_canonical(bundle[section]) == manifest["inputs"][name]


@pytest.mark.parametrize("value,expected", [
    (0.0, "0"), (5.0, "5"), (-3.0, "-3"), (0.1, "0.1"), (1234.567, "1234.567"),
    (1e-6, "0.000001"), (1.5e-7, "1.5e-7"), (2e21, "2e+21"), (123456789012.5, "123456789012.5"),
])
def test_canonical_numbers_follow_javascript(value, expected):
    assert canonical.canonical_json(value) == expected


def test_canonical_rejects_non_finite():
    with pytest.raises(ValueError):
        canonical.canonical_json(float("nan"))


def test_text_files_are_lf_in_the_repository():
    # .gitattributes force LF ; ce test garde la règle visible si elle saute.
    for path in [*PACK_DIR.glob("*.json"), FRONT_FILE]:
        assert b"\r\n" not in path.read_bytes(), f"{path.name} contient des fins de ligne CRLF"


# --------------------------------------------------------------------------- #
# Bouclages
# --------------------------------------------------------------------------- #
def test_lines_roll_up_to_scopes_and_totals(results):
    for y in _years(results):
        lines = y["lines"]
        s1 = sum((D(x["tco2e"]) for x in lines if x["scope"] == 1), Decimal(0))
        s2l = sum((D(x["tco2e"]) for x in lines if x["scope"] == 2 and x["basis"] == "location"), Decimal(0))
        s2m = sum((D(x["tco2e"]) for x in lines if x["scope"] == 2 and x["basis"] == "market"), Decimal(0))
        s3 = sum((D(x["tco2e"]) for x in lines if x["scope"] == 3), Decimal(0))
        sc = y["scopes"]
        assert D(sc["scope1"]) == s1
        assert D(sc["scope2_location"]) == s2l
        assert D(sc["scope2_market"]) == s2m
        assert D(sc["scope3"]) == s3
        assert D(y["totals"]["location_based"]) == s1 + s2l + s3
        assert D(y["totals"]["market_based"]) == s1 + s2m + s3


def test_subtotals_roll_up_to_scopes(results):
    for y in _years(results):
        st, sc = y["subtotals"], y["scopes"]
        assert sum(map(D, st["scope1_by_post"].values())) == D(sc["scope1"])
        assert sum(map(D, st["scope2_location_by_site"].values())) == D(sc["scope2_location"])
        assert sum(map(D, st["scope2_market_by_site"].values())) == D(sc["scope2_market"])
        assert sum(map(D, st["scope3_by_category"].values())) == D(sc["scope3"])


def test_entities_roll_up_to_scopes(results):
    for y in _years(results):
        for key in ("scope1", "scope2_location", "scope2_market", "scope3"):
            assert sum(D(e[key]) for e in y["by_entity"].values()) == D(y["scopes"][key])


def test_monthly_series_sum_to_the_year(results, pack):
    for y in _years(results):
        lines = y["lines"]
        gas = sum((D(x["tco2e"]) for x in lines if x["category"] == "1A"), Decimal(0))
        assert sum(map(D, y["monthly"]["scope1_natural_gas"])) == gas
        assert sum(map(D, y["monthly"]["scope2_location"])) == D(y["scopes"]["scope2_location"])
        assert sum(map(D, y["monthly"]["scope2_market"])) == D(y["scopes"]["scope2_market"])
        elec = [e for e in pack.activity.energy if e.year == y["year"] and e.carrier == "electricity"]
        assert sum(map(D, y["monthly_energy"]["electricity_mwh"])) == sum(D(sum(e.months)) for e in elec)
        assert D(y["scope2"]["consumption_mwh"]) == sum(D(sum(e.months)) for e in elec)


def test_location_and_market_based_only_differ_by_scope2(results):
    for y in _years(results):
        diff = D(y["totals"]["location_based"]) - D(y["totals"]["market_based"])
        assert diff == D(y["scopes"]["scope2_location"]) - D(y["scopes"]["scope2_market"])


def test_every_line_rounded_to_the_kilogram(results):
    for y in _years(results):
        for x in y["lines"]:
            assert D(x["tco2e"]) == D(x["tco2e"]).quantize(Decimal("0.001")), x["id"]
            assert D(x["tco2e"]) >= 0, x["id"]


# --------------------------------------------------------------------------- #
# Intensités
# --------------------------------------------------------------------------- #
def test_intensities_recomputed_from_revenue_and_fte(results, pack):
    for y in _years(results):
        year = y["year"]
        revenue = sum(next(f for f in e.figures if f.year == year).net_revenue_eur
                      for e in pack.organisation.entities)
        fte = sum(D(next(f for f in e.figures if f.year == year).fte) for e in pack.organisation.entities)
        assert y["denominators"]["net_revenue_eur"] == revenue
        meur = Decimal(revenue) / Decimal(1_000_000)
        q = Decimal("0.0001")
        i = y["intensities"]
        assert D(i["market_based_tco2e_per_meur"]) == (D(y["totals"]["market_based"]) / meur).quantize(q)
        assert D(i["location_based_tco2e_per_meur"]) == (D(y["totals"]["location_based"]) / meur).quantize(q)
        assert D(i["market_based_tco2e_per_fte"]) == (D(y["totals"]["market_based"]) / fte).quantize(q)
        assert D(i["location_based_tco2e_per_fte"]) == (D(y["totals"]["location_based"]) / fte).quantize(q)


# --------------------------------------------------------------------------- #
# Cohérence réglementaire
# --------------------------------------------------------------------------- #
def test_group_is_above_omnibus_thresholds_both_years(pack):
    org = pack.organisation
    for year in (org.base_year, org.reporting_year):
        revenue = sum(next(f for f in e.figures if f.year == year).net_revenue_eur for e in org.entities)
        employees = sum(next(f for f in e.figures if f.year == year).employees_average for e in org.entities)
        assert employees > 1000, f"{year} : {employees} salariés"
        assert revenue > 450_000_000, f"{year} : CA {revenue}"


def test_altiverre_profile_and_value_chain_cap(pack, results):
    alt = next(p for p in pack.organisation.value_chain_partners if p.key == "altiverre")
    # Profil partagé avec PROBANT et FinVal Studio : ne pas le modifier ici.
    assert (alt.legal_name, alt.siren, alt.naf_code) == ("Altiverre SAS", "000 000 000", "23.12Z")
    assert (alt.fiscal_year, alt.net_revenue_eur, alt.employees_approx) == (2026, 85_000_000, 350)
    assert alt.employees_approx <= 1000 and alt.value_chain_cap_protected
    assert "2026/1560" in alt.reporting_framework
    # Sous le plafond, aucune PCF n'est exigée : la ligne reste en méthode physique moyenne.
    line = next(x for x in results["years"]["2026"]["lines"] if x["id"] == "S3C1-2026-CAB-VITRAGE")
    assert line["method"] == "average_physical"
    spend = next(p.spend_eur for p in pack.activity.purchases if p.id == "S3C1-2026-CAB-VITRAGE")
    assert spend < alt.net_revenue_eur * 0.2, "achats du groupe incohérents avec le CA d'Altiverre"


def test_all_scope3_categories_declared_and_applied(pack, results):
    decisions = {c.category: c.status for c in pack.methodology.scope3_categories}
    assert sorted(decisions) == list(range(1, 16))
    expected_calculated = {1, 2, 3, 4, 5, 6, 7, 9, 12}
    assert {c for c, s in decisions.items() if s == "calculated"} == expected_calculated
    assert decisions[11] == "memo"
    for y in _years(results):
        present = {int(c) for c in y["subtotals"]["scope3_by_category"]}
        assert present == expected_calculated
        assert y["memo"] and all(m["category"] == 11 and m["included_in_total"] is False for m in y["memo"])


def test_scope2_headline_and_market_based_hierarchy(results):
    assert results["scope2_headline"] == "market_based"
    for y in _years(results):
        mb = [x for x in y["lines"] if x["scope"] == 2 and x["basis"] == "market"]
        methods = {x["method"] for x in mb}
        assert methods <= {"contractual_instrument", "residual_mix_sourced", "documented_fallback"}
        # Le Maroc n'a pas de mix résiduel : repli documenté, jamais présenté comme market-based pur.
        assert all(x["method"] == "documented_fallback" for x in mb if x["site"] == "tanger")
        assert y["scope2"]["documented_fallback_used"] is True


# --------------------------------------------------------------------------- #
# Cohérence physique
# --------------------------------------------------------------------------- #
def _purchase_mass(pack, year, entity, material):
    return sum(p.quantity for p in pack.activity.purchases
               if p.year == year and p.entity == entity and p.material == material and p.unit == "t")


def test_purchased_materials_cover_bill_of_materials(pack):
    """Achats matière ≥ besoin nomenclature × volumes, avec au plus 20 % de chute."""
    for year in (pack.organisation.base_year, pack.organisation.reporting_year):
        for product in pack.products.products:
            units = product.units_sold[str(year)]
            for mat in product.bom:
                if mat.purchase_material is None:
                    continue
                need_t = units * mat.kg_per_unit / 1000
                bought = _purchase_mass(pack, year, product.entity, mat.purchase_material)
                assert bought >= need_t, f"{year} {product.key} {mat.material}: {bought} < {need_t}"
                assert bought <= need_t * 1.20, f"{year} {product.key} {mat.material}: chute > 20 %"


METALS = ("acier", "acier électrique", "cuivre", "aluminium")


def test_metal_scrap_matches_mass_balance(pack):
    """Déchets métalliques déclarés ≈ achats métal − métal livré dans les produits (± 10 %)."""
    sites_by_entity: dict[str, set[str]] = {}
    for s in pack.organisation.sites:
        sites_by_entity.setdefault(s.entity, set()).add(s.key)
    for year in (pack.organisation.base_year, pack.organisation.reporting_year):
        for product in pack.products.products:
            units = product.units_sold[str(year)]
            balance = 0.0
            for mat in product.bom:
                if mat.purchase_material in METALS:
                    balance += _purchase_mass(pack, year, product.entity, mat.purchase_material) \
                        - units * mat.kg_per_unit / 1000
            declared = sum(w.mass_t for w in pack.activity.waste
                           if w.year == year and w.site in sites_by_entity[product.entity]
                           and w.factor == "FE-DECHET-METAL-RECYCL")
            assert declared == pytest.approx(balance, rel=0.10), f"{year} {product.key}"


def test_magnet_mass_per_motor_is_plausible(pack):
    motor = next(p for p in pack.products.products if p.key == "motor")
    ndfeb = next(m for m in motor.bom if m.material == "aimants NdFeB")
    # Moteur de traction de 250 kW : ordre de grandeur de 1 à 6 kg d'aimants.
    assert 1.0 <= ndfeb.kg_per_unit <= 6.0


def test_purchases_to_revenue_ratio_is_plausible(pack):
    for year in (pack.organisation.base_year, pack.organisation.reporting_year):
        for e in pack.organisation.entities:
            revenue = next(f for f in e.figures if f.year == year).net_revenue_eur
            if revenue == 0:
                continue
            spend = sum(p.spend_eur for p in pack.activity.purchases
                        if p.year == year and p.entity == e.key and p.category == 1)
            assert 0.35 <= spend / revenue <= 0.65, f"{year} {e.key}: {spend / revenue:.2f}"


def test_unit_material_prices_are_plausible(pack):
    # Prix d'achat implicites (€/kg) : bornes larges, pour repérer une erreur d'unité.
    bounds = {"aimants NdFeB": (30, 200), "cuivre": (7, 20), "aluminium": (2, 12),
              "acier": (0.6, 5), "acier électrique": (1, 5), "verre": (2, 30)}
    for p in pack.activity.purchases:
        if p.material in bounds and p.quantity:
            low, high = bounds[p.material]
            price = p.spend_eur / (p.quantity * 1000)
            assert low <= price <= high, f"{p.id}: {price:.2f} €/kg"


def test_energy_annual_is_sum_of_twelve_invoices(pack):
    for e in pack.activity.energy:
        assert len(e.months) == 12 and all(m >= 0 for m in e.months), e.id


def test_green_certificates_never_exceed_consumption(pack):
    for c in pack.activity.contracts:
        assert sum(c.allocations.values()) <= c.volume_mwh
        for site, mwh in c.allocations.items():
            elec = next(e for e in pack.activity.energy
                        if e.year == c.year and e.site == site and e.carrier == "electricity")
            assert mwh <= sum(elec.months)


# --------------------------------------------------------------------------- #
# Traçabilité
# --------------------------------------------------------------------------- #
def test_every_line_is_traceable(results):
    for y in _years(results):
        for x in y["lines"]:
            assert x["activity"]["unit"], x["id"]
            if x["method"] in ("contractual_instrument", "active_mode_zero"):
                continue
            assert x["factor"] and x["factor"]["id"] and x["factor"]["unit"], x["id"]


def test_every_factor_is_sourced_dated_and_unitized(pack):
    for f in pack.factors.factors:
        assert f.unit and f.per_unit, f.id
        assert f.source.name and f.source.version and f.source.published, f.id
        assert f.source.licence and f.source.attribution, f.id


def test_factors_are_pinned_to_their_published_source(pack):
    """Aucun facteur provisoire : chaque facteur cite l'identifiant de sa source."""
    unpinned = [f.id for f in pack.factors.factors
                if f.source.version == "provisoire" or not (f.source.identifier or f.kind == "gwp")]
    assert not unpinned, f"facteurs non figés : {unpinned}"


def test_used_factors_exist_and_unused_factors_do_not_linger(pack, results):
    used = {x["factor"]["id"] for y in _years(results) for x in y["lines"] if x["factor"]}
    used |= {m["factor"]["id"] for y in _years(results) for m in y["memo"]}
    used |= {c.gwp_factor for b in pack.factors.gwp_blends for c in b.components}
    declared = {f.id for f in pack.factors.factors} | {b.id for b in pack.factors.gwp_blends}
    assert used <= declared
    assert declared - used == set(), f"facteurs déclarés mais inutilisés : {declared - used}"


def test_pack_is_flagged_fictional(pack):
    assert pack.organisation.synthetic is True
    assert "fictive" in pack.organisation.disclaimer and "attestation" in pack.organisation.disclaimer
