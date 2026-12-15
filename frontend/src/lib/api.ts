/**
 * URL utilities for split-deploy (Vercel frontend + Railway backend).
 *
 * When VITE_API_URL is set (production), all paths are prefixed with the
 * backend origin. When unset (local dev), paths are returned unchanged
 * so the Vite proxy or same-origin server handles them.
 */

function getApiBase(): string {
  return import.meta.env.VITE_API_URL?.replace(/\/+$/, '') ?? '';
}

function getApiKey(): string {
  return import.meta.env.VITE_APP_API_KEY ?? '';
}

/** Prefix an API path (e.g. `/api/video/providers`) with the backend URL. */
export function apiUrl(path: string): string {
  const base = getApiBase();
  return base ? `${base}${path}` : path;
}

/**
 * Build a WebSocket URL for the given path.
 *
 * Production: converts the VITE_API_URL scheme (https → wss, http → ws).
 * Local dev:  derives from window.location as before.
 */
export function wsUrl(path: string): string {
  const base = getApiBase();
  const apiKey = getApiKey();
  const authenticated = (url: string): string => {
    if (!apiKey) return url;
    const parsed = new URL(url);
    parsed.searchParams.set('api_key', apiKey);
    return parsed.toString();
  };
  if (base) {
    const ws = base.replace(/^https:/, 'wss:').replace(/^http:/, 'ws:');
    return authenticated(`${ws}${path}`);
  }
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  return authenticated(`${protocol}//${window.location.host}${path}`);
}

/** Prefix a static-file path (e.g. `/projects/...`, `/fonts/...`) with the backend URL. */
export function staticUrl(path: string): string {
  const base = getApiBase();
  return base ? `${base}${path}` : path;
}

/**
 * Add the API key header (when one is configured) to a RequestInit, for
 * callers that use fetch() directly instead of fetchApi.
 */
export function withApiKey(init?: RequestInit): RequestInit {
  const apiKey = getApiKey();
  const headers = new Headers(init?.headers);
  if (apiKey && !headers.has('x-api-key')) headers.set('x-api-key', apiKey);
  return { ...init, headers };
}

/** Fetch an API path with authentication, preserving the raw response for
 * streams, blobs, custom error handling and status/header inspection. */
export function fetchApiResponse(path: string, init?: RequestInit): Promise<Response> {
  return fetch(apiUrl(path), withApiKey(init));
}

/**
 * Fetch wrapper with standardized error handling.
 *
 * - Prepends apiUrl() to the path
 * - Parses JSON responses
 * - Extracts error messages from {error: "..."} or {detail: "..."} shapes
 * - Throws an Error with the extracted message on non-2xx responses
 */
export async function fetchApi<T = unknown>(
  path: string,
  init?: RequestInit,
): Promise<T> {
  const res = await fetchApiResponse(path, init);
  if (!res.ok) {
    let msg = `Request failed (${res.status})`;
    try {
      const body = await res.json();
      msg = body.error || body.detail || body.message || msg;
    } catch {
      // response wasn't JSON
    }
    throw new Error(msg);
  }
  return res.json() as Promise<T>;
}

/**
 * Same as fetchApi but for POST with JSON body.
 */
export async function postApi<T = unknown>(
  path: string,
  body: unknown,
  init?: RequestInit,
): Promise<T> {
  return fetchApi<T>(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...init?.headers },
    body: JSON.stringify(body),
    ...init,
  });
}

/**
 * Download an authenticated API file response as a browser file save.
 *
 * - Fetches via fetchApiResponse() so the API key header is attached
 * - Throws an Error with extracted server error text on non-2xx responses
 * - Turns the response body into a Blob, triggers an object-URL anchor click,
 *   and revokes the object URL afterwards
 */
export async function downloadApiFile(
  path: string,
  filename: string,
  init?: RequestInit,
): Promise<void> {
  const res = await fetchApiResponse(path, init);
  if (!res.ok) {
    let msg = `Download failed (${res.status})`;
    try {
      const text = (await res.text()).trim();
      if (text) {
        try {
          const body = JSON.parse(text) as { error?: unknown; detail?: unknown; message?: unknown };
          const extracted = body.error ?? body.detail ?? body.message;
          msg = typeof extracted === 'string' && extracted.trim() ? extracted.trim() : text;
        } catch {
          msg = text;
        }
      }
    } catch {
      // response body unreadable
    }
    throw new Error(msg);
  }

  const blob = await res.blob();
  const href = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = href;
  a.download = filename;
  try {
    document.body.appendChild(a);
    a.click();
  } finally {
    a.remove();
    URL.revokeObjectURL(href);
  }
}
