# Deploy on Oracle Cloud (Always Free)

One free server runs everything: the website and API (HTTPS), PostgreSQL, Redis and our own call relay.
Tested: the same production stack runs on ARM64 (the Oracle free processor) with HTTPS, live
connections, the admin account and weather all working.

Time needed: about 45 minutes the first time.

---

## 1. Create the Oracle account
1. Go to **cloud.oracle.com** → *Sign up*.
2. **Home region:** choose **India South (Hyderabad)** or **India West (Mumbai)**. It can't be changed later.
3. Oracle verifies you with a card. **Always Free resources are not charged.**

## 2. Create the server
1. Menu → **Compute → Instances → Create instance**.
2. **Image:** *Canonical Ubuntu 24.04*.
3. **Shape:** *Ampere* → **VM.Standard.A1.Flex**, **4 OCPUs, 24 GB** (the free maximum; 2 OCPU / 12 GB is fine too).
   If you see *"Out of capacity"*, try again later or pick fewer OCPUs — free ARM capacity fills up.
4. **Networking:** keep *Assign a public IPv4 address* on.
5. **SSH keys:** *Generate a key pair* → **download the private key** (keep it safe; you can't download it again).
6. *Create*. When it's running, note the **Public IP address**.
7. Make the IP permanent: **Networking → IP management → Reserved public IPs** → reserve it and attach it to
   the instance's VNIC (otherwise the IP can change if the server is stopped).

## 3. Open the ports in Oracle's firewall
Instance → **Subnet → Security List → Add Ingress Rules** (Source CIDR `0.0.0.0/0`):

| Protocol | Port(s) | For |
|---|---|---|
| TCP | 80 | HTTPS certificate + redirect |
| TCP | 443 | the website and API |
| UDP | 443 | faster HTTP/3 (optional) |
| TCP | 3478 | call relay |
| UDP | 3478 | call relay |
| UDP | 49160-49400 | call relay media |

(SSH port 22 is already open.) The server's own firewall is opened by `setup-server.sh`.

## 4. Get a free web address (HTTPS needs a name, not just an IP)
1. Go to **duckdns.org**, sign in, create a subdomain, e.g. `foryou-sai` → `foryou-sai.duckdns.org`.
2. Set its **current ip** to your server's public IP → *update ip*.
(Or use your own domain: an **A record** to the server IP.)

## 5. Set up the server
On your Mac:
```bash
chmod 600 ~/Downloads/ssh-key-*.key
ssh -i ~/Downloads/ssh-key-*.key ubuntu@<PUBLIC_IP>
```
On the server:
```bash
git clone -b platform https://github.com/CHARANSAI1000/message.git foryou
cd foryou/infra/oracle
sudo ./setup-server.sh        # Docker, firewall, generated secrets, daily backups
nano .env                     # fill the values it lists (see below), Ctrl+O Enter, Ctrl+X
exit                          # log out once so Docker permissions apply
```
If the repository is private, `git clone` asks for your GitHub username and a **personal access token**
(GitHub → Settings → Developer settings → Fine-grained tokens, read-only access to this repository).

Fill in `.env` (the passwords and keys are already generated):

| Setting | Value |
|---|---|
| `DOMAIN` | `foryou-sai.duckdns.org` |
| `ACME_EMAIL` | your email (certificate notices) |
| `TURN_PUBLIC_IP` | the server's public IP |
| `ADMIN_EMAIL` | `saimedanki@gmail.com` (you become the admin) |
| `ADMIN_PASSWORD` | only used if that account doesn't exist yet on this new server — choose a long password |
| `ADMIN_REQUIRE_TWO_STEP` | `true` (recommended; prevents turning off authenticator sign-in in the portal) |
| `SMTP_HOST`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL` | same Gmail values as your local `apps/api/.env` |
| `VAPID_*`, `GOOGLE_CLIENT_ID` | optional: copy from your local `apps/api/.env` |

## 6. Start it
```bash
ssh -i ~/Downloads/ssh-key-*.key ubuntu@<PUBLIC_IP>
cd foryou/infra/oracle
./deploy.sh
```
The first build takes a few minutes. Then open **https://foryou-sai.duckdns.org**:
sign in as the admin → **Admin** → set up your authenticator app.

If you use Google sign-in, add `https://<your domain>` to *Authorized JavaScript origins* in Google Cloud.

## Everyday commands (on the server, in `foryou/infra/oracle`)
| Command | What it does |
|---|---|
| `./deploy.sh` | get the latest code from GitHub, rebuild, restart (data kept) |
| `./deploy.sh status` | are all services running and healthy? |
| `./deploy.sh logs` | live app logs (sign-in codes are **not** printed in production) |
| `ls backups/` | daily database backups (03:30, kept 14 days) |

Restore a backup (replaces the current database):
```bash
docker compose exec -T db pg_restore -U foryou -d foryou --clean --if-exists < backups/foryou-YYYY-MM-DD.dump
```

## Good to know
- **Keep the server busy enough:** Oracle may reclaim *idle* Always Free instances (very low CPU/network
  for 7 days). Real use prevents it; upgrading the account to *Pay As You Go* (still free within the
  Always Free limits) removes this risk.
- **Back up `.env`** somewhere safe (password manager). Losing `LOCATION_ENCRYPTION_KEY`,
  `DATA_ENCRYPTION_KEYS` or `DATA_INDEX_KEY` makes encrypted data (emails, device names, saved places,
  locations…) **permanently unreadable**; losing the database password locks you out of the data.
- Rotating a data key: add `2:<new key>` to `DATA_ENCRYPTION_KEYS`, redeploy, run
  `docker compose exec app python -m app.core.rekey`, then remove the old key.
- Copy backups off the server now and then (`scp`), in case the server is lost.
- Calls on mobile data now work: the relay runs on this server with a public IP.
- TURN over TLS (port 5349) is off for now; plain TURN on 3478 covers mobile networks. It can be added later.
