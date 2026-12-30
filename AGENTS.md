# AGENTS.md — Router Proxy Panel 自动化部署指南

本文件写给 **AI 编程 Agent**：当用户把本仓库交给你，并说「按 AGENTS.md 部署 / 一键部署」时，按本文件执行。
先读 [`README.md`](README.md)（架构、限制、安全说明），本文件是执行手册。

**部署目标**：OpenWrt 路由器按 IP 分流 → Linux 代理主机上的 mihomo 透明代理（REDIRECT + TPROXY）→
Windows 面板管理（可选：Home Assistant 集成 + 仪表盘）。

**一句话流程**：收齐变量 → 预检 → 部署代理主机 → 部署 Windows 面板 → 面板开关下发路由器规则 →
端到端验证 →（可选）安装 HA 集成 → 交付。

---

## 0. 先收集变量（向用户询问，不要猜测）

| 变量 | 含义 | 示例 | 必填 |
|---|---|---|---|
| `ROUTER_HOST` | 路由器 LAN IP | `192.168.1.1` | ✅ |
| `ROUTER_SSH_PORT` | 路由器 SSH 端口 | `22` | ✅ |
| `ROUTER_SSH_USER` | 路由器 SSH 用户 | `root` | ✅ |
| `ROUTER_SSH_PASS` | 路由器 SSH 密码 | — | ✅ |
| `ROUTER_LAN_IF` | 路由器 LAN 接口 | `br-lan` | ✅ |
| `LAN_CIDR` | 局域网网段 | `192.168.1.0/24` | ✅ |
| `PROXY_HOST` | 代理主机（mihomo 所在 Linux）LAN IP | `192.168.1.66` | ✅ |
| `PROXY_SSH_PORT` / `PROXY_SSH_USER` / `PROXY_SSH_PASS` | 代理主机 SSH | `22` / `root` / — | ✅ |
| `PROXY_LAN_IF` | 代理主机接 LAN 的网卡 | `eth0` | ✅ |
| `SUB_URL` | mihomo/Clash 订阅地址 | `https://…` | ✅ |
| `PANEL_HOST_IP` | 面板主机（Windows）LAN IP | `192.168.1.100` | ✅ |
| `PANEL_WEB_USER` / `PANEL_WEB_PASS` | 面板登录账号 / 密码（强随机） | `admin` / 随机 | ✅ |
| `MIHOMO_BIN` | 代理主机 mihomo 路径 | `/usr/local/bin/mihomo` | 默认值 |
| `HA_URL` / `HA_TOKEN` | Home Assistant 地址 / 长期令牌（可选） | `http://192.168.1.66:8123` | ❌ 可选 |

说明与规则：

- 任何凭据只放在本机运行时文件（`config.json` 等，已 `.gitignore`）或环境变量里；**不要写进仓库任何受控文件**，不要 `git add -f`，交付时不要在总结里回显密码。
- 先做只读探测，再改动；不要动用户路由器/代理主机/HA 上与本项目无关的服务和规则。
- 浏览器里访问面板使用 `http://<PANEL_HOST_IP>:10146`（或面板机本机 `127.0.0.1:10146`）。

---

## 1. 预检（只读）

```bash
# 路由器（需 OpenWrt，iptables+ipset，fw3）
ssh -p $ROUTER_SSH_PORT $ROUTER_SSH_USER@$ROUTER_HOST 'uname -a; which ipset iptables ip; iptables -V; mkdir -p /data && df -k /data; crontab -l 2>/dev/null | tail -5'
# 说明：若没有 ipset → 让用户执行 opkg update && opkg install ipset；/data 不可写 → 见 README「已知限制」

# 代理主机
ssh -p $PROXY_SSH_PORT $PROXY_SSH_USER@$PROXY_HOST 'uname -a; systemctl --version | head -1; which python3 curl ip iptables; python3 -c "import yaml; print(\"PyYAML ok\")"; ls -l /usr/local/bin/mihomo 2>/dev/null; ss -ltnp 2>/dev/null | grep -E ":(7890|7893|7895|9090) " || true'

# 面板主机（Windows，本地执行）
python --version    # 需 3.10+
ssh -V              # 系统 OpenSSH 客户端
```

冲突处理：若 `7890/7893/7895/9090` 已被占用，先问用户是否可停用旧服务/换端口（换端口需同步改 `proxy-host` 与面板 `config.json`）；
若 mihomo 未安装，按 README 从官方 Releases 安装对应架构到 `/usr/local/bin/mihomo`（Linux amd64/arm64）。

