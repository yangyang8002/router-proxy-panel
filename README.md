# Router Proxy Panel（RPP）

把「**指定设备**」或「**指定目标 IP**」的流量从 OpenWrt 路由器引流到一台 Linux 代理主机上的 [mihomo](https://github.com/MetaCubeX/mihomo)，用一体化 Web 面板来管理；同时提供 **Home Assistant 自定义集成**。

> 路由器只做 `ipset` 匹配 + `fwmark` + 策略路由，加解密和代理全部发生在代理主机的 mihomo（REDIRECT / TPROXY）里 —— 不占路由器 CPU，不用在路由器上装 Clash 内核。

[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-red.svg)](LICENSE)

---

## 特性

- **Web 控制面板**（`app.py`，仅 Python 标准库）：加入/移除 IP 或 CIDR、切换匹配方式、开关代理转发、实时查看路由器规则状态。
- **两种匹配方式**
  - `src` 来源设备模式：按**来源 IP** 匹配（手机、电脑等整个设备的流量走代理）；
  - `dst` 目标 IP 模式：按**目标 IP** 匹配（只有访问指定地址的流量走代理）。
- **代理节点管理**：下拉切换节点、测当前节点延迟、切换 rule/global/direct 路由模式、清空连接。
- **每 IP 单独选节点**：IP 列表每行有「节点」下拉，可为该 IP 单独指定代理节点（留空＝跟随主组当前节点），修改即时热重载。
  `src` 模式经「路由器 SNAT 虚拟源地址 + mihomo `SRC-IP-CIDR` 规则」实现；`dst` 模式用 `IP-CIDR` 规则。
- **实时统计**：实时上下行速率、累计流量、活跃连接数、活跃连接 Top 12、代理节点列表。
- **看门狗（fail-open）**：每 5 秒探测代理端口，并经 mihomo mixed 端口端到端探测上游（`https://www.gstatic.com/generate_204`）。
  端口不可达、或上游节点全部失败（如订阅到期）都会自动摘除路由器规则并标记 `paused`（列表内设备回退直连，不会整体断网）；
  连续 3 次探测确认后才会摘除（防抖），恢复后自动重新挂上。
- **路由器规则自愈**：规则脚本幂等重建；cron 每分钟 `ensure`，路由器重启 / 接口重拨后自动恢复。
- **源头防回环**：`src` 模式自动排除私网/组播/回环目的地址，并排除「路由器当前 WAN 公网 IP」，让 DDNS、端口映射回流访问不会被误送代理。
- **WebUI 密码保护**：HTTP Basic Auth；密码以 PBKDF2-HMAC-SHA256 哈希保存；`Host` 头白名单。
- **IPv6 不拦截、不代理**：IPv6 直连，保持原有访问方式。
- **Home Assistant 集成**：19 个实体（开关 / 下拉 / 按钮 / 传感器 / 待办清单）+ 8 个服务，可选内置仪表盘。
- **一键部署**：把仓库交给 AI Agent，按 [`AGENTS.md`](AGENTS.md) 逐步或自动完成部署。

## 架构

```
  局域网客户端 (如 192.168.1.23)          OpenWrt 路由器 192.168.1.1
        │                                        │
        │  ipset rpp: 命中 src 或 dst            │
        └─▶ mangle PREROUTING ── MARK 0x1f4 ────▶ ip rule fwmark 0x1f4 lookup 172
             (src 模式先 RETURN 私网/组播/WAN IP)     │  table 172 default via 192.168.1.66
                                                    ▼
                                    ┌──────────── 代理主机 192.168.1.66 ────────────┐
                                    │  nat    PREROUTING  TCP → RPP_REDIR →  :7893   │
                                    │  mangle PREROUTING  UDP → RPP_TPROXY → :7895   │
                                    │  rule fwmark 0x1fc table 173 (local default)   │
                                    │  mihomo: redir-port 7893 / tproxy-port 7895     │
                                    │          mixed-port 7890 / controller :9090     │
                                    │            └──▶ 节点 ──▶ Internet              │
                                    └────────────────────────────────────────────────┘
           ▲
   Windows 面板管理（Python 标准库）── SSH ──▶ 路由器（下发 /data/rpp 规则脚本）
                                      └─ HTTP ─▶ mihomo controller（节点/统计）
                                      └─ HTTP ─▶ HA 集成（可选）◀─ Home Assistant
```

