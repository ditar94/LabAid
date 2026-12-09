/** The seeded users (see seed_visual_lab.py) and where their sessions are saved. */
import path from "node:path";

export const ROLES = ["lab_admin", "supervisor", "tech", "read_only"] as const;
export type Role = (typeof ROLES)[number];
/** The LabAid staff account. It belongs to no lab, so it is kept out of ROLES. */
export const SUPER_ADMIN = "super_admin";
/** Every account global-setup signs in. */
export const ACCOUNTS = [...ROLES, SUPER_ADMIN];

/** Screens every lab role opens. */
export const LAB_SCREENS = [
  "dashboard", "inventory", "inventory/count", "scan-search", "storage", "cocktails",
  "orders", "supplies", "supplies/count", "audit", "reports", "users", "billing", "settings",
  "tickets",
];
/** Screens only LabAid staff use to run the platform. */
export const SUPER_ADMIN_SCREENS = ["labs", "all-labs", "demos", "analytics", "tickets", "global-search", "users", "super-admins"];
export const PASSWORD = "VisualPass123!";

/**
 * Where a role's saved session lives. `VISUAL_AUTH_DIR` lets the base and PR runs keep their
 * sessions apart.
 */
export function authFile(role: string): string {
  return path.resolve(process.env.VISUAL_AUTH_DIR ?? ".visual-auth", `${role}.json`);
}
