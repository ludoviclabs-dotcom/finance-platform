/**
 * Forme canonique d'une valeur JSON : clés triées, aucun espace, nombres au
 * format `JSON.stringify`. Miroir exact de `apps/api/demo/case_pack/canonical.py` :
 * les empreintes SHA-256 du manifeste du paquet de cas se recalculent donc à
 * l'identique côté front, quel que soit le formatage du fichier (CRLF / LF).
 */

export type Json = null | boolean | number | string | Json[] | { [key: string]: Json };

export function canonicalJson(value: Json): string {
  if (value === null || typeof value !== "object") {
    if (typeof value === "number" && !Number.isFinite(value)) {
      throw new Error(`nombre non fini interdit dans le paquet : ${value}`);
    }
    return JSON.stringify(value);
  }
  if (Array.isArray(value)) {
    return `[${value.map(canonicalJson).join(",")}]`;
  }
  const keys = Object.keys(value).sort();
  return `{${keys.map((k) => `${JSON.stringify(k)}:${canonicalJson(value[k])}`).join(",")}}`;
}
