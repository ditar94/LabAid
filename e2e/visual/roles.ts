/** The seeded users (see seed_visual_lab.py) and where their sessions are saved. */
import path from "node:path";

export const ROLES = ["lab_admin", "supervisor", "tech", "read_only"] as const;
export type Role = (typeof ROLES)[number];
export const PASSWORD = "VisualPass123!";

export function authFile(role: string): string {
  return path.resolve(process.env.VISUAL_AUTH_DIR ?? ".visual-auth", `${role}.json`);
}
