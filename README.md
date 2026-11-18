# Government Payment Analytics Portal

Multi-jurisdiction AP analytics portal: a Next.js frontend (`frontend-ap-site/`),
a FastAPI backend (`backend/`), PostgreSQL, and Auth0 for sign-in. The risk
model is the intern team's Week 2/3 work (`original_intern_code/`), refactored
into `analytics/pipeline.py`.

**Taking this over?** [HANDOFF.md](HANDOFF.md) covers the account transfers and
model traps. Its run instructions describe the removed Streamlit build; use
this README for those.

## How access works

* **Sign-in** happens on Auth0's hosted page: email and password, password
  reset, and MFA. There is no public sign-up; users arrive by invitation.
* **Each user belongs to exactly one jurisdiction** and has one role:

  | Role | Upload data | Detailed records | Dashboards | Manage users |
  |---|---|---|---|---|
  | Administrator | yes | yes | yes | yes |
  | Finance / AP Staff | yes | yes | yes | no |
  | Executive | no | no | yes (summaries) | no |

* **The backend decides.** The browser talks only to Next.js; `/api/*` is
  proxied to FastAPI with the user's access token, which the browser never
  sees. FastAPI verifies the token against Auth0, loads the user's
  jurisdiction and role from the database, and refuses anything else. The
  frontend never sends a jurisdiction ID.
* **Isolation has two layers:** every query filters by the user's
  jurisdiction, and PostgreSQL row-level security limits the API's database
  role to that jurisdiction for the current transaction.
* **Onboarding:** a Vendors First operator creates a jurisdiction (pending),
  confirms it, and invites its first Administrator with `backend/cli.py`. That
  Administrator invites everyone else from the **Users** page. The system
  refuses to deactivate or downgrade the last active Administrator.
* **Audit:** sign-ins, refusals, invitations, role changes, deactivations, and
  uploads are recorded in `audit_events` (append-only for the API).

## Run it locally

Prerequisites: Python 3.11+, Node 20+, PostgreSQL 15+ (`brew install
postgresql@17 && brew services start postgresql@17`), and an Auth0 tenant set
up per [docs/auth0-setup.md](docs/auth0-setup.md).

```bash
# Backend (from the repository root)
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements-dev.txt
backend/scripts/init_local_db.sh            # creates databases, roles, backend/.env
# fill in the AUTH0_* values in backend/.env
.venv/bin/alembic -c backend/alembic.ini upgrade head
.venv/bin/uvicorn backend.main:app --reload --port 8000
```

```bash
# Frontend
cd frontend-ap-site
npm install
cp .env.local.example .env.local            # fill in the Auth0 values
npm run dev
```

Then create your jurisdiction and first Administrator:

```bash
.venv/bin/python -m backend.cli create-jurisdiction "Example County"
.venv/bin/python -m backend.cli activate-jurisdiction <id> --admin-email you@example.gov
```

Open the printed invitation link, set a password, and sign in at
http://localhost:3000. Upload `data/sample_raw_dataset.xlsx` to see the
dashboard.

> **iCloud note:** if the project lives in an iCloud-synced folder (Desktop or
> Documents with "Desktop & Documents Folders" on), macOS may offload
> `node_modules` and `.venv`, which makes everything very slow. Keep the
> project outside iCloud, or name the virtualenv folder `.venv.nosync` and
> symlink `.venv` to it.

## Tests

```bash
.venv/bin/pytest
```

The tests use the `vendors_first_test` database (they recreate its tables)
and locally signed tokens, so they need PostgreSQL but not Auth0. They cover
401 vs 403, all three roles across two jurisdictions, cross-jurisdiction
attempts through the API and directly against row-level security,
invitations, deactivation, and the last-Administrator rule.

## Deploying

Everything is configured through environment variables (`backend/.env.example`,
`frontend-ap-site/.env.local.example`), so a cloud deployment needs:

* HTTPS for every external URL.
* A managed PostgreSQL with two roles: an owner for migrations and the
  platform CLI, and a non-owner, non-`BYPASSRLS` role for the API
  (`backend/scripts/init_local_db.sh` shows the grants). Run
  `alembic upgrade head` as the owner.
* Secrets (database URLs, Auth0 client secrets, `AUTH0_SECRET`) in the host's
  secret store, never in the repository.
* The backend reachable only from the Next.js server, not from the internet.
* Auth0 callback and logout URLs updated to the deployed domain.

## What changed vs. the interns' original code, and why

The two scripts they handed off (`Week2.py`, `Week3.py`) were not actually
connected:

* **Week2.py** read a local file, trained the models, and printed results to
  the console. It never wrote a file Week3 could read.
* **Week3.py** expected a user to already have a 4-sheet workbook
  ("Executive Summary", "Invoice Risk Rankings", "Feature Importance",
  "Agency & Program Risk") - which nothing actually produced.
