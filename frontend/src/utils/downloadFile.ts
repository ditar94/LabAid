import api from "../api/client";

/**
 * Download a file from the API and save it with the server's filename
 * (Content-Disposition), falling back to `fallbackName`. Returns the name used.
 */
export async function downloadFile(
  path: string,
  params: Record<string, string>,
  fallbackName: string,
): Promise<string> {
  const res = await api.get(path, { params, responseType: "blob" });
  const match = (res.headers["content-disposition"] || "").match(/filename="?([^"]+)"?/);
  const filename = match ? match[1] : fallbackName;
  const url = URL.createObjectURL(res.data as Blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
  return filename;
}

/** Download the printable antibody count sheet PDF. */
export function downloadCountSheet(): Promise<string> {
  return downloadFile(
    "/stock-count/sheet.pdf",
    { tz: Intl.DateTimeFormat().resolvedOptions().timeZone },
    "AntibodyCountSheet.pdf",
  );
}
