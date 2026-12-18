from services import *


def supported_debian():
    import platform
    info = platform.freedesktop_os_release()
    return info.get("ID") == "debian" and info.get("VERSION_ID") in ("12", "13")


def hub():
    p = chooseport("本机面板端口", S.get("hub", 8090), "tcp", S.get("hub"))
    service(
        "beszel",
        "xizi",
        f"{BIN}/beszel serve --http=127.0.0.1:{p}",
        "StateDirectory=beszel\nStateDirectoryMode=0700\nWorkingDirectory=/var/lib/beszel",
    )
    S["hub"] = p
    save()
    call(
        "curl",
        "--retry",
        "3",
        "--retry-connrefused",
        "--noproxy",
        "*",
        "-fsS",
        f"http://127.0.0.1:{p}/api/health",
    )
    access()


def access():
    p = S["hub"]
    print(f"\nWindows 启动器填写 SSH 地址和面板端口 {p}。也可在 PowerShell 运行")
    print(f"ssh -N -L 127.0.0.1:{p}:127.0.0.1:{p} -p {sshports()[0]} root@服务器IP")
    print(f"浏览器打开 http://127.0.0.1:{p}，创建管理员，添加系统，主机填 /run/beszel/beszel.sock")


def monitor():
    mode = S.get("mode") or menu("本机 Hub + Agent", "远程 Agent")
    require(mode, "取消")
    account("xizi")
    meta = release("henrygd/beszel")
    if mode == 1:
        if "beszelHash" not in S:
            binary("beszel", meta)
        if "hub" not in S:
            hub()
        else:
            access()
        listen = "/run/beszel/beszel.sock"
    else:
        print("先在主面板添加这台服务器，使用下面的 Agent 端口并在云防火墙只放行 Hub 来源。")
        src = str(ipaddress.IPv4Address(ask("主服务器出口 IPv4")))
        portnum = chooseport("Agent TCP", 45876, "tcp", S.get("remotePort"))
        enable()
        require("deny (incoming)" in out("ufw", "status", "verbose"), "需要默认拒绝入站")
        rule("agent", portnum, "tcp", src)
        call("ufw", "status", "numbered")
        confirm("核实没有其他宽泛放行此端口的规则")
        listen = "0.0.0.0:" + str(portnum)
    S["mode"] = mode
    save()
    key = ask("粘贴面板公钥，0 稍后配置")
    if key == "0":
        print("已暂停配对，稍后从菜单 8 → 1 继续")
        return False
    require(re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/=]+(?: [\w.@-]+)?", key), "需要面板 ed25519 公钥")
    call("ssh-keygen", "-lf", "-", data=key + "\n")
    token = prompt("Agent Token（隐藏）> ", secret=True)
    require(re.fullmatch("[a-zA-Z0-9._~+/=-]+", token), "Token 无效")
    if "beszel-agentHash" not in S:
        binary("beszel-agent", meta)
    env = ROOT / "agent.env"
    snapshot(env)
    write(env, f'KEY="{key}"\nTOKEN="{token}"\nLISTEN="{listen}"\n')
    service(
        "beszel-agent",
        "xizi",
        BIN / "beszel-agent",
        f"EnvironmentFile={env}\nStateDirectory=beszel-agent\nStateDirectoryMode=0700\nRuntimeDirectory=beszel\nRuntimeDirectoryMode=0700\nWorkingDirectory=/var/lib/beszel-agent",
    )
    if mode == 1:
        require(P(listen).is_socket(), "Socket 未生成")
    else:
        require(busy("tcp", portnum, portnum), "Agent 未监听")
        S["remotePort"] = portnum
        save()
        prune("agent", [(portnum, "tcp")], source=src)
    print("请在面板确认绿色在线及 systemd 指标")


def beszel():
    print("Hub", S.get("hub", "无"), "Agent", S.get("beszel-agentVersion", "无"))
    i = menu("安装或重新配置", "面板访问及启动器说明", "查看状态和资源", "检查通信日志", "修改面板端口", "更新", "卸载")
    if i == 1:
        monitor()
    if i == 2:
        access()
    if i == 3:
        call("systemctl", "status", "beszel", "beszel-agent", "--no-pager", check=False)
    if i == 4:
        call("journalctl", "-u", "beszel-agent", "-n", "20", "--no-pager")
    if i == 5:
        require("hub" in S, "未安装 Hub")
        hub()
    if i == 6:
        updatebin("beszel")
    if i == 7:
        remove("beszel")


