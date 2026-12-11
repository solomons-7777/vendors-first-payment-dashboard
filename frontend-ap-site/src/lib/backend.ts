// Server-only: the FastAPI service is not reachable from browsers. Every
// browser request goes through the /api/* route handler, which attaches the
// signed-in user's access token here.
export const BACKEND_URL = process.env.BACKEND_URL ?? "http://localhost:8000";

export async function backendFetch(
  path: string,
  { token, ...init }: RequestInit & { token: string }
): Promise<Response> {
  const headers = new Headers(init.headers);
  headers.set("authorization", `Bearer ${token}`);
  return fetch(new URL(path, BACKEND_URL), { ...init, headers, cache: "no-store" });
}
