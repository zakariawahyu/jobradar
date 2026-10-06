import { cookies } from "next/headers";

export const BACKEND_URL = process.env.BACKEND_URL ?? "http://127.0.0.1:8000";
export const TOKEN_COOKIE = "jr_token";

/**
 * Cookie options for the httpOnly JWT.
 *
 * ``Secure`` is on by default in production (the platform is expected to be
 * served over HTTPS). Set ``COOKIE_SECURE=false`` to run `next start` locally
 * over plain http://127.0.0.1.
 */
export function tokenCookieOptions() {
  const secure = process.env.COOKIE_SECURE
    ? process.env.COOKIE_SECURE === "true"
    : process.env.NODE_ENV === "production";
  return {
    httpOnly: true,
    sameSite: "lax" as const,
    secure,
    path: "/",
    maxAge: 60 * 60 * 24 * 7,
  };
}

/** Read the JWT from the httpOnly cookie (server-side only). */
export async function authToken(): Promise<string | undefined> {
  const store = await cookies();
  return store.get(TOKEN_COOKIE)?.value;
}

/** Call the Python backend with an optional bearer token. */
export async function backendFetch(
  path: string,
  init: RequestInit = {},
  token?: string,
): Promise<Response> {
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  return fetch(`${BACKEND_URL}${path}`, { ...init, headers, cache: "no-store" });
}

/** JSON body from the backend plus its status, without throwing on non-2xx. */
export async function backendJson<T>(
  path: string,
  init: RequestInit = {},
  token?: string,
): Promise<{ status: number; data: T }> {
  const res = await backendFetch(path, init, token);
  const text = await res.text();
  let data: unknown = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { error: text };
  }
  return { status: res.status, data: data as T };
}
