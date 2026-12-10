"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { FileSpreadsheet, History, Loader2, TriangleAlert } from "lucide-react";
import { PageShell } from "@/components/layout/PageShell";
import { Tabs, type TabItem } from "@/components/dashboard/Tabs";
import { ExecutiveSummaryTab } from "@/components/dashboard/tabs/ExecutiveSummaryTab";
import { RiskRankingsTab } from "@/components/dashboard/tabs/RiskRankingsTab";
import { FeatureImportanceTab } from "@/components/dashboard/tabs/FeatureImportanceTab";
import { AgencyProgramRiskTab } from "@/components/dashboard/tabs/AgencyProgramRiskTab";
import { VendorImpactTab } from "@/components/dashboard/tabs/VendorImpactTab";
import { Card, CardBody } from "@/components/ui/Card";
import { ApiError, getDashboard, getUploadResult } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import type { DashboardResponse, Me } from "@/lib/types";

/** `uploadId` reopens an earlier completed upload; without it the
 * dashboard shows the jurisdiction's most recent completed upload. */
export function DashboardView({ uploadId }: { uploadId?: string }) {
  return <PageShell>{(me) => <Dashboard me={me} uploadId={uploadId} />}</PageShell>;
}

function Dashboard({ me, uploadId }: { me: Me; uploadId?: string }) {
  const [data, setData] = useState<DashboardResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  // Executives cannot open individual uploads, only the current dataset.
  const requested = uploadId && me.permissions.upload_data ? uploadId : undefined;

  useEffect(() => {
    let cancelled = false;
    (requested ? getUploadResult(requested) : getDashboard())
      .then((response) => !cancelled && setData(response))
      .catch(
        (err) =>
          !cancelled &&
          setError(err instanceof ApiError ? err.message : "Could not load the dashboard.")
      );
    return () => {
      cancelled = true;
    };
  }, [requested]);

  if (error) {
    return (
      <Card className="mx-auto max-w-lg">
        <CardBody className="flex items-start gap-3 text-sm text-text-secondary">
          <TriangleAlert size={18} className="mt-0.5 shrink-0 text-status-critical" />
          <span>
            {error}{" "}
            {requested && (
              <Link href="/dashboard" className="font-medium text-brand hover:text-brand-strong">
                Show the current dataset
              </Link>
            )}
          </span>
        </CardBody>
      </Card>
    );
  }

  if (!data) {
    return (
      <div className="flex justify-center py-20 text-text-muted">
        <Loader2 size={20} className="animate-spin" />
      </div>
    );
  }

  const { upload, result } = data;
  if (!upload || !result) {
    return (
      <Card className="mx-auto max-w-lg">
        <CardBody className="flex flex-col items-center gap-3 py-10 text-center">
          <FileSpreadsheet size={28} className="text-text-muted" />
          <h1 className="text-base font-semibold text-text-primary">No dataset yet</h1>
          {me.permissions.upload_data ? (
            <>
              <p className="text-sm text-text-secondary">
                Upload your jurisdiction&apos;s workbook to populate the dashboard.
                Everyone in {me.jurisdiction.name} will see the results.
              </p>
              <Link href="/upload" className="text-sm font-medium text-brand hover:text-brand-strong">
                Upload data
              </Link>
            </>
          ) : (
            <p className="text-sm text-text-secondary">
              Results appear here once your jurisdiction&apos;s Finance or AP staff
              upload a dataset.
            </p>
          )}
        </CardBody>
      </Card>
    );
  }

  const riskRows = result["Invoice Risk Rankings"];
  const tabs: TabItem[] = [
    {
      key: "executive-summary",
      label: "Executive Summary",
      content: (
        <ExecutiveSummaryTab
          portfolio={result["Portfolio Summary"]}
          counties={result["Executive Summary"]}
          metrics={result._metrics}
        />
      ),
    },
    // Transaction-level records: the backend sends them only to
    // Administrators and Finance / AP Staff.
    ...(me.permissions.view_details && riskRows
      ? [
          {
            key: "risk-rankings",
            label: "High Risk Transactions",
            content: <RiskRankingsTab rows={riskRows} />,
          },
        ]
      : []),
    {
      key: "agency-risk",
      label: "Agency & Program Risk",
      content: (
        <AgencyProgramRiskTab
          agencies={result["Agency & Program Risk"]}
          programs={result["Program Risk"]}
        />
      ),
    },
    {
      key: "vendor-impact",
      label: "Vendor Impact",
      content: <VendorImpactTab rows={result["Vendor Impact"]} />,
    },
    {
      key: "feature-importance",
      label: "Feature Importance",
      section: "insights",
      content: <FeatureImportanceTab rows={result["Feature Importance"]} />,
    },
  ];

  return (
    <>
      {!upload.is_current && (
        <div className="mb-4 flex flex-wrap items-center gap-2 rounded-md bg-status-warning-soft px-4 py-2.5 text-sm text-status-warning">
          <History size={16} className="shrink-0" />
          <span>
            You are viewing an earlier upload. Everyone else sees the most recent
            completed dataset.
          </span>
          <Link href="/dashboard" className="font-medium underline">
            Show the current dataset
          </Link>
        </div>
      )}
      <div className="mb-6 flex flex-wrap items-baseline justify-between gap-2">
        <div>
          <h1 className="text-xl font-semibold text-text-primary">Dashboard</h1>
          <p className="mt-1 text-sm text-text-secondary">
            Source: <span className="font-medium">{upload.file_name}</span> · uploaded by{" "}
            {upload.uploaded_by.name} on {formatDateTime(upload.created_at)}
          </p>
        </div>
        {me.permissions.upload_data && (
          <Link href="/upload" className="text-sm font-medium text-brand hover:text-brand-strong">
            Upload history
          </Link>
        )}
      </div>
      <Tabs items={tabs} />
    </>
  );
}
