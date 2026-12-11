import { NextRequest } from "next/server";
import { auth0 } from "@/lib/auth0";
import { BACKEND_URL } from "@/lib/backend";

/**
 * Same-origin proxy from the browser to FastAPI.
 *
 * The browser sends only its HttpOnly session cookie. This handler swaps it
 * for the user's access token (refreshing it when needed) and forwards the
 * request. It passes no identity or jurisdiction of its own: FastAPI derives
 * both from the token and makes every authorization decision.
 */

const FORWARDED_REQUEST_HEADERS = ["content-type", "content-length", "accept", "user-agent"];
const FORWARDED_RESPONSE_HEADERS = ["content-type", "content-disposition", "www-authenticate"];

function error(status: number, code: string, message: string) {
  return Response.json({ detail: { code, message } }, { status });
}

async function forward(
  request: NextRequest,
  { params }: { params: Promise<{ path: string[] }> }
) {
  // Session cookies are SameSite=Lax; also refuse cross-origin writes outright.
  if (!["GET", "HEAD"].includes(request.method)) {
    const origin = request.headers.get("origin");
    if (origin && origin !== request.nextUrl.origin) {
      return error(403, "cross_origin", "Cross-origin requests are not allowed.");
    }
  }

  const { path } = await params;
  if (path.some((segment) => segment === "." || segment === "..")) {
    return error(400, "bad_path", "Invalid path.");
  }

  const session = await auth0.getSession();
  if (!session) {
    return error(401, "unauthenticated", "Sign in to continue.");
  }

  let token: string;
  try {
    ({ token } = await auth0.getAccessToken());
  } catch {
    return error(401, "unauthenticated", "Your session has expired. Sign in again.");
  }

  const target = new URL(`/api/${path.map(encodeURIComponent).join("/")}`, BACKEND_URL);
  target.search = request.nextUrl.search;

  const headers = new Headers();
  for (const name of FORWARDED_REQUEST_HEADERS) {
    const value = request.headers.get(name);
    if (value) headers.set(name, value);
  }
  headers.set("authorization", `Bearer ${token}`);
  const clientIp = request.headers.get("x-forwarded-for")?.split(",")[0]?.trim();
  if (clientIp) headers.set("x-forwarded-for", clientIp);

  const init: RequestInit & { duplex?: "half" } = {
    method: request.method,
    headers,
    cache: "no-store",
    redirect: "manual",
  };
  if (!["GET", "HEAD"].includes(request.method)) {
    init.body = request.body;
    init.duplex = "half";
  }

  let upstream: Response;
  try {
    upstream = await fetch(target, init);
  } catch {
    return error(
      502,
      "backend_unreachable",
      "Could not reach the analytics service. Try again in a moment."
    );
  }

  const responseHeaders = new Headers({
    "cache-control": "no-store",
    "x-content-type-options": "nosniff",
  });
  for (const name of FORWARDED_RESPONSE_HEADERS) {
    const value = upstream.headers.get(name);
    if (value) responseHeaders.set(name, value);
  }
  return new Response(upstream.body, { status: upstream.status, headers: responseHeaders });
}

export { forward as GET, forward as POST, forward as PATCH, forward as PUT, forward as DELETE };