---

## 2. 部署代理主机（Linux）

```bash
# 2.1 获取仓库（在能访问 GitHub 的机器上执行；面板主机或代理主机均可）
git clone https://github.com/yangyang8002/router-proxy-panel.git
cd router-proxy-panel

# 2.2 复制文件到代理主机（把 PORT/USER 换成实际值）
scp -P $PROXY_SSH_PORT proxy-host/mihomo-build-config.py proxy-host/mihomo-select.py \
    proxy-host/mihomo-tproxy.sh proxy-host/mihomo-sub-update.sh proxy-host/rpp-perip-apply.py \
    $PROXY_SSH_USER@$PROXY_HOST:/usr/local/sbin/
scp -P $PROXY_SSH_PORT proxy-host/mihomo.service proxy-host/mihomo-tproxy.service \
    proxy-host/mihomo-sub-update.service proxy-host/mihomo-sub-update.timer \
    $PROXY_SSH_USER@$PROXY_HOST:/etc/systemd/system/
```

```bash
# 2.3 在代理主机上执行（ssh 登录后）
chmod 755 /usr/local/sbin/mihomo-build-config.py /usr/local/sbin/mihomo-select \
          /usr/local/sbin/mihomo-tproxy.sh /usr/local/sbin/mihomo-sub-update.sh \
          /usr/local/sbin/rpp-perip-apply.py
python3 -c "import yaml" 2>/dev/null || apt-get install -y python3-yaml
mkdir -p /etc/mihomo && chmod 700 /etc/mihomo
if [ ! -s /etc/mihomo/api_secret ]; then openssl rand -hex 16 > /etc/mihomo/api_secret; chmod 600 /etc/mihomo/api_secret; fi
printf '%s\n' "$SUB_URL" > /etc/mihomo/subscription.url && chmod 600 /etc/mihomo/subscription.url

# 首次拉订阅并构建配置（会设置 redir/tproxy/mixed/controller/sniffer/dns 等）
curl -fsSL -A 'clash.meta/1.19.36' -o /tmp/sub.yaml "$(cat /etc/mihomo/subscription.url)"
python3 /usr/local/sbin/mihomo-build-config.py /tmp/sub.yaml /etc/mihomo/config.yaml
chmod 600 /etc/mihomo/config.yaml && rm -f /tmp/sub.yaml
/usr/local/bin/mihomo -t -d /etc/mihomo -f /etc/mihomo/config.yaml

systemctl daemon-reload
systemctl enable --now mihomo.service mihomo-tproxy.service mihomo-sub-update.timer
systemctl is-active mihomo mihomo-tproxy
curl -s -H "Authorization: Bearer $(cat /etc/mihomo/api_secret)" http://127.0.0.1:9090/version; echo
/usr/local/sbin/mihomo-tproxy.sh status
```

要点：

- `mihomo-tproxy.sh` 默认网卡 `eth0`、LAN 网段自动推导；不对时用 `RPP_IN_IF` / `RPP_LAN_NET` 覆盖（可加到
  `/etc/systemd/system/mihomo-tproxy.service` 的 `[Service]` 里 `Environment=` 后 `systemctl daemon-reload && systemctl restart mihomo-tproxy`）。
- 若主机 `:53` 被 DNS 服务占用（AdGuard Home 等）：`mihomo-build-config.py` 已把 `dns.listen` 设为 `127.0.0.1:1053`；同时提醒用户**不要把 DNS 服务器 IP 加入分流列表**。
- 记录 `API_SECRET=/etc/mihomo/api_secret` 的值供面板 `mihomo_secret` 使用（不要输出到聊天/日志）。
- 若要只允许本机访问 controller：设 `RPP_EXT_CONTROLLER=127.0.0.1:9090` 后重新构建配置；默认 `0.0.0.0:9090` 带 secret。

---

## 3. 部署 Windows 面板

把仓库放到 Windows 面板机（如 `C:\rpp`），PowerShell 中：

```powershell
cd C:\rpp
Copy-Item config.example.json config.json
# 编辑 config.json（或由脚本写入）：router_host / router_port / router_user / proxy_ip / panel_host /
# lan_if / mihomo_url / mihomo_secret / proxy_group(可留空)
```

