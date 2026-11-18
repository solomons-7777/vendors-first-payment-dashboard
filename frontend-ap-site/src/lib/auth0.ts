import { NextResponse } from "next/server";
import { Auth0Client } from "@auth0/nextjs-auth0/server";
import { backendFetch } from "./backend";

/** Only same-site relative paths, so a crafted returnTo cannot redirect off-site. */
function safeReturnPath(returnTo: string | undefined, base: string): string {
  if (!returnTo) return "/dashboard";
  try {
    const url = new URL(returnTo, base);
    if (url.origin !== new URL(base).origin) return "/dashboard";
    if (url.pathname === "/" || url.pathname.startsWith("/auth/")) return "/dashboard";
    return `${url.pathname}${url.search}`;
  } catch {
    return "/dashboard";
  }
}

/**
 * Auth0 client. Sign-in, password reset, and MFA happen on Auth0's hosted
 * pages (Universal Login); this app never sees a password.
 *
 * - Authorization code flow with PKCE, handled by the SDK.
 * - The session lives in an encrypted HttpOnly cookie (Secure in production,
 *   SameSite=Lax). The access token stays on the server.
 * - Sessions end after 1 hour of inactivity or 24 hours in total.
 */
export const auth0 = new Auth0Client({
  authorizationParameters: {
    audience: process.env.AUTH0_AUDIENCE,
    // offline_access lets the server refresh the short-lived access token
    // within the 24-hour session without sending the user back to Auth0.
    scope: "openid profile email offline_access",
  },
  session: {
    rolling: true,
    inactivityDuration: 60 * 60,
    absoluteDuration: 24 * 60 * 60,
  },
  // Token-mediating backend: browser JavaScript never receives tokens.
  enableAccessTokenEndpoint: false,
  signInReturnToPath: "/dashboard",

  async onCallback(error, ctx, session) {
    const base = ctx.appBaseUrl ?? process.env.APP_BASE_URL ?? "http://localhost:3000";
    if (error || !session) {
      return NextResponse.redirect(new URL("/?error=sign_in_failed", base));
    }

    // The backend decides access: it records the sign-in, accepts a pending
    // invitation, or refuses (no membership, deactivated, inactive
    // jurisdiction) and records the refusal.
    let response: Response;
    try {
      response = await backendFetch("/api/auth/sign-in", {
        method: "POST",
        token: session.tokenSet.accessToken,
      });
    } catch {
      return NextResponse.redirect(new URL("/?error=service_unavailable", base));
    }

    if (response.status === 401 || response.status === 403) {
      const body = await response.json().catch(() => null);
      const reason = body?.detail?.code ?? "access_denied";
      return NextResponse.redirect(
        new URL(`/access-denied?reason=${encodeURIComponent(reason)}`, base)
      );
    }
    if (!response.ok) {
      return NextResponse.redirect(new URL("/?error=service_unavailable", base));
    }
    return NextResponse.redirect(new URL(safeReturnPath(ctx.returnTo, base), base));
  },
});
