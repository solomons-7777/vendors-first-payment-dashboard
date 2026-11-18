"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { ApiError, getMe } from "./api";
import type { Me } from "./types";

// One /api/me request per page load, shared by every component that asks.
let pending: Promise<Me> | null = null;

export function useCurrentUser(): { me: Me | null; error: ApiError | null } {
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);
  const [error, setError] = useState<ApiError | null>(null);

  useEffect(() => {
    let cancelled = false;
    pending ??= getMe();
    pending.then(
      (value) => {
        if (!cancelled) setMe(value);
      },
      (err: unknown) => {
        pending = null;
        if (cancelled) return;
        const apiError =
          err instanceof ApiError ? err : new ApiError("Something went wrong.", 0);
        if (apiError.status === 403) {
          router.replace(`/access-denied?reason=${encodeURIComponent(apiError.code ?? "")}`);
          return;
        }
        setError(apiError);
      }
    );
    return () => {
      cancelled = true;
    };
  }, [router]);

  return { me, error };
}
