"use client";

import Link from "next/link";
import { FileSpreadsheet } from "lucide-react";
import { PageShell } from "@/components/layout/PageShell";
import { Tabs, type TabItem } from "@/components/dashboard/Tabs";
import { ExecutiveSummaryTab } from "@/components/dashboard/tabs/ExecutiveSummaryTab";
import { RiskRankingsTab } from "@/components/dashboard/tabs/RiskRankingsTab";
import { FeatureImportanceTab } from "@/components/dashboard/tabs/FeatureImportanceTab";
import { AgencyProgramRiskTab } from "@/components/dashboard/tabs/AgencyProgramRiskTab";
import { VendorImpactTab } from "@/components/dashboard/tabs/VendorImpactTab";
import { Card, CardBody } from "@/components/ui/Card";
import { getWorkbook, getWorkbookFilename } from "@/lib/workbook-store";
import type { Me } from "@/lib/types";

export default function DashboardPage() {
  return <PageShell>{(me) => <Dashboard me={me} />}</PageShell>;
}

function Dashboard({ me }: { me: Me }) {
  const workbook = getWorkbook();
  const filename = getWorkbookFilename();

  if (!workbook) {
    return (
      <Card className="mx-auto max-w-lg">
        <CardBody className="flex flex-col items-center gap-3 py-10 text-center">
          <FileSpreadsheet size={28} className="text-text-muted" />
          <h1 className="text-base font-semibold text-text-primary">No dataset loaded</h1>
          {me.permissions.upload_data ? (
            <>
              <p className="text-sm text-text-secondary">
                Upload your jurisdiction&apos;s workbook to populate the dashboard.
              </p>
              <Link href="/upload" className="text-sm font-medium text-brand hover:text-brand-strong">
                Upload data
              </Link>
            </>
          ) : (
            <p className="text-sm text-text-secondary">
              Results appear here once your jurisdiction&apos;s Finance or AP staff
              share an analysis. Saved results for every role arrive with the data
              management release.
            </p>
          )}
        </CardBody>
      </Card>
    );
  }

  const tabs: TabItem[] = [
    {
      key: "executive-summary",
      label: "Executive Summary",
      content: (
        <ExecutiveSummaryTab
          summary={workbook["Executive Summary"]}
          riskRows={workbook["Invoice Risk Rankings"]}
          metrics={workbook._metrics}
        />
      ),
    },
    // Transaction-level records: Administrators and Finance / AP Staff only.
    ...(me.permissions.view_details
      ? [
          {
            key: "risk-rankings",
            label: "High Risk Transactions",
            content: <RiskRankingsTab rows={workbook["Invoice Risk Rankings"]} />,
          },
        ]
      : []),
    {
      key: "agency-risk",
      label: "Agency & Program Risk",
      content: (
        <AgencyProgramRiskTab
          agencies={workbook["Agency & Program Risk"]}
          programs={workbook["Program Risk"]}
        />
      ),
    },
    {
      key: "vendor-impact",
      label: "Vendor Impact",
      content: <VendorImpactTab rows={workbook["Invoice Risk Rankings"]} />,
    },
    {
      key: "feature-importance",
      label: "Feature Importance",
      section: "insights",
      content: <FeatureImportanceTab rows={workbook["Feature Importance"]} />,
    },
  ];

  return (
    <>
      <div className="mb-6 flex items-baseline justify-between">
        <div>
          <h1 className="text-xl font-semibold text-text-primary">Dashboard</h1>
          {filename && (
            <p className="mt-1 text-sm text-text-secondary">
              Source: <span className="font-medium">{filename}</span>
            </p>
          )}
        </div>
        {me.permissions.upload_data && (
          <Link href="/upload" className="text-sm font-medium text-brand hover:text-brand-strong">
            Upload a different file
          </Link>
        )}
      </div>
      <Tabs items={tabs} />
    </>
  );
}
