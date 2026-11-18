"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import clsx from "clsx";
import { Check, Copy, Loader2, TriangleAlert, UserPlus } from "lucide-react";
import { PageShell } from "@/components/layout/PageShell";
import { Button } from "@/components/ui/Button";
import { Card, CardBody, CardHeader, CardTitle } from "@/components/ui/Card";
import { DataTable, type DataTableColumn } from "@/components/ui/DataTable";
import {
  ApiError,
  inviteUser,
  listUsers,
  resendInvitation,
  revokeInvitation,
  updateUser,
} from "@/lib/api";
import { ROLE_LABELS, type Me, type Role, type UserRecord } from "@/lib/types";

const ROLES: Role[] = ["admin", "finance", "executive"];

const inputClass =
  "rounded-md border border-border-strong bg-surface px-3 py-2 text-sm text-text-primary outline-none focus:border-brand";

export default function UsersPage() {
  return <PageShell requires="manage_users">{(me) => <UserManagement me={me} />}</PageShell>;
}

function formatDate(value: string | null): string {
  if (!value) return "—";
  return new Date(value).toLocaleDateString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}

function errorText(err: unknown): string {
  return err instanceof ApiError ? err.message : "Something went wrong. Try again.";
}

function UserManagement({ me }: { me: Me }) {
  const [users, setUsers] = useState<UserRecord[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [link, setLink] = useState<{ email: string; url: string } | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      setUsers(await listUsers());
    } catch (err) {
      setError(errorText(err));
    }
  }, []);

  useEffect(() => {
    // Initial load; setState happens after the request resolves.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void refresh();
  }, [refresh]);

  async function run(id: string, action: () => Promise<void>) {
    setBusyId(id);
    setError(null);
    setNotice(null);
    try {
      await action();
      await refresh();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusyId(null);
    }
  }

  const columns: DataTableColumn<UserRecord>[] = [
    {
      key: "user",
      header: "User",
      render: (u) => (
        <div className="leading-tight">
          <div className="font-medium text-text-primary">
            {u.display_name ?? u.email}
            {u.is_self && <span className="ml-1.5 text-xs text-text-muted">(you)</span>}
          </div>
          {u.display_name && <div className="text-xs text-text-muted">{u.email}</div>}
        </div>
      ),
    },
    {
      key: "role",
      header: "Role",
      render: (u) => (
        <select
          aria-label={`Role for ${u.email}`}
          value={u.role}
          disabled={busyId === u.id}
          onChange={(e) => {
            const role = e.target.value as Role;
            void run(u.id, async () => {
              await updateUser(u.id, { role });
              setNotice(`${u.email} is now ${ROLE_LABELS[role]}.`);
            });
          }}
          className={clsx(inputClass, "py-1.5")}
        >
          {ROLES.map((r) => (
            <option key={r} value={r}>
              {ROLE_LABELS[r]}
            </option>
          ))}
        </select>
      ),
    },
    { key: "status", header: "Status", render: (u) => <StatusBadge user={u} /> },
    { key: "last", header: "Last sign-in", render: (u) => formatDate(u.last_sign_in_at) },
    {
      key: "actions",
      header: "",
      align: "right",
      render: (u) => (
        <div className="flex justify-end gap-1">
          {busyId === u.id && <Loader2 size={15} className="my-auto animate-spin text-text-muted" />}
          {u.status === "invited" && (
            <>
              <Button
                variant="ghost"
                disabled={busyId === u.id}
                onClick={() =>
                  run(u.id, async () => {
                    const result = await resendInvitation(u.id);
                    setLink({ email: u.email, url: result.invitation_url });
                  })
                }
              >
                New link
              </Button>
              <Button
                variant="ghost"
                disabled={busyId === u.id}
                onClick={() => {
                  if (!window.confirm(`Revoke the invitation for ${u.email}?`)) return;
                  void run(u.id, async () => {
                    await revokeInvitation(u.id);
                    setNotice(`Invitation for ${u.email} revoked.`);
                  });
                }}
              >
                Revoke
              </Button>
            </>
          )}
          {u.status === "active" && (
            <Button
              variant="ghost"
              disabled={busyId === u.id}
              onClick={() => {
                const who = u.is_self ? "your own account" : u.email;
                if (!window.confirm(`Deactivate ${who}? They lose access immediately.`)) return;
                void run(u.id, async () => {
                  const result = await updateUser(u.id, { status: "deactivated" });
                  setNotice(result.warnings[0] ?? `${u.email} has been deactivated.`);
                });
              }}
            >
              Deactivate
            </Button>
          )}
          {u.status === "deactivated" && (
            <Button
              variant="ghost"
              disabled={busyId === u.id}
              onClick={() =>
                run(u.id, async () => {
                  await updateUser(u.id, { status: "active" });
                  setNotice(`${u.email} can sign in again.`);
                })
              }
            >
              Reactivate
            </Button>
          )}
        </div>
      ),
    },
  ];

  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-xl font-semibold text-text-primary">Users</h1>
        <p className="mt-1 text-sm text-text-secondary">
          People with access to {me.jurisdiction.name}. Administrators manage users;
          Finance / AP Staff upload data and see detailed records; Executives see
          dashboards and summaries.
        </p>
      </div>

      <InviteForm
        onInvited={async (email, url) => {
          setLink({ email, url });
          setNotice(null);
          setError(null);
          await refresh();
        }}
      />

      {link && <InvitationLink email={link.email} url={link.url} onDismiss={() => setLink(null)} />}

      {error && (
        <div className="flex items-start gap-2 rounded-md bg-status-critical-soft px-3 py-2.5 text-sm text-status-critical">
          <TriangleAlert size={16} className="mt-0.5 shrink-0" />
          <span>{error}</span>
        </div>
      )}
      {notice && (
        <div className="rounded-md bg-brand-soft px-3 py-2.5 text-sm text-text-secondary">{notice}</div>
      )}

      <Card>
        <CardHeader>
          <CardTitle>Jurisdiction users</CardTitle>
        </CardHeader>
        {users === null ? (
          <div className="flex justify-center py-10 text-text-muted">
            <Loader2 size={18} className="animate-spin" />
          </div>
        ) : (
          <DataTable columns={columns} rows={users} getRowKey={(u) => u.id} emptyMessage="No users yet." />
        )}
      </Card>
    </div>
  );
}