需要写入的关键值：`router_host=$ROUTER_HOST`、`proxy_ip=$PROXY_HOST`、`mihomo_url=http://$PROXY_HOST:9090`、
`mihomo_secret=<API_SECRET>`、`lan_if=$ROUTER_LAN_IF`、`proxy_ssh_port=$PROXY_SSH_PORT`（每 IP 节点同步用；密码与路由器 SSH 密码相同）。
`password_dpapi` 与 `webui_*` 不要手填，交给面板生成。

```powershell
# 3.1 设置路由器 SSH 密码（DPAPI 加密落盘）；经 stdin 传入，避免出现在命令行参数/进程列表里
$ROUTER_SSH_PASS | python app.py --password-stdin

# 3.2 启动面板（前台调试）
python app.py
# 另一个窗口/浏览器打开 http://127.0.0.1:10146
```

- 首次进入页面「连接设置」：设置 **WebUI 用户名 / 新密码**（密码只存 PBKDF2 哈希）并保存（保存会立即生效，之后所有请求需 Basic Auth）。
- 确认「连接设置」中地址正确、`代理主机端口` 是 mihomo 的 mixed 端口（默认 7890）。
- 需要其他设备访问：放行 Windows 防火墙 TCP 10146（仅私有网络）。
- 验证 API（PowerShell）：

  ```powershell
  $b64 = [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes("$PANEL_WEB_USER:$PANEL_WEB_PASS"))
  $h = @{ Authorization = "Basic $b64" }
  Invoke-RestMethod "http://$PANEL_HOST_IP:10146/api/status" -Headers $h | ConvertTo-Json -Depth 5
  ```

- 开机自启（可选）：把 `pythonw.exe app.py` 的快捷方式放到 `shell:startup`（用户登录后自启）。
- 面板进程：`pythonw app.py`（无窗口）；停止：结束对应 pythonw 进程。

---

## 4. 让面板下发路由器规则

面板已内置路由器脚本（`app.py` 的 `ROUTER_SH`），**无需手工复制任何文件到路由器**。流程：

1. 在面板「匹配方式」选择 `src`（按来源设备）或 `dst`（按目标 IP）。
2. 添加 IP：`src` 加设备 IP（如 `192.168.1.23`）；`dst` 加目标 IP/CIDR。
3. 打开「代理转发总开关」。面板会：SSH 到路由器 → 写 `/data/rpp/rpp.sh`、`/data/rpp/ips`、`/data/rpp/enabled`
   → 应用 ipset / iptables / ip rule / ip route → 添加 crontab `* * * * * /data/rpp/rpp.sh ensure` → 校验。
4. 断言：`GET /api/status` 中 `enabled=true`、`paused=null`、`proxy_online=true`，
   且 `router` 的 `rule / nat / fwd / ips / iprule / route` 全部为 `"1"`、`cron` 为 `"1"`。
   否则查看 `/data/rpp/rpp.sh status` 或页面事件日志。

> 也可用 `python tools/test_deploy.py` 仅下发脚本（不启用）。出现错误 → 查 SSH 连通性、`ipset` 是否安装、`/data` 是否可写、`lan_if` 是否 `br-lan`。

---

## 5. 端到端验证（必须做）

- 面板：`/api/status` 正常；`/api/nodes` 能列出节点；`/api/stats` 有数值。
- 代理主机：`systemctl is-active mihomo mihomo-tproxy`；`mihomo-tproxy.sh status` 各计数为 1；
  `journalctl -u mihomo -n 20 --no-pager` 无致命错误。
- 在被加入列表的设备上（`src` 模式）或访问被加入的目标 IP（`dst` 模式）：

  ```bash
  curl -s -o /dev/null -w '%{http_code}\n' --max-time 10 https://www.google.com/generate_204   # 期望 204（走代理）
  ```

- 面板「数据统计」的活跃连接 / 速率有变化；mihomo 日志出现对应连接。
- 每 IP 节点（可选）：临时给测试 IP 选一个节点，`GET /api/status` 的 `perip_rules` 应出现 `SRC-IP-CIDR,10.66.a.b/32,<节点>`，
  代理主机 `/etc/mihomo/config.yaml` 的 `rules[0]` 为该规则，`journalctl -u mihomo` 出现 `match SrcIPCIDR(10.66.a.b/32) using <节点>`；
  测完把测试 IP 的节点清空（或删除测试 IP）。
