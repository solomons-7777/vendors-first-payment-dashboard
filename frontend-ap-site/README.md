# AP Portal frontend

Next.js 16 app for the Government Payment Analytics Portal. Setup, the access
model, and how to run the whole stack are in the repository
[README](../README.md); Auth0 configuration is in
[docs/auth0-setup.md](../docs/auth0-setup.md).

```bash
npm install
cp .env.local.example .env.local   # fill in the Auth0 values
npm run dev                        # http://localhost:3000 (needs the FastAPI backend on :8000)
```

Where things are:

| Path | What it does |
|---|---|
| `src/proxy.ts` | Mounts Auth0's `/auth/login`, `/auth/callback`, `/auth/logout` and rolls the session |
| `src/lib/auth0.ts` | Auth0 client: session limits, and the post-sign-in check against the backend |
| `src/app/api/[...path]/route.ts` | Same-origin proxy to FastAPI; attaches the access token server-side |
| `src/lib/api.ts` | Browser-side API calls (always same-origin `/api/*`) |
| `src/components/layout/PageShell.tsx` | Loads the signed-in user and hides pages the role cannot use |
| `src/app/upload/page.tsx` | Data uploads: requirements, template, upload results, history |
| `src/components/dashboard/DashboardView.tsx` | Loads the current (or a reopened) dataset from `/api/dashboard` |
| `src/app/users/page.tsx` | Administrator user management |

Hiding a page or button is a convenience only. The backend enforces every
role and jurisdiction rule on each request.
