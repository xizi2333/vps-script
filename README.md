# xizi · VPS Manager

面向个人 Debian 12/13 amd64 服务器的中文管理工具。以 root 运行，使用 systemd、Bash 与 Python 3 标准库。退出菜单后管理工具不常驻。

**第一次使用请选一台空闲服务器。** 准备可用的云控制台和备用登录方式。已有其他面板、同名账户、Nginx、ACME 或 Xray 的服务器不建议直接部署。

## 启动

从本地项目目录上传打包文件后，按 [AWS 集中验收清单](docs/集中验收.md) 操作。也可在服务器上进入已审核的源码根目录运行以下命令。

```bash
sudo bash install.sh --local
```

公开托管后，先把下面的 OWNER 换成仓库所属 GitHub 用户名。下载到临时目录并检查安装脚本，确认来源后执行。使用 root shell。

```bash
repo=OWNER/vps-script
tmp=$(mktemp -d)
curl -fLsS "https://raw.githubusercontent.com/$repo/main/install.sh" -o "$tmp/install.sh" && cat "$tmp/install.sh"
# 核对后执行
bash "$tmp/install.sh" "$repo"
```

已确认信任来源时，可直接运行下列入口。此方式会执行远端代码。

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/OWNER/vps-script/main/install.sh) OWNER/vps-script
```

管理程序在线安装按 main 的提交下载，站点按需下载。源码安装复制五套模板，升级时重新上传完整目录并运行 --local。两种方式均需联网下载上游软件。不依赖 GitHub Actions 或本项目的发布包。

| 命令 | 用途 |
|---|---|
| `xizi` | 编号后按回车，主菜单支持方向键，多选用空格。退格只删字，0 加回车返回，主菜单输入 0 加回车清屏退出 |
| `xizi status` | 本机概览 |
| `xizi check` | 输出脱敏项目检查，存在异常时退出码 1 |
| `xizi update` | 在线安装更新管理程序，退出重进生效 |
| `xizi uninstall` | 选择卸载范围 |
| `xizi version`、`xizi help` | 版本和命令 |

## 使用顺序

1. 新机器选 13，按需勾选，N 清空、A 全选。中途退出后再次选择 13 可继续或放弃计划。单项操作直接从主菜单进入。
2. [系统、SSH 和防火墙](docs/主机管理.md) 可独立使用。先验证登录，再考虑修改访问方式。
3. [网站、证书与节点](docs/服务管理.md) 使用单域名。选 6 独立建站，选 7 生成协议配置或修改已有节点。
4. [Beszel 和 Windows 启动器](docs/监控.md) 提供本机与多机监控。
5. [更新、故障处理和卸载](docs/维护.md) 介绍文件位置和恢复顺序。交接请看 [AGENTS.md](AGENTS.md)。

## 网站预览

| 旅行 · Still Roads | 摄影 · North Frame | 阅读 · Paper Trail |
|---|---|---|
| ![旅行](websites/still-roads/0.webp) | ![风景](websites/north-frame/0.svg) | ![书页](websites/paper-trail/0.svg) |

| 植物 · Small Garden | 技术 · Quiet Desk |
|---|---|
| ![植物](websites/small-garden/0.svg) | ![技术](websites/quiet-desk/0.svg) |

在本地打开各模板的 index.html 可查看完整页面。North Frame 使用原创矢量风景图。代码许可见 [MIT](LICENSE)。运行时下载的第三方项目遵循各自许可。
