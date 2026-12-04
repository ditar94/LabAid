/**
 * Signs in once per role and saves the session cookie for the tests.
 *
 * Login is rate-limited to 5 per minute per IP, so the tests must not each
 * sign in themselves. That is also why ACCOUNTS stays at five or fewer.
 */
import { request, type FullConfig } from "@playwright/test";
import { existsSync, mkdirSync } from "node:fs";
import path from "node:path";
import { ACCOUNTS, PASSWORD, authFile } from "./roles";

/** Sign in as each role and save its session file before any screen is photographed. */
export default async function globalSetup(config: FullConfig): Promise<void> {
  const baseURL = config.projects[0].use.baseURL as string;
  mkdirSync(path.dirname(authFile(ACCOUNTS[0])), { recursive: true });
  for (const role of ACCOUNTS) {
    // run.sh starts each run with an empty folder; reusing saved sessions
    // lets a local rerun skip the rate-limited login.
    if (existsSync(authFile(role))) continue;
    const ctx = await request.newContext({ baseURL });
    const res = await ctx.post("/api/auth/login", { data: { email: `${role}@visuallab.io`, password: PASSWORD } });
    if (!res.ok()) throw new Error(`Login as ${role} failed: ${res.status()} ${await res.text()}`);
    await ctx.storageState({ path: authFile(role) });
    await ctx.dispose();
  }
}
