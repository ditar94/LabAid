/**
 * The API client every screen uses: sends the session cookie, turns validation errors into
 * readable sentences, and sends people to sign-in when their session has ended.
 */

import axios from "axios";

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || "/api";
const PUBLIC_PATHS = new Set(["/login", "/signup", "/setup", "/set-password", "/forgot-password", "/terms", "/privacy", "/auth/callback"]);

let sessionCheckPromise: Promise<boolean> | null = null;

/** URL of the "who am I" check, built the same way as the API base. */
function getAuthCheckUrl(): string {
  if (API_BASE_URL.startsWith("http://") || API_BASE_URL.startsWith("https://")) {
    return `${API_BASE_URL.replace(/\/$/, "")}/auth/me`;
  }
  const base = API_BASE_URL.startsWith("/") ? API_BASE_URL : `/${API_BASE_URL}`;
  return `${base}/auth/me`;
}

/**
 * Ask the server whether the session is still valid after a 401. Concurrent failures share one
 * check, so a page firing ten requests doesn't make ten checks.
 */
async function verifySessionStillValid(): Promise<boolean> {
  if (sessionCheckPromise) return sessionCheckPromise;
  sessionCheckPromise = (async () => {
    try {
      const res = await fetch(getAuthCheckUrl(), {
        method: "GET",
        credentials: "include",
      });
      return res.ok;
    } catch {
      return false;
    } finally {
      sessionCheckPromise = null;
    }
  })();
  return sessionCheckPromise;
}

type ValidationIssue = { loc?: (string | number)[]; msg?: string };

/**
 * Turn FastAPI's 422 list of field errors into one readable sentence.
 *
 * Pages show `response.data.detail` as text, and a list renders as
 * "[object Object]" (for example, a mistyped email on the login page).
 */
export function validationMessage(detail: ValidationIssue[]): string {
  return detail
    .map((issue) => {
      const field = issue.loc?.filter((part) => part !== "body").pop();
      const msg = (issue.msg || "Invalid value").replace(/^Value error, /, "");
      // email-validator's reasons are written for developers ("special-use or reserved name").
      if (msg.startsWith("value is not a valid email address")) return "Enter a valid email address";
      if (typeof field !== "string") return msg;
      const name = field.replace(/_/g, " ");
      return `${name.charAt(0).toUpperCase()}${name.slice(1)}: ${msg}`;
    })
    .join(". ");
}

const api = axios.create({
  baseURL: API_BASE_URL,
  withCredentials: true,
  timeout: 30_000,
});

api.interceptors.response.use(
  (res) => res,
  async (err) => {
    if (Array.isArray(err.response?.data?.detail)) {
      err.response.data.detail = validationMessage(err.response.data.detail);
    }
    if (err.response?.status === 401) {
      const url = err.config?.url || "";
      const isAuthCheck = url.includes("/auth/me") || url.includes("/auth/login") || url.includes("/auth/logout");
      if (!isAuthCheck && !PUBLIC_PATHS.has(window.location.pathname)) {
        const stillValid = await verifySessionStillValid();
        if (!stillValid) {
          window.location.href = "/login";
        }
      }
    }
    return Promise.reject(err);
  }
);

export default api;
