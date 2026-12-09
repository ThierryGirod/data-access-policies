#!/usr/bin/env bash
# Access-policy pipeline for ONE environment – the same steps run in CI and on a laptop.
#   scripts/pipeline.sh <env> plan    validate standards, test + evaluate guardrails, render, tofu plan
#   scripts/pipeline.sh <env> apply   … and tofu apply, then write status/<env>/applied.json for the bridge
# <env> is dev, int or prod (config/environments.yaml). Each environment has its own OpenTofu state:
# CI writes infra/<root>/backend_override.tf for remote state; without it, state is local per environment.
set -euo pipefail
ENV="${1:?usage: pipeline.sh <dev|int|prod> <plan|apply>}"
MODE="${2:-plan}"
cd "$(dirname "$0")/.."

echo "::group::1. Standards (ODPS / ODCS / ODRL schemas)"
python render/validate_standards.py
echo "::endgroup::"

echo "::group::2. Guardrail unit tests (OPA)"
opa check --strict policies
opa test policies
echo "::endgroup::"

echo "::group::3. Evaluate agreements and render OpenTofu for $ENV"
python render/render.py --env "$ENV"
echo "::endgroup::"

roots=(databricks)
[ "${APIM_ENABLED:-false}" = "true" ] && [ "$ENV" != "dev" ] && roots+=(apim)

for r in "${roots[@]}"; do
  echo "::group::4. tofu $MODE – $ENV / $r"
  (
    cd "infra/$r"
    export TF_DATA_DIR=".terraform-$ENV"
    if [ ! -f backend_override.tf ] || grep -q "local-per-env" backend_override.tf; then
      printf '# local-per-env (written by pipeline.sh)\nterraform {\n  backend "local" {\n    path = "terraform.%s.tfstate"\n  }\n}\n' "$ENV" > backend_override.tf
    fi
    tofu init -input=false -no-color -reconfigure >/dev/null
    tofu plan -input=false -no-color -out=tfplan
    if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
      { echo "### tofu plan – $ENV / $r"; echo '```'; tofu show -no-color tfplan | tail -n 200; echo '```'; } >> "$GITHUB_STEP_SUMMARY"
    fi
    if [ "$MODE" = "apply" ]; then
      tofu apply -input=false -no-color -auto-approve tfplan
    fi
  )
  echo "::endgroup::"
done

if [ "$MODE" = "apply" ]; then
  python render/render.py --env "$ENV" --mark-applied
fi
