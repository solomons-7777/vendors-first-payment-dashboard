"""
Analytics engine for the Government Payment Analytics Portal.

This is a refactor of the interns' Week2.py (risk model) so it can run
in-memory behind the FastAPI backend instead of as a standalone script that
reads/writes local files. The approach is Week2's: a RandomForest
late-payment classifier on the same six features, feature importance, and
vendor/county/agency/program rollups.

Where it deliberately differs from Week2:

* The forest uses 300 trees, not 500, to keep the upload responsive. On the
  sample dataset that leaves accuracy identical and moves ROC AUC by under
  0.01. Set it back to 500 if you want to match Week2's numbers exactly.
* The county rollup carries the columns the dashboard shows (obligation and
  penalty totals) instead of Week2's Avg_Model_Risk.
* Two guards Week2 didn't have: a single-class label raises PipelineError
  with an explanation, and the split drops stratification when a class has
  only one row (sklearn would otherwise raise on it).
* Estimated_Penalty is computed here rather than in the dashboard, so every
  sheet is built in one place.
* Week2's LogisticRegression comparison and ROC plot are not ported. They
  were model-selection scratch work, and the SRS asks for no new modeling.

It also fixes the schema mismatch between Week2.py's output and Week3.py's
expected input: Week2 produced snake_case columns (Processing_Lag,
Risk_Percentile, ...) but Week3 expected human-readable columns with units
(e.g. "Processing Lag (d)"). build_dashboard_workbook() below produces
sheets in the exact shape the dashboard (frontend-ap-site) expects.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.model_selection import train_test_split
from sklearn.metrics import accuracy_score, roc_auc_score

PROMPT_PAY_DAYS = 30
COST_OF_CAPITAL = 0.12


class PipelineError(ValueError):
    """Raised when the data cannot support the risk model."""


def run_risk_model(risk_df: pd.DataFrame) -> dict:
    """Same modeling approach as Week2.py: RF classifier on a median-lag
    threshold label, plus feature importance and rollups. Returns the
    enriched dataframe and model metrics.
    """
    lag_threshold = risk_df["Processing_Lag"].median()
    risk_df = risk_df.copy()
    risk_df["Late_Payment"] = (risk_df["Processing_Lag"] > lag_threshold).astype(int)

    if risk_df["Late_Payment"].nunique() < 2:
        raise PipelineError(
            "Every row falls on the same side of the median processing lag, "
            "so a late/on-time label can't be created. Upload a dataset with "
            "more variation in Processing_Lag."
        )

    X = risk_df[["County", "Awarding_Agency", "CFDA_Program", "Obligation", "Outlay", "Pct_Outlayed"]]
    y = risk_df["Late_Payment"]
    X_enc = pd.get_dummies(X, columns=["County", "Awarding_Agency", "CFDA_Program"])

    stratify = y if y.value_counts().min() >= 2 else None
    X_train, X_test, y_train, y_test = train_test_split(
        X_enc, y, test_size=0.20, random_state=42, stratify=stratify
    )

    rf = RandomForestClassifier(n_estimators=300, random_state=42, class_weight="balanced")
    rf.fit(X_train, y_train)

    preds = rf.predict(X_test)
    probs = rf.predict_proba(X_test)[:, 1]
    metrics = {
        "accuracy": round(accuracy_score(y_test, preds), 4),
        "roc_auc": round(roc_auc_score(y_test, probs), 4) if y_test.nunique() > 1 else float("nan"),
    }

    risk_df["Predicted_Risk"] = rf.predict_proba(X_enc)[:, 1]
    risk_df["Risk_Rank"] = risk_df["Predicted_Risk"].rank(ascending=False, method="dense")

    importance_df = pd.DataFrame({
        "Feature": X_enc.columns,
        "Importance": rf.feature_importances_,
    }).sort_values("Importance", ascending=False).reset_index(drop=True)

    return {"risk_df": risk_df, "importance_df": importance_df, "metrics": metrics}


def build_dashboard_workbook(raw_df: pd.DataFrame) -> dict:
    """
    Full pipeline: validated rows -> Week2 modeling -> the sheets the
    dashboard renders. raw_df comes from analytics.template.validate_workbook,
    which has already matched columns by name and checked every value, so
    nothing here guesses at missing or malformed data.

    The first four keys are the sheet names Week3.py read, in the shapes it
    expected. "Program Risk" and "Vendor Targeting" are Week2 rollups that
    Week3 had no tab for; the dashboard now shows them. Note that "Agency & Program
    Risk" keeps its Week3 name but holds agency rows only -- the program
    rows live under "Program Risk".
    """
    result = run_risk_model(raw_df)
    risk_df = result["risk_df"]
    importance_df = result["importance_df"]

    risk_df["Estimated_Penalty"] = (
        risk_df["Obligation"] * (COST_OF_CAPITAL / 365) * risk_df["Processing_Lag"]
    )

    # ---- "Invoice Risk Rankings" sheet: rename to the labels the dashboard uses
    risk_sheet = risk_df.rename(columns={
        "Awarding_Agency": "Awarding Agency",
        "CFDA_Program": "CFDA Program",
        "Obligation": "Obligation ($)",
        "Outlay": "Outlay ($)",
        "Processing_Lag": "Processing Lag (d)",
        "Risk_Index": "Risk Index",
        "Risk_Percentile": "Risk Percentile",
        "Risk_Tier": "Risk Tier",
        "Estimated_Penalty": "Estimated Penalty",
    })

    # ---- "Executive Summary" sheet: county rollup
    county_dashboard = (
        risk_sheet.groupby("County")
        .agg(
            Transactions=("County", "size"),
            Avg_Lag=("Processing Lag (d)", "mean"),
            Avg_Risk_Percentile=("Risk Percentile", "mean"),
            Total_Obligation=("Obligation ($)", "sum"),
            Total_Penalty=("Estimated Penalty", "sum"),
        )
        .sort_values("Avg_Risk_Percentile", ascending=False)
        .reset_index()
    )

    # ---- "Agency & Program Risk" sheet
    agency_dashboard = (
        risk_sheet.groupby("Awarding Agency")
        .agg(
            Awards=("Awarding Agency", "size"),
            Avg_Lag=("Processing Lag (d)", "mean"),
            Avg_Model_Risk=("Predicted_Risk", "mean"),
        )
        .sort_values("Avg_Model_Risk", ascending=False)
        .reset_index()
    )

    # ---- "Program Risk" sheet: Week2's program rollup
    program_dashboard = (
        risk_sheet.groupby("CFDA Program")
        .agg(
            Awards=("CFDA Program", "size"),
            Avg_Lag=("Processing Lag (d)", "mean"),
            Avg_Model_Risk=("Predicted_Risk", "mean"),
        )
        .sort_values("Avg_Model_Risk", ascending=False)
        .reset_index()
    )

    # ---- "Vendor Targeting" sheet: Week2's vendor rollup and Priority_Score
    vendor_dashboard = risk_sheet.groupby("Recipient").agg(
        Awards=("Recipient", "size"),
        Avg_Obligation=("Obligation ($)", "mean"),
        Avg_Outlay=("Outlay ($)", "mean"),
        Avg_Lag=("Processing Lag (d)", "mean"),
        Avg_Model_Risk=("Predicted_Risk", "mean"),
    )
    vendor_dashboard["Priority_Score"] = (
        vendor_dashboard["Avg_Model_Risk"]
        * np.log1p(vendor_dashboard["Awards"])
        * np.log1p(vendor_dashboard["Avg_Obligation"])
        * np.log1p(vendor_dashboard["Avg_Lag"])
    )
    vendor_dashboard = vendor_dashboard.sort_values(
        "Priority_Score", ascending=False
    ).reset_index()

    return {
        "Portfolio Summary": portfolio_summary(risk_sheet),
        "Executive Summary": county_dashboard,
        "Invoice Risk Rankings": risk_sheet,
        "Feature Importance": importance_df,
        "Agency & Program Risk": agency_dashboard,
        "Program Risk": program_dashboard,
        "Vendor Targeting": vendor_dashboard,
        "Vendor Impact": vendor_impact(risk_sheet),
        "_metrics": result["metrics"],
    }


# Summary-level results. Executives see these instead of transaction rows,
# so they are computed here rather than in the browser.

def _outstanding(risk_sheet: pd.DataFrame) -> pd.Series:
    return (risk_sheet["Obligation ($)"] - risk_sheet["Outlay ($)"]).clip(lower=0)


def portfolio_summary(risk_sheet: pd.DataFrame) -> dict:
    lag = risk_sheet["Processing Lag (d)"]
    outstanding = _outstanding(risk_sheet)
    overdue = lag > PROMPT_PAY_DAYS
    pending = outstanding > 0.005
    count = len(risk_sheet)
    return {
        "prompt_pay_days": PROMPT_PAY_DAYS,
        "transactions": count,
        "on_time_rate": float((count - overdue.sum()) / count) if count else 0.0,
        "overdue_payments": int(overdue.sum()),
        "overdue_outstanding": float(outstanding[overdue].sum()),
        "pending_payments": int(pending.sum()),
        "outstanding_balance": float(outstanding[pending].sum()),
        "avg_lag": float(lag.mean()),
        "avg_risk_percentile": float(risk_sheet["Risk Percentile"].mean()),
        "total_obligation": float(risk_sheet["Obligation ($)"].sum()),
        "total_penalty": float(risk_sheet["Estimated Penalty"].sum()),
        "aging": [
            {"label": "0–30 days", "value": int((lag <= 30).sum())},
            {"label": "31–60 days", "value": int(((lag > 30) & (lag <= 60)).sum())},
            {"label": "61–90 days", "value": int(((lag > 60) & (lag <= 90)).sum())},
            {"label": "90+ days", "value": int((lag > 90).sum())},
        ],
    }


def vendor_impact(risk_sheet: pd.DataFrame) -> pd.DataFrame:
    frame = risk_sheet.assign(
        _overdue=(risk_sheet["Processing Lag (d)"] > PROMPT_PAY_DAYS).astype(int),
        _outstanding=_outstanding(risk_sheet),
    )
    impact = frame.groupby("Recipient").agg(
        Payments=("Recipient", "size"),
        Overdue=("_overdue", "sum"),
        Outstanding_Balance=("_outstanding", "sum"),
        Total_Obligation=("Obligation ($)", "sum"),
        Avg_Lag=("Processing Lag (d)", "mean"),
        Max_Lag=("Processing Lag (d)", "max"),
    )
    impact["Overdue_Rate"] = impact["Overdue"] / impact["Payments"]
    return impact.sort_values("Outstanding_Balance", ascending=False).reset_index()
