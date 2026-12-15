# Free testing deployment (no card): Render + Neon + Brevo

For **testing and development**. Gives you an `https://…onrender.com` link that works when your laptop
is off, from any phone or network. About 20–30 minutes.

| Free plan limit | Effect |
|---|---|
| Render sleeps after ~15 min without visitors | first visit afterwards takes ~30–50 s |
| No call relay | calls work on most Wi-Fi; may fail on mobile data |
| 512 MB memory, 1 worker | fine for testing, not for many users |

For production use a real server (`infra/oracle` works on any Ubuntu server).

---

## 1. Database — Neon (free PostgreSQL)
1. **neon.tech** → sign in with GitHub → **New project**, region **Singapore** (closest to India), PostgreSQL 17.
2. **Connect** → choose **Pooled connection** → copy the connection string.
   It looks like `postgresql://user:password@ep-…-pooler.ap-southeast-1.aws.neon.tech/neondb?sslmode=require`.
   Keep it private.

## 2. Email — Brevo (free, 300 emails/day)
1. **brevo.com** → sign up with your email.
2. **Senders, Domains & Dedicated IPs → Senders → Add a sender** → your Gmail address → confirm the email Brevo sends.
3. **SMTP & API → API Keys → Generate a new API key** → copy it (shown once).

## 3. Secrets for Render
On your Mac:
```bash
cd /Users/triplenin/charansai-imp/platform
make render-values           # writes .local/render-values.txt (private, never committed)
cat .local/render-values.txt
```

## 4. Render (backend + website)
1. **render.com** → sign in with GitHub → allow access to the `message` repository.
2. **New → Blueprint** → pick `CHARANSAI1000/message`, branch **`platform`** → it reads `render.yaml`.
3. Render asks for the values marked "sync: false":

| Key | Value |
|---|---|
| `DATABASE_URL` | the Neon pooled connection string |
| `PUBLIC_ORIGIN` | `https://foryou-platform.onrender.com` (if Render shows a different URL after creating, update this) |
| `LOCATION_ENCRYPTION_KEY` | from `.local/render-values.txt` |
| `DATA_ENCRYPTION_KEYS`, `DATA_INDEX_KEY` | from `.local/render-values.txt` (encrypt personal data at rest) |
| `ADMIN_EMAIL` | your email (that account becomes admin) |
| `ADMIN_PASSWORD` | a long password (creates the admin account on this new database) |
| `ADMIN_REQUIRE_TWO_STEP` | `true` (recommended; prevents disabling authenticator sign-in in the portal) |
| `BREVO_API_KEY` | the Brevo key |
| `SMTP_FROM_EMAIL` | the sender address you verified in Brevo |
| `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY` | from `.local/render-values.txt` (optional) |
| `VAPID_SUBJECT` | `mailto:<your email>` (optional) |
| `GOOGLE_CLIENT_ID` | optional — leave empty to skip Google sign-in |

4. **Apply**. The first build takes ~5–10 minutes. When the service shows **Live**, open its URL.
5. If the URL differs from what you put in `PUBLIC_ORIGIN`: **Environment** → fix `PUBLIC_ORIGIN` → *Save* (it redeploys).

## 5. Check it
- Open the URL → **Create an account** with your admin email (or sign in with `ADMIN_PASSWORD`)
  → the code arrives by email (check spam the first time).
- **Admin** tab → set up your authenticator app.
- Every push to the `platform` branch redeploys automatically.

## Troubleshooting
| Symptom | Fix |
|---|---|
| Deploy fails "Production requires …" | a required value above is empty |
| No email arrives | sender not verified in Brevo, or wrong API key; see Render → Logs |
| "Cross-site request rejected" on sign-in | `PUBLIC_ORIGIN` doesn't exactly match the URL in the browser |
| First load very slow | the free service was asleep — normal |
