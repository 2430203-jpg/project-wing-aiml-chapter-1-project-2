const STORAGE_KEY = "aerosentinel_api_key";

export function getApiKey(): string {
  const envKey = (import.meta as { env?: { VITE_API_KEY?: string } }).env?.VITE_API_KEY;
  if (typeof envKey === "string" && envKey.trim()) {
    return envKey.trim();
  }
  if (typeof window !== "undefined") {
    try {
      const stored = window.localStorage.getItem(STORAGE_KEY);
      if (stored && stored.trim()) {
        return stored.trim();
      }
    } catch {
      // Ignore storage access errors in restricted browser contexts.
    }
  }
  return "";
}

export function withApiKeyHeaders(
  headersInit?: HeadersInit,
  apiKey = getApiKey(),
): HeadersInit | undefined {
  if (!apiKey) return headersInit;
  const headers = new Headers(headersInit);
  if (!headers.has("X-API-Key")) {
    headers.set("X-API-Key", apiKey);
  }
  return headers;
}

export function alertsWebSocketUrl(
  origin: string,
  apiBase: string,
  regionId: string,
  apiKey = getApiKey(),
): string {
  const params = new URLSearchParams({ region_id: regionId });
  if (apiKey) {
    params.set("api_key", apiKey);
  }
  return `${origin}${apiBase}/ws/alerts?${params.toString()}`;
}
