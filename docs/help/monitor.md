# Monitoring Dashboard

URL: /monitor
Who can open it: admin, ops

## What it is for

Health of Sahayak's hand-offs to other systems and of the server itself: the AutoGMap integration (employee
recordings), the Prachi integration (DC list sync and DC recordings sent to Prachi's CRM), the database, and recent
sync errors. It refreshes every 10 seconds. The page has no top menu bar; open it by its address.

## Sections

### Header
- "Auto-refresh: N s" countdown.
- **Refresh Now**: loads the numbers again straight away.

### AutoGMap Integration
- **Numbers Sync** card: status badge (OK, degraded or error), **Last Sync**, **Status**, **Numbers Count**,
  **Success Rate** with a bar (red under 50%, amber under 95%).
  - **Sync Now** (`POST /api/monitor/sync-autogmap`, admin only): asks for a sync. It does not run one at once; the
    sync runs at the next scheduled interval.
- **Recording Uploads** card: **Uploaded**, **Failed**, **Pending**, **Success Rate (24h)** with a bar, and the time
  of the last upload.
  - **Retry Failed** (`POST /api/monitor/retry-failed-uploads`, admin only): wakes the recordings processing loop so
    failed uploads are tried again.
- **Performance** card: **Avg Sync Time**, **Avg Upload Time**, **P95 Latency**, **Network Availability**.

### Prachi Integration
- **Google Sheets Sync** card: status badge, **Last Sync**, **Status**, number of **DCs** and **Officials**,
  **Last Changes** (+added ~updated -deleted DCs).
- **DC Submissions (24h)** card: **Total**, **Success**, **Failed**, **Success Rate**, **Avg Response Time**.

### System Health
- **Database** card: status, **Connection**, number of **Recordings**, **DCs**, **RMs**.
- **Recent Alerts**: up to 5 recent sync errors (type, status, how long ago, message), or "No alerts in the last
  7 days."

### Recent Activity (Last 10 Events)
Table: **Type**, **Status**, **Timestamp**, **Details** for the latest sync events.

## How to ...

### Retry failed AutoGMap uploads (admin)
1. In **Recording Uploads**, click **Retry Failed**.
2. Wait for the next refresh and check **Failed** and **Pending**.

### Check whether the Prachi DC list is up to date
1. Look at **Google Sheets Sync**: **Last Sync**, **Status** and **Last Changes**.
2. Check **Recent Alerts** for sync errors.

## Filters and links
- The page reads no URL parameters and has no filters.

## Good to know
- The page only reads data, except the two admin buttons, which start background work (no data is deleted).
- If an ops user clicks **Sync Now** or **Retry Failed**, the server refuses (admin only) and the page shows nothing.
- **Network Availability** always shows 99.9%: it is fixed in the page, not measured. **P95 Latency** is never
  filled in. **Avg Sync Time** only says "Tracking enabled".
- Known problem: the page calls `/api/...` from the site root instead of relative to the app, so when Sahayak runs
  under a prefix (as on the shared server) the numbers may not load and "Failed to load dashboard data" appears.
- AutoGMap pushes may be switched off on the server (AUTOGMAP_ENABLED); that setting is not changed from the app.
