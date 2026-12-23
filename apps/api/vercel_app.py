"""Entry point for the deployment on Vercel (docs/DEPLOY.md).

Vercel installs only the default dependencies. `vercel-build.sh` puts the
packages for local speech and search models in `vendor/`, and the web app in `dist/`.
"""

import sys
from pathlib import Path

sys.path.append(str(Path(__file__).parent / "vendor"))

from strata.api.main import app

# Behind every API route. Vercel copies these files to its CDN.
app.frontend("/", directory="dist", fallback="404.html", check_dir=False)

__all__ = ["app"]
