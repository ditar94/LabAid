/** Opens uploaded documents (lot and cocktail QC certificates, order paperwork) in a new browser tab. */

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || "/api";

/** The API's base URL without a trailing slash, whether it's configured as a full URL or a path. */
function resolveApiBase(): string {
  if (API_BASE_URL.startsWith("http://") || API_BASE_URL.startsWith("https://")) {
    return API_BASE_URL.replace(/\/$/, "");
  }
  const relative = API_BASE_URL.startsWith("/") ? API_BASE_URL : `/${API_BASE_URL}`;
  return relative.replace(/\/$/, "");
}

/** Open an API file URL in a new tab; the session cookie authenticates it. */
function openInNewTab(path: string): void {
  const url = `${resolveApiBase()}${path}`;
  const newTab = window.open(url, "_blank", "noopener,noreferrer");
  if (!newTab) {
    const a = document.createElement("a");
    a.href = url;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    a.click();
  }
}

/** Open a lot's uploaded document (such as a QC certificate) in a new tab. */
export async function openDocumentInNewTab(documentId: string): Promise<void> {
  openInNewTab(`/documents/${encodeURIComponent(documentId)}`);
}

/** Open a cocktail lot's document (its QC report or CoA) in a new tab. */
export function openCocktailDocumentInNewTab(documentId: string): void {
  openInNewTab(`/cocktail-documents/${encodeURIComponent(documentId)}`);
}

/** Open a document attached to an order (quote, packing slip) in a new tab. */
export function openOrderDocumentInNewTab(documentId: string): void {
  openInNewTab(`/orders/documents/${encodeURIComponent(documentId)}`);
}
