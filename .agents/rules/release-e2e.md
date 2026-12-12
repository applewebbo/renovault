# Release E2E Validation (Renovault)

When running the `/release` workflow for **Renovault**, perform these project-specific steps during **Pre-Release Validation** (before merging to `main`, tagging, or creating the GitHub release):

1. **Review New Features for E2E Coverage:**
   - Inspect the issues and commits included in the release.
   - If new pages, interactive Alpine.js flows, HTMX modals, or Chart.js visualizations were added or changed, add or update corresponding smoke tests in `tests/e2e/test_smoke.py` (and commit them to the release branch).

2. **Run Playwright E2E Smoke Suite:**
   - Execute `just test-e2e` and verify all E2E tests pass with zero browser console or uncaught page errors, in addition to `just lint` and `just ftest --tb=short`.
