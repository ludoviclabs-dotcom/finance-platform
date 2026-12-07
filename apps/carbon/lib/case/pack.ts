/**
 * Paquet de cas figé « Groupe Asterion » — entreprise 100 % fictive.
 *
 * Source unique des chiffres de la vitrine. Le fichier
 * `data/case-pack/groupe-asterion-v1.json` est GÉNÉRÉ par
 * `apps/api/scripts/build_case_pack.py` à partir des entrées de
 * `apps/api/demo/scenarios/groupe-asterion-v1/` : ne jamais l'éditer à la main.
 *
 * Ce module valide la forme du paquet (Zod) et expose des accès typés. Aucun
 * chiffre n'est recalculé ni saisi ici : les écrans lisent ces valeurs, les
 * tests (`tests/case-pack.test.ts`) vérifient empreintes et bouclages.
 */

import { z } from "zod";

import raw from "@/data/case-pack/groupe-asterion-v1.json";

const num = z.number().finite();
const dataStatus = z.enum(["verified", "estimated", "manual"]);

const factorRef = z.object({ id: z.string(), value: num, unit: z.string() });

export const caseLineSchema = z.object({
  id: z.string(),
  scope: z.union([z.literal(1), z.literal(2), z.literal(3)]),
  category: z.string(),
  basis: z.enum(["location", "market"]).nullable(),
  entity: z.string(),
  site: z.string().nullable(),
  label: z.string(),
  activity: z.object({ value: num, unit: z.string(), detail: z.string().nullable() }),
  factor: factorRef.nullable(),
  method: z.string(),
  tco2e: num.nonnegative(),
  data_status: dataStatus,
  evidence: z.object({ type: z.string(), reference: z.string() }).nullable(),
  source_line: z.string().nullable(),
});

const scopes = z.object({
  scope1: num,
  scope2_location: num,
  scope2_market: num,
  scope3: num,
});

const monthly12 = z.array(num).length(12);

export const caseYearSchema = z.object({
  year: z.number().int(),
  lines: z.array(caseLineSchema),
  subtotals: z.object({
    scope1_by_post: z.record(z.string(), num),
    scope2_location_by_site: z.record(z.string(), num),
    scope2_market_by_site: z.record(z.string(), num),
    scope3_by_category: z.record(z.string(), num),
  }),
  scopes,
  totals: z.object({ location_based: num, market_based: num }),
  by_entity: z.record(z.string(), scopes),
  monthly: z.object({
    scope1_natural_gas: monthly12,
    scope2_location: monthly12,
    scope2_market: monthly12,
  }),
  monthly_energy: z.object({ natural_gas_mwh_pcs: monthly12, electricity_mwh: monthly12 }),
  scope2: z.object({
    consumption_mwh: num,
    contractual_coverage_mwh: num,
    contractual_coverage_pct: num,
    residual_mix_used: z.boolean(),
    documented_fallback_used: z.boolean(),
    engine: z.object({ code: z.string(), version: z.string() }),
  }),
  denominators: z.object({ net_revenue_eur: num, employees_average: num, fte: num }),
  intensities: z.object({
    market_based_tco2e_per_meur: num,
    location_based_tco2e_per_meur: num,
    market_based_tco2e_per_fte: num,
    location_based_tco2e_per_fte: num,
  }),
  memo: z.array(
    z.object({
      category: z.literal(11),
      product: z.string(),
      included_in_total: z.literal(false),
      kwh_losses_per_unit: num,
      units_sold: num,
      factor: factorRef,
      tco2e: num,
      rationale: z.string(),
    }),
  ),
});

const factorSchema = z.object({
  id: z.string(),
  label: z.string(),
  value: num,
  unit: z.string(),
  per_unit: z.string(),
  kind: z.string(),
  geography: z.string().nullable(),
  source: z.object({
    name: z.string(),
    identifier: z.string().nullable(),
    version: z.string(),
    published: z.string(),
    url: z.string().nullable(),
    licence: z.string(),
    attribution: z.string(),
    detail: z.string().nullable().optional(),
  }),
  uncertainty_pct: num.nullable(),
  note: z.string().nullable(),
});

export const casePackSchema = z.object({
  manifest: z.object({
    format: z.literal("carbonco-case-pack/1"),
    group_key: z.string(),
    synthetic: z.literal(true),
    hash_algorithm: z.string(),
    inputs: z.record(z.string(), z.string().regex(/^[0-9a-f]{64}$/)),
    outputs: z.record(z.string(), z.string().regex(/^[0-9a-f]{64}$/)),
    fingerprint: z.string().regex(/^[0-9a-f]{64}$/),
  }),
  organisation: z
    .object({
      group_key: z.string(),
      group_name: z.string(),
      synthetic: z.literal(true),
      disclaimer: z.string(),
      reporting_year: z.number().int(),
      base_year: z.number().int(),
    })
    .passthrough(),
  methodology: z.object({ scope2_headline: z.enum(["market_based", "location_based"]) }).passthrough(),
  factors: z.object({ factors: z.array(factorSchema) }).passthrough(),
  products: z.object({}).passthrough(),
  results: z.object({
    format: z.literal("carbonco-case-pack/1"),
    group_key: z.string(),
    reporting_year: z.number().int(),
    base_year: z.number().int(),
    scope2_headline: z.enum(["market_based", "location_based"]),
    years: z.record(z.string(), caseYearSchema),
  }),
});

export type CasePack = z.infer<typeof casePackSchema>;
export type CaseYear = z.infer<typeof caseYearSchema>;
export type CaseLine = z.infer<typeof caseLineSchema>;

/**
 * Paquet validé. Une forme invalide fait échouer le chargement du module. On
 * expose le JSON d'origine (et non la sortie de `parse`, qui retirerait les
 * clés non décrites) : les empreintes du manifeste restent recalculables.
 */
casePackSchema.parse(raw);
export const CASE_PACK = raw as unknown as CasePack;

/** Exercice publié (année de reporting du dossier). */
export function reportingYear(pack: CasePack = CASE_PACK): CaseYear {
  return pack.results.years[String(pack.results.reporting_year)];
}

/** Année de référence de la trajectoire. */
export function baseYear(pack: CasePack = CASE_PACK): CaseYear {
  return pack.results.years[String(pack.results.base_year)];
}
