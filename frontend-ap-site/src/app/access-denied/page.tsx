import { ShieldX } from "lucide-react";
import { Card, CardBody } from "@/components/ui/Card";

const REASONS: Record<string, string> = {
  no_membership:
    "Your sign-in worked, but this account is not linked to a jurisdiction. Ask your jurisdiction administrator for an invitation.",
  account_deactivated:
    "This account has been deactivated. Contact your jurisdiction administrator if you need access again.",
  invitation_expired:
    "Your invitation expired before it was accepted. Ask your administrator to resend it.",
  jurisdiction_inactive:
    "Your jurisdiction's portal is not active yet. Contact Vendors First support.",
  unauthenticated:
    "The portal could not verify your sign-in. Sign out and try again.",
};

export default async function AccessDeniedPage({
  searchParams,
}: {
  searchParams: Promise<{ reason?: string }>;
}) {
  const { reason } = await searchParams;
  const message =
    (reason && REASONS[reason]) ??
    "You do not have access to the portal. Contact your jurisdiction administrator.";

  return (
    <div className="flex min-h-full flex-1 items-center justify-center bg-background px-4 py-12">
      <Card className="w-full max-w-md">
        <CardBody className="flex flex-col items-center gap-4 py-8 text-center">
          <span className="flex h-11 w-11 items-center justify-center rounded-lg bg-status-critical-soft text-status-critical">
            <ShieldX size={22} />
          </span>
          <h1 className="text-lg font-semibold text-text-primary">Access not available</h1>
          <p className="text-sm text-text-secondary">{message}</p>
          <a
            href="/auth/logout"
            className="inline-flex items-center justify-center rounded-md border border-border-strong bg-surface px-4 py-2 text-sm font-medium text-text-primary hover:bg-surface-sunken"
          >
            Sign out
          </a>
        </CardBody>
      </Card>
    </div>
  );
}
