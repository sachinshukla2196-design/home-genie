# HOME GENIES — environment variables

Set these in the hosting provider's secret/environment settings (e.g. Vercel → Project → Settings →
Environment Variables). **Never commit real values** to Git, docs, commit messages or chat.

## Frontend (`frontend/`, Create React App)

| Variable | Required | Notes |
|---|---|---|
| `REACT_APP_BACKEND_URL` | Yes | Public origin of the API: `https://…`, no path, no trailing slash, e.g. `https://<api-project>.vercel.app`. Baked in **at build time**: redeploy the frontend after changing it. Not secret. (A `VITE_*` name will not work — this is not a Vite app.) |

- `npm run build` runs `scripts/check-env.js` first and **fails** if the variable is missing, not https,
  points at localhost, or includes a path such as `/api`. There is no fallback URL.
- In Vercel set it for **Production** and **Preview** (Preview may point at a staging API if you have one;
  otherwise the same production API). Development uses `frontend/.env.development.local` (git-ignored).
- Every `REACT_APP_*` value is public (it ships inside the JavaScript bundle). Never put API keys,
  database URLs, admin passwords or other secrets in frontend variables.
- Node.js: **22.x** (`package.json` `engines`, `.nvmrc`). Set Vercel → Settings → General → Node.js Version to 22.x to match.

## Backend / API (`backend/`, FastAPI)

Vercel project: Root Directory **`backend`**, Framework Preset **FastAPI** (entry point `server.py` → `app`, auto-detected).
Dependencies come from `backend/pyproject.toml` (Vercel prefers it over `requirements.txt`, which is the Emergent list).
`backend/vercel.json` sets a 60 s limit and the daily cron.

### Required
| Variable | Notes |
|---|---|
| `MONGO_URL` | MongoDB connection string (e.g. Atlas `mongodb+srv://…`). Secret. |
| `DB_NAME` | Database name, e.g. `homegenies`. |
| `JWT_SECRET` | Long random string (64+ chars) used to sign login sessions. Secret. Changing it signs everyone out. |
| `CORS_ORIGINS` | Comma-separated exact frontend origin(s), e.g. `https://home-genie-9zfc.vercel.app`. `*` is rejected. (`CORS_ALLOWED_ORIGINS` also accepted.) |
| `ADMIN_EMAIL` | Super-admin login email. |
| `ADMIN_PASSWORD_HASH` | **Preferred.** bcrypt hash of the admin password, from `python3 backend/scripts/hash_admin_password.py`. Keeps the plaintext out of every env store. |
| `ADMIN_PASSWORD` | Plaintext alternative to `ADMIN_PASSWORD_HASH` (ignored when the hash is set). Remove it once the hash is configured. |

The admin account is synchronised from these on startup (on Vercel: on the first request). When the
configured credential differs from the stored one, the account is updated, the change is written to
the audit log, and **all admin sessions issued before the change are signed out**.

### Optional
| Variable | Notes |
|---|---|
| `ADMIN_USERNAME` | Admin username (default `admin`). |
| `CRON_SECRET` (Vercel) / `WEBHOOK_CRON_SECRET` (Emergent) | Bearer secret for the daily points-release job. Vercel Cron sends `CRON_SECRET` automatically. |
| `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET` | Online payments. Without them, online checkout returns "not configured" (COD still works). |
| `TWILIO_ENABLED`, `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM_NUMBER`, `OTP_PEPPER` | SMS OTP. Disabled unless `TWILIO_ENABLED=true`. |
| `OTP_TTL_SECONDS`, `OTP_MAX_ATTEMPTS`, `OTP_RESEND_COOLDOWN` | OTP tuning. |
| `EMERGENT_LLM_KEY`, `INTEGRATION_PROXY_URL` | Emergent object storage for server-side image uploads (profile photos, admin product / merchandising images). Preferred when set. |
| `CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY`, `CLOUDINARY_API_SECRET`, `CLOUDINARY_UPLOAD_PRESET` | Cloudinary. Used for the signed direct uploads (vendor product images and documents, admin platform images) and (V6-01) as the server-side image store when `EMERGENT_LLM_KEY` is not set - this is the provider to configure on Vercel. `API_SECRET` is a secret and never leaves the server; `UPLOAD_PRESET` is optional (a signed preset). |
| `IMAGE_STORAGE_PROVIDER` | V6-01, optional: `emergent` or `cloudinary` forces the server-side image store; unset = automatic (Emergent if its key is set, else Cloudinary). **With no provider configured every server-side upload answers HTTP 503 "Image storage is not configured"** (vendor uploads answer 503 "not configured yet" and offer a link field). Images already stored on Emergent keep being read from Emergent, so keep its key while such images exist. |
| `EMERGENT_EMAIL_KEY`, `EMAIL_FROM_NAME` | Outbound email. |
| `STRIPE_API_KEY` | Card checkout ("Place order & pay"). Real `sk_live_…`/`sk_test_…` key. On Emergent the private package handles it; elsewhere (Vercel) `backend/stripe_checkout.py` uses the official `stripe` SDK. Unset → checkout returns a clear "not configured" message (COD/Razorpay/UPI unaffected). |
| `STRIPE_WEBHOOK_SECRET` | `whsec_…` signing secret for `/api/webhook/stripe` (Vercel/official-SDK path). Unset → webhooks are rejected; payments are still confirmed when the customer returns via `/api/payments/status`. |
| `PENDING_PAYMENT_TTL_MINUTES` | Minutes an unpaid ONLINE order keeps its reserved stock before it is cancelled and the stock returned (default `15`). COD orders are never expired. |
| `ADMIN_PASSCODE` | **Unused** — the admin passcode was removed. Delete it from any environment. |
| `PAYMENT_IN_PROGRESS_GRACE_MINUTES` | Programme 01 (B-006): extra minutes an unpaid online order keeps its stock when the gateway has already reported a payment for it (default `60`). |
| `ORDER_CREATE_PER_USER_10MIN` | Programme 01 (B-006): orders one account may place per 10 minutes (default `10`; `RATE_LIMIT_SCALE` applies). |
| `ORDER_CREATE_PER_IP_10MIN` | Programme 01 (B-006): orders one IP address may place per 10 minutes across accounts (default `60`, generous for shared networks). |
| `ORDER_OPEN_UNPAID_MAX` | Programme 01 (B-006): open orders per account still awaiting payment or seller acceptance before new orders are refused (default `5`). |
| `ORDER_SUBMIT_WINDOW_SECONDS` | Programme 01 (B-006): the same cart submitted again within this many seconds returns the same order (default `60`). |
| `CRON_RUN_BUDGET_SECONDS` | Programme 01 (B-005): seconds one cron run spends on repair / release sweeps before stopping with a checkpoint (default `40`; the platform stops functions at 60). |

**Programme 01 deployment prerequisite:** money writes are refused (HTTP 503 `FIN_INDEX_NOT_READY`) until the protective unique indexes
exist. Run `backend/scripts/vendor_foundation_migrate.py --apply` against the production database after a verified backup BEFORE deploying
this code (see `docs/PROGRAMME_01_TECHNICAL_SPECIFICATIONS.md` §4).

## Rotating the admin password safely
1. `python3 backend/scripts/hash_admin_password.py --generate` (or without `--generate` to type your own).
   Save the shown password in a password manager.
2. Set `ADMIN_PASSWORD_HASH` to the printed hash in the API's environment; delete `ADMIN_PASSWORD`.
3. Redeploy/restart the API. Log in with the new password; old admin sessions stop working.
4. Changing the password does **not** remove old passwords from Git history or chat logs — treat every
   previously shared value as compromised and never reuse it.
