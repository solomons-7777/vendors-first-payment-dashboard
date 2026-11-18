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

export interface Workbook {
  "Executive Summary": ExecutiveSummaryRow[];
  "Invoice Risk Rankings": InvoiceRiskRow[];
  "Feature Importance": FeatureImportanceRow[];
  "Agency & Program Risk": AgencyRiskRow[];
  "Program Risk": ProgramRiskRow[];
  "Vendor Targeting": VendorTargetingRow[];
  _metrics: Metrics;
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
