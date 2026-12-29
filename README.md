# xizi · VPS Manager

为 **Debian 12 / 13 · amd64 · systemd** 编写的中文 VPS 管理脚本。输入 `xizi` 即可打开菜单，单独管理一项服务，或在新服务器上勾选需要的组件。

管理菜单使用 Bash 和 Python 3 标准库。退出后管理程序不常驻，已安装的服务由 systemd 管理。无需 Docker。

[快速安装](#快速安装) · [第一次使用](#第一次使用) · [端口规划](#端口规划) · [网站模板](#网站模板) · [更新与卸载](#更新与卸载) · [维护手册](docs/维护.md)

## 快速安装

在服务器的 **root Bash** 中执行。普通用户可先运行 `sudo -i`。在线安装需要 `curl`、有效的 CA 证书，以及能访问 GitHub API 和原始文件的网络。

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/xizi2333/vps-script/main/install.sh) xizi2333/vps-script
```

这条命令会以 root 身份执行远程脚本。请先核对仓库地址。安装完成后，日常使用只需输入：

```bash
xizi
```

<details>
<summary>先检查代码再安装，或从本地源码安装</summary>

使用 Git 下载完整项目，在同一目录检查入口和模块。确认代码来源及内容后再执行安装。

```bash
git clone https://github.com/xizi2333/vps-script.git
cd vps-script
git log -1 --oneline
cat install.sh
```

从已审核的仓库根目录或完整源码解压目录运行：

```bash
bash install.sh --local
```

在线安装会将各模块固定到同一个 main 提交，网站模板按需下载。本地安装会复制五套网站，后续用新版源码重复执行本地安装命令。两种模式安装上游软件时都需要联网。常规安装不会自动更换来源。

已有本地版要改用 GitHub 更新时，先退出菜单，在包含迁移功能的新版源码目录执行：

```bash
bash install.sh xizi2333/vps-script --from-local
```

此操作切换到 GitHub main 的当前版本。请先确认线上版本符合预期。只替换管理程序，保留业务配置和服务。原本地版作为上一版保留到下一次更新，回退后也会恢复本地更新方式。迁移成功后使用 `xizi update`。

</details>

> **首次部署请保留备用登录方式。** 修改 SSH 或 UFW 前，先确认云控制台可用，保留原 SSH 连接和安全组规则。已有面板、同名账户或自行安装的 Nginx、acme.sh、Xray 时，先检查冲突，避免覆盖现有业务。

## 第一次使用

| 想做什么 | 菜单 | 操作说明 |
|---|---|---|
| 初始化新机器 | **14** | 用空格勾选，A 全选，N 清空，回车确认。中断后重新进入 14 继续或放弃计划 |
| 查看配置、管理 Swap 和网络 | **1–3** | 检查已有 Swap、BBR 和 fq，按需更新 Debian 软件包 |
| 修改 SSH 或管理防火墙 | **4–5** | 添加公钥与关闭密码登录分开操作。端口支持 `80,443,9000-9010` |
| 部署 HTTPS 网站 | **6** | 准备一个主域名，手动添加 A 记录，选择模板并通过 HTTP-01 申请证书 |
| 管理 Xray | **7** | 可选 VLESS + REALITY + Vision、Hysteria2 或两者。已有 Reality 443 后，可在 **7 → 6** 添加 CF + XHTTP 备用入口。支持名称、端口、跳跃范围和 v2rayN 链接导出 |
| Telegram 代理 | **8** | 独立安装 mtg、查看链接、更换端口或密钥、管理服务 |
| 查看服务器监控 | **9** | 本机 Hub + Agent，或在另一台机器上单独安装 Agent 接入已有 Hub |
| 检查状态、清理磁盘 | **10–11** | 查看服务、证书、定时器和日志占用，按需生成脱敏报告 |
| 更新、回退、卸载 | **12–13** | 按组件操作，可单独移除管理工具并保留已部署的服务 |

**操作键**　输入编号后按 Enter。主菜单也支持 ↑ / ↓。Backspace 只删除字符，输入 `0` 后按 Enter 返回上级，在主菜单执行同样操作会清屏退出。

### 只想看监控

直接进入菜单 9，无需域名或网站。Hub 默认只监听本机。使用 [Windows 启动器](windows) 或 SSH 本地转发访问。首次在浏览器创建管理员并添加本机系统，主机填写 `/run/beszel/beszel.sock`，再回到终端完成配对。[查看完整步骤](docs/监控.md)

### 使用域名和证书

将域名的 A 记录指向 VPS 公网 IPv4。使用 Cloudflare 时选择「仅 DNS」，核对是否存在其他 A 或 AAAA 记录。无需 Cloudflare API Token。脚本使用 Nginx 和 acme.sh，默认申请 Let's Encrypt ECC P-384 证书，由 systemd 定时检查续期。[查看服务配置](docs/服务管理.md)

### 已部署后更换域名

已有节点无需重装。**6 → 1** 更换网站、Reality 和 HY2 共用的主域名。**7 → 6 → 5** 单独更换 CF + XHTTP 备用域名，可跨 DNS 区域。两个都换时，逐个完成。

新域名先设「仅 DNS」并指向本机，旧域名失效也能开始。切换会短暂重启 Xray，请保留独立 SSH 连接。切换后进入 **6 或 7** 查看、导出链接，客户端测试通过后确认完成，也可回退。[迁移与恢复说明](docs/服务管理.md#更换域名)

### 可选的 Cloudflare + XHTTP 备用入口

首次启用或更换备用域名后，脚本会停在设置页，列出橙云、Full (strict) 和绕过缓存的匹配条件。迁移期间从迁移菜单重新打开，完成后从 **7 → 6 → 6** 打开。若切回灰云后仍解析到代理地址，可按提示选 **1** 清理本机 DNS 缓存再查，回车只重查。

优选 IP 完全可选。仅在客户端改过地址时，服务器显示「已保存 0 个」是正常的。换域名后请更新客户端 Host 和 SNI，可沿用原地址先验证连接，无需先跑一轮完整优选。

启用后，在 **7 → 6 → 4** 输入优选 IPv4，临时生成链接或保存地址。**7 → 2** 可同时导出域名节点和优选节点。Windows 可用独立的 [cf-optimizer](https://github.com/xizi2333/cf-optimizer) 分网卡测试和生成链接，无需登录 VPS。

默认关闭。使用脚本部署网站和 TCP 443 的 Reality 后，从 **7 → 6** 添加备用域名。主域名始终保持「仅 DNS」，备用域名先用「仅 DNS」签发证书，通过本机验收后再单独开启代理。复用现有 Xray 和 Nginx，无需新增公网端口、常驻程序或 API Token。客户端需要手动切换节点。

[Cloudflare 自助服务协议 §2.2.1(j)](https://www.cloudflare.com/terms/) 限制 VPN 及类似代理服务，仅在适用协议允许时启用。[查看配置、续期及移除步骤](docs/服务管理.md#cloudflare--xhttp-备用入口)

## 端口规划

下表为默认值。请按实际选择同时检查云防火墙与系统防火墙，无需一次开放全部端口。

| 用途 | 端口或路径 | 访问范围 |
|---|---|---|
| SSH | 当前 SSH 端口 | 保留已有管理入口，优先限制可信来源 |
| HTTP 跳转和证书验证 | TCP 80 | 使用 HTTP-01 时保持公网可达 |
| HTTPS / VLESS | TCP 443 | 网站独立运行时由 Nginx 监听，启用 VLESS 后由 Xray 接入 |
| 可选 XHTTP 回环入站 | TCP 10085 | 仅本机，可更换。对外复用 TCP 443 |
| 网站回环后端 | TCP 8443 | 仅本机，无需公网放行 |
| Hysteria2 | UDP 8443 | 按配置放行，TCP 与 UDP 可使用相同端口号 |
| 可选端口跳跃 | UDP 20000–20099 | 仅在启用时放行选定范围，当前使用 IPv4 转发 |
| Telegram 代理 | TCP 9443 | 可自定义，单独放行云防火墙 |
| Beszel Hub | TCP 8090 | 仅 `127.0.0.1`，通过 SSH 隧道访问 |
| Beszel 本机 Agent | Unix Socket | 无需公网端口 |
| Beszel 远程 Agent | TCP 45876 | 仅允许 Hub 的出口 IP |

## 网站模板

每套包含首页、文章、关于页和 404 页。下方为模板插图。下载源码后，在浏览器中打开相应目录的 `index.html` 可查看完整排版。

| [Still Roads](websites/still-roads) | [North Frame](websites/north-frame) | [Paper Trail](websites/paper-trail) |
|---|---|---|
| ![旅行随笔](websites/still-roads/0.webp) | ![风景图集](websites/north-frame/0.svg) | ![阅读笔记](websites/paper-trail/0.svg) |

| [Small Garden](websites/small-garden) | [Quiet Desk](websites/quiet-desk) |
|---|---|
| ![植物记录](websites/small-garden/0.svg) | ![技术博客](websites/quiet-desk/0.svg) |

也可导入可信的 `.tar.gz` 静态站点，压缩包根目录需直接包含 `index.html`。切换前请备份自行修改的内容。

## 更新与卸载

`xizi update` 和 **12 → 1** 由 VPS 访问 GitHub。先检查 main 提交号，相同则跳过下载。遇到 HTTP 503 等临时错误会显示文件名并最多重试 3 次。下载时固定同一提交，按 [GitHub 文件树](https://docs.github.com/en/rest/git/trees) 中的 Blob ID 校验文件内容，再检查脚本语法。校验用于核对内容一致性，不能验证发布者身份。下载或检查失败时保留当前版和回退版。

首次从旧版本升级时仍由本机旧安装器执行，下一次更新才采用新提示。菜单更新后请退出并重新打开 `xizi`。

菜单 **12 → 6** 并排查看服务的本机记录和上游稳定版，单项查询失败可稍后重试。Nginx 展示本机 APT 索引中的候选版本。检查不会自动安装。

| 菜单 12 子项 | 更新范围 |
|---|---|
| 1 | xizi 管理脚本 |
| 2、3、7 | 分别更新 Xray、Beszel、mtg。直接回车选 latest，也可输入上游版本标签。Beszel 同时处理本机托管的 Hub 和 Agent |
| 4 | 更新 acme.sh 程序，不强制续期证书 |
| 5 | 更新系统软件包 |
| 8 | 仅请求升级托管网站的 Nginx 及必要依赖，更新前后检查配置 |

更新服务可能短暂断开连接。Xray、Beszel 和 mtg 更新失败时会尝试恢复旧程序。APT 和 acme.sh 使用各自的升级机制，不提供相同的自动回退。

| 命令 | 用途 |
|---|---|
| `xizi status` | 查看资源、服务和证书概览 |
| `xizi check` | 综合检查。检测到异常时返回退出码 1 |
| `xizi update` | 更新通过 GitHub 安装的管理脚本。软件组件另从菜单 12 更新 |
| `xizi update --force` | 重新下载 main 最新提交，修复同一提交时保留已有回退版本 |
| `xizi uninstall` | 选择仅移除管理工具、卸载单个组件或移除全部托管业务 |
| `xizi version` / `xizi help` | 查看版本或命令列表 |

管理脚本和业务服务独立运行。卸载前核对数据保留提示。证书、系统账户、系统软件和部分安全设置会保留。操作前备份存放于 `/var/backups/xizi/`，重要数据仍需自行做异机备份。

## 隐私与问题反馈

提交 Issue 时请附上系统版本、菜单路径、复现步骤和脱敏后的报错。可从菜单 10 导出报告，发送前再次检查内容。

**不要上传** `/etc/xizi/`、`/root/.acme.sh/`、服务配置、备份、SSH 私钥、完整节点链接、Agent Token 或 Windows 启动器配置。截图请遮挡公网 IP、域名、用户名及登录信息。

## 文档与许可

- [系统、SSH 与防火墙](docs/主机管理.md) · [网站、证书与节点](docs/服务管理.md) · [监控与 Windows 启动器](docs/监控.md)
- [维护与故障排查](docs/维护.md) · [集中验收清单](docs/集中验收.md) · [开发交接](AGENTS.md) · [变更记录](CHANGELOG.md)
- 项目代码采用 [MIT 许可证](LICENSE)。运行时下载的第三方软件遵循各自的许可条款。

## Telegram 代理

菜单 8 单独安装 [mtg](https://github.com/9seconds/mtg)，无需先安装 Xray。首次安装通过 HTTPS 向 checkip.amazonaws.com 查询出口 IPv4 作为连接地址默认值，5 秒超时。请核对 NAT 或多出口机器的入站地址。可手动输入 IPv4 或直连域名，查询失败时直接手填。TLS 域名默认使用已部署的网站域名，也可填写自己的可用 HTTPS 站点，如 `example.org`，不带协议和端口。两者可相同。mtg 使用独立 IPv4 TCP 端口，保留 80 和 443，记得同步调整云防火墙。

安装后在菜单 8 查看链接。优先用 `tg://` 在本机打开，链接包含密钥，不要贴到公开聊天、截图或报告里。更换端口或密钥后重新导入。Telegram 通话需另行确认网络路径。服务以禁止登录的 mtg 用户运行，配置位于 `/etc/xizi-mtg.toml`，变更前的备份也含密钥。卸载保留系统账户和受限备份。

