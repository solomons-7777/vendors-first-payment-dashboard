"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import clsx from "clsx";
import {
  CheckCircle2,
  Download,
  FileWarning,
  Info,
  Loader2,
  TriangleAlert,
  XCircle,
} from "lucide-react";
import { PageShell } from "@/components/layout/PageShell";
import { FileDropzone } from "@/components/upload/FileDropzone";
import { Button } from "@/components/ui/Button";
import { Card, CardBody, CardHeader, CardTitle } from "@/components/ui/Card";
import { DataTable, type DataTableColumn } from "@/components/ui/DataTable";
import {
  ApiError,
  archiveUpload,
  createUpload,
  getUploadRequirements,
  listUploads,
  TEMPLATE_URL,
  uploadFileUrls,
} from "@/lib/api";
import { formatBytes, formatDateTime, formatNumber } from "@/lib/format";
import type {
  Me,
  UploadDetail,
  UploadRequirements,
  UploadStatus,
  UploadSummary,
} from "@/lib/types";

export default function UploadPage() {
  return <PageShell requires="upload_data">{(me) => <DataManagement me={me} />}</PageShell>;
}

function errorText(err: unknown): string {
  return err instanceof ApiError ? err.message : "Something went wrong. Try again.";
}

function DataManagement({ me }: { me: Me }) {
  const [requirements, setRequirements] = useState<UploadRequirements | null>(null);
  const [history, setHistory] = useState<UploadSummary[] | null>(null);
  const [showArchived, setShowArchived] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [latest, setLatest] = useState<UploadDetail | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      setHistory(await listUploads(showArchived));
    } catch (err) {
      setError(errorText(err));
    }
  }, [showArchived]);

  useEffect(() => {
    // Loads on mount and when the archived filter changes; setState runs
    // after the request resolves.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void refresh();
  }, [refresh]);

  useEffect(() => {
    getUploadRequirements()
      .then(setRequirements)
      .catch((err) => setError(errorText(err)));
  }, []);

  async function archive(upload: UploadSummary) {
    const warning = upload.is_current
      ? " It is the current dataset: the dashboard will go back to the previous completed upload."
      : "";
    if (!window.confirm(`Archive ${upload.file_name}?${warning} Its record and files are kept.`)) return;
    setBusyId(upload.id);
    setError(null);
    try {
      await archiveUpload(upload.id);
      if (latest?.id === upload.id) setLatest(null);
      await refresh();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-xl font-semibold text-text-primary">Data uploads</h1>
        <p className="mt-1 text-sm text-text-secondary">
          Upload {me.jurisdiction.name}&apos;s payment workbook. Each file is checked
          completely before anything is imported; the dashboard shows the most recent
          upload that passed.
        </p>
      </div>

      {error && (
        <div className="flex items-start gap-2 rounded-md bg-status-critical-soft px-3 py-2.5 text-sm text-status-critical">
          <TriangleAlert size={16} className="mt-0.5 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-5">
        <div className="lg:col-span-3">
          <UploadForm
            maxBytes={requirements?.max_file_bytes}
            onUploaded={(detail) => {
              setLatest(detail);
              void refresh();
            }}
          />
          {latest && <UploadOutcome upload={latest} />}
        </div>
        <div className="lg:col-span-2">
          <Requirements requirements={requirements} />
        </div>
      </div>

      <Card>
        <CardHeader className="flex flex-wrap items-center justify-between gap-3">
          <CardTitle>Upload history</CardTitle>
          <label className="flex items-center gap-2 text-sm text-text-secondary">
            <input
              type="checkbox"
              checked={showArchived}
              onChange={(e) => setShowArchived(e.target.checked)}
            />
            Show archived
          </label>
        </CardHeader>
        {history === null ? (
          <div className="flex justify-center py-10 text-text-muted">
            <Loader2 size={18} className="animate-spin" />
          </div>
        ) : (
          <HistoryTable
            rows={history}
            canArchive={me.role === "admin"}
            busyId={busyId}
            onArchive={archive}
          />
        )}
      </Card>
    </div>
  );
}

// ------------------------------------------------------------ the form

function UploadForm({
  maxBytes,
  onUploaded,
}: {
  maxBytes?: number;
  onUploaded: (upload: UploadDetail) => void;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [isUploading, setIsUploading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleUpload() {
    if (!file) return;
    if (maxBytes && file.size > maxBytes) {
      setError(`The file is larger than ${formatBytes(maxBytes)}.`);
      return;
    }
    setIsUploading(true);
    setError(null);
    try {
      onUploaded(await createUpload(file));
      setFile(null);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setIsUploading(false);
    }
  }

  return (
    <Card>
      <CardBody className="flex flex-col gap-4">
        <FileDropzone
          onFileSelected={(f) => {
            setFile(f);
            setError(null);
          }}
          selectedFile={file}
          disabled={isUploading}
        />
        {error && (
          <div className="flex items-start gap-2 rounded-md bg-status-critical-soft px-3 py-2.5 text-sm text-status-critical">
            <TriangleAlert size={16} className="mt-0.5 shrink-0" />
            <span>{error}</span>
          </div>
        )}
        <Button onClick={handleUpload} disabled={!file || isUploading} className="w-full">
          {isUploading && <Loader2 size={15} className="animate-spin" />}
          {isUploading ? "Checking the file and running the analysis…" : "Upload and analyze"}
        </Button>
      </CardBody>
    </Card>
  );
}

// ------------------------------------------------------ the last result

function UploadOutcome({ upload }: { upload: UploadDetail }) {
  const urls = uploadFileUrls(upload.id);
  const errors = upload.issue_preview.filter((i) => i.severity === "error");
  const warnings = upload.issue_preview.filter((i) => i.severity === "warning");

  const heading = {
    completed: {
      icon: <CheckCircle2 size={18} className="text-status-good" />,
      title: "Upload complete",
      text: `${formatNumber(upload.total_rows)} rows imported. The dashboard now shows this dataset.`,
    },
    rejected: {
      icon: <XCircle size={18} className="text-status-critical" />,
      title: "File rejected: nothing was imported",
      text: `${formatNumber(upload.error_count)} problem${upload.error_count === 1 ? "" : "s"} found${
        upload.failed_rows ? ` in ${formatNumber(upload.failed_rows)} of ${formatNumber(upload.total_rows)} rows` : ""
      }. Fix ${upload.error_count === 1 ? "it" : "them"} in the workbook and upload it again. The dashboard has not changed.`,
    },
    failed: {
      icon: <TriangleAlert size={18} className="text-status-critical" />,
      title: "Upload failed",
      text: `Something went wrong on our side and nothing was imported. Try again, or contact support with reference ${upload.failure_reference}.`,
    },
    validating: { icon: <Loader2 size={18} className="animate-spin" />, title: "Checking the file", text: "" },
    processing: { icon: <Loader2 size={18} className="animate-spin" />, title: "Running the analysis", text: "" },
  }[upload.status];

  return (
    <Card className="mt-4">
      <CardBody className="flex flex-col gap-3">
        <div className="flex items-start gap-3">
          <span className="mt-0.5 shrink-0">{heading.icon}</span>
          <div>
            <div className="text-sm font-semibold text-text-primary">{heading.title}</div>
            <p className="mt-0.5 text-sm text-text-secondary">{heading.text}</p>
          </div>
        </div>

        {upload.same_file_uploaded_before && (
          <p className="flex items-start gap-2 rounded-md bg-surface-sunken px-3 py-2 text-xs text-text-secondary">
            <Info size={14} className="mt-0.5 shrink-0" />
            This exact file was already uploaded on{" "}
            {formatDateTime(upload.same_file_uploaded_before.created_at)} as{" "}
            {upload.same_file_uploaded_before.file_name}.
          </p>
        )}

        {errors.length > 0 && (
          <IssueList title="Problems to fix" tone="critical" issues={errors.map((i) => i.message)}
            more={upload.error_count - errors.length} />
        )}
        {warnings.length > 0 && (
          <IssueList title="Warnings (not blocking)" tone="warning" issues={warnings.map((i) => i.message)}
            more={upload.warning_count - warnings.length} />
        )}

        <div className="flex flex-wrap gap-2">
          {upload.status === "completed" && (
            <Link
              href="/dashboard"
              className="inline-flex items-center gap-2 rounded-md bg-brand px-4 py-2 text-sm font-medium text-white hover:bg-brand-strong"
            >
              View dashboard
            </Link>
          )}
          {upload.has_error_report && (
            <a
              href={urls.errors}
              className="inline-flex items-center gap-2 rounded-md border border-border-strong px-4 py-2 text-sm font-medium text-text-primary hover:bg-surface-sunken"
            >
              <FileWarning size={15} />
              Download full report (CSV)
            </a>
          )}
        </div>
      </CardBody>
    </Card>
  );
}

function IssueList({
  title,
  issues,
  more,
  tone,
}: {
  title: string;
  issues: string[];
  more: number;
  tone: "critical" | "warning";
}) {
  return (
    <div
      className={clsx(
        "rounded-md px-3 py-2.5 text-sm",
        tone === "critical" ? "bg-status-critical-soft" : "bg-status-warning-soft"
      )}
    >
      <div
        className={clsx(
          "mb-1 font-medium",
          tone === "critical" ? "text-status-critical" : "text-status-warning"
        )}
      >
        {title}
      </div>
      <ul className="list-disc space-y-0.5 pl-5 text-text-primary">
        {issues.map((message, index) => (
          <li key={index}>{message}</li>
        ))}
      </ul>
      {more > 0 && (
        <p className="mt-1 text-xs text-text-secondary">
          …and {formatNumber(more)} more in the full report.
        </p>
      )}
    </div>
  );
}

// -------------------------------------------------------- requirements

function Requirements({ requirements }: { requirements: UploadRequirements | null }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>File requirements</CardTitle>
      </CardHeader>
      <CardBody className="flex flex-col gap-3 text-sm text-text-secondary">
        {requirements ? (
          <>
            <ul className="list-disc space-y-1 pl-5">
              <li>Excel workbook (.xlsx), up to {formatBytes(requirements.max_file_bytes)}.</li>
              <li>
                Data on a sheet named <span className="font-medium text-text-primary">{requirements.sheet_name}</span>,
                one payment per row.
              </li>
              <li>
                {formatNumber(requirements.min_rows)} to {formatNumber(requirements.max_rows)} rows.
              </li>
              <li>All {requirements.columns.length} columns are required, in any order. Every cell must be filled in.</li>
            </ul>
            <details className="rounded-md border border-border-strong">
              <summary className="cursor-pointer px-3 py-2 font-medium text-text-primary">
                Required columns
              </summary>
              <dl className="divide-y divide-border-strong border-t border-border-strong">
                {requirements.columns.map((column) => (
                  <div key={column.name} className="px-3 py-1.5">
                    <dt className="font-medium text-text-primary">
                      {column.name}{" "}
                      <span className="text-xs font-normal text-text-muted">
                        {column.type === "number" ? "number" : "text"}
                      </span>
                    </dt>
                    <dd className="text-xs">{column.description}</dd>
                  </div>
                ))}
              </dl>
            </details>
          </>
        ) : (
          <Loader2 size={16} className="animate-spin text-text-muted" />
        )}
        <a
          href={TEMPLATE_URL}
          className="inline-flex items-center justify-center gap-2 rounded-md border border-border-strong px-4 py-2 text-sm font-medium text-text-primary hover:bg-surface-sunken"
        >
          <Download size={15} />
          Download template
        </a>
      </CardBody>
    </Card>
  );
}

// ------------------------------------------------------------- history

const STATUS_STYLE: Record<UploadStatus, { label: string; className: string }> = {
  completed: { label: "Completed", className: "bg-status-good-soft text-status-good" },
  rejected: { label: "Rejected", className: "bg-status-critical-soft text-status-critical" },
  failed: { label: "Failed", className: "bg-status-critical-soft text-status-critical" },
  validating: { label: "Validating", className: "bg-surface-sunken text-text-secondary" },
  processing: { label: "Processing", className: "bg-surface-sunken text-text-secondary" },
};

function StatusBadge({ upload }: { upload: UploadSummary }) {
  const style = STATUS_STYLE[upload.status];
  return (
    <span className="flex flex-wrap items-center gap-1">
      <span className={clsx("rounded px-2 py-0.5 text-xs font-medium", style.className)}>
        {style.label}
      </span>
      {upload.is_current && (
        <span className="rounded bg-brand-soft px-2 py-0.5 text-xs font-medium text-brand">
          On dashboard
        </span>
      )}
      {upload.archived_at && (
        <span className="rounded bg-surface-sunken px-2 py-0.5 text-xs font-medium text-text-muted">
          Archived
        </span>
      )}
    </span>
  );
}

const actionClass = "rounded-md px-2 py-1 text-sm font-medium text-brand hover:bg-surface-sunken";

function HistoryTable({
  rows,
  canArchive,
  busyId,
  onArchive,
}: {
  rows: UploadSummary[];
  canArchive: boolean;
  busyId: string | null;
  onArchive: (upload: UploadSummary) => void;
}) {
  const columns: DataTableColumn<UploadSummary>[] = [
    {
      key: "file",
      header: "File",
      render: (u) => <span className="font-medium text-text-primary">{u.file_name}</span>,
    },
    {
      key: "when",
      header: "Uploaded",
      render: (u) => (
        <div className="leading-tight">
          <div className="whitespace-nowrap">{formatDateTime(u.created_at)}</div>
          <div className="text-xs text-text-muted">{u.uploaded_by.name}</div>
        </div>
      ),
    },
    { key: "status", header: "Status", render: (u) => <StatusBadge upload={u} /> },
    { key: "total", header: "Rows", align: "right", render: (u) => formatNumber(u.total_rows) },
    { key: "ok", header: "Valid", align: "right", render: (u) => formatNumber(u.successful_rows) },
    {
      key: "failed",
      header: "Failed",
      align: "right",
      render: (u) => (
        <span className={u.failed_rows ? "font-medium text-status-critical" : undefined}>
          {formatNumber(u.failed_rows)}
        </span>
      ),
    },
    {
      key: "actions",
      header: "",
      align: "right",
      render: (u) => {
        const urls = uploadFileUrls(u.id);
        return (
          <div className="flex justify-end gap-1 whitespace-nowrap">
            {busyId === u.id && <Loader2 size={15} className="my-auto animate-spin text-text-muted" />}
            {u.has_result && (
              <Link href={u.is_current ? "/dashboard" : `/dashboard?upload=${u.id}`} className={actionClass}>
                Open
              </Link>
            )}
            <a href={urls.source} className={actionClass}>
              Source
            </a>
            {u.has_error_report && (
              <a href={urls.errors} className={actionClass}>
                {u.status === "rejected" ? "Errors" : "Warnings"}
              </a>
            )}
            {canArchive && !u.archived_at && !["validating", "processing"].includes(u.status) && (
              <button
                type="button"
                disabled={busyId === u.id}
                onClick={() => onArchive(u)}
                className="rounded-md px-2 py-1 text-sm font-medium text-text-secondary hover:bg-surface-sunken disabled:opacity-50"
              >
                Archive
              </button>
            )}
          </div>
        );
      },
    },
  ];

  return (
    <DataTable
      columns={columns}
      rows={rows}
      getRowKey={(u) => u.id}
      emptyMessage="No uploads yet. Files you upload appear here."
    />
  );
}
