from app.modules.admin import features
from app.modules.admin.router import public as platform_router
from app.modules.admin.router import router as admin_router
from app.modules.devices.router import router as devices_router
from app.modules.mcp.router import router as mcp_router
from app.modules.support.router import router as support_router
from app.modules.weather.router import router as weather_router
from app.routers import attachments, auth, calls, contacts, health, keys, messages, profile, push, users

MESSENGER = [features.require("messenger")]

# (router, dependencies added when mounting). Services the admin can switch off answer
# 403 "feature_disabled" while off. Shared core (accounts, sessions, notifications) is always on.
all_routers = [
    (health.router, []), (auth.router, []), (profile.router, []), (keys.router, []), (push.router, []),
    (users.router, MESSENGER), (contacts.router, MESSENGER), (messages.router, MESSENGER),
    (attachments.router, MESSENGER), (calls.router, []),  # calls: WebSocket also serves devices; gated inside
    (devices_router, [features.require("devices")]),
    (weather_router, [features.require("weather")]),
    (support_router, [features.require("support")]),
    (mcp_router, []),  # checks the "mcp" switch itself (its endpoints aren't under /api)
    (platform_router, []), (admin_router, []),
]
