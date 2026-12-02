// Converting an IVD kit's markers between the antibody form and the API.

import type { ReagentComponent } from "../api/types";
import type { AntibodyFormValues, KitMarker } from "../components/AntibodyForm";

/** Form rows for a saved reagent's kit markers. */
export function kitMarkersFrom(components: ReagentComponent[] | undefined): KitMarker[] {
  return (components ?? []).map((c) => ({ target: c.target, fluorochrome: c.fluorochrome, clone: c.clone ?? "" }));
}

/** The API's components list: filled-in kit markers for an IVD kit, none otherwise. */
export function kitMarkersPayload(values: AntibodyFormValues) {
  if (values.designation !== "ivd") return [];
  return values.components
    .map((m) => ({ target: m.target.trim(), fluorochrome: m.fluorochrome.trim(), clone: m.clone.trim() || null }))
    .filter((m) => m.target && m.fluorochrome)
    .map((m, ordinal) => ({ ...m, ordinal }));
}
