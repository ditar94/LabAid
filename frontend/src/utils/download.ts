/**
 * Helpers that fetch a file from the API and save it under the file name the server gives.
 */

import api from "../api/client";

/** Download a file from the API (a count sheet, a CSV, the lab's data export) under its server-given name. */
export async function downloadFile(path: string, fallbackName: string) {
  const res = await api.get(path, { responseType: "blob" });
  const match = (res.headers["content-disposition"] || "").match(/filename="?([^"]+)"?/);
  const url = URL.createObjectURL(res.data as Blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = match ? match[1] : fallbackName;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

/** Download the printable antibody count sheet, with times in the browser's time zone. */
export function downloadCountSheet() {
  const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
  return downloadFile(`/stock-count/sheet.pdf?tz=${encodeURIComponent(tz)}`, "ReagentCountSheet.pdf");
}
