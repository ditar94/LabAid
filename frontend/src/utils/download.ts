import api from "../api/client";

/** Download a file from the API (the count sheet PDF) under its server-given name. */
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
