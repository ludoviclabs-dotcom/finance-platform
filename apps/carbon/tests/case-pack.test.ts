/**
 * Paquet de cas « Groupe Asterion » — contrôles côté front (PR 1).
 *
 * Le paquet est généré côté API ; ce test vérifie que la copie servie au front
 * est intacte (empreintes SHA-256 recalculées, tolérantes aux CRLF) et que ses
 * chiffres bouclent : lignes → scopes → totaux, 12 mois = année, intensités.
 */

import { createHash } from "crypto";
import { readFileSync } from "fs";
import { join, resolve } from "path";
import { describe, expect, it } from "vitest";

import { canonicalJson, type Json } from "../lib/case/canonical";
import { CASE_PACK, baseYear, casePackSchema, reportingYear, type CaseYear } from "../lib/case/pack";

const ROOT = resolve(__dirname, "..");
const FILE = join(ROOT, "data/case-pack/groupe-asterion-v1.json");

const sha = (v: unknown) =>
  createHash("sha256").update(canonicalJson(v as Json), "utf8").digest("hex");

/** Somme exacte au millième (les tCO2e sont arrondies au kg). */
const sumKg = (values: number[]) => values.reduce((a, v) => a + Math.round(v * 1000), 0);
const kg = (v: number) => Math.round(v * 1000);

const years = (): CaseYear[] => Object.values(CASE_PACK.results.years);

describe("Paquet de cas — intégrité", () => {
  it("le fichier respecte le schéma, y compris relu avec des fins de ligne CRLF", () => {
    const text = readFileSync(FILE, "utf8").replace(/\r?\n/g, "\r\n");
    expect(() => casePackSchema.parse(JSON.parse(text))).not.toThrow();
  });

  it("les empreintes des sections correspondent au manifeste", () => {
    const { manifest } = CASE_PACK;
    expect(sha(CASE_PACK.organisation)).toBe(manifest.inputs["organisation.json"]);
    expect(sha(CASE_PACK.methodology)).toBe(manifest.inputs["methodology.json"]);
    expect(sha(CASE_PACK.factors)).toBe(manifest.inputs["factors.json"]);
    expect(sha(CASE_PACK.products)).toBe(manifest.inputs["products.json"]);
    expect(sha(CASE_PACK.results)).toBe(manifest.outputs["results.json"]);
    expect(sha({ inputs: manifest.inputs, outputs: manifest.outputs })).toBe(manifest.fingerprint);
  });

  it("une valeur modifiée change l'empreinte", () => {
    const tampered = structuredClone(CASE_PACK.results);
    tampered.years[String(tampered.reporting_year)].totals.market_based += 1;
    expect(sha(tampered)).not.toBe(CASE_PACK.manifest.outputs["results.json"]);
  });

  it("la forme canonique écrit les nombres comme Python", () => {
    expect(canonicalJson({ b: 5, a: [0.1, 1e-6, 1.5e-7, 1234.567] })).toBe(
      '{"a":[0.1,0.000001,1.5e-7,1234.567],"b":5}',
    );
  });

  it("le dossier est étiqueté fictif", () => {
    expect(CASE_PACK.organisation.synthetic).toBe(true);
    expect(CASE_PACK.organisation.disclaimer).toMatch(/fictive/);
    expect(CASE_PACK.organisation.disclaimer).toMatch(/attestation/);
  });
});

describe("Paquet de cas — bouclages", () => {
  it("lignes → scopes → totaux location-based et market-based", () => {
    for (const y of years()) {
      const s1 = sumKg(y.lines.filter((l) => l.scope === 1).map((l) => l.tco2e));
      const s2l = sumKg(y.lines.filter((l) => l.scope === 2 && l.basis === "location").map((l) => l.tco2e));
      const s2m = sumKg(y.lines.filter((l) => l.scope === 2 && l.basis === "market").map((l) => l.tco2e));
      const s3 = sumKg(y.lines.filter((l) => l.scope === 3).map((l) => l.tco2e));
      expect(kg(y.scopes.scope1)).toBe(s1);
      expect(kg(y.scopes.scope2_location)).toBe(s2l);
      expect(kg(y.scopes.scope2_market)).toBe(s2m);
      expect(kg(y.scopes.scope3)).toBe(s3);
      expect(kg(y.totals.location_based)).toBe(s1 + s2l + s3);
      expect(kg(y.totals.market_based)).toBe(s1 + s2m + s3);
    }
  });

  it("sous-totaux par poste, site et catégorie = scopes", () => {
    for (const y of years()) {
      expect(sumKg(Object.values(y.subtotals.scope1_by_post))).toBe(kg(y.scopes.scope1));
      expect(sumKg(Object.values(y.subtotals.scope2_location_by_site))).toBe(kg(y.scopes.scope2_location));
      expect(sumKg(Object.values(y.subtotals.scope2_market_by_site))).toBe(kg(y.scopes.scope2_market));
      expect(sumKg(Object.values(y.subtotals.scope3_by_category))).toBe(kg(y.scopes.scope3));
    }
  });

  it("douze mois = l'année", () => {
    for (const y of years()) {
      expect(sumKg(y.monthly.scope2_location)).toBe(kg(y.scopes.scope2_location));
      expect(sumKg(y.monthly.scope2_market)).toBe(kg(y.scopes.scope2_market));
      expect(sumKg(y.monthly.scope1_natural_gas)).toBe(
        sumKg(y.lines.filter((l) => l.category === "1A").map((l) => l.tco2e)),
      );
      expect(sumKg(y.monthly_energy.electricity_mwh)).toBe(kg(y.scope2.consumption_mwh));
    }
  });

  it("intensités = total / CA net (M€) et total / ETP", () => {
    for (const y of years()) {
      const meur = y.denominators.net_revenue_eur / 1_000_000;
      expect(y.intensities.market_based_tco2e_per_meur).toBeCloseTo(y.totals.market_based / meur, 4);
      expect(y.intensities.location_based_tco2e_per_meur).toBeCloseTo(y.totals.location_based / meur, 4);
      expect(y.intensities.market_based_tco2e_per_fte).toBeCloseTo(y.totals.market_based / y.denominators.fte, 4);
    }
  });

  it("la catégorie 11 reste hors total", () => {
    for (const y of years()) {
      expect(y.subtotals.scope3_by_category["11"]).toBeUndefined();
      expect(y.memo.every((m) => m.included_in_total === false)).toBe(true);
    }
  });

  it("les deux exercices du dossier sont présents", () => {
    expect(reportingYear().year).toBe(CASE_PACK.organisation.reporting_year);
    expect(baseYear().year).toBe(CASE_PACK.organisation.base_year);
  });
});
