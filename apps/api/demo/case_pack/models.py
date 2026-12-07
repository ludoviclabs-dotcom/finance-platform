"""
models.py — schéma STRICT du paquet de cas « Groupe Asterion » (PR 1).

Le paquet de cas est la source unique des chiffres de la vitrine. Chaque fichier
d'entrée est validé ici avant tout calcul : un champ inconnu, une unité absente,
un facteur non sourcé ou une référence cassée font échouer le build.

Règles portées par le schéma (et non par une convention implicite) :

* tout facteur porte sa valeur, son unité, sa source, sa version et sa date ;
* toute donnée d'activité porte sa quantité, son unité, sa période, son entité,
  sa pièce justificative (fictive) et son statut (vérifié / estimé / manuel) ;
* toute catégorie Scope 3 du GHG Protocol est déclarée : calculée, exclue avec
  justification, ou en information complémentaire hors total.
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

DataStatus = Literal["verified", "estimated", "manual"]
Basis = Literal["location", "residual_mix"]

#: Catégories Scope 3 du GHG Protocol (1 à 15).
SCOPE3_CATEGORIES: tuple[int, ...] = tuple(range(1, 16))


class _Strict(BaseModel):
    """Aucun champ inconnu toléré : une faute de frappe dans le paquet est une
    erreur, pas une donnée silencieusement ignorée."""

    model_config = ConfigDict(extra="forbid", frozen=True)


# --------------------------------------------------------------------------- #
# Organisation
# --------------------------------------------------------------------------- #
class FiscalYearFigures(_Strict):
    year: int
    net_revenue_eur: int = Field(ge=0)
    employees_average: int = Field(ge=0)
    fte: float = Field(ge=0)


class Entity(_Strict):
    key: str
    legal_name: str
    legal_form: str
    role: str
    country: str
    consolidation: Literal["full", "excluded"] = "full"
    ownership_pct: float = Field(ge=0, le=100)
    figures: list[FiscalYearFigures]


class Site(_Strict):
    key: str
    name: str
    entity: str
    city: str
    country: str
    grid_zone: str
    latitude: float
    longitude: float
    role: str


class ValueChainPartner(_Strict):
    """Partenaire de la chaîne de valeur (fournisseur protégé, client…).

    Les chiffres d'un partenaire viennent de son propre dossier (autre projet du
    portfolio) : le paquet ne les recalcule pas, il les cite."""

    key: str
    legal_name: str
    relationship: Literal["supplier", "customer"]
    siren: str | None = None
    naf_code: str | None = None
    activity: str
    fiscal_year: int
    net_revenue_eur: int
    employees_approx: int
    reporting_framework: str
    value_chain_cap_protected: bool
    source_note: str


class Organisation(_Strict):
    group_key: str
    group_name: str
    synthetic: Literal[True]
    disclaimer: str
    sector: str
    nace_hint: str
    headquarters_country: str
    consolidation_method: Literal["operational_control", "financial_control", "equity_share"]
    reporting_year: int
    base_year: int
    reporting_framework: str
    regulatory_basis: list[str]
    entities: list[Entity]
    sites: list[Site]
    value_chain_partners: list[ValueChainPartner] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_refs(self) -> "Organisation":
        keys = {e.key for e in self.entities}
        for site in self.sites:
            if site.entity not in keys:
                raise ValueError(f"site {site.key} : entité inconnue {site.entity}")
        for entity in self.entities:
            years = {f.year for f in entity.figures}
            for needed in (self.reporting_year, self.base_year):
                if needed not in years:
                    raise ValueError(f"entité {entity.key} : chiffres {needed} absents")
        return self


# --------------------------------------------------------------------------- #
# Facteurs
# --------------------------------------------------------------------------- #
class FactorSource(_Strict):
    name: str
    identifier: str | None = None
    version: str
    published: str
    url: str | None = None
    licence: str
    attribution: str
    detail: str | None = None


class Factor(_Strict):
    """Un facteur figé. `value` est en kgCO2e par `per_unit` (sauf PRG, sans
    dimension, et mix résiduel AIB, en gCO2/kWh converti à la lecture)."""

    id: str
    label: str
    value: float
    unit: str
    per_unit: str
    kind: Literal[
        "combustion",
        "upstream",
        "electricity_location",
        "electricity_upstream",
        "residual_mix",
        "gwp",
        "material",
        "monetary",
        "transport",
        "waste",
        "travel",
        "end_of_life",
    ]
    geography: str | None = None
    source: FactorSource
    uncertainty_pct: float | None = Field(default=None, ge=0)
    note: str | None = None


class GwpBlendComponent(_Strict):
    gas: str
    mass_fraction: float = Field(gt=0, le=1)
    gwp_factor: str


class GwpBlend(_Strict):
    """Mélange frigorigène : PRG = Σ fraction massique × PRG du composant
    (méthode ASHRAE 34 / GIEC). Calculé au build, jamais saisi."""

    id: str
    label: str
    components: list[GwpBlendComponent]

    @model_validator(mode="after")
    def _fractions_sum_to_one(self) -> "GwpBlend":
        total = sum(c.mass_fraction for c in self.components)
        if abs(total - 1.0) > 1e-9:
            raise ValueError(f"mélange {self.id} : fractions massiques = {total}, attendu 1")
        return self


class FactorsFile(_Strict):
    factors: list[Factor]
    gwp_blends: list[GwpBlend] = Field(default_factory=list)

    @model_validator(mode="after")
    def _unique_ids(self) -> "FactorsFile":
        ids = [f.id for f in self.factors] + [b.id for b in self.gwp_blends]
        dupes = {i for i in ids if ids.count(i) > 1}
        if dupes:
            raise ValueError(f"identifiants de facteur dupliqués : {sorted(dupes)}")
        return self


# --------------------------------------------------------------------------- #
# Données d'activité
# --------------------------------------------------------------------------- #
class Evidence(_Strict):
    type: str
    reference: str


class _Activity(_Strict):
    id: str
    entity: str
    year: int
    label: str
    evidence: Evidence
    data_status: DataStatus


class MonthlyEnergy(_Activity):
    """Relevé mensuel d'énergie (facture). Le total annuel n'est jamais saisi :
    il est la somme des 12 mois."""

    site: str
    carrier: Literal["natural_gas", "electricity"]
    unit: Literal["kWh_PCS", "MWh"]
    months: list[float] = Field(min_length=12, max_length=12)
    combustion_factor: str | None = None
    upstream_factor: str
    location_factor: str | None = None
    residual_mix_factor: str | None = None


class FuelUse(_Activity):
    site: str | None = None
    quantity: float = Field(ge=0)
    unit: str
    combustion_factor: str
    upstream_factor: str
    bege_post: str


class RefrigerantLeak(_Activity):
    """Fuite estimée par la méthode des recharges (quantité rechargée en
    maintenance = quantité émise, hypothèse conservatrice standard)."""

    site: str
    quantity_kg: float = Field(ge=0)
    gas: str
    gwp_ref: str


class GoContract(_Strict):
    id: str
    year: int
    instrument_type: Literal["GO", "PPA", "tarif_vert"]
    volume_mwh: float = Field(gt=0)
    technology: str
    country: str
    certificate_reference: str
    allocations: dict[str, float]


class PurchaseLine(_Activity):
    """Ligne d'achat (catégorie 1 ou 2), confiée au moteur `procurement.py`."""

    category: Literal[1, 2]
    supplier: str | None = None
    spend_eur: float = Field(ge=0)
    quantity: float | None = Field(default=None, ge=0)
    unit: str | None = None
    physical_factor: str | None = None
    spend_factor: str | None = None
    material: str | None = None