- 看门狗（可选，会影响在用设备）：`systemctl stop mihomo` → 5 秒内面板应显示已摘除并 `paused`；`systemctl start mihomo` → 自动恢复。**执行前告知用户**。
- 不要验证时把本机 IP 留在列表里——验证完删掉临时条目，恢复用户原始列表。

---

## 6. Home Assistant 集成（可选，用户要求时才做）

```bash
# 复制到 HA 配置目录（Docker 中宿主机路径示例：/opt/.../home-assistant/data；群晖/HAOS 对应 /config）
cp -r homeassistant/custom_components/rpp <HA_CONFIG_DIR>/custom_components/rpp
```

1. **重启 Home Assistant**（自定义组件新增/修改 Python 需要重启；先确认可接受短暂中断）。
2. 网页：设置 → 设备与服务 → 添加集成 → 搜「Router Proxy Panel」→ 填面板 URL（`http://<PANEL_HOST_IP>:10146`）+
   `PANEL_WEB_USER` / `PANEL_WEB_PASS`。
3. 可选自动化创建配置条目（需要 HA 长期访问令牌，在 HA 个人资料 → 安全 → 长期访问令牌 创建）：

   ```bash
   # 打开 flow
   curl -s -X POST "$HA_URL/api/config/config_entries/flow" \
     -H "Authorization: Bearer $HA_TOKEN" -H "Content-Type: application/json" \
     -d '{"handler":"rpp"}'
   # 从上一步取 flow_id 后提交
   curl -s -X POST "$HA_URL/api/config/config_entries/flow/<FLOW_ID>" \
     -H "Authorization: Bearer $HA_TOKEN" -H "Content-Type: application/json" \
     -d "{\"url\":\"http://$PANEL_HOST_IP:10146\",\"username\":\"$PANEL_WEB_USER\",\"password\":\"$PANEL_WEB_PASS\"}"
   ```
4. 验证：HA 中应出现 19 个 `router_proxy_panel_*` 实体（switch/select/button/sensor/todo）和 `rpp.*` 8 个服务；
   调用 `rpp.delay_test`、`button.press` 应成功。HA 日志只应有正常的「custom integration rpp not tested」提示。
5. 可选仪表盘：用 HA WebSocket API `lovelace/dashboards/create` + `lovelace/config/save` 创建（实体 ID 见 README）。
6. 若 HA 有自带备份，先备份；**不要直接改 `.storage/auth`** 来造令牌，用 HA 自己创建的长期令牌。

---

## 7. 回滚 / 清理

按影响从大到小（先摘路由器规则）：

```bash
# 路由器（任选）：在面板关闭「代理转发总开关」；或
ssh $ROUTER_SSH_USER@$ROUTER_HOST '/data/rpp/rpp.sh clear; rm -rf /data/rpp; crontab -l 2>/dev/null | grep -v "/data/rpp/rpp.sh ensure" | crontab -'
# 代理主机：先清透明代理规则，再停服务
ssh $PROXY_SSH_USER@$PROXY_HOST 'systemctl disable --now mihomo-tproxy mihomo-sub-update.timer; /usr/local/sbin/mihomo-tproxy.sh clear; systemctl disable --now mihomo'
# 可选删除已装文件：/usr/local/sbin/{mihomo-build-config.py,mihomo-select,mihomo-tproxy.sh,mihomo-sub-update.sh}
#                 /etc/systemd/system/mihomo*.service /etc/systemd/system/mihomo-sub-update.timer
#                 谨慎：/etc/mihomo 含订阅与 config，自行决定
# 面板：结束 pythonw app.py 进程；若要彻底清除，删除 config.json / state.json / panel.log
# HA：设置 → 设备与服务 → Router Proxy Panel → 删除；删除 <HA_CONFIG>/custom_components/rpp 后重启
```

回滚前确认用户意图；`systemctl disable --now mihomo` 会影响代理主机上其他依赖它的服务。

---

## 8. 交付时给用户的清单

- 面板地址与登录方式（用户名/密码不要写进仓库和长期日志；可单独告知用户）。
- 代理主机 systemd 服务状态、透明代理规则状态。
- 路由器规则状态摘要（rule/nat/fwd/iprule/route/cron）。
- 已添加的 IP / 匹配方式 / 当前节点与延迟。
- 验证结果（204、统计、看门狗行为是否测试）。
- （如做了 HA）实体/服务数量与仪表盘位置。
- 保留的备份位置（如改动前备份了路由器 iptables-save、crontab 或 HA 备份）。
