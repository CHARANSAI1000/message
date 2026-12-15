"""Every ORM model of the platform, in one place.

Importing this module registers all tables on `Base.metadata` — Alembic (migrations/env.py) and the
test suite rely on it. Each model lives in its own feature module; add new ones here.
"""

from app.core.orm import Base
from app.core.runtime_config import PlatformConfig

# Shared platform modules
from app.modules.accounts.models.auth_session import AuthSession
from app.modules.accounts.models.email_code import EmailCode
from app.modules.accounts.models.user import User
from app.modules.messenger.models.attachment import Attachment
from app.modules.messenger.models.block import Block
from app.modules.messenger.models.contact import Contact
from app.modules.messenger.models.message import Message, message_rev_seq
from app.modules.messenger.models.public_key import PublicKey
from app.modules.notifications.models.device_token import DeviceToken
from app.modules.notifications.models.push_subscription import PushSubscription

# Feature modules
from app.modules.admin.models import AdminPasskey, AdminRecoveryCode, AuditEntry, PlatformFeature
from app.modules.devices.models import Device, DeviceCommand, DeviceLocation
from app.modules.mcp.models import (McpAuthCode, McpClient, McpGrant, McpOutsideServer, McpRingRequest, McpToken,
                                   McpToolSetting)
from app.modules.support.models import SupportCase
from app.modules.weather.models import WeatherLocation, WeatherSettings

__all__ = [
    "Base", "PlatformConfig",
    "AuthSession", "EmailCode", "User",
    "Attachment", "Block", "Contact", "Message", "PublicKey", "message_rev_seq",
    "DeviceToken", "PushSubscription",
    "AdminPasskey", "AdminRecoveryCode", "AuditEntry", "PlatformFeature",
    "Device", "DeviceCommand", "DeviceLocation",
    "McpAuthCode", "McpClient", "McpGrant", "McpOutsideServer", "McpRingRequest", "McpToken", "McpToolSetting",
    "SupportCase",
    "WeatherLocation", "WeatherSettings",
]