def updatebin(kind):
    names = [n for n in (["xray"] if kind == "xray" else ["beszel", "beszel-agent"]) if n + "Hash" in S]
    require(names, "组件未安装")
    meta = release("XTLS/Xray-core" if kind == "xray" else "henrygd/beszel", ask("latest 或指定标签", "latest"))
    print([(n, S[n + "Version"]) for n in names], "→", meta["tag_name"])
    confirm("更新或修复程序，短暂停止相关服务")
    old = S.copy()
    changed = []
    try:
        for n in names:
            require((BIN / n).is_file() and digest(BIN / n) == S[n + "Hash"], "程序缺失或已修改")
            snapshot(BIN / n)
        if "beszel" in names:
            call("systemctl", "stop", "beszel")
            backup = BACK / "beszel.tar.gz"
            with tempfile.TemporaryDirectory(dir=BACK) as td:
                archive = P(td) / backup.name
                call("tar", "-czf", archive, "-C", "/var/lib", "beszel")
                call("tar", "-tzf", archive, capture=True)
                archive.chmod(0o600)
                archive.replace(backup)
        for n in names:
            changed.append(n)
            binary(n, meta, backed_up=True)
            if n == "xray":
                call("runuser", "-u", "xray", "--", BIN / n, "run", "-test", "-config", XR)
            call("systemctl", "restart", n)
            time.sleep(2)
            require(active(n), "启动失败")
    except BaseException:
        for n in changed:
            restore(BIN / n, BACK / (BIN / n).relative_to("/"))
        S.update(old)
        save()
        for n in set(changed) | ({"beszel"} if "beszel" in names and not active("beszel") else set()):
            call("systemctl", "restart", n, check=False)
        print("已尝试恢复程序。若数据库版本不兼容，停服后从 beszel.tar.gz 恢复数据")
        raise


def center():
    print("xizi", P("VERSION").read_text().strip(), {k: v for k, v in S.items() if k.endswith("Version")})
    i = menu("更新 xizi", "更新或修复 Xray", "更新或修复 Beszel", "更新 acme.sh", "更新系统", "查询最新版本")
    if i == 1:
        call("bash", "install.sh", P("repo").read_text().strip(), "update")
    if i in (2, 3):
        updatebin("xray" if i == 2 else "beszel")
    if i == 4:
        call(ACME, "--upgrade")
    if i == 5:
        upgrade()
    if i == 6:
        for r in ["XTLS/Xray-core", "henrygd/beszel", "acmesh-official/acme.sh"]:
            print(r, release(r)["tag_name"])


def dropunit(n):
    p = UNIT / (n + ".service")
    if not p.exists():
        return
    require(p.read_text().startswith("# xizi\n"), "检测到外部服务")
    call("systemctl", "disable", "--now", n)
    p.unlink()
    call("systemctl", "daemon-reload")


