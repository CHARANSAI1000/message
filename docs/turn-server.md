# Our own TURN relay for calls (no third party)

Calls connect **directly** between devices when the networks allow it. Mobile data (Jio, Airtel, Vi) and
strict routers often don't — then the call goes through a **TURN relay**. We run our own: **coturn**
(free, open source). Our backend gives every signed-in caller a credential that **expires** (6 hours by
default), so only our users can use the relay and leaked credentials stop working.

```
Phone (mobile data) ──► our coturn (public IP) ◄── Laptop (Wi-Fi)
                 audio/video stay end-to-end encrypted; the relay only forwards packets
```

## How it fits together

| Piece | Where |
|---|---|
| Relay server | production: `infra/oracle/docker-compose.yml` service `turn` (coturn 4.6.3); local: `scripts/local-services.sh`. Config `infra/turn/turnserver.conf` |
| Credentials | Backend `app/modules/messenger/services/call_service.py` → `GET /api/v1/calls/ice-servers` |
| Shared secret | `TURN_SHARED_SECRET` — **same value** in the backend and coturn; never sent to browsers |
| Relay addresses | Backend `TURN_SERVERS` |

Credential format (coturn "TURN REST API", `use-auth-secret`):
`username = "<expiry unix time>:<opaque user ref>"`, `password = base64(HMAC-SHA1(secret, username))`.

## Local development (this Mac)

```bash
brew install coturn            # once
make turn-secret               # once: paste TURN_SHARED_SECRET=… into apps/api/.env
# apps/api/.env also: TURN_SERVERS=turn:<your LAN IP>:3478?transport=udp,turn:<your LAN IP>:3478?transport=tcp
make db                        # starts PostgreSQL, Redis and the relay (scripts/local-services.sh)
```

The development relay allows relaying inside your home network (so two browsers on this Mac or phones on
your Wi-Fi can test it). It can't help a phone on **mobile data** — that needs a server with a public IP.

## Production server (public IP)

1. **Rent a small Linux VPS** in India (Mumbai region): 1 vCPU / 1 GB RAM is enough to start.
   Note its public IPv4 address.
2. **DNS:** create `turn.<your-domain>` → the VPS IP (A record, *not* proxied through a CDN).
3. **Firewall** (provider panel and `ufw`): allow
   - `3478/udp`, `3478/tcp` — TURN
   - `5349/tcp` — TURN over TLS (for networks that only allow HTTPS-like traffic)
   - `49160-49400/udp` — relay ports (must match `min-port`/`max-port` in `infra/turn/turnserver.conf`)
   - nothing else except SSH.
4. **TLS certificate** (free, Let's Encrypt):
   ```bash
   sudo apt install certbot && sudo certbot certonly --standalone -d turn.<your-domain>
   sudo mkdir -p /opt/foryou/turn/certs
   sudo cp /etc/letsencrypt/live/turn.<your-domain>/{fullchain,privkey}.pem /opt/foryou/turn/certs/
   ```
   Renew every ~60 days (certbot timer) and copy again, then `docker compose restart turn`.
5. **Install Docker**, copy this repository (or just `docker-compose.yml` + `infra/turn/`), and set in `.env`:
   ```
   TURN_SHARED_SECRET=<from make turn-secret>
   TURN_REALM=turn.<your-domain>
   TURN_PUBLIC_IP=<VPS public IPv4>
   TURN_CERT_DIR=/opt/foryou/turn/certs
   ```
6. **Start it:** it starts with the rest of the platform (`infra/oracle/deploy.sh`) → `docker compose logs -f turn`
7. **Backend** (wherever it runs) `.env`:
   ```
   TURN_SHARED_SECRET=<same secret>
   TURN_SERVERS=turn:turn.<your-domain>:3478?transport=udp,turn:turn.<your-domain>:3478?transport=tcp,turns:turn.<your-domain>:5349?transport=tcp
   ```
   Restart the backend. Production refuses to start if the secret is shorter than 32 characters.

## Test it

- **Credentials:** `turnutils_uclient -y -W "<secret>" -c -n 3 turn.<your-domain>` → "Total lost packets 0".
  With a wrong secret it must fail ("Cannot complete Allocation").
- **A real call:** phone on mobile data (Wi-Fi off) ↔ laptop on Wi-Fi. It should connect in a few seconds.
- In Chrome, `chrome://webrtc-internals` → the selected candidate pair shows `relay` when the relay is used.

## Security built in

- Only signed-in users get credentials; they expire; the secret stays on the servers.
- The relay **refuses to forward into private networks** (`denied-peer-ip` for 10/8, 172.16/12, 192.168/16,
  127/8, 169.254/16 incl. cloud metadata, CGNAT 100.64/10, IPv6 private) — it can't be used to reach your
  servers or the provider's internal network.
- Per-credential and server-wide session limits and a per-session bandwidth cap stop abuse.
- TLS 1.2+ only on 5349; no admin CLI; no software version advertised.
- Relay logs contain an opaque per-user reference, not the user id.

## Scaling

Only calls that can't connect directly use the relay (typically 15–30%). Bandwidth is the main cost:
roughly 0.1 MB/s per voice call and 0.3–1.5 MB/s per video call through the relay.

- **More capacity:** add servers (same secret) and list them all in `TURN_SERVERS`; browsers try them and
  use the one that answers best.
- **Other regions:** e.g. `turn-mum`, `turn-hyd`, `turn-del` subdomains; list all.
- Watch bandwidth and CPU on each relay; raise `total-quota` / add servers before they saturate.
