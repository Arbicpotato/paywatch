# Frontend browser test

`mock.js` is a stand-in for the API (same response shapes as the real backend). `ui.js` drives the web app in a real
browser with Playwright: sign-in, every page, search, inline edit, review actions, incident recovery, upload, Ask PayWatch,
settings, night mode, command palette, role gating and phone width.

```bash
npm i playwright && npx playwright install chromium
node frontend-tests/mock.js &          # serves the app and the mock API on http://localhost:8765
node frontend-tests/ui.js              # prints PASS/FAIL per check (29 checks)
```
This tests the frontend only. It does not prove the real backend returns exactly these shapes; `tests/test_pipeline_api.py` does that side.
