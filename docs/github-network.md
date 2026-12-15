# GitHub 推送网络说明（本机专用）

## 现象与根因（2026-12-10 实测）

- `git push` 超时：全局 git 配置 `url.https://ghfast.top/https://github.com/.insteadOf` 把 remote 重写到 ghfast.top 镜像，该镜像 SSL 连接超时。
- 绕过镜像直连仍超时：本机 DNS 把 `github.com` 解析到 `57.155.223.240`（非 GitHub 真实 IP，TCP 443 不通）；`api.github.com` 正常（gh CLI 可用）。
- 经 AliDNS DoH（`https://dns.alidns.com/resolve`）取得真实 IP（当日为 `20.6.7.17`），`curl --resolve` 钉住后 HTTPS 200，推送成功。

## 推荐做法：仓库级脚本（不动系统）

```bash
scripts/git-github.sh fetch origin
scripts/git-github.sh push -u origin master
scripts/git-github.sh push -u origin main
```

脚本只做三件事，全部按次生效、不改任何持久配置：

1. 探测系统解析 IP 的 443 可达性，并合并 AliDNS/DNSPod 两家 DoH 的全部 A 记录逐个探测（GitHub 多 IP、可达性随时间波动；DoH 偶尔也返回被污染的假 IP，靠探测过滤），选第一个可达的。探测用 HEAD 请求——GitHub 首页正文较大，GET 会因下载超时把可达 IP 误判为不通；
2. `git -c http.curloptResolve=github.com:443:<IP>` 钉住本次连接的 IP；
3. `GIT_CONFIG_GLOBAL=/dev/null` 绕过全局 insteadOf 重写，凭据用 `gh auth git-credential`。

提交（`git commit`）仍用普通 git；脚本仅用于 fetch/push/ls-remote 等网络操作。

## 根治建议（需用户自行决定，脚本不代做）

- **修 DNS**：排查本机 DNS/代理工具为何把 github.com 解析到 57.155.223.240（ hosts 文件当日无 github 条目，疑似上游 DNS 或代理软件所致）；恢复正确解析后普通 `git push` 即可用。
- **镜像重写**：全局 `url.insteadOf` 指向的 ghfast.top 已失效。若不再需要镜像，可 `git config --global --unset url.https://ghfast.top/https://github.com/.insteadOf`（会影响本机所有仓库，慎用）；或保留全局配置、仅用本脚本绕过。
- GitHub 真实 IP 会变化，脚本每次动态解析，不写死 IP。