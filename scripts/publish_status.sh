#!/usr/bin/env bash
# Commit status/<env>/ after a successful apply so the environment's bridge can read it.
set -euo pipefail
ENV="${1:?usage: publish_status.sh <env>}"
cd "$(dirname "$0")/.."
git config user.name  "access-policy-bot"
git config user.email "access-policy-bot@users.noreply.github.com"
git add "status/$ENV"
git diff --cached --quiet && exit 0
git commit -q -m "status($ENV): enforced ${GITHUB_SHA:0:7} [skip ci]"
for i in 1 2 3; do
  git pull -q --rebase --autostash && git push -q && exit 0
  sleep $((i * 5))
done
echo "could not push status for $ENV" >&2
exit 1
