export type RiskTier = "Low" | "Medium" | "High";

export interface ExecutiveSummaryRow {
  County: string;
  Transactions: number;
  Avg_Lag: number;
  Avg_Risk_Percentile: number;
  Total_Obligation: number;
  Total_Penalty: number;
}

export interface InvoiceRiskRow {
  County: string;
  Recipient: string;
  "Awarding Agency": string;
  "CFDA Program": string;
  "Obligation ($)": number;
  "Outlay ($)": number;
  Pct_Outlayed: number;
  "Processing Lag (d)": number;
  "Risk Index": number;
  "Risk Percentile": number;
  "Risk Tier": RiskTier;
  Late_Payment: number;
  Predicted_Risk: number;
  Risk_Rank: number;
  "Estimated Penalty": number;
}

export interface FeatureImportanceRow {
  Feature: string;
  Importance: number;
}

export interface AgencyRiskRow {
  "Awarding Agency": string;
  Awards: number;
  Avg_Lag: number;
  Avg_Model_Risk: number;
}

export interface ProgramRiskRow {
  "CFDA Program": string;
  Awards: number;
  Avg_Lag: number;
  Avg_Model_Risk: number;
}

export interface VendorTargetingRow {
  Recipient: string;
  Awards: number;
  Avg_Obligation: number;
  Avg_Outlay: number;
  Avg_Lag: number;
  Avg_Model_Risk: number;
  Priority_Score: number;
}

export interface Metrics {
  accuracy: number | null;
  roc_auc: number | null;
}


// ---- Identity and access (from the FastAPI /api/me and /api/admin/users)

export type Role = "admin" | "finance" | "executive";
export type MembershipStatus = "invited" | "active" | "deactivated";

export const ROLE_LABELS: Record<Role, string> = {
  admin: "Administrator",
  finance: "Finance / AP Staff",
  executive: "Executive",
};

export interface Permissions {
  upload_data: boolean;
  view_details: boolean;
  manage_users: boolean;
}

export interface Me {
  id: string;
  email: string;
  display_name: string | null;
  role: Role;
  jurisdiction: { id: string; name: string };
  permissions: Permissions;
}

export interface UserRecord {
  id: string;
  email: string;
  display_name: string | null;
  role: Role;
  status: MembershipStatus;
  invited_at: string;
  invitation_expires_at: string | null;
  accepted_at: string | null;
  last_sign_in_at: string | null;
  deactivated_at: string | null;
  is_self: boolean;
}

export interface Invitation {
  user: UserRecord;
  invitation_url: string;
}

export interface UserUpdateResult {
  user: UserRecord;
  warnings: string[];
}

// ---- Summary results (computed by the backend; every role receives these)

export interface PortfolioSummary {
  prompt_pay_days: number;
  transactions: number;
  on_time_rate: number;
  overdue_payments: number;
  overdue_outstanding: number;
  pending_payments: number;
  outstanding_balance: number;
  avg_lag: number;
  avg_risk_percentile: number;
  total_obligation: number;
  total_penalty: number;
  aging: { label: string; value: number }[];
}

export interface VendorImpactRow {
  Recipient: string;
  Payments: number;
  Overdue: number;
  Overdue_Rate: number;
  Outstanding_Balance: number;
  Total_Obligation: number;
  Avg_Lag: number;
  Max_Lag: number;
}

/** Dashboard results. Transaction rows are present only for roles that may
 * view detailed records; the backend leaves them out for Executives. */
export interface DashboardResult {
  "Portfolio Summary": PortfolioSummary;
  "Executive Summary": ExecutiveSummaryRow[];
  "Invoice Risk Rankings"?: InvoiceRiskRow[];
  "Feature Importance": FeatureImportanceRow[];
  "Agency & Program Risk": AgencyRiskRow[];
  "Program Risk": ProgramRiskRow[];
  "Vendor Targeting": VendorTargetingRow[];
  "Vendor Impact": VendorImpactRow[];
  _metrics: Metrics;
}

// ---- Uploads (from /api/uploads)

export type UploadStatus = "validating" | "rejected" | "processing" | "completed" | "failed";

export interface UploadSummary {
  id: string;
  file_name: string;
  uploaded_by: { id: string; name: string };
  created_at: string;
  completed_at: string | null;
  status: UploadStatus;
  total_rows: number | null;
  successful_rows: number | null;
  failed_rows: number | null;
  error_count: number;
  warning_count: number;
  has_error_report: boolean;
  has_result: boolean;
  archived_at: string | null;
  is_current: boolean;
}

export interface UploadIssue {
  severity: "error" | "warning";
  row: number | null;
  column: string | null;
  value: string | null;
  message: string;
}

export interface UploadDetail extends UploadSummary {
  size_bytes: number;
  template_version: string;
  issue_preview: UploadIssue[];
  failure_reference: string | null;
  same_file_uploaded_before: {
    id: string;
    file_name: string;
    created_at: string;
    status: UploadStatus;
  } | null;
}

export interface UploadRequirements {
  template_version: string;
  sheet_name: string;
  file_types: string[];
  max_file_bytes: number;
  min_rows: number;
  max_rows: number;
  columns: { name: string; type: "text" | "number"; description: string }[];
}

export interface DashboardResponse {
  upload: UploadSummary | null;
  result: DashboardResult | null;
}