菜单 12 更新 mtg，默认取最新稳定版，当前接受 2.x。更新后核对监听，失败尝试恢复旧程序。菜单 10 的本机检查不代表 Telegram 已能收发消息。

## MTU 与 MSS 诊断

菜单 3 → 3 查看接口 MTU（单个 IP 包的大小上限）、TCP 的发送 MSS（每段数据长度）、接收样本 rcvmss、本机通告 advmss 和内核估计的路径 MTU（pmtu）。相同参数合并计数。MSS 不适用于 Hysteria2 的 UDP 流量。tcp_mtu_probing 的 0、1、2 分别表示禁用 TCP 分组层探测、检测到黑洞后启用、始终启用。

菜单 3 → 4 输入目标 IP 或域名。若缺少工具，可按需运行 `apt install iputils-tracepath`。查看抵达目标后的 pmtu，单位为字节。UDP 探测从 VPS 出发，不能代表家宽到 VPS 的反向路径。无响应可能由过滤造成，不能据此推断 MTU 过大。两项诊断均不修改网络设置。

## IPv4 与 IPv6

菜单 3 → 5 查看本机地址、主路由表和 IPv6 接口开关。IPv4 与 IPv6 分别直连 api64.ipify.org，失败再试 icanhazip.com。检测站点可见出口 IP。失败不一定意味着整条线路不可用。

菜单 3 → 6 管理托管 Xray 的出站，默认自动。优先模式先解析指定地址族，解析不到再尝试另一族。已得到 IP 后连接失败不保证回退。仅 IPv4 或仅 IPv6 会先验证对应 HTTPS 出口，再限制域名解析并拒绝另一族的直接 IP 目标。优先模式无法改变客户端已经指定的 IP。切换会重启正在运行的 Xray，保留节点参数，不改 mtg、网站、客户端 DNS 或系统出站。重新生成节点时沿用策略。

菜单 3 → 7 单独管理全系统 IPv6。涉及回环、已有和新接口，写入 `/etc/sysctl.d/99-xizi-ipv6.conf`。关闭会移除 IPv6 地址和路由，须先验证 IPv4 备用登录。开启不保证恢复原有地址，云网络和网络管理器仍须提供配置。无控制台救援时建议保持原状。只需控制代理出口时用菜单 3 → 6。
