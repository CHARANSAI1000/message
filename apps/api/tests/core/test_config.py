from app.core.config import settings
from app.core.database import BACKEND_DIR  # apps/api, wherever the tests live


def test_static_dir_points_at_backend_static():
    # Docker copies the built web app to /app/static, i.e. <backend>/static.
    assert settings.static_dir == BACKEND_DIR / "static"
