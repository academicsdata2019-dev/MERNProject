# Student Project Management System (SPMS)

Streamlit + Python + Neon PostgreSQL application for student project registration, automatic group allocation, faculty approvals, project definitions, review logs and progress monitoring.

## Deploy on Streamlit Community Cloud

1. Create a PostgreSQL database in Neon. Copy the pooled connection string and ensure it includes `sslmode=require`.
2. Open Streamlit Community Cloud and choose **Create app**.
3. Select this repository: `academicsdata2019-dev/MERNProject`.
4. Select branch `main` and main file path `app.py`.
5. Before deploying, open **Advanced settings → Secrets** and add:

```toml
DATABASE_URL = "postgresql://USER:PASSWORD@HOST/DBNAME?sslmode=require"
BOOTSTRAP_ADMIN_USERNAME = "admin"
BOOTSTRAP_ADMIN_PASSWORD = "REPLACE_WITH_A_LONG_RANDOM_PASSWORD"
BOOTSTRAP_ADMIN_NAME = "SPMS Administrator"
```

6. Deploy the app. On first startup, SPMS creates its database tables and the bootstrap administrator account.
7. Sign in as the administrator, import the student Excel workbook, create faculty accounts, and create student login accounts.

Never commit database credentials, passwords, or `.streamlit/secrets.toml` to GitHub.

## Local run

```bash
python -m venv .venv
# Windows PowerShell: .venv\\Scripts\\Activate.ps1
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

Set the following environment variables (or use Streamlit secrets):

- `DATABASE_URL`: Neon PostgreSQL connection string.
- `BOOTSTRAP_ADMIN_USERNAME`: initial administrator username.
- `BOOTSTRAP_ADMIN_PASSWORD`: strong initial administrator password.
- `BOOTSTRAP_ADMIN_NAME`: administrator display name.

Then run:

```bash
streamlit run app.py
```

## Confirmed operating rules

- Standard group size is two students.
- Individual projects require Faculty Incharge approval.
- Any member added beyond the standard two requires faculty approval.
- Group numbers are allocated automatically, sequentially within each academic year (GRP-001, GRP-002, ...).
- Progress is calculated using weighted milestones, with faculty override and a recorded reason.
- Student master data is imported from Excel.

## Roles and features

**Administrator:** Excel student import/update, faculty account creation, student login creation, group register.

**Student:** partner search by roll number or name, group registration, individual-project request, project definition submission and resubmission, group/individual review requests, milestone dashboard, faculty remarks and completed visit history.

**Faculty:** individual/additional-member approvals, review request approval/rejection, completed review logs with remarks and attendee details, project definition decisions, milestone updates and overall progress override.

## Important rollout notes

This is an MVP foundation and should be piloted with test accounts before real student data or college-wide use. It currently provides institution-wide faculty visibility rather than faculty-wise group restrictions. Before production rollout, add first-login password reset, password recovery, login throttling/account lockout, partner acceptance if required, scheduled database backups, audit review, stronger authorization testing, and a documented student-data retention policy. Keep Neon credentials private and use a strong unique bootstrap password.
