"""Entry point for the deployment on Vercel (docs/DEPLOY.md).

Vercel installs only the default dependencies. `vercel-build.sh` puts the
packages for local speech and search models in `vendor/`.
"""

import sys
from pathlib import Path

sys.path.append(str(Path(__file__).parent / "vendor"))

from strata.api.main import app

__all__ = ["app"]
