"""Every HTTP/WebSocket router of the platform, and which admin feature switch guards it.

Services the admin can switch off answer 403 "feature_disabled" while off. The shared core
(health, accounts, notifications) is always on.
"""

from app.core import health
from app.modules.accounts.routers import auth, profile
from app.modules.admin import features
from app.modules.admin.router import public as platform_router
from app.modules.admin.router import router as admin_router
from app.modules.devices.router import router as devices_router
from app.modules.mcp.router import router as mcp_router
from app.modules.messenger.routers import attachments, calls, contacts, keys, messages, users
from app.modules.notifications.routers import push
from app.modules.support.router import router as support_router
from app.modules.weather.router import router as weather_router

MESSENGER = [features.require("messenger")]

# (router, dependencies added when mounting)
all_routers = [
    # shared core
    (health.router, []), (auth.router, []), (profile.router, []), (push.router, []),
    # messenger (keys stay on: they belong to the account's encryption identity)
    (keys.router, []), (users.router, MESSENGER), (contacts.router, MESSENGER), (messages.router, MESSENGER),
    (attachments.router, MESSENGER),
    (calls.router, []),  # its WebSocket also serves devices and live updates; calls are gated inside
    # feature modules
    (devices_router, [features.require("devices")]),
    (weather_router, [features.require("weather")]),
    (support_router, [features.require("support")]),
    (mcp_router, []),  # checks the "mcp" switch itself (its endpoints aren't under /api)
    (platform_router, []), (admin_router, []),
]
