#!/bin/sh
# Vercel runs this after installing dependencies (see [tool.vercel.scripts]).
# The function only gets files below this folder, so bring in what it reads at
# run time. Then migrate the database and load the demo corpus: both do nothing
# when they are already up to date.
set -eu

mkdir -p evals data
cp -R ../../evals/datasets ../../evals/reports evals/
cp -R ../../data/demo data/
cp vercel.env .env

if [ -n "${DATABASE_URL:-}" ]; then
  python -m alembic upgrade head
  python -m strata.demo seed
else
  echo "DATABASE_URL is not set: skipping migrations and the demo corpus"
fi