def remove(kind):
    confirm("移除托管组件 " + kind)
    purge_data = kind == "beszel" and S.get("mode") and yes("永久删除此安装的 Beszel 数据及管理员信息")
    if kind == "website":
        require(S.get("web") and not S.get("nodes"), "请先卸载 Xray，或检查站点是否托管")
        purge_site = S.get("theme") and yes("永久删除托管网站（保留证书及 ACME 账户）")
        require(not CONF.exists() or CONF.read_text().startswith("# xizi\n"), "站点配置归属不符")
        require(not SITE.is_symlink(), "站点目录为外部链接")
        old = snapshot(CONF)
        CONF.unlink(missing_ok=True)
        try:
            call("nginx", "-t")
            call("systemctl", "reload", "nginx")
        except BaseException:
            restore(CONF, old)
            raise
        call("systemctl", "disable", "--now", "xizi-acme.timer", check=False)
        for p in [UNIT / "xizi-acme.timer", UNIT / "xizi-acme.service"]:
            p.unlink(missing_ok=True)
        call("systemctl", "daemon-reload")
        S.pop("domain", None)
        if purge_site and SITE.exists():
            shutil.rmtree(SITE)
            S.pop("theme", None)
        save()
        prune("http")
        prune("https")
        return
    names = ["xray"] if kind == "xray" else ["beszel-agent", "beszel"]
    names = [n for n in names if n + "Hash" in S]
    require(names, "没有托管的组件")
    for n in names:
        unit = UNIT / (n + ".service")
        require(not unit.is_symlink() and (not unit.exists() or unit.read_text().startswith("# xizi\n")), "服务归属不符")
        require(digest(BIN / n) == S[n + "Hash"], "程序被更改，停止")
    if kind == "xray" and S.get("nodes"):
        require(S.get("xrhash") == digest(XR), "Xray 配置已被修改")
        require(not S.get("hook") or digest(HOOK) == S["hook"], "钩子已被修改")
        call("systemctl", "stop", "xray")
        try:
            applyweb(nginx(S["domain"]))
        except BaseException:
            call("systemctl", "start", "xray")
            raise
    for n in names:
        dropunit(n)
        (BIN / n).unlink()
        S.pop(n + "Hash")
        S.pop(n + "Version")
        save()
    if kind == "xray":
        hop({})
        if S.get("nodes"):
            S.pop("nodes")
            if XR.exists() and S.get("xrhash") == digest(XR):
                snapshot(XR)
                XR.unlink()
            P("/root/xizi-links.txt").unlink(missing_ok=True)
        save()
        prune("hy2")
    else:
        if purge_data:
            for n in ["beszel-agent"] + (["beszel"] if S.get("hub") else []):
                path = P("/var/lib") / n
                if path.exists() and path.stat().st_uid == S["uidxizi"]:
                    shutil.rmtree(path)
        for key in ("hub", "mode", "remotePort"):
            S.pop(key, None)
        (ROOT / "agent.env").unlink(missing_ok=True)
        save()
        prune("agent")
    save()


def uninstall():
    i = menu("仅移除管理程序", "卸载单个组件", "移除全部托管业务及管理程序")
    if i == 2:
        page(remove_menu)
        if sys.stdin.isatty():
            raise Back
    if i == 3:
        if "xrayHash" in S:
            remove("xray")
        if "mode" in S:
            remove("beszel")
        if "web" in S:
            remove("website")
    if i in (1, 3):
        confirm("保留配置记录、备份、系统包、证书及安全设置，移除管理入口和本地程序")
        base = P("/usr/local/lib/xizi")
        require(
            (BIN / "xizi").is_symlink()
            and (BIN / "xizi").resolve() == P("xizi.sh").resolve()
            and P.cwd().parent == base,
            "非标准安装",
        )
        (BIN / "xizi").unlink()
        for name in ("previous", "current"):
            ref = base / name
            if (
                ref.is_symlink()
                and ref.resolve().parent == base
                and ref.resolve().name.startswith("build.")
            ):
                shutil.rmtree(ref.resolve())
                ref.unlink()
        raise SystemExit(0)


def remove_menu():
    n = menu("Xray", "Beszel", "网站配置及续期定时器")
    if n:
        remove(["", "xray", "beszel", "website"][n])


def status():
    mem = {
        l.split(":")[0]: int(l.split()[1])
        for l in P("/proc/meminfo").read_text().splitlines()
        if l.startswith(("MemTotal:", "MemAvailable:"))
    }
    disk = shutil.disk_usage("/")
    print("xizi", P("VERSION").read_text().strip(), out("uname", "-r"), "负载", round(os.getloadavg()[0], 2))

    def cpu():
        v = list(map(int, P("/proc/stat").read_text().splitlines()[0].split()[1:9]))
        return sum(v), v[3] + v[4]

    a, b = cpu()
    time.sleep(0.12)
    c, d = cpu()
    print(
        "CPU",
        round(100 * (1 - (d - b) / max(1, c - a)), 1),
        "%",
        out("sysctl", "-n", "net.ipv4.tcp_congestion_control", "net.core.default_qdisc").replace(
            "\n", " + "
        ),
        "UFW",
        "●" if shutil.which("ufw") and "Status: active" in out("ufw", "status") else "○",
    )
    print(
        "可用内存",
        mem["MemAvailable"] // 1024,
        "/",
        mem["MemTotal"] // 1024,
        "MiB  磁盘",
        round(100 * disk.used / disk.total, 1),
        "%",
    )
    print(" ".join(n + (" ●" if active(n) else " ○") for n in ["nginx", "xray", "beszel", "beszel-agent"]))
    if S.get("domain"):
        stamp = (
            out("openssl", "x509", "-in", CERT / "fullchain.pem", "-enddate", "-noout").split("=", 1)[1]
            if (CERT / "fullchain.pem").exists()
            else None
        )
        if stamp:
            import calendar

            days = int(
                (calendar.timegm(time.strptime(stamp, "%b %d %H:%M:%S %Y GMT")) - time.time()) // 86400
            )
            print("证书剩余", days, "天", "正常" if days > 30 else "检查续期" if days >= 15 else "紧急")
        else:
            print("证书缺失")


