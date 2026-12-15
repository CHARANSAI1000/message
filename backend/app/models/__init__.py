"""ORM models. Importing this package registers every table on Base.metadata (used by Alembic)."""

from app.models.attachment import Attachment
from app.models.auth_session import AuthSession
from app.models.base import Base
from app.models.block import Block
from app.models.contact import Contact
from app.models.device_token import DeviceToken
from app.models.email_code import EmailCode
from app.models.message import Message, message_rev_seq
from app.models.public_key import PublicKey
from app.models.push_subscription import PushSubscription
from app.models.user import User

# Platform modules register their tables on the same metadata (one database, one migration history).
from app.modules.devices.models import Device, DeviceCommand, DeviceLocation  # noqa: E402
from app.modules.admin.models import AuditEntry, PlatformFeature  # noqa: E402
from app.modules.weather.models import WeatherLocation, WeatherSettings  # noqa: E402
from app.modules.support.models import SupportCase  # noqa: E402
from app.modules.mcp.models import McpAuthCode, McpClient, McpGrant, McpRingRequest, McpToken, McpToolSetting  # noqa: E402

__all__ = ["McpAuthCode", "McpClient", "McpGrant", "McpRingRequest", "McpToken", "McpToolSetting", "SupportCase", "AuditEntry", "PlatformFeature", "Device", "DeviceCommand", "DeviceLocation", "WeatherLocation", "WeatherSettings", "Attachment", "AuthSession", "Base", "Block", "Contact", "DeviceToken", "EmailCode", "Message", "PublicKey", "PushSubscription", "User", "message_rev_seq"]