## 仓库结构

```
router-proxy-panel/
├── app.py                 # 面板后端（标准库 HTTP 服务 + 路由器/代理控制）
├── index.html             # 面板前端（单页，内嵌 CSS/JS）
├── start-panel.cmd        # Windows 启动脚本（pythonw 后台 + 打开浏览器）
├── config.example.json    # 配置示例（复制为 config.json 后填写）
├── proxy-host/            # 部署到 Linux 代理主机的文件
│   ├── mihomo.service                 # mihomo systemd unit
│   ├── mihomo-build-config.py         # 订阅 YAML → mihomo 配置（加入 REDIRECT/TPROXY/sniffer 等）
│   ├── mihomo-tproxy.service          # 透明代理规则 unit
│   ├── mihomo-tproxy.sh               # TCP REDIRECT + UDP TPROXY iptables/ip rule 规则
│   ├── rpp-perip-apply.py             # 每 IP 节点规则：写 config 顶部 → mihomo -t 校验 → 热重载
│   ├── mihomo-sub-update.{service,sh,timer}  # 每日自动更新订阅并重启 mihomo
│   └── mihomo-select.py               # 命令行切换/列出节点（与面板功能重合，可选）
├── homeassistant/custom_components/rpp/  # Home Assistant 自定义集成源码
├── tools/                 # 开发/部署辅助脚本（可选）
│   ├── ssh66.py / upload66.py / rcli.py / test_deploy.py
│   ├── build_config.py / fetch_subscription.py
│   └── askpass.cmd
├── README.md
├── AGENTS.md              # 给 AI Agent 的自动化部署指南
└── LICENSE
```

## 环境要求

| 组件 | 要求 |
|---|---|
| 路由器 | OpenWrt（**iptables + ipset**，fw3；**fw4/nftables 不适用**），开放 SSH（root 密码登录），`/data` 可写（脚本固定使用 `/data/rpp`），`ipset` 包已安装 |
| 代理主机 | Linux（在 Ubuntu 24.04 上验证），systemd，mihomo 1.19+ 位于 `/usr/local/bin/mihomo`，python3 + PyYAML，`curl` |
| 面板主机 | **Windows 10/11**（路由器 SSH 密码使用 Windows DPAPI 加密，故仅支持 Windows），Python 3.10+，系统自带 OpenSSH 客户端 `ssh.exe` |
| 可选 | Home Assistant（验证于 2026.9.4） |

> 网络拓扑假设：路由器 LAN 与代理主机同网段；路由器能把流量按策略路由送到代理主机；代理主机能访问互联网和订阅节点。

## 部署

> 推荐让 AI Agent 按 [`AGENTS.md`](AGENTS.md) 执行；下面是手工步骤。

### 1. 代理主机（Linux + mihomo）