class TransportLeg(_Activity):
    category: Literal[4, 9]
    mass_t: float = Field(ge=0)
    distance_km: float = Field(ge=0)
    factor: str
    paid_by: Literal["company", "customer"]


class WasteStream(_Activity):
    site: str
    mass_t: float = Field(ge=0)
    factor: str
    treatment: str


class TravelLine(_Activity):
    quantity: float = Field(ge=0)
    unit: str
    factor: str


class CommutingSurvey(_Activity):
    """Enquête domicile-travail par site : les passagers.km ne sont jamais
    saisis, ils sont recalculés (effectif × jours sur site × aller-retour ×
    part modale)."""

    site: str
    employees: int = Field(ge=0)
    days_on_site: int = Field(ge=0, le=366)
    one_way_km: float = Field(ge=0)
    modal_split: dict[str, float]
    mode_factors: dict[str, str | None]

    @model_validator(mode="after")
    def _split_sums_to_one(self) -> "CommutingSurvey":
        total = sum(self.modal_split.values())
        if abs(total - 1.0) > 1e-9:
            raise ValueError(f"{self.id} : parts modales = {total}, attendu 1")
        if set(self.modal_split) != set(self.mode_factors):
            raise ValueError(f"{self.id} : modes sans facteur ou facteurs sans mode")
        return self


class BomMaterial(_Strict):
    material: str
    kg_per_unit: float = Field(ge=0)
    end_of_life_factor: str
    purchase_material: str | None = None


class Product(_Strict):
    key: str
    entity: str
    label: str
    units_sold: dict[str, int]
    process_scrap_rate: float = Field(ge=0, lt=1)
    bom: list[BomMaterial]


class UsePhaseMemo(_Strict):
    """Catégorie 11 en information complémentaire : pertes du moteur sur sa
    durée de vie. Paramètres explicites, calculés au build, HORS total."""

    product: str
    vehicle_km_per_year: float
    lifetime_years: float
    traction_energy_kwh_per_km: float
    motor_efficiency: float = Field(gt=0, le=1)
    electricity_factor: str
    rationale: str


class ActivityFile(_Strict):
    fuel: list[FuelUse] = Field(default_factory=list)
    energy: list[MonthlyEnergy] = Field(default_factory=list)
    refrigerants: list[RefrigerantLeak] = Field(default_factory=list)
    contracts: list[GoContract] = Field(default_factory=list)
    purchases: list[PurchaseLine] = Field(default_factory=list)
    transport: list[TransportLeg] = Field(default_factory=list)
    waste: list[WasteStream] = Field(default_factory=list)
    travel: list[TravelLine] = Field(default_factory=list)
    commuting: list[CommutingSurvey] = Field(default_factory=list)


class ProductsFile(_Strict):
    products: list[Product]
    use_phase_memo: list[UsePhaseMemo] = Field(default_factory=list)


# --------------------------------------------------------------------------- #
# Méthodologie
# --------------------------------------------------------------------------- #
class CategoryDecision(_Strict):
    category: int = Field(ge=1, le=15)
    status: Literal["calculated", "excluded", "memo"]
    justification: str


class Methodology(_Strict):
    standard: list[str]
    gwp_set: str
    rounding: str
    scope2_headline: Literal["market_based", "location_based"]
    scope2_market_fallback_note: str
    scope1_process_emissions: str
    intra_group_flows: str
    scope3_categories: list[CategoryDecision]
    reference_date: date

    @model_validator(mode="after")
    def _all_categories_declared(self) -> "Methodology":
        declared = sorted(c.category for c in self.scope3_categories)
        if declared != list(SCOPE3_CATEGORIES):
            raise ValueError(
                "les 15 catégories Scope 3 doivent être déclarées une fois chacune "
                f"(trouvé : {declared})"
            )
        return self
