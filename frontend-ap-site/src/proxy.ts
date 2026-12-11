import { auth0 } from "./lib/auth0";

// Mounts /auth/login, /auth/callback, /auth/logout and keeps the rolling
// session alive. Page and API authorization is decided by the backend.
export async function proxy(request: Request) {
  return await auth0.middleware(request);
}

export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico|sitemap.xml|robots.txt).*)"],
};