function StatusBadge({ user }: { user: UserRecord }) {
  const expired =
    user.status === "invited" &&
    user.invitation_expires_at !== null &&
    new Date(user.invitation_expires_at) < new Date();
  const label = expired
    ? "Invitation expired"
    : { invited: "Invited", active: "Active", deactivated: "Deactivated" }[user.status];
  const tone = expired || user.status === "deactivated"
    ? "bg-status-critical-soft text-status-critical"
    : user.status === "invited"
      ? "bg-status-warning-soft text-text-secondary"
      : "bg-status-good-soft text-status-good";
  return (
    <span className={clsx("inline-flex rounded-full px-2 py-0.5 text-xs font-medium", tone)}>
      {label}
    </span>
  );
}

function InviteForm({ onInvited }: { onInvited: (email: string, url: string) => Promise<void> }) {
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [role, setRole] = useState<Role>("finance");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      const result = await inviteUser(email, role, name);
      setEmail("");
      setName("");
      await onInvited(result.user.email, result.invitation_url);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Invite a user</CardTitle>
      </CardHeader>
      <CardBody>
        <form onSubmit={handleSubmit} className="flex flex-col gap-3 md:flex-row md:items-end">
          <label className="flex flex-1 flex-col gap-1.5 text-xs font-medium text-text-secondary">
            Email
            <input
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="name@agency.gov"
              className={inputClass}
            />
          </label>
          <label className="flex flex-1 flex-col gap-1.5 text-xs font-medium text-text-secondary">
            Name (optional)
            <input
              value={name}
              maxLength={200}
              onChange={(e) => setName(e.target.value)}
              className={inputClass}
            />
          </label>
          <label className="flex flex-col gap-1.5 text-xs font-medium text-text-secondary">
            Role
            <select value={role} onChange={(e) => setRole(e.target.value as Role)} className={inputClass}>
              {ROLES.map((r) => (
                <option key={r} value={r}>
                  {ROLE_LABELS[r]}
                </option>
              ))}
            </select>
          </label>
          <Button type="submit" disabled={submitting}>
            {submitting ? <Loader2 size={15} className="animate-spin" /> : <UserPlus size={15} />}
            Send invitation
          </Button>
        </form>
        {error && <p className="mt-3 text-sm text-status-critical">{error}</p>}
      </CardBody>
    </Card>
  );
}

function InvitationLink({ email, url, onDismiss }: { email: string; url: string; onDismiss: () => void }) {
  const [copied, setCopied] = useState(false);
  return (
    <Card className="border-brand">
      <CardBody className="flex flex-col gap-3">
        <p className="text-sm text-text-secondary">
          Send this single-use link to <span className="font-medium">{email}</span>. They
          choose a password, then set up multi-factor authentication at first sign-in.
          The link is shown only now; use <span className="font-medium">New link</span>{" "}
          if it is lost.
        </p>
        <div className="flex gap-2">
          <input readOnly value={url} className={clsx(inputClass, "flex-1 font-mono text-xs")} />
          <Button
            variant="secondary"
            onClick={async () => {
              await navigator.clipboard.writeText(url);
              setCopied(true);
            }}
          >
            {copied ? <Check size={15} /> : <Copy size={15} />}
            {copied ? "Copied" : "Copy"}
          </Button>
          <Button variant="ghost" onClick={onDismiss}>
            Done
          </Button>
        </div>
      </CardBody>
    </Card>
  );
}
