#!/usr/bin/env bash
# 构建全部证明，检查它们的公理，再写 rules.json。失败时，rules.json 保持原样。
set -euo pipefail
cd "$(dirname "$0")"
lake exe cache get
lake build
lake exe export rules.json
