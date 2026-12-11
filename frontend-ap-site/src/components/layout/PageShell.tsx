"use client";

import { ReactNode } from "react";
import { Loader2, Lock, TriangleAlert } from "lucide-react";
import { Card, CardBody } from "@/components/ui/Card";
import { useCurrentUser } from "@/lib/use-current-user";
import type { Me, Permissions } from "@/lib/types";
import { TopBar } from "./TopBar";

interface PageShellProps {
  children: (me: Me) => ReactNode;
  /** Permission required to see this page. Hidden pages are a convenience;
   * the backend enforces the same rule on every request. */
  requires?: keyof Permissions;
}

export function PageShell({ children, requires }: PageShellProps) {
  const { me, error } = useCurrentUser();

  let content: ReactNode;
  if (error) {
    content = (
      <Notice icon={<TriangleAlert size={18} className="text-status-critical" />}>
        {error.message}
      </Notice>
    );
  } else if (!me) {
    content = (
      <div className="flex justify-center py-20 text-text-muted">
        <Loader2 size={20} className="animate-spin" />
      </div>
    );
  } else if (requires && !me.permissions[requires]) {
    content = (
      <Notice icon={<Lock size={18} className="text-text-muted" />}>
        Your role does not have access to this page. Contact your jurisdiction
        administrator if you need it.
      </Notice>
    );
  } else {
    content = children(me);
  }

  return (
    <div className="flex min-h-full flex-col bg-background">
      <TopBar me={me} />
      <main className="mx-auto w-full max-w-7xl flex-1 px-6 py-8">{content}</main>
    </div>
  );
}

function Notice({ icon, children }: { icon: ReactNode; children: ReactNode }) {
  return (
    <Card className="mx-auto max-w-lg">
      <CardBody className="flex items-start gap-3 text-sm text-text-secondary">
        <span className="mt-0.5 shrink-0">{icon}</span>
        <span>{children}</span>
      </CardBody>
    </Card>
  );
}