1. 安装 mihomo 到 `/usr/local/bin/mihomo`（从 [MetaCubeX/mihomo Releases](https://github.com/MetaCubeX/mihomo/releases) 下载对应架构的二进制）。
2. 安装依赖：`apt-get install -y python3 python3-yaml curl iproute2 iptables`。
3. 复制文件：

   ```bash
   git clone https://github.com/yangyang8002/router-proxy-panel.git
   cd router-proxy-panel

   install -m 755 proxy-host/mihomo-build-config.py /usr/local/sbin/
   install -m 755 proxy-host/rpp-perip-apply.py /usr/local/sbin/
   install -m 755 proxy-host/mihomo-select.py /usr/local/sbin/mihomo-select
   install -m 755 proxy-host/mihomo-tproxy.sh /usr/local/sbin/
   install -m 755 proxy-host/mihomo-sub-update.sh /usr/local/sbin/
   install -m 644 proxy-host/mihomo.service proxy-host/mihomo-tproxy.service \
                  proxy-host/mihomo-sub-update.service proxy-host/mihomo-sub-update.timer \
                  /etc/systemd/system/
   ```

4. 准备目录、API 密钥和订阅：

   ```bash
   mkdir -p /etc/mihomo && chmod 700 /etc/mihomo
   openssl rand -hex 16 > /etc/mihomo/api_secret && chmod 600 /etc/mihomo/api_secret
   echo 'https://your-subscription-url' > /etc/mihomo/subscription.url && chmod 600 /etc/mihomo/subscription.url
   ```

5. 首次生成配置并校验（`mihomo-build-config.py` 会设置 `redir-port 7893`、`tproxy-port 7895`、
   `mixed-port 7890`、`allow-lan`、`external-controller 0.0.0.0:9090` + secret、sniffer、`dns.listen 127.0.0.1:1053`、`tun.enable false`）：

   ```bash
   curl -fsSL -A 'clash.meta/1.19.36' -o /tmp/sub.yaml "$(cat /etc/mihomo/subscription.url)"
   python3 /usr/local/sbin/mihomo-build-config.py /tmp/sub.yaml /etc/mihomo/config.yaml
   chmod 600 /etc/mihomo/config.yaml && rm -f /tmp/sub.yaml
   /usr/local/bin/mihomo -t -d /etc/mihomo -f /etc/mihomo/config.yaml
   ```

6. 启动并启用开机自启：

   ```bash
   systemctl daemon-reload
   systemctl enable --now mihomo.service mihomo-tproxy.service mihomo-sub-update.timer
   systemctl is-active mihomo mihomo-tproxy
   curl -s -H "Authorization: Bearer $(cat /etc/mihomo/api_secret)" http://127.0.0.1:9090/version
   /usr/local/sbin/mihomo-tproxy.sh status
   ```

   说明：
   - `mihomo-tproxy.sh` 默认网卡 `eth0`，LAN 网段自动从该网卡地址推导（如 `192.168.1.66/24` → `192.168.1.0/24`）；
     如需修改：编辑脚本顶部或用环境变量 `RPP_IN_IF` / `RPP_LAN_NET`（可在 `mihomo-tproxy.service` 里加 `Environment=`）。
   - `mihomo-tproxy.sh` 还会匹配虚拟源网段 `10.66.0.0/16`（每 IP 节点用；可用 `RPP_ALIAS_NET` 覆盖），
     需重启 `mihomo-tproxy` 后生效（`systemctl restart mihomo-tproxy && /usr/local/sbin/mihomo-tproxy.sh status`）。
   - `external-controller` 默认监听 `0.0.0.0:9090`（带 secret），方便面板从局域网访问；只允许本机访问可设
     `RPP_EXT_CONTROLLER=127.0.0.1:9090` 后再构建配置。
   - 如果主机上已有 DNS 服务占用 `:53`（例如 AdGuard Home），mihomo 的 DNS 已改为监听 `127.0.0.1:1053`，互不冲突。
   - `mihomo-sub-update.timer` 每天 04:30 自动拉订阅 → 校验 → 替换 → 重启；失败保留旧配置。

### 2. 面板主机（Windows）

1. 安装 Python 3.10+ 并确认 `python --version`、`ssh -V` 可用；克隆本仓库到任意目录，例如 `C:\rpp`。
2. 准备配置：

   ```powershell
   cd C:\rpp
   Copy-Item config.example.json config.json
   notepad config.json     # 按「配置参考」填写 router_host / proxy_ip / mihomo_secret 等
   ```

   `mihomo_secret` 填代理主机上的 `cat /etc/mihomo/api_secret`；`proxy_group` 可留空（自动识别主代理组）。
   也可以直接运行面板，在页面「连接设置」里改地址/密码（SSH 密码用 DPAPI 加密保存）。  
   **路由器 SSH 密码**：用页面的「路由器 SSH 密码」字段，或 `python app.py --set-password` / `--password-stdin`。
3. 启动：`python app.py`（或双击 `start-panel.cmd`），浏览器打开 <http://127.0.0.1:10146>。
4. 首次进入「连接设置」设置 **WebUI 用户名 / 密码**（只保存 PBKDF2 哈希），保存后所有页面与 API 都需要 Basic Auth。
5. 防火墙：若其他设备（如 Home Assistant）需要访问面板，请在 Windows 防火墙放行 TCP `10146`（仅限专用/可信网络）。
6. 开机自启（可选）：把 `start-panel.cmd` 或 `pythonw.exe app.py` 的快捷方式放进
   `shell:startup`（当前用户登录后自启）。仓库不带自启脚本的具体快捷方式，请按本机路径创建。

### 3. 路由器

无需手动改路由器：当面板开启代理转发（或添加 IP）时，会通过 SSH 自动下发并应用：

- `/data/rpp/rpp.sh`：规则脚本（`apply` / `clear` / `status` / `ensure`）
- `/data/rpp/ips`：IP/CIDR 列表
- `/data/rpp/enabled`：启用标记
- crontab：`* * * * * /data/rpp/rpp.sh ensure`

前提检查（在路由器上）：

```sh
which ipset iptables ip;  mkdir -p /data && df -k /data
# 如果缺少 ipset：opkg update && opkg install ipset
# 需要 cron 在运行（OpenWrt 默认 busybox crond）
```

### 4. 使用

1. 面板首页「匹配方式」选择：`src 来源设备` 或 `dst 目标 IP`。
2. 在「IP 列表」添加：`src` 模式填设备 IP（如 `192.168.1.23`）；`dst` 模式填目标 IP 或 CIDR（如 `1.2.3.4`、`10.0.0.0/24`）。
3. 打开「代理转发总开关」→ 面板会应用并校验路由器规则；状态区会显示 `rule/nat/fwd/ips/iprule/route` 是否全为 1。
4. 「节点」「路由模式」「测速」「数据统计」等即可使用。
5. 关闭开关：立即调用 `rpp.sh clear` 清除路由器规则（`enabled` 文件被删），cron 的 `ensure` 不会再重新应用。

## Home Assistant 集成（可选）

集成源码位于 [`homeassistant/custom_components/rpp`](homeassistant/custom_components/rpp)，无需 HACS 以外的依赖。

1. 把 `homeassistant/custom_components/rpp` 整个目录复制到 Home Assistant 配置目录下的 `custom_components/rpp`
   （Docker 中即映射到 `/config` 的目录）。
2. 重启 Home Assistant（新增/更新自定义组件需要重启；仅改配置条目可重载）。
3. **设置 → 设备与服务 → 添加集成 → 搜索 “Router Proxy Panel”**，填写面板地址（如 `http://192.168.1.100:10146`）、
   WebUI 用户名与密码。
4. 集成每 20 秒轮询 `/api/status`、`/api/stats`、`/api/nodes`。

**实体**（前缀 `router_proxy_panel_`，中文友好名在 Home Assistant 里显示）：

| 类型 | 实体（entity_id 后缀） | 说明 |
|---|---|---|
| 开关 | `switch.router_proxy_panel_dai_li_zhuan_fa_zong_kai_guan` | 代理转发总开关（属性带 IP 列表、规则状态） |
| 下拉 | `select.router_proxy_panel_dai_li_jie_dian` | 代理节点 |
| 下拉 | `select.router_proxy_panel_fen_liu_pi_pei_fang_shi` | 匹配方式 `src` / `dst` |
| 下拉 | `select.router_proxy_panel_dai_li_lu_you_mo_shi` | 路由模式 `rule` / `global` / `direct` |
| 按钮 | `button.router_proxy_panel_ce_su_dang_qian_jie_dian` | 测速当前节点 |
| 按钮 | `button.router_proxy_panel_qing_kong_dai_li_lian_jie` | 清空代理连接 |
| 按钮 | `button.router_proxy_panel_shua_xin_mian_ban_shu_ju` | 立即刷新数据 |
| 待办清单 | `todo.router_proxy_panel_fen_liu_ip_lie_biao` | **分流 IP 列表**：增删条目即增删 IP/CIDR，描述即备注 |
| 传感器 ×11 | 实时下载速度 / 实时上传速度（B/s）、累计下载 / 上传流量（B）、活跃连接数、当前节点、当前节点延迟（ms）、路由模式、匹配方式、IP 数量、路由器规则（已生效/未生效） |

**服务**（可在自动化中调用）：

`rpp.add_ip {ip, note?}`、`rpp.remove_ip {ip}`、`rpp.set_enabled {enabled}`、`rpp.set_match {match}`、
`rpp.set_node {name}`、`rpp.set_mode {mode}`、`rpp.clear_connections`、`rpp.delay_test {name?}`（可选返回 `{name, delay}`）。

> 待办清单说明：每个 todo item 的 `uid` 是 IP，`summary` 是 IP，`description` 是备注；`todo.add_item` / `todo.remove_item` / `todo.update_item`
> 分别对应面板的添加 / 删除 / 改备注。改备注时面板无单独 API，集成先删再加实现。

## 配置参考

`config.json`（运行时生成，已在 `.gitignore` 中；`config.example.json` 是示例）：

| 键 | 默认 | 说明 |
|---|---|---|
| `router_host` | `192.168.1.1` | 路由器 LAN IP |
| `router_user` / `router_port` | `root` / `22` | 路由器 SSH 用户 / 端口 |
| `proxy_ip` | `192.168.1.66` | 代理主机 LAN IP（mihomo 所在机器） |
| `proxy_port` | `7890` | mihomo `mixed-port`，用于在线探测 |
| `lan_if` | `br-lan` | 路由器 LAN 接口（策略路由入口） |
| `set_name` | `rpp` | ipset / 规则注释名 |
| `mark` | `0x1f4` | 路由器 fwmark（十进制 500） |
| `table` | `172` | 路由器策略路由表号 |
| `panel_port` / `panel_host` | `10146` / `0.0.0.0` | 面板监听端口 / 地址（`0.0.0.0` 允许局域网访问） |
| `proxy_mode` | `tproxy` | `tproxy`（mihomo 在代理主机，推荐）；`tun` 为旧的本机 TUN 方案，仅历史兼容 |
| `mihomo_url` | 空 | mihomo external-controller 地址；留空按 `http://<proxy_ip>:9090` |
| `mihomo_secret` | 空 | mihomo API secret（与代理主机 `/etc/mihomo/api_secret` 相同） |
| `proxy_group` | 空 | mihomo 中主代理组名称；留空自动取第一个非 `GLOBAL` 的 Selector 组 |
| `health_url` | 空 | 可选；看门狗端到端探测用的 URL（默认 `https://www.gstatic.com/generate_204`） |
| `proxy_ssh_port` / `proxy_ssh_user` | `22` / `root` | 每 IP 节点同步：SSH 到代理主机的端口 / 用户（密码沿用路由器 SSH 密码；端口按实际填，如 `38888`） |
| `webui_user` / `webui_password_hash` | 空 | 面板登录用户名 / PBKDF2 哈希（由面板写入，不存明文） |
| `password_dpapi` | 空 | 路由器 SSH 密码的 Windows DPAPI 密文（由面板写入） |

`state.json`（运行时状态）：

```json
{ "enabled": true, "match": "src", "ips": [ { "ip": "192.168.1.23", "note": "", "at": "2026-01-01 00:00", "node": "香港 01" } ] }
```

`node` 可选（省略/空＝跟随主组当前节点）。同步到代理主机的文件：`/etc/mihomo/rpp_perip.json`（期望规则列表）、
`/etc/mihomo/rpp_perip.applied`（上次已应用的列表，用于干净替换）。

`proxy-host/api_secret`（不进仓库）：`openssl rand -hex 16` 生成的 mihomo API 密钥。
`proxy-host/subscription.url`：订阅地址（不进仓库）。

## HTTP API

面板监听 `panel_host:panel_port`。除本机/私网 `Host` 头外请求返回 403；设置 WebUI 密码后全部接口需 Basic Auth
（未认证返回 `401` + `WWW-Authenticate`）。写操作串行化，SSH/代理操作可能耗时较长。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/status[?force=1]` | 面板状态：enabled / paused / ips（含每 IP 的 `node`）/ match / perip_rules / router 规则状态 / proxy_online / proxy_usable / tun / events |
| GET | `/api/config` | 连接设置（不返回密码、secret、哈希） |
| POST | `/api/config` | 修改设置（含 `password`=路由器 SSH 密码、`webui_user`/`webui_password`） |
| POST | `/api/toggle {enabled}` | 开启 / 关闭代理转发 |
| POST | `/api/ip/add {ip, note}` | 添加 IP 或 CIDR（自动校验并向路由器 apply） |
| POST | `/api/ip/remove {ip}` | 删除 IP |
| POST | `/api/ip/node {ip, node}` | 给某个 IP 单独指定节点（`node` 留空＝跟随主组）；同步到代理主机并热重载 mihomo |
| POST | `/api/match {match: "src"\|"dst"}` | 切换匹配方式（先 clear 再 apply） |
| GET | `/api/nodes` | 代理组当前节点、节点列表（含延迟）、路由模式 |
| POST | `/api/node {name}` | 切换节点 |
| POST | `/api/delay {name?}` | 测速（不传 name 则当前节点） |
| POST | `/api/mode {mode: "rule"\|"global"\|"direct"}` | mihomo 路由模式 |
| GET | `/api/stats` | 流量统计、实时速率、活跃连接 Top 12 |
| POST | `/api/connections/clear` | 清空 mihomo 连接 |

## 工作原理与关键设计

- **标记与策略路由**：路由器 `mangle PREROUTING` 对 `ipset rpp` 命中的包 `MARK 0x1f4`；
  `ip rule fwmark 0x1f4 lookup 172`，表 172 默认路由走代理主机 `proxy_ip`；
  `POSTROUTING -o br-lan -m mark ... -j MASQUERADE` 做源地址伪装；`FORWARD ... -j ACCEPT`
  （OpenWrt fw3 默认 `REJECT br-lan→br-lan` 转发，必须有此条）。`! -s proxy_ip` 排除代理主机自己的流量。
- **`src` 模式**：`ipset` 匹配源地址；进入 `RPP_PRE` 链后先 `RETURN` 目的为保留/私网/组播的包（0/8、10/8、127/8、
  169.254/16、172.16/12、192.168/16、224/4、240/4）；**再 `RETURN` 目的为当前 WAN 公网 IP 的包**——
  否则访问 DDNS / 端口映射（访问 WAN IP 后被 DNAT 到内网主机）的包会被送给代理主机，而代理主机会因
  「私网目的不接管 + FORWARD 默认 DROP」把它丢掉。WAN IP 每次 apply 时从 `ip -4 -o addr show scope global`
  动态获取，PPPoE 重拨换 IP 后 cron 每分钟的 `ensure` 会刷新。
- **`dst` 模式**：`ipset` 匹配目的地址，直接 MARK。
- **每 IP 选节点**：`src` 模式下，路由器为每个普通 IPv4 条目 SNAT 到独立虚拟源地址 `10.66.<第3段>.<第4段>/32`
  （`POSTROUTING -s <ip>/32 -o br-lan -m mark --mark 0x1f4 -m comment --comment "RPP-PERIP:rpp" -j SNAT --to-source 10.66.a.b`，
  仅标记流量，优先于兜底 MASQUERADE；虚拟地址 `ip addr add 10.66.a.b/32 dev br-lan`）。代理主机的 `mihomo-tproxy.sh`
  额外匹配 `10.66.0.0/16` 源进 `RPP_REDIR` / `RPP_TPROXY`。面板把「每 IP 节点」写成 mihomo 规则
  `SRC-IP-CIDR,10.66.a.b/32,<节点>` 并**插在 `rules` 最前面**（`/etc/mihomo/rpp_perip.json` → `rpp-perip-apply.py`
  `mihomo -t` 校验后经 controller 热重载；已应用列表记在 `rpp_perip.applied`，便于替换/删除而不动订阅规则）。
  `dst` 模式无需虚拟源地址，直接生成 `IP-CIDR,<目标>,<节点>`。`mihomo-build-config.py` 在每日订阅重建时也会把
  `rpp_perip.json` 的规则重新插到最前（节点已不存在则自动忽略）。
- **代理主机侧**：`nat PREROUTING -i <lan_if> -s <lan_net> -p tcp` 走 `RPP_REDIR`（先 RETURN 私网目的）→
  `REDIRECT --to-ports 7893` 给 mihomo `redir-port`；`mangle PREROUTING` 的 UDP 同理由 `RPP_TPROXY` →
  `TPROXY --on-port 7895 --tproxy-mark 0x1fc`，配合 `ip rule fwmark 0x1fc lookup 173` + `ip route local default dev lo table 173`。
  两条链都先对私网/保留目的 `RETURN`，只处理路由器转来的 LAN 流量。
- **mihomo 配置**：由订阅 YAML 生成，附加 `redir-port`/`tproxy-port`/`mixed-port`/`allow-lan`/`bind-address`/
  `external-controller`（+ `secret`）/`sniffer`/`profile.store-selected`；`tun.enable=false`、`ipv6=false`；
  `dns.listen=127.0.0.1:1053` 避免抢占 `0.0.0.0:53`。
- **看门狗（fail-open）**：每 5 s 先探测 `proxy_ip:proxy_port`（mixed）TCP；在线时再经该 mixed 端口做端到端探测
  （默认 `https://www.gstatic.com/generate_204`，`health_url` 可改，结果缓存 15 s）。端口不可达，或**端口在线但上游节点
  全部失败**（典型：订阅到期 / 节点全挂）→ 自动 `rpp.sh clear` 并写 `paused`，列表内设备回退直连而不是整体断网；
  连续 3 次探测失败才摘除（防抖；探测超时 8 s、缓存 15 s，mihomo 重载后会清零计数），恢复后自动重新 `apply`。
  `/api/status` 的 `proxy_usable` 给出最近一次探测结果。
- **路由器脚本自愈**：脚本每次 `apply` 先清理旧链/旧规则再重建（`iptables -S` 按注释匹配删除），
  因此可重复执行、重启后由 cron `ensure` 恢复。
- **IPv6**：不拦截、不代理，按系统原路由直连（没有 ip6tables 规则）。

## 已知限制 / 注意事项

- 仅支持 **iptables + ipset 的 OpenWrt（fw3）**；OpenWrt 22.03+ 默认 fw4/nftables 的环境需要自行移植，未验证。
- 路由器脚本固定使用 `/data/rpp`；请确保路由器有可写的 `/data`（或自行改 `ROUTER_SH` 中的 `DIR=`）。
- 代理主机的 **UDP（TPROXY）是否可用取决于所选节点**（如 Hysteria2/部分支持 UDP 的节点）；TCP 一般无此问题。
- 若代理主机上 `:53` 被其他 DNS 服务（如 AdGuard Home）占用：mihomo DNS 已监听 `127.0.0.1:1053`，
  同时**不要把 DNS 服务器 IP 加入代理列表**，否则 UDP TPROXY 回程会因 `:53` 地址占用失败。
- 面板是 **Windows 专用**（路由器 SSH 密码基于 Windows DPAPI 加密）；Linux/macOS 上不了 DPAPI。
- Basic Auth 走 HTTP 明文（base64 可逆），仅适用于可信局域网；不要把面板端口暴露到公网；面板无 TLS。
- mihomo 的 mixed/redir/tproxy 端口默认无认证且 `allow-lan`；请只在内网使用，不要把 7890/7893/7895 暴露到公网。
- IPv6 未被代理，因此访问 IPv6 优先的站点可能绕过代理直连。
- 订阅由代理主机 `/etc/mihomo/subscription.url` 提供，面板不负责拉订阅；面板只切节点/模式、改 IP 列表。
- **每 IP 节点**：`src` 模式只支持**普通 IPv4**（CIDR 条目不支持单独选节点）；虚拟源地址为 `10.66.<o3>.<o4>/32`，
  因此列表里不能有「后两段相同」的两个 IPv4（如 `192.168.31.5` 与 `192.168.32.5` 会撞 `10.66.31.5`）；选中的节点会作用于
  该设备**全部流量**（含它发往公共 DNS 的查询）；节点名不能含逗号。`dst` 模式支持普通 IP 与 CIDR。
  修改后 mihomo 会热重载（约 1 s 内生效）。
- 每 IP 节点同步需要面板能 SSH 到代理主机：在「连接设置」填对 `proxy_ssh_port`（默认 22；本机实测为 38888），
  用户 `proxy_ssh_user`（默认 root），密码沿用路由器 SSH 密码（DPAPI 共用）。未配置/连不上时 `/api/ip/node` 会报错，
  其它功能不受影响。

## 稳定性与内网通信效率建议

- **订阅到期 / 节点全挂**：订阅过期的典型现象是「mihomo 端口还在监听，但所有节点都不通」。本项目的看门狗会经
  mixed 端口做端到端探测，上游不可用时自动摘除路由器规则（列表内设备回退直连），但根本还是要及时续费；
  节点列表里的「剩余流量 / 套餐到期」条目由订阅更新，可用来做过期提醒。
- **优先自动选择节点**：主代理组是 Selector 时，可以在面板/HA 里把当前节点选成「自动选择」或「故障转移」
  （它们也是组成员），单个节点失效时 mihomo 会自动换可用节点，而不是一直卡在坏节点上。
- **代理主机 `:53` 冲突**：若代理主机上 AdGuard Home 等监听 `0.0.0.0:53`，而列表内设备又硬编码了公共 DNS
  （114.114.114.114 等），mihomo 的 UDP TPROXY 回程会报 `listenLocalConn ... address already in use` 并丢包。
  解决：让 AdGuard 只监听 `192.168.31.66:53`（Docker 映射写 `192.168.31.66:53:53`），或让列表内设备只用
  DHCP 下发的 DNS（路由器 dnsmasq → AdGuard），不要手填公共 DNS。
- **内网解析/访问**：LAN 设备 DNS 走路由器 dnsmasq → AdGuard（有缓存）；内网目的地址在路由器 `RPP_PRE` 已
  `RETURN`，不会绕代理主机；清单外的设备完全不受影响。
- **减少不必要的代理范围**：`src` 模式会让列表内设备的**全部外网流量**经过代理主机（加一跳）。只把需要代理的
  设备/目标加入列表，可降低代理主机负载与延迟。
- **代理主机内存**：若同机还跑 Home Assistant、QQ 等重服务，内存紧张时 swap 抖动会让**所有**服务同时变慢/超时
  （端口还通但没有响应）。请留足内存（8GB+）或把重服务迁走/限制内存。
- **日志级别**：订阅自带的 `log-level: info` 会写大量日志；可改成 `warning` 降低 IO 与日志量
  （`mihomo-build-config.py` 的 `c["log-level"]`）。

## 安全说明

- 不要把 `config.json`、`state.json`、`panel.log`、`proxy-host/api_secret`、`proxy-host/config.yaml`、
  `proxy-host/subscription.url`、`tools/known_hosts` 等提交到 Git（`.gitignore` 已忽略）。
- 首次部署请用随机生成的 API secret 和强 WebUI 密码；路由器/代理主机 SSH 建议仅内网开放。
- 泄露后处理：更换路由器 SSH 密码、重新生成 `api_secret` 并重建 config、修改面板 WebUI 密码；如把订阅地址写进了
  公开日志，轮换订阅链接。
- 本工具涉及流量转发，请确保在所在地法律法规与网络服务条款允许的范围内使用；仅供个人内网技术研究。

## License

[MIT + NO CLAUDE License (MITNC-1.0)](LICENSE)
