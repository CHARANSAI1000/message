from pathlib import Path

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_DATABASE_URL = "postgresql://messenger:messenger@localhost:5432/messenger"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: str = "development"
    database_url: str = DEV_DATABASE_URL
    db_pool_max: int = 5
    db_pool_overflow: int = 0          # extra short-lived connections allowed above db_pool_max
    db_pool_timeout_seconds: float = 5  # wait this long for a free connection, then answer 503 (no pile-ups)
    db_statement_timeout_ms: int = 0   # >0 kills runaway queries; leave 0 behind poolers that reject startup options

    # ---- Scale-out (high traffic). Without REDIS_URL everything works in one process (free tier).
    # With REDIS_URL, several instances/workers share rate limits, real-time delivery and caches.
    redis_url: str = ""
    web_concurrency: int = 1           # uvicorn workers per container (WEB_CONCURRENCY); >1 needs REDIS_URL
    # Load shedding: requests in flight per process. Beyond this the server answers 503 + Retry-After
    # immediately instead of queueing until everything times out.
    max_inflight_requests: int = 256
    # Every API client (per IP) — a broad flood guard on top of the per-feature limits.
    # Generous: many mobile users in India share one carrier-grade NAT address. Put a WAF/CDN (e.g. Cloudflare)
    # in front for real DDoS protection; this is only a last-line guard per instance.
    global_rate_limit_per_minute: int = 3000

    # Public origin the browser uses, e.g. https://my-messenger.onrender.com.
    # State-changing requests whose Origin header is not listed are rejected.
    public_origin: str = "http://localhost:8000"
    extra_allowed_origins: str = "http://localhost:5173"

    # Sessions: opaque random token in an HttpOnly cookie; only its SHA-256 is stored.
    session_idle_days: int = 7
    session_absolute_days: int = 30

    # Messages are deleted after this many days even without a disappearing timer.
    max_message_retention_days: int = 30
    max_ciphertext_bytes: int = 48_000
    max_request_bytes: int = 128_000
    cleanup_interval_seconds: int = 300  # 0 disables the background cleanup job (tests)

    # How to find the real client IP for rate limiting (never trust client-supplied values):
    # - CLIENT_IP_HEADER: a header your edge proxy overwrites, e.g. "true-client-ip" on Render/Cloudflare.
    # - TRUSTED_PROXY_HOPS: number of proxies that append to X-Forwarded-For.
    # Neither set: the TCP peer address (safe, but behind a proxy all users share one bucket).
    client_ip_header: str = ""
    trusted_proxy_hops: int = 0

    # Sign in with Google (OAuth 2.0 Web client ID). Empty disables the Google button.
    google_client_id: str = ""

    # Email for one-time codes. Provider "smtp" (e.g. Gmail) or "brevo" (HTTPS API — use this on hosts
    # that block SMTP ports, such as Render's free tier). With neither configured (dev only) codes are logged.
    email_provider: str = "smtp"
    brevo_api_key: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from_email: str = "no-reply@example.com"
    smtp_from_name: str = "ForYou"
    otp_ttl_minutes: int = 10
    # DEVELOPMENT ONLY: also print one-time codes in the server terminal (even when email works).
    # Refused in production: anyone with log access could sign in as any user.
    dev_print_email_codes: bool = False
    otp_max_attempts: int = 5
    unverified_account_hours: int = 24

    # Media: encrypted attachments are stored in PostgreSQL (fine for small/free deployments).
    max_attachment_bytes: int = 10 * 1024 * 1024
    max_avatar_bytes: int = 300 * 1024
    message_edit_minutes: int = 15

    # Calls: STUN is always included. For networks that block direct calls (mobile data, strict routers)
    # add a TURN relay. Preferred: OUR OWN coturn servers with short-lived credentials (no third party):
    #   TURN_SERVERS = comma-separated turn:/turns: URLs of our relays
    #   TURN_SHARED_SECRET = the same long random secret as coturn's static-auth-secret
    # Alternatives kept for compatibility: static TURN_URLS/USERNAME/CREDENTIAL, or Cloudflare.
    turn_servers: str = ""
    turn_shared_secret: str = ""
    turn_credential_ttl_seconds: int = 6 * 3600

    # Web Push (ring/notify when the app is closed). Generate with `make vapid`.
    vapid_public_key: str = ""
    vapid_private_key: str = ""
    vapid_subject: str = "mailto:admin@example.com"

    # Firebase Cloud Messaging for the native apps (service-account JSON text, or base64 of it).
    fcm_service_account_json: str = ""

    # ---- Platform admin (exactly one). On start-up this account becomes admin (created if missing, using
    # ADMIN_PASSWORD only for that first creation; it is stored hashed). Any other admin is demoted.
    admin_email: str = ""
    admin_password: str = ""
    admin_session_hours: int = 12  # admin console needs a fresh unlock this often
    admin_idle_minutes: int = 15   # console locks after this long without admin activity
    admin_stepup_minutes: int = 5  # sensitive actions need a confirmation this recent
    # Optional: only these networks may use the admin console (comma-separated CIDRs, e.g. "49.36.0.0/16").
    # Kept in .env on purpose: a mistake in the portal could otherwise lock the admin out.
    admin_allowed_networks: str = ""
    # true = the admin MUST use two-step sign-in (it can't be turned off in the portal). Recommended in production.
    admin_require_two_step: bool = False

    # ---- Encryption at rest for personal data (see app/core/crypto.py). `make data-keys` prints both.
    # Required in production; development uses fixed insecure keys and logs a warning.
    data_encryption_keys: str = ""   # "1:<base64 32 bytes>" (add "2:…" to rotate; newest version encrypts)
    data_index_key: str = ""         # base64 32 bytes, for blind-index lookups (e.g. find account by email)

    # ---- Find My Device
    # AES-256-GCM key (base64 of 32 random bytes) that encrypts stored device locations at rest.
    # Generate with `make location-key`. Required in production; development derives a fixed dev key.
    location_encryption_key: str = ""
    device_location_history: int = 50          # points kept per device (trail on the map)
    device_location_retention_days: int = 30   # older points are deleted
    device_command_ttl_seconds: int = 600      # an undelivered locate/ring command expires after this

    # ---- Weather & solar module (public data providers; responses are cached and shared)
    open_meteo_base_url: str = "https://api.open-meteo.com/v1"
    open_meteo_geocoding_url: str = "https://geocoding-api.open-meteo.com/v1/search"
    open_meteo_flood_url: str = "https://flood-api.open-meteo.com/v1/flood"
    open_street_map_reverse_url: str = "https://nominatim.openstreetmap.org/reverse"
    usgs_earthquake_url: str = "https://earthquake.usgs.gov/fdsnws/event/1/query"
    weather_default_latitude: float = 17.385
    weather_default_longitude: float = 78.486
    weather_default_location_name: str = "Hyderabad"
    solar_system_efficiency: float = 0.75
    imd_alerts_enabled: bool = True
    imd_api_base_url: str = "https://api.imd.gov.in/api/v1"
    imd_alerts_feed_url: str = "https://api.imd.gov.in/api/v1/cyclone_track"
    imd_cyclone_wind_url: str = "https://api.imd.gov.in/api/v1/cyclone_wind"
    imd_cyclone_cone_url: str = "https://api.imd.gov.in/api/v1/cyclone_cou"
    imd_api_auth_header_name: str = "Authorization"
    imd_api_authorization_header: str = ""
    weather_upstream_concurrency: int = 16     # max simultaneous calls to outside weather providers per process

    # Built React app. Served from the same origin, so no CORS is needed.
    static_dir: Path = Path(__file__).resolve().parents[2] / "static"  # apps/api/static (dev) or /app/static (Docker)

    @property
    def is_production(self) -> bool:
        return self.environment.lower() == "production"

    @property
    def push_enabled(self) -> bool:
        return bool(self.vapid_public_key and self.vapid_private_key)

    @property
    def email_delivery_enabled(self) -> bool:
        if self.email_provider.lower() == "brevo":
            return bool(self.brevo_api_key)
        return bool(self.smtp_host)

    @property
    def allowed_origins(self) -> set[str]:
        origins = {self.public_origin.rstrip("/")}
        if not self.is_production:
            origins |= {o.strip().rstrip("/") for o in self.extra_allowed_origins.split(",") if o.strip()}
        return origins

    @property
    def cookie_name(self) -> str:
        # The __Host- prefix forces Secure, Path=/ and no Domain in the browser.
        return "__Host-sm_session" if self.is_production else "sm_session"

    @model_validator(mode="after")
    def check_production(self):
        if self.is_production:
            if self.database_url == DEV_DATABASE_URL:
                raise ValueError("Production requires DATABASE_URL")
            if not self.public_origin.startswith("https://"):
                raise ValueError("Production requires an https:// PUBLIC_ORIGIN")
            if self.dev_print_email_codes:
                raise ValueError("DEV_PRINT_EMAIL_CODES must be off in production")
            if not self.data_encryption_keys or not self.data_index_key:
                raise ValueError("Production requires DATA_ENCRYPTION_KEYS and DATA_INDEX_KEY (run `make data-keys`)")
            if not self.location_encryption_key:
                raise ValueError("Production requires LOCATION_ENCRYPTION_KEY (run `make location-key`)")
        if self.turn_servers.strip() and len(self.turn_shared_secret) < 32:
            raise ValueError("TURN_SERVERS needs TURN_SHARED_SECRET of at least 32 characters (make turn-secret)")
        if self.web_concurrency > 1 and not self.redis_url:
            raise ValueError("WEB_CONCURRENCY > 1 requires REDIS_URL (shared rate limits and real-time delivery)")
        return self


settings = Settings()
