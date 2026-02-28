# Job Application AI Agent

Full-stack scaffold for an autonomous job application system with:

- TypeScript + Node.js backend
- Groq (`llama-3.3-70b-versatile`) for scoring and cover letters
- Supabase for persistence
- ActionBook (`actionbook.dev`) SDK + CLI integration
- Bright Data (`brightdata.com`) scrape-provider integration
- AContext (`acontext.app`) telemetry integration
- React dashboard for operations and manual review

## Project Structure

```
backend/     Express API + agent orchestration
frontend/    React dashboard (Vite)
supabase/    SQL schema
```

## Environment Variables

Create `.env` in the project root:

```
GROQ_API_KEY=...
SUPABASE_URL=...
SUPABASE_ANON_KEY=...
ACTIONBOOK_API_KEY=...
ACTIONBOOK_BROWSER_MODE=isolated
# Optional: fail fast if ActionBook command hangs
ACTIONBOOK_COMMAND_TIMEOUT_MS=45000
# Providers (defaults keep current Python behavior)
JOB_SCRAPE_PROVIDER=python
JOB_APPLY_PROVIDER=python
# Backward-compatible switch for LinkedIn apply only
LINKEDIN_APPLY_ENGINE=python
PYTHON_EXECUTABLE=python
LINKEDIN_APPLY_HEADLESS=true
# Optional custom adapter path
# LINKEDIN_APPLY_SCRIPT_PATH=C:\\Users\\USER\\Downloads\\Donald\\linkedin-easyapply-using-AI\\adapter_apply.py
# Optional: set only if your local setup needs a fixed profile
# ACTIONBOOK_PROFILE=job-agent
# Optional: set explicit browser path to avoid switching between browsers
# ACTIONBOOK_BROWSER_PATH=C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe
# Bright Data (used when JOB_SCRAPE_PROVIDER=brightdata or hybrid)
BRIGHTDATA_API_KEY=...
BRIGHTDATA_BASE_URL=https://api.brightdata.com
# Absolute URL or relative path to your Bright Data scrape endpoint
BRIGHTDATA_SCRAPER_ENDPOINT=...
BRIGHTDATA_TIMEOUT_MS=60000
# AContext telemetry (optional)
ACONTEXT_ENABLED=false
ACONTEXT_API_KEY=...
# Can be full events endpoint or API base URL
ACONTEXT_BASE_URL=https://api.acontext.app/v1/events
PORT=4000
VITE_API_BASE_URL=http://localhost:4000
```

`ACTIONBOOK_API_KEY` is optional in open beta; leave it blank if your ActionBook setup does not require one.

For LinkedIn auto-apply with the Python adapter, include these keys in `Personal details` form field:

- `linkedin_email: your-linkedin-login-email`
- `linkedin_password: your-linkedin-login-password`

## Supabase Setup

Run the SQL in `supabase/schema.sql` (or `schema.sql` at project root) inside Supabase SQL Editor.

Tables created:

- `users`
- `user_profiles`
- `job_preferences`
- `applications`
- `application_errors`

## Install and Run

```bash
npm install
# Python deps for LinkedIn adapter
pip install -r linkedin-easyapply-using-AI/requirements.txt
# one-time ActionBook setup
node node_modules/@actionbookdev/cli/bin/actionbook.js setup
npm run dev
```

Services:

- Backend: `http://localhost:4000`
- Frontend: `http://localhost:5173`

## Agent Workflow

1. Scrape jobs via provider (`JOB_SCRAPE_PROVIDER`):
   - `python` (default): LinkedIn Python scraper
   - `actionbook`: ActionBook browser automation (`open` + `text`) and Groq extraction
   - `brightdata`: Bright Data endpoint adapter (`BRIGHTDATA_*`)
   - `hybrid`: merges all configured providers and dedupes by company + job title
2. Score each listing with Groq.
3. Decision threshold (enforced by score):
   - `> 70`: apply
   - `40-70`: flag
   - `< 40`: skip
4. Generate a 3-paragraph cover letter for apply decisions.
5. Submit forms via provider (`JOB_APPLY_PROVIDER`):
   - `python` (default): LinkedIn Python Selenium adapter
   - `actionbook`: ActionBook browser `click/fill/upload/wait-nav`
   - `hybrid`: Python first, then ActionBook fallback on non-safety failures
6. Safety controls:
   - Stop on CAPTCHA/OTP and alert user
   - Stop before payment step
   - Never bypass verification
   - Dedupe by `company + job_title` per user
7. Rate limiting:
   - 3-5 second delay between applications on each platform
8. Optional run telemetry:
   - AContext event capture when `ACONTEXT_ENABLED=true`

## ActionBook Commands Used

- `search`: discover relevant action manuals
- `get`: retrieve manual details/selectors
- `browser open`: open listing/search pages
- `browser text`: extract page text for scraper parsing
- `browser click`, `browser fill`, `browser upload`: application flow automation
- `browser wait`, `browser wait-nav`, `browser close`: flow control and cleanup

## API Endpoints

- `POST /api/users`
- `GET /api/users/by-email?email=...`
- `GET /api/user-context/:userId`
- `PUT /api/user-profile/:userId`
- `PUT /api/job-preferences/:userId`
- `POST /api/agent/run/:userId`
- `GET /api/applications?userId=...`
- `GET /api/applications/flagged?userId=...`
- `POST /api/applications/:applicationId/review`
- `GET /api/stats?userId=...`

## Notes

- This implementation includes integrations for ActionBook (`actionbook.dev/docs`), Bright Data (`docs.brightdata.com/introduction`), and AContext (`docs.acontext.app`).
- Selector profiles for application forms are scaffold defaults and may need tuning per locale/account/page variation.
- For private production use, configure Supabase RLS and server-side auth.
