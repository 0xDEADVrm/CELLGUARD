from app.core.db import get_db  # noqa: F401
from app.core.security import get_current_user, require_role  # noqa: F401

viewer = require_role("viewer")
analyst = require_role("analyst")
investigator = require_role("investigator")
admin = require_role("admin")
