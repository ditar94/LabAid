/**
 * Code that loads on demand but is fetched in the background once someone
 * signs in, so the first click on a page or popup doesn't wait on the network.
 *
 * Lives outside App.tsx so eagerly loaded modules (the dashboard) can register
 * their own on-demand pieces without importing App, which imports them.
 */
import { lazy, type ComponentType } from "react";

const preloadImporters: Array<() => Promise<unknown>> = [];

/** `lazy()` that also remembers the importer so `preloadAppChunks` can fetch it early. */
export function lazyPreloaded<P extends object>(importer: () => Promise<{ default: ComponentType<P> }>) {
  preloadImporters.push(importer);
  return lazy(importer);
}

/**
 * Download every registered chunk in the background once someone is signed in.
 *
 * Without this, the first click on a page waits for its chunk, and a slow
 * response from the host (we have seen 20 s stalls) made sidebar links look
 * dead. Repeat calls are cheap: the browser caches each module import.
 */
export function preloadAppChunks() {
  for (const importer of preloadImporters) importer().catch(() => {});
}
