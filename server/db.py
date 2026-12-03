"""Re-exportación retrocompatible de `core.db` para `server.*` y pruebas existentes."""
from __future__ import annotations

from core.db import *  # noqa: F401,F403
from core.db import __all__  # noqa: F401