* The column names didn't even match between the two
  (`Processing_Lag` vs. `"Processing Lag (d)"`, `Risk_Percentile` vs.
  `"Risk Percentile"`, etc).

`analytics/pipeline.py` is Week2's modeling logic (same RandomForest
classifier, same six features, same four rollups) refactored to run in-memory
and output the sheet shapes Week3's tabs expect, so **Upload Dataset ->
Analytics Dashboard** is a real, working pipeline instead of two disconnected
scripts. The dashboard tabs were first ported from `Week3.py` in Streamlit and have
since been rebuilt in Next.js.

Where the port deviates from Week2, and why:

* **300 trees instead of 500**, to keep the upload responsive. On the sample
  dataset accuracy is identical and ROC AUC moves by under 0.01. Change it in
  `analytics/pipeline.run_risk_model` to match Week2 exactly.
* **The county rollup** carries obligation and penalty totals, which the
  dashboard displays, rather than Week2's `Avg_Model_Risk`.
* **Week2's LogisticRegression comparison and ROC plot are not ported.** They
  were model-selection scratch work, and the SRS asks for no new modeling.
* **A 6th tab, Vendor Targeting.** Week2's most directly useful output was its
  ranked "top 20 vendors to target" list (`Priority_Score` = model risk scaled
  by award count, award size, and lag). Week3 had no tab for it, so it would
  otherwise have been computed and thrown away. The SRS names 5 tabs, so this
  is one past spec - but it reuses existing intern analytics rather than adding
  new ones, which is what SRS section 1 asks for. Drop the tab if Solomon wants
  a strict 5.
* **Week2's program rollup** now appears under Feature Importance next to the
  agency rollup. The workbook key `"Agency & Program Risk"` keeps its Week3
  name but holds agency rows only; program rows are under `"Program Risk"`.

## Known gaps / not done

* **Sign-in and access (first release limits):**
  * MFA is configured in Auth0, not in code. Auth0's pricing page lists MFA
    from the paid Essentials plan; it must be on for every account before the
    external pilot. See [docs/auth0-setup.md](docs/auth0-setup.md).
  * Wrong-password and failed-MFA attempts are logged by Auth0 (*Monitoring →
    Logs*), not in `audit_events`, which records the refusals the backend makes.
  * The app does not send email. Invitation links are shown to the
    Administrator to forward; password-reset email needs a real email
    provider in Auth0 before the pilot.
  * After deactivation, the user's portal cookie remains until it expires,
    but every API call is refused immediately and Auth0 blocks new sign-ins.
  * No audit search screen yet; query `audit_events` directly.
* **Data**: `data/sample_raw_dataset.xlsx` is synthetic (random values), not
  the interns' real `Invoice_Late_Payment_Analysis_REAL.xlsx` (shared via
  OneDrive links in Tayveon's email, not as an attachment, so it isn't in this
  repo). Swap in the real file to validate against actual numbers - columns
  must appear in the same **order** as `analytics/pipeline.RAW_COLUMNS`, since
  the loader maps them positionally.

  The sample file is built by `data/generate_sample_dataset.py`, which makes
  processing lag genuinely depend on agency, county, program, award size, and
  share outlayed. The model therefore finds real structure (about 0.81
  accuracy, 0.89 ROC AUC) and the charts show a plausible story. The numbers
  are still invented - they demonstrate that the pipeline works, and nothing
  about actual government payment behaviour. Do not quote them externally.
* **Model quality caveat inherited from the interns' approach**: the "late
  payment" label is defined as "processing lag above the dataset's own
  median" rather than an actual contractual due date, so accuracy/ROC AUC
  numbers are relative, not calibrated against ground truth. Worth flagging
  to Solomon before this number goes in front of anyone external. Also
  inherited from Week2: `Predicted_Risk` is scored over every row including
  the 80% the model trained on, so per-row risk reads optimistically. The
  accuracy and ROC AUC on Dashboard Home come from the held-out test split
  and are honest; the per-row column is not.
* **The model does little work in the UI.** "High Risk Transactions" sorts by
  `Risk Percentile`, which arrives precomputed in the uploaded file, not by
  the model's `Predicted_Risk`. That is what `Week3.py` did and the port kept
  it. The RandomForest currently drives Feature Importance, the agency and
  program rollups, and Vendor Targeting - not the headline risk table. Worth
  deciding which number the dashboard should rank on.
* **Uploads are matched by column position, not name.** `load_raw_sheet`
  checks the column count and then renames by order, so a file with the right
  number of columns in a different order is silently mislabeled rather than
  rejected. Fixed by the next phase (Data Upload and Management proposal),
  which also stores uploads per jurisdiction. Until then, upload results live
  only in the uploader's browser tab, so Executives see an empty dashboard.
* **Report export**: SRS marks this optional; not built.
