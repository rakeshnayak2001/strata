#!/bin/sh
# Vercel runs this after installing dependencies (see [tool.vercel.scripts]).
# The function only gets files below this folder, so bring in what it reads at
# run time: data, local models and the packages that run them. Then migrate the
# database and load the demo corpus: both do nothing when already up to date.
# The web app becomes plain files in public/, which Vercel serves from its CDN.
set -eu

mkdir -p evals data
cp -R ../../evals/datasets ../../evals/reports evals/
cp -R ../../data/demo data/
cp vercel.env .env

# What the `voice` extra adds to the default dependencies, at the locked versions.
export_deps() {
  uv export --frozen --no-hashes --no-dev --no-emit-project --no-annotate --no-header -q "$@" | sort
}
work=$(mktemp -d)
export_deps > "$work/default.txt"
export_deps --extra voice > "$work/voice.txt"
comm -13 "$work/default.txt" "$work/voice.txt" > "$work/vendor.txt"
uv pip install --python "$(command -v python)" --target vendor --no-deps -r "$work/vendor.txt"
export PYTHONPATH="${PYTHONPATH:+$PYTHONPATH:}$PWD/vendor"
python -m strata.providers.prefetch
du -sh vendor models

(
  cd ../web
  npm ci --no-audit --no-fund
  STATIC_EXPORT=1 NEXT_PUBLIC_API_URL="" npm run build
)
rm -rf public
cp -R ../web/out public

if [ -n "${DATABASE_URL:-}" ]; then
  python -m alembic upgrade head
  python -m strata.demo seed
else
  echo "DATABASE_URL is not set: skipping migrations and the demo corpus"
fi
