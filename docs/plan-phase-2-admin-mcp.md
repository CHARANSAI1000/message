# Phase 2 plan: Admin console, lost-device support, our MCP server

Status: **approved — in progress**.

## Decisions so far
- One platform, one **admin** (more can be added later), everyone else is a **user**.
- Admin can turn platform **features on/off**, including our MCP server and each of its tools.
- **MCP: we only offer our own services** (our platform is an MCP server). No outside MCP servers are
  plugged in, and **no AI is added inside the platform** for now; that may come in a later phase.
- Admin sees **accounts and usage** — never message content (impossible: end-to-end encrypted) and never a
  device's location.
- When someone has **really lost a device and can't sign in**, they can contact support; after their
  identity is verified, the admin can help.

---

## 2A — Admin console and feature switches

**Who is admin**
- Role on the account: `user` (default) or `admin`. Made admin only from the server terminal
  (`make admin EMAIL=…`), never from the web UI, so a web bug can't create admins.
- Admins must turn on **two-step sign-in (authenticator app, TOTP)** before the console opens.
- Admin console at `/admin`, separate menu entry visible only to admins.

**Feature switches** (`platform_features` table, cached ~30 s, shared via Redis)

| Feature | When OFF |
|---|---|
| Messenger | Chats/Calls/Contacts hidden; API answers `feature_disabled`; existing data kept |
| Weather | Weather tab hidden; API answers `feature_disabled` |
| Find My Device | Devices tab hidden; devices stop reporting; lost-mode/erase still finish for safety |
| MCP server (AI assistants use the platform) | `/mcp` refuses all connections |

**Users page**: search, sign-up date, last active, features used, number of devices, sessions;
actions: suspend / unsuspend (signs the user out everywhere), force sign-out.
**Not shown**: messages, contacts, locations, device history.

**Audit log**: every admin action (who, what, when, from where) in an append-only table, visible in
the console; it can't be edited or deleted from the UI.

---

## 2B — Stolen / lost phone support (verified owners only)

The normal path needs no admin: the owner signs in anywhere (password or email code) → Find My Device.
Support is for owners who **can't** (the stolen phone was their only device).

**Flow**
1. Public form "My phone was lost or stolen": account email/username, device name, roughly when it was last
   used, **police complaint (FIR) number**, a contact email for this case.
2. The account's email is notified at once ("a support case was opened — not you? cancel it").
3. Verification, **all required**: a code sent to the account email, matching account details, and the FIR
   number. The admin ticks each check in the console.
4. Verified → for **that one device, for 24 hours**, the admin can:
   - **send the live location to the owner**: a private, time-limited link (24 h) to the case's verified
     contact email, showing the location on our own map and updating live. The admin does not need to
     see the location.
   - turn on **Lost mode**, **Ring**, **Erase** our app's data.
5. Owner guidance in the case: block the phone on all Indian networks via **Sanchar Saathi / CEIR**
   (sancharsaathi.gov.in) with the IMEI and FIR.
6. **Not possible:** remotely powering off a phone — Android/iOS don't allow apps to do it, and a switched-off
   phone can't be located anyway.
7. No account recovery through support. Every step is in the audit log; cases close after 7 days.

---

## 2C — Our MCP server: outside AI assistants can use our services

- Endpoint `/mcp` (MCP Streamable HTTP). Sign-in with **OAuth 2.1 + PKCE**; the user sees a consent screen
  listing exactly what the assistant may do, and can revoke it later in Settings → Connected apps.
- Tools (admin switches each on/off):

| Tool | Default |
|---|---|
| `weather_current`, `weather_forecast`, `solar_estimate`, `cyclone_alerts`, `hazards` | on |
| `devices_list` (names, online, battery — no location) | on |
| `device_last_location` | off (user must also allow it on the consent screen) |
| `device_ring` | off; asks the user to confirm in the platform before ringing |
| Lost mode, erase, messages, contacts | **never available** |

- Own rate limits and audit trail; tokens are short-lived and revocable.

## Later (not in Phase 2)
- Connecting outside MCP servers and an AI assistant inside the portal — deferred by decision.

---

## Suggested order
1. 2A admin console + feature switches + audit log
2. 2B lost-device support
3. 2C MCP server

## Decided
- First admin: ADMIN_EMAIL / ADMIN_PASSWORD in `.env` (saimedanki@gmail.com).
- Stolen-phone verification: email code + account details + FIR. Build 2A, 2B, 2C now.
