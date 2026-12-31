#!/usr/bin/env bash
# 用外部定时器（cron-job.org / Cloudflare Worker）触发 workflow_dispatch
# 需要环境变量：GH_PAT（细粒度 token，权限 Actions: Read and write）
# 用法：GH_PAT=xxx bash scripts/dispatch.sh <owner>/<repo>
set -euo pipefail
REPO="${1:?用法: dispatch.sh <owner>/<repo>}"
curl -sS -X POST \
  -H "Authorization: Bearer ${GH_PAT:?缺少 GH_PAT}" \
  -H "Accept: application/vnd.github+json" \
  -H "Content-Type: application/json" \
  "https://api.github.com/repos/${REPO}/actions/workflows/premarket.yml/dispatches" \
  -d '{"ref":"main","inputs":{"stage":"auto","force":"false"}}' \
  -w " -> HTTP %{http_code}\n"
