#!/usr/bin/env bash
# git-github.sh — 本仓库专用的 GitHub 网络兜底包装（只作用于经此脚本的调用）。
#
# 背景：本机 DNS 曾把 github.com 解析到假 IP（57.155.223.240，TCP 443 不通），
# 全局 url.insteadOf 又把 remote 重写到已失效的 ghfast.top 镜像。本脚本：
#   1) 探测系统解析的 IP 是否可达；不可达时经 AliDNS DoH 取真实 IP；
#   2) 用 http.curloptResolve 按次钉住该 IP（不改系统 DNS/hosts）；
#   3) 用 GIT_CONFIG_GLOBAL=/dev/null 绕过全局 insteadOf 重写（不改全局配置），
#      凭据走 gh auth git-credential（需已 gh auth login）。
#
# 用法：scripts/git-github.sh fetch origin
#       scripts/git-github.sh push -u origin master
#       scripts/git-github.sh ls-remote origin
# 注意：提交（commit）请直接用 git（本脚本绕过全局配置，会丢 user.name/email）。
set -euo pipefail
HOST=github.com

# HEAD 探测：GitHub 首页正文较大，GET 会因下载超时误判；只验证 TLS+响应头即可。
# 慢网下 TLS 握手可能超过 6 秒（2026-12-30 夜间两次误判「不可达」，实际 25s 内可完成）：
# 分两轮探测——第一轮 12s 保持快路径，全部失败再放宽到 25s 复探，避免把可达 IP 误判为不可达。
probe() { curl -s -o /dev/null --head --max-time "$2" --resolve "$HOST:443:$1" "https://$HOST/"; }

# 候选 IP：系统解析 + AliDNS/DNSPod DoH 的全部 A 记录（GitHub 多 IP，可达性各异，逐个探测择优；
# DoH 偶尔也会返回被污染的假 IP，靠探测过滤）
candidates=$(dscacheutil -q host -a name "$HOST" | awk '/ip_address/{print $2}')
doh=$( for url in "https://dns.alidns.com/resolve?name=$HOST&type=A" "https://doh.pub/dns-query?name=$HOST&type=A"; do
  curl -s --max-time 8 -H 'accept: application/dns-json' "$url" \
  | python3 -c 'import json,sys
try:
    d = json.load(sys.stdin)
    print("\n".join(a["data"] for a in d.get("Answer", []) if a.get("type") == 1))
except Exception:
    pass' 2>/dev/null || true
done )
candidates=$(printf '%s\n%s\n' "$candidates" "$doh" | awk 'NF && !seen[$0]++')
ip=""
for budget in 12 25; do
  for cand in $candidates; do
    if probe "$cand" "$budget"; then ip=$cand; break; fi
  done
  [ -n "$ip" ] && break
done
if [ -z "$ip" ]; then
  echo "github.com 不可达（已按 12s/25s 两轮探测候选 IP：$(echo $candidates | tr '\n' ' ')）。请检查网络，或稍后重试。" >&2
  exit 1
fi
echo "github.com -> $ip（按次钉住，未改系统 DNS/全局配置）" >&2
exec env GIT_CONFIG_GLOBAL=/dev/null git \
  -c credential.helper='!gh auth git-credential' \
  -c "http.curloptResolve=$HOST:443:$ip" "$@"