/**
 * Normalization utilities for cross-lab matching.
 *
 * These functions mirror the backend's normalize_for_matching() to enable
 * client-side antibody matching with shared catalog data.
 */

import type { Antibody } from "../api/types";

/**
 * Normalize a string for matching across labs.
 *
 * Transformations:
 * - Unicode normalization (handles copy-paste from PDFs)
 * - Remove spaces, hyphens, underscores, periods
 * - Convert to UPPERCASE
 *
 * Examples:
 *   "CD-45"       → "CD45"
 *   "CD 45"       → "CD45"
 *   "APC-R700"    → "APCR700"
 *   "PerCP-Cy5.5" → "PERCPCY55"
 */
export function normalizeForMatching(value: string | null | undefined): string {
  if (!value) return "";

  // Unicode normalization (matches Python's unicodedata.normalize('NFKD'))
  const normalized = value.normalize("NFKD");

  // Remove spaces, hyphens, underscores, periods; uppercase
  return normalized.toUpperCase().replace(/[\s\-_\.]+/g, "");
}

/**
 * Find an antibody that matches the given normalized target and fluorochrome.
 *
 * Used to auto-select an existing antibody when scanning a barcode that
 * has matching data in the shared vendor catalog.
 *
 * @param antibodies - List of antibodies to search
 * @param targetNormalized - Normalized target from shared catalog
 * @param fluoroNormalized - Normalized fluorochrome from shared catalog
 * @returns Matching antibody or null
 */
export function findMatchingAntibody(
  antibodies: Antibody[],
  targetNormalized: string | undefined,
  fluoroNormalized: string | undefined,
): Antibody | null {
  // The Sysmex catalog and FDA paths send display names ("Pacific Orange"),
  // not normalized ones, so normalize both sides before comparing.
  const target = normalizeForMatching(targetNormalized);
  const fluoro = normalizeForMatching(fluoroNormalized);
  if (!target || !fluoro) {
    return null;
  }

  return (
    antibodies.find((ab) => {
      const abTargetNorm = normalizeForMatching(ab.target);
      const abFluoroNorm = normalizeForMatching(ab.fluorochrome);
      return abTargetNorm === target && abFluoroNorm === fluoro;
    }) || null
  );
}

/**
 * Find the lab's reagent with this vendor catalog number.
 *
 * A new lot of a reagent the lab already stocks carries the same catalog
 * number, so it should be received onto that reagent rather than offered as
 * a new one. Returns null when no reagent, or more than one, has the number.
 */
export function findAntibodyByCatalog(
  antibodies: Antibody[],
  catalogNumber: string | null | undefined,
): Antibody | null {
  const wanted = normalizeForMatching(catalogNumber);
  if (!wanted) return null;
  const matches = antibodies.filter((ab) => normalizeForMatching(ab.catalog_number) === wanted);
  return matches.length === 1 ? matches[0] : null;
}