def checks(export=False):
    rows = []

    def test(name, result):
        rows.append(("通过 " if result else "异常 ") + name)

    test("Debian 12/13", supported_debian())
    test("磁盘可用超过 512 MiB", shutil.disk_usage("/").free > 512 * 1048576)
    test("SSH", ok("sshd", "-t") and (active("ssh") or active("ssh.socket")))
    test("时间同步", out("timedatectl", "show", "-p", "NTPSynchronized", "--value") == "yes")
    test(
        "BBR + fq",
        out("sysctl", "-n", "net.ipv4.tcp_congestion_control", "net.core.default_qdisc").split()
        == ["bbr", "fq"],
    )
    if shutil.which("ufw"):
        test("UFW", "Status: active" in out("ufw", "status"))
    for name in ["xray", "beszel", "beszel-agent"]:
        if name + "Hash" in S:
            test(name, active(name) and ok("systemctl", "is-enabled", name))
        else:
            rows.append("未托管 " + name)
    if S.get("hub"):
        test(
            "面板健康",
            ok(
                "curl",
                "--noproxy",
                "*",
                "-fsS",
                "--max-time",
                "4",
                f"http://127.0.0.1:{S['hub']}/api/health",
            ),
        )
        if "beszel-agentHash" in S:
            test("本地 Socket", P("/run/beszel/beszel.sock").is_socket())
        else:
            rows.append("未完成 Agent 配对（菜单 8 → 1）")
    if S.get("nodes"):
        test("Xray 配置", ok("runuser", "-u", "xray", "--", BIN / "xray", "run", "-test", "-config", XR))
    if S.get("hook"):
        test("UDP NAT", "XIZI-HY2" in out("iptables", "-t", "nat", "-S"))
    if S.get("domain"):
        test("Nginx", active("nginx") and ok("nginx", "-t"))
        test("续期任务", active("xizi-acme.timer") and not ok("systemctl", "is-failed", "xizi-acme.service"))
        test(
            "证书剩余至少 15 天",
            ok("openssl", "x509", "-noout", "-checkend", "1296000", "-in", CERT / "fullchain.pem"),
        )
        d = S["domain"]
        p = S["public"]
        test(
            "HTTPS",
            ok(
                "curl",
                "--noproxy",
                "*",
                "--resolve",
                f"{d}:{p}:127.0.0.1",
                "-fsS",
                "--max-time",
                "8",
                f"https://{d}:{p}/",
            ),
        )
    if shutil.which("logrotate"):
        test("日志轮转", active("logrotate.timer"))
    report = "\n".join(rows) + "\n"
    print(report)
    if export and yes("保存脱敏报告到 /root/xizi-report.txt"):
        write("/root/xizi-report.txt", report)
    return not any(l.startswith("异常") for l in rows)


def control():
    names = [n for n in ["xray", "beszel", "beszel-agent"] if n + "Hash" in S]
    if S.get("domain"):
        names.append("nginx")
    i = menu(*names)
    if not i:
        return
    page(lambda: service_action(names[i - 1]))
    if sys.stdin.isatty():
        raise Back


def service_action(n):
    print(n)
    j = menu("启动", "停止", "重启", "查看状态", "日志")
    if j in (1, 2, 3):
        confirm("操作 " + n)
        call("systemctl", ["", "start", "stop", "restart"][j], n)
    if j == 4:
        call("systemctl", "status", "--no-pager", n, check=False)
    if j == 5:
        call("journalctl", "--no-pager", "-u", n, "-n", "30")


