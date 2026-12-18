# vps-script 交接

中文沟通。面向个人 Debian 12/13 amd64，保留 Bash 入口和 Python 3 标准库，无额外常驻管理进程。开发规范见 docs/规格.md。修改前核对 git status。每个逻辑阶段检查差异与测试后独立提交，未经用户同意不推送。

- install.sh 固定同一次提交。在线新增模块需同步下载清单，本地模式检查模板清单。xizi.sh 管理 TTY 和锁，结果码供向导分支使用。
- core.py 负责状态、文件、下载及校验。host.py 管理系统、SSH、UFW。services.py 生成网站及协议配置。manager.py 协调菜单、Beszel、恢复、升级与卸载。
- 根目录运行 bash tests/run.sh，另用 shellcheck -x install.sh xizi.sh tests/run.sh。可选 python3 -B tests/upstream.py 使用临时目录检验上游内核。修改模板后更新 themes.json，使用文件 SHA-256 和 LF 换行。
- 仓库不能含真实地址、私钥、密码、Token、面板数据及导出文件。避免打印子进程敏感参数。用户提供的目录和既有业务不能默认接管。
- 修改 SSH 需要备用连接、超时回退、独立验证。不要把密码关闭与添加公钥绑定。远程 Agent 必须限制来源。管理入口卸载后服务应独立工作。
- 不在生产机做破坏性测试。真实环境验收集中执行，见 docs/集中验收.md。交接需区分已验证的本地检查和实机结果。
