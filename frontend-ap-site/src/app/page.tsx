import { redirect } from "next/navigation";
import { CircleCheck, Landmark, TriangleAlert } from "lucide-react";
import { Card, CardBody } from "@/components/ui/Card";
import { auth0 } from "@/lib/auth0";

const ERRORS: Record<string, string> = {
  sign_in_failed:
    "Sign-in did not complete. If your account was deactivated, contact your jurisdiction administrator.",
  service_unavailable:
    "Signed in, but the portal service did not respond. Try again in a moment.",
};

export default async function SignInPage({
  searchParams,
}: {
  searchParams: Promise<{ invited?: string; error?: string }>;
}) {
  if (await auth0.getSession()) {
    redirect("/dashboard");
  }
  const { invited, error } = await searchParams;
  const errorMessage = error ? (ERRORS[error] ?? ERRORS.sign_in_failed) : null;

  return (
    <div className="flex min-h-full flex-1 items-center justify-center bg-background px-4 py-12">
      <div className="w-full max-w-sm">
        <div className="mb-6 flex flex-col items-center text-center">
          <span className="flex h-11 w-11 items-center justify-center rounded-lg bg-brand-soft text-brand">
            <Landmark size={22} strokeWidth={2} />
          </span>
          <h1 className="mt-3 text-lg font-semibold text-text-primary">
            Government Payment Analytics Portal
          </h1>
          <p className="mt-1 text-sm text-text-secondary">
            Sign in to review vendor payment risk and processing performance.
          </p>
        </div>

        <Card>
          <CardBody className="flex flex-col gap-4">
            {invited && (
              <div className="flex items-start gap-2 rounded-md bg-status-good-soft px-3 py-2.5 text-sm text-text-secondary">
                <CircleCheck size={16} className="mt-0.5 shrink-0 text-status-good" />
                <span>
                  Your password is set. Sign in to finish setting up multi-factor
                  authentication.
                </span>
              </div>
            )}
            {errorMessage && (
              <div className="flex items-start gap-2 rounded-md bg-status-critical-soft px-3 py-2.5 text-sm text-status-critical">
                <TriangleAlert size={16} className="mt-0.5 shrink-0" />
                <span>{errorMessage}</span>
              </div>
            )}
            {/* Plain <a>, not <Link>: /auth/login is a server redirect to Auth0. */}
            <a
              href="/auth/login?returnTo=/dashboard"
              className="inline-flex w-full items-center justify-center rounded-md bg-brand px-4 py-2 text-sm font-medium text-white hover:bg-brand-strong"
            >
              Sign in
            </a>
            <p className="text-center text-xs text-text-muted">
              Accounts are created by invitation from your jurisdiction&apos;s
              administrator. Forgot your password? Use the link on the sign-in page.
            </p>
          </CardBody>
        </Card>
      </div>
    </div>
  );
}
