"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import clsx from "clsx";
import { Landmark, LogOut } from "lucide-react";
import { clearWorkbook } from "@/lib/workbook-store";
import { ROLE_LABELS, type Me } from "@/lib/types";

export function TopBar({ me }: { me: Me | null }) {
  const pathname = usePathname();

  const links = me
    ? [
        { href: "/dashboard", label: "Dashboard", show: true },
        { href: "/upload", label: "Upload data", show: me.permissions.upload_data },
        { href: "/users", label: "Users", show: me.permissions.manage_users },
      ].filter((l) => l.show)
    : [];

  return (
    <header className="border-b border-border-strong bg-surface">
      <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-6 py-3.5">
        <div className="flex items-center gap-6">
          <div className="flex items-center gap-2.5">
            <span className="flex h-8 w-8 items-center justify-center rounded-md bg-brand-soft text-brand">
              <Landmark size={18} strokeWidth={2} />
            </span>
            <div className="leading-tight">
              <div className="text-sm font-semibold text-text-primary">
                Government Payment Analytics Portal
              </div>
              <div className="text-xs text-text-muted">
                {me ? me.jurisdiction.name : "Vendors First"}
              </div>
            </div>
          </div>
          {links.length > 0 && (
            <nav className="flex items-center gap-1">
              {links.map((link) => (
                <Link
                  key={link.href}
                  href={link.href}
                  className={clsx(
                    "rounded-md px-3 py-1.5 text-sm font-medium",
                    pathname === link.href
                      ? "bg-brand-soft text-brand"
                      : "text-text-secondary hover:bg-surface-sunken"
                  )}
                >
                  {link.label}
                </Link>
              ))}
            </nav>
          )}
        </div>
        {me && (
          <div className="flex items-center gap-4">
            <span className="text-right text-xs leading-tight text-text-secondary">
              <span className="block font-medium">{me.display_name ?? me.email}</span>
              <span className="text-text-muted">{ROLE_LABELS[me.role]}</span>
            </span>
            {/* A full navigation, not a client route: /auth/logout clears the
                session cookie and ends the Auth0 session. */}
            <a
              href="/auth/logout"
              onClick={() => clearWorkbook()}
              className="inline-flex items-center gap-2 rounded-md px-3 py-2 text-sm font-medium text-text-secondary hover:bg-surface-sunken"
            >
              <LogOut size={14} />
              Sign out
            </a>
          </div>
        )}
      </div>
    </header>
  );
}
