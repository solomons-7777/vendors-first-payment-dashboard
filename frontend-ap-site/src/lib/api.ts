import type {
  DashboardResponse,
  Invitation,
  Me,
  Role,
  UploadDetail,
  UploadRequirements,
  UploadSummary,
  UserRecord,
  UserUpdateResult,
} from "./types";

// All calls are same-origin: /api/* is the Next.js proxy, which attaches the
// access token server-side. The browser never chooses a jurisdiction.

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly code?: string
  ) {
    super(message);
  }
}

function messageFrom(detail: unknown, status: number): { message: string; code?: string } {
  if (typeof detail === "string") return { message: detail };
  if (detail && typeof detail === "object" && "message" in detail) {
    const d = detail as { message: string; code?: string };
    return { message: d.message, code: d.code };
  }
  if (Array.isArray(detail)) return { message: "Check the form fields and try again." };
  return { message: `Request failed with status ${status}.` };
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, { credentials: "same-origin", ...init });
  } catch {
    throw new ApiError(
      "Could not reach the portal. Check your connection and try again.",
      0
    );
  }

  if (response.status === 401) {
    const returnTo = window.location.pathname;
    // /auth/login is a server redirect to Auth0, not a Next.js page, so it
    // needs a full navigation.
    // eslint-disable-next-line @next/next/no-location-assign-relative-destination
    window.location.assign(`/auth/login?returnTo=${encodeURIComponent(returnTo)}`);
    throw new ApiError("Your session has ended. Redirecting to sign in…", 401, "unauthenticated");
  }

  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const { message, code } = messageFrom(body?.detail, response.status);
    throw new ApiError(message, response.status, code);
  }

  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

function json(method: string, body: unknown): RequestInit {
  return {
    method,
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  };
}

export const getMe = () => request<Me>("/api/me");

export const getDashboard = () => request<DashboardResponse>("/api/dashboard");

export const getUploadRequirements = () =>
  request<UploadRequirements>("/api/uploads/requirements");

export function createUpload(file: File): Promise<UploadDetail> {
  const formData = new FormData();
  formData.append("file", file);
  return request<UploadDetail>("/api/uploads", { method: "POST", body: formData });
}

export const listUploads = (includeArchived = false) =>
  request<UploadSummary[]>(`/api/uploads${includeArchived ? "?include_archived=true" : ""}`);

export const getUploadResult = (id: string) =>
  request<DashboardResponse>(`/api/uploads/${encodeURIComponent(id)}/result`);

export const archiveUpload = (id: string) =>
  request<UploadDetail>(`/api/uploads/${encodeURIComponent(id)}/archive`, { method: "POST" });

/** Download links are plain same-origin GETs through the proxy. */
export const uploadFileUrls = (id: string) => ({
  source: `/api/uploads/${encodeURIComponent(id)}/source`,
  errors: `/api/uploads/${encodeURIComponent(id)}/errors`,
});
export const TEMPLATE_URL = "/api/uploads/template";

export const listUsers = () => request<UserRecord[]>("/api/admin/users");

export const inviteUser = (email: string, role: Role, displayName: string) =>
  request<Invitation>(
    "/api/admin/users",
    json("POST", { email, role, display_name: displayName || null })
  );

export const updateUser = (
  id: string,
  changes: { role?: Role; status?: "active" | "deactivated" }
) => request<UserUpdateResult>(`/api/admin/users/${encodeURIComponent(id)}`, json("PATCH", changes));

export const resendInvitation = (id: string) =>
  request<Invitation>(`/api/admin/users/${encodeURIComponent(id)}/resend-invitation`, {
    method: "POST",
  });

export const revokeInvitation = (id: string) =>
  request<void>(`/api/admin/users/${encodeURIComponent(id)}/revoke-invitation`, {
    method: "POST",
  });