def rollback_manager(base):
    current, previous = base / "current", base / "previous"
    before, after = current.resolve(), previous.resolve()
    require(before != after, "无独立上版")
    for link in (current, previous):
        target = link.resolve()
        require(link.is_symlink() and target.parent == base and target.name.startswith("build.")
                and (target / "xizi.sh").is_file(), "安装路径无效")
    with tempfile.TemporaryDirectory(dir=base) as td:
        swap = P(td)
        (swap / "next").symlink_to(after)
        (swap / "old").symlink_to(before)
        (swap / "next").replace(current)
        try:
            (swap / "old").replace(previous)
        except BaseException:
            (swap / "old").replace(current)
            raise


def manage():
    i = menu("服务控制", "卸载", "查看备份", "返回上个管理程序版本")
    if i == 1:
        page(control)
        if sys.stdin.isatty():
            raise Back
    if i == 2:
        page(uninstall)
        if sys.stdin.isatty():
            raise Back
    if i == 3:
        call("du", "-ah", BACK)
    if i == 4:
        base = P("/usr/local/lib/xizi")
        require((base / "previous/xizi.sh").exists(), "无上版")
        confirm("切换上个版本后请退出重新运行")
        rollback_manager(base)
        print("已切换版本，请重新启动 xizi")
        raise SystemExit(11)


def wizard(args):
    jobs = [
        ("系统升级", upgrade),
        ("Swap", swap),
        ("BBR", lambda: bbr(True)),
        ("UFW", enable),
        ("安全更新", security),
        ("网站证书", web),
        ("Xray", nodes),
        ("Beszel", monitor),
        ("日志", lambda: logs(True)),
        ("SSH 公钥", lambda: ssh(2)),
    ]
    if args:
        selected = sorted(set(map(int, args)))
        if 6 in selected:
            selected = sorted(set(selected + [5, 3]))
        print(" → ".join(jobs[i][0] for i in selected))
        confirm("执行以上步骤")
        S["pending"] = selected
        save()
    else:
        i = menu("继续未完成部署", "放弃计划，保留已安装服务")
        if i == 2:
            S.pop("pending", None)
            save()
            return
        if not i:
            return
    while S.get("pending"):
        i = S["pending"][0]
        print("正在执行", jobs[i][0])
        if i == 5 and S.get("domain"):
            testweb()
        elif i == 6 and S.get("nodes") and active("xray"):
            print("已运行")
        elif i == 7 and S.get("mode") and active("beszel-agent"):
            print("已运行")
        else:
            if jobs[i][1]() is False:
                return
        S["pending"].pop(0)
        save()
    checks(True)


def main():
    os.environ["LC_ALL"] = "C.UTF-8"
    os.umask(0o022)
    try:
        require(
            supported_debian()
            and out("dpkg", "--print-architecture") == "amd64",
            "仅 Debian 12/13 amd64",
        )
        for p in [ROOT, BACK]:
            require(not p.is_symlink(), "目录异常")
            p.mkdir(exist_ok=True, parents=True)
            p.chmod(0o700)
        if STATE.exists():
            S.update(json.loads(STATE.read_text()))
        arg = sys.argv[1]
        if arg == "resume":
            raise SystemExit(0 if S.get("pending") else 1)
        if arg == "newnode":
            raise SystemExit(1 if S.get("nodes") else 0)
        if arg == "check":
            raise SystemExit(0 if checks() else 1)
        jobs = [
            info,
            updates,
            bbr,
            ssh,
            firewall,
            website,
            xmenu,
            beszel,
            lambda: checks(True),
            logs,
            center,
            manage,
        ]
        if arg.isdigit():
            if sys.stdin.isatty() and arg != "8":
                page(jobs[int(arg)])
                raise SystemExit(10)
            jobs[int(arg)]()
        elif arg == "nodes":
            nodes("".join("vh"[int(v)] for v in sys.argv[2:]))
        elif arg == "plan":
            require(len(sys.argv) > 2, "请选择模块")
            wizard(sys.argv[2:])
        elif arg == "run":
            wizard([])
        elif arg == "status":
            status()
        elif arg == "uninstall":
            page(uninstall)
    except Back:
        raise SystemExit(10)
    except subprocess.CalledProcessError as e:
        print("命令执行失败", e.cmd[0], e.returncode)
        raise SystemExit(1)
    except (Exception, KeyboardInterrupt) as e:
        print("操作停止", str(e) if not isinstance(e, KeyError) else "组件未配置")
        raise SystemExit(1)
