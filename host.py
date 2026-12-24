from core import *
import secrets, shlex


def swap(op=1):
    call("swapon", "--show")
    p = P("/xizi.swap")
    if op == 1 and out("swapon", "--noheadings", "--show"):
        print("已有 Swap，跳过")
        return
    require(not p.is_symlink() and (not p.exists() or S.get("swap")), "已有外部文件")
    f = P("/etc/fstab")
    line = "/xizi.swap none swap sw 0 0 # xizi"
    if op != 3:
        n = int(
            ask("Swap MiB", 1024 if int(P("/proc/meminfo").read_text().split()[1]) <= 1048576 else 2048)
        )
        require(128 <= n <= 16384 and shutil.disk_usage("/").free > (n + 512) * 1048576, "容量或磁盘空间不足")
        require(out("findmnt", "-no", "FSTYPE", "/") in ("ext4", "xfs"), "仅支持 ext4/xfs")
    confirm("调整脚本管理的 Swap")
    snapshot(f)
    if p.exists():
        if str(p) in out("swapon", "--show"):
            call("swapoff", p)
        p.unlink()
    write(f, f.read_text().replace(line + "\n", ""), 0o644)
    S["swap"] = False
    save()
    if op != 3:
        p.touch(mode=0o600, exist_ok=False)
        call("dd", "if=/dev/zero", "of=" + str(p), "bs=1M", "count=" + str(n), "status=progress")
        p.chmod(0o600)
        call("mkswap", p)
        call("swapon", p)
        write(f, f.read_text().rstrip() + "\n" + line + "\n", 0o644)
        S["swap"] = True
        save()
    call("systemctl", "daemon-reload")
    call("free", "-h")


def info():
    call("hostnamectl")
    call("uptime")
    call("lscpu")
    call("free", "-h")
    call("df", "-h", "/")
    call("ip", "-br", "address")
    call("timedatectl")
    i = menu("创建 Swap", "调整托管 Swap", "删除托管 Swap", "设置时区", "设置主机名", "启用时间同步")
    if 1 <= i <= 3:
        swap(i)
    if i == 4:
        call("timedatectl", "set-timezone", ask("时区，例如 Asia/Shanghai", "UTC"))
    if i == 5:
        name = ask("主机名")
        require(re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9.-]{0,62}", name), "主机名无效")
        call("hostnamectl", "set-hostname", name)
    if i == 6:
        call("timedatectl", "set-ntp", "true")


def upgrade():
    call("apt-get", "update")
    call("apt-get", "upgrade", "--no-remove")


def security():
    apt("unattended-upgrades")
    write(
        "/etc/apt/apt.conf.d/52xizi",
        'APT::Periodic::Update-Package-Lists "1";\nAPT::Periodic::Unattended-Upgrade "1";\n',
        0o644,
    )
    call("systemctl", "enable", "--now", "apt-daily.timer", "apt-daily-upgrade.timer")


def updates():
    print("需要重启" if P("/run/reboot-required").exists() else "未发现重启标记", out("uname", "-r"))
    i = menu("刷新并检查更新", "常规升级", "开启自动安全更新", "查看内核", "清理 APT 缓存", "撤销 xizi 自动更新设置")
    if i == 1:
        call("apt-get", "update")
        call("apt", "list", "--upgradable")
    if i == 2:
        upgrade()
    if i == 3:
        security()
    if i == 4:
        call("dpkg-query", "-W", "linux-image-*")
    if i == 5:
        clean()
    if i == 6:
        P("/etc/apt/apt.conf.d/52xizi").unlink(missing_ok=True)


def mtu_info():
    call("ip", "-o", "link", "show")
    call("sysctl", "net.ipv4.tcp_mtu_probing")
    print("已建立 TCP 连接的协商与路径参数（隐藏对端地址）")
    samples = {}
    for line in out("ss", "-tniH", "state", "established").splitlines():
        values = re.findall(r"\b(?:pmtu|mss|advmss|rcvmss):[0-9]+", line)
        if values:
            key = " ".join(values)
            samples[key] = samples.get(key, 0) + 1
    for key, count in samples.items():
        print(count, "条", key)
    if not samples:
        print("暂无可用 TCP 样本")


def path_mtu():
    require(shutil.which("tracepath"), "未安装 tracepath，可执行 apt install iputils-tracepath 后重试")
    target = ask("目标 IP 或英文域名")
    try:
        target = str(ipaddress.ip_address(target))
    except ValueError:
        require(len(target) <= 253 and "." in target and all(
            re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
            for label in target.split(".")
        ), "无效的目标地址")
    print("从 VPS 发起 UDP 探测，最多 35 秒。未抵达目标时只能参考已探测部分。", flush=True)
    result = call("timeout", "-k", "2", "35", "stdbuf", "-oL", "tracepath", "-n", "-m", "24", target, check=False)
    if result.returncode:
        print("探测超时或失败，无法确认完整路径 MTU")


IPV6_CONF = P("/etc/sysctl.d/99-xizi-ipv6.conf")
IPV6_DIR = P("/proc/sys/net/ipv6/conf")


def ip_probe(version):
    for endpoint in ("api64.ipify.org", "icanhazip.com"):
        try:
            raw = out("curl", "-q", f"-{version}fsS", "--noproxy", "*", "--max-time", "4",
                      "--max-filesize", "128", "https://" + endpoint)
            ip = ipaddress.ip_address(raw)
            if ip.version == version and ip.is_global and not ip.is_multicast:
                return str(ip)
        except (ValueError, subprocess.CalledProcessError, OSError):
            continue
    return ""


def ipv6_flags():
    return {p.parent.name: p.read_text().strip() for p in IPV6_DIR.glob("*/disable_ipv6")}


def ip_info():
    print("IPv6 接口开关（0 启用，1 关闭）", ipv6_flags() or "内核未提供")
    for version in (4, 6):
        flag = f"-{version}"
        print(f"IPv{version} 全局范围地址", out("ip", flag, "-br", "addr", "show", "scope", "global") or "无")
        print("主表默认路由", out("ip", flag, "route", "show", "default") or "无")
        print("HTTPS 出口", ip_probe(version) or "探测失败，可能是路由、DNS 或检测站点问题")


def set_ipv6(disable):
    before = ipv6_flags()
    require("all" in before and "default" in before, "内核不提供 IPv6 开关")
    require(not IPV6_CONF.is_symlink() and (not IPV6_CONF.exists() or
            digest(IPV6_CONF) == S.get("ipv6Hash")), "已有外部或手动修改的 IPv6 配置")
    if disable:
        conn = os.environ.get("SSH_CONNECTION", "").split()
        require(not conn or (len(conn) == 4 and ":" not in conn[2]), "请通过 IPv4 SSH 登录后操作")
        require(S.get("strategy") != "ForceIPv6", "先取消 Xray 仅 IPv6 模式")
        require(out("ip", "-4", "route", "show", "default"), "未检测到 IPv4 默认路由")
        require(ip_probe(4), "IPv4 出口未验证，停止关闭 IPv6")
        confirm("将删除所有接口的 IPv6 地址和路由，可能中断连接。已确认 IPv4 备用登录可用")
    confirm(("关闭" if disable else "开启") + "全系统 IPv6（含回环接口），重启后仍生效")
    value = str(int(disable))
    backup = snapshot(IPV6_CONF)
    old = S.copy()
    try:
        write(IPV6_CONF, "".join(f"net.ipv6.conf.{k}.disable_ipv6 = {value}\n" for k in ("default", "all")), 0o644)
        call("sysctl", "-p", IPV6_CONF)
        flags = ipv6_flags()
        require(flags and set(flags.values()) == {value}, "接口开关未全部生效")
        S["ipv6Hash"] = digest(IPV6_CONF)
        save()
    except BaseException:
        restore(IPV6_CONF, backup)
        S.clear()
        S.update(old)
        for key in ["all"] + sorted(before.keys() - {"all"}):
            path = IPV6_DIR / key / "disable_ipv6"
            if path.exists():
                call("sysctl", "-w", f"net/ipv6/conf/{key}/disable_ipv6={before[key]}", check=False)
        print("已尝试恢复开关，原 IPv6 地址和路由可能需重新配置")
        raise
    print("IPv6 开关已更新。开启后需网络管理器和服务商提供地址及路由。")


def ipv6_menu():
    print("IPv6 接口开关（0 启用，1 关闭）", ipv6_flags())
    choice = menu("开启系统 IPv6", "关闭系统 IPv6")
    if choice:
        set_ipv6(choice == 2)


def bbr(auto=False, strategy_menu=None):
    keys = ["net.core.default_qdisc", "net.ipv4.tcp_congestion_control"]
    old = [out("sysctl", "-n", k) for k in keys]
    print(*old)
    i = 1 if auto else menu("启用 BBR + fq", "恢复原值", "查看 MTU 与 TCP MSS", "检测路径 MTU",
                          "IPv4 / IPv6 网络检测", "Xray 出站策略", "系统 IPv6 开关")
    if i == 5:
        return ip_info()
    if i == 6:
        return page(strategy_menu)
    if i == 7:
        return page(ipv6_menu)
    if i == 3:
        return mtu_info()
    if i == 4:
        return path_mtu()
    if not i:
        return
    p = P("/etc/sysctl.d/99-xizi.conf")
    if i == 1:
        if old == ["fq", "bbr"]:
            return
        require(not p.exists() or "net" in S, "已有同名配置")
        call("modprobe", "tcp_bbr", check=False)
        require("bbr" in out("sysctl", "-n", "net.ipv4.tcp_available_congestion_control").split(), "内核不支持")
        S.setdefault("net", old)
        save()
        write(p, keys[0] + "=fq\n" + keys[1] + "=bbr\n", 0o644)
        call("sysctl", "-p", p)
    else:
        require("net" in S, "无记录")
        for k, v in zip(keys, S["net"]):
            call("sysctl", "-w", k + "=" + v)
        p.unlink(missing_ok=True)
        S.pop("net")
        save()
    call("sysctl", *keys)


def sshports():
    return [port(x.split()[1]) for x in out("sshd", "-T").splitlines() if x.startswith("port ")]


def ufwsnap():
    for name in ("user.rules", "user6.rules", "after.init"):
        p = P("/etc/ufw") / name
        if p.exists():
            b = snapshot(p)
            if not P(str(b) + ".original").exists():
                shutil.copy2(b, str(b) + ".original")


def find_rule(current, p, proto, src):
    for line in current.splitlines():
        if not line.startswith("ufw allow "):
            continue
        body, _, note = line[10:].partition(" comment ")
        if src == "any" and body in (f"{p}/{proto}", str(p)):
            return note.strip("'")
        words = body.split()
        if not set(words) <= {"from", src, "to", "any", "proto", proto, "port", str(p)}:
            continue
        pairs = dict(zip(words[::2], words[1::2]))
        if (pairs.get("from", "any") == src and pairs.get("to", "any") == "any"
                and pairs.get("proto") == proto and pairs.get("port") == str(p)):
            return note.strip("'")
    return None


def rule(owner, p, proto="tcp", src="any"):
    if not shutil.which("ufw"):
        return
    args = ["allow", "from", src, "to", "any", "port", str(p), "proto", proto, "comment", "xizi-" + owner]
    current = out("ufw", "show", "added")
    found = find_rule(current, p, proto, src)
    if args in S.get("rules", []) and found == args[-1]:
        return
    if args in S.get("rules", []):
        S["rules"].remove(args)
        save()
    if found is not None:
        return
    confirm(f"UFW 允许 {src} → {p}/{proto} ({owner})")
    ufwsnap()
    call("ufw", *args)
    if find_rule(out("ufw", "show", "added"), p, proto, src) == args[-1]:
        S.setdefault("rules", []).append(args)
        save()


def prune(owner, keep=(), source=None):
    for args in list(S.get("rules", [])):
        if args[-1] != "xizi-" + owner or ((int(args[6]), args[8]) in keep and source in (None, args[2])):
            continue
        if find_rule(out("ufw", "show", "added"), args[6], args[8], args[2]) != args[-1]:
            print("规则已变更，保留现场配置")
            S["rules"].remove(args)
            save()
            continue
        if yes("移除旧规则 " + " ".join(args)):
            call("ufw", "delete", *args)
            S["rules"].remove(args)
            save()


def enable():
    apt("ufw")
    if "Status: active" in out("ufw", "status"):
        return
    require(not active("ssh.socket"), "请先人工确认 socket 激活的 SSH 端口")
    ports = sshports()
    require(ports, "未识别 SSH 监听端口，停止启用 UFW")
    connection = os.environ.get("SSH_CONNECTION", "").split()
    require(not connection or int(connection[-1]) in ports, "当前会话端口不在 SSH 配置中")
    for p in ports:
        rule("ssh", p)
    call("ufw", "show", "added")
    confirm("请核对其他已有业务已放行，开启 UFW")
    call("ufw", "--force", "enable")


def firewall():
    apt("ufw")
    call("ufw", "status", "numbered")
    i = menu("启用", "添加放行规则", "拒绝来源", "删除规则", "日志级别", "停用", "修改备注", "备份规则", "查看待启用规则")
    if not i:
        return
    if i == 1:
        enable()
    if i == 9:
        call("ufw", "show", "added")
    if i in (2, 3, 7):
        raw, proto, src, comment = fields(
            ("端口 示例 8080，8080,8443，9000-9010，80,443,9000-9010", "", ranges),
            ("tcp / udp / both", "tcp", lambda v: require(v.lower() in ("tcp", "udp", "both"), "协议错误")),
            ("来源 IP 或 CIDR", "any", lambda v: v == "any" or ipaddress.ip_network(v, strict=False)),
            ("备注，留空可清除", "", str),
        )
        ports = ranges(raw)
        proto = proto.lower()
        if src != "any":
            src = str(ipaddress.ip_network(src, strict=False))
        require(
            not comment.startswith("xizi-")
            and len(comment) < 100
            and all(c.isprintable() for c in comment),
            "备注无效或保留",
        )
        if i == 3 and proto != "udp":
            require(not any(a <= p <= b for a, b in ports for p in sshports()), "保护 SSH")
        print(ports, proto, src, comment)
        confirm("按输入添加或更新同条件规则（修改备注须输入完整原条件）")
        ufwsnap()
        for a, b in ports:
            for t in ["tcp", "udp"] if proto == "both" else [proto]:
                call(
                    "ufw",
                    "deny" if i == 3 else "allow",
                    "from",
                    src,
                    "to",
                    "any",
                    "port",
                    str(a) if a == b else f"{a}:{b}",
                    "proto",
                    t,
                    "comment",
                    comment,
                )
    if i == 4:
        n = int(ask("规则编号"))
        row = next(
            (x for x in out("ufw", "status", "numbered").splitlines() if re.match(rf"^\[\s*{n}\]", x)), None
        )
        require(row and re.match(r"^\[\s*\d+\]\s+\d+/(tcp|udp)\s", row), "复杂规则请人工处理")
        require(int(row.split("]")[1].split("/")[0]) not in sshports(), "保护 SSH")
        confirm(row)
        ufwsnap()
        call("ufw", "delete", str(n))
    if i == 5:
        call("ufw", "logging", ask("off/low/medium/high", "low"))
    if i == 6:
        confirm("停止防火墙会暴露监听服务")
        call("ufw", "disable")
    if i == 8:
        ufwsnap()
    call("ufw", "status", "verbose")


SSH = P("/etc/ssh/sshd_config")
AUTH = P("/root/.ssh/authorized_keys")


def sshchange(prefix, final=None):
    require(active("ssh") and not active("ssh.socket"), "仅支持 ssh.service")
    old = SSH.read_text()
    require(not re.search(r"(?im)^\s*(match|listenaddress)\s", old), "存在特殊 SSH 策略，请手动管理")
    for inc in P("/etc/ssh/sshd_config.d").glob("*.conf"):
        require(
            not re.search(r"(?im)^\s*(match|listenaddress|port)\s", inc.read_text()),
            "附加配置含单独的 Match、Port 或 ListenAddress，请手动管理",
        )
    require(
        not out("systemctl", "list-timers", "--all", "--no-legend", "--no-pager", "xizi-ssh-*.timer"),
        "已有待回退 SSH 操作",
    )
    b = snapshot(SSH)
    if not P(str(b) + ".original").exists():
        shutil.copy2(b, str(b) + ".original")
    tag = "xizi-ssh-" + secrets.token_hex(4)
    rollback = ROOT / "rollback-ssh"
    write(rollback, f"#!/bin/sh\ncp -p {b} {SSH} && /usr/sbin/sshd -t && systemctl reload ssh\n", 0o700)
    call("systemd-run", "--unit=" + tag, "--on-active=5min", rollback)

    def apply(data):
        write(SSH, data)
        call("sshd", "-t")
        print(
            "\n".join(
                l
                for l in out("sshd", "-T").splitlines()
                if l.split()[0]
                in ["port", "authenticationmethods", "permitrootlogin", "passwordauthentication"]
            )
        )
        call("systemctl", "reload", "ssh")

    try:
        apply(prefix)
        token = secrets.token_hex(6)
        proof = ROOT / token
        cmd = 'test "$SSH_CONNECTION" != ' + shlex.quote(os.environ.get("SSH_CONNECTION", "")) + " && "
        if final:
            cmd += f'test "${{SSH_CONNECTION##* }}" = "{final[0]}" && '
        print("五分钟内在新 root SSH 窗口登录后执行（原窗口请保留）\n" + cmd + f"touch {proof}")
        confirm("完成独立登录验证后继续")
        require(proof.exists() and active(tag + ".timer"), "没有新连接确认或已超时")
        proof.unlink()
        if final:
            apply(final[1])
            require(sshports() == [final[0]], "配置还有额外 Port")
        call("systemctl", "stop", tag + ".timer")
    except BaseException:
        call(rollback)
        call("systemctl", "stop", tag + ".timer", check=False)
        raise


def ssh(i=None):
    old = SSH.read_text()
    if not i:
        print(
            "\n".join(
                x
                for x in out("sshd", "-T").splitlines()
                if x.split()[0]
                in (
                    "port",
                    "pubkeyauthentication",
                    "permitrootlogin",
                    "passwordauthentication",
                    "authenticationmethods",
                    "kbdinteractiveauthentication",
                )
            )
        )
        i = menu("修改端口", "添加 root 公钥", "查看指纹", "删除指定公钥", "仅密钥登录", "恢复上次配置", "近期登录", "允许 root 密码登录")
    if i == 1:
        ports = sshports()
        require(len(ports) == 1, "多端口配置请人工处理")
        p = chooseport("新端口（确认云防火墙可达）", secrets.randbelow(18000) + 10000)
        rule("ssh", p)
        clean = re.sub(r"(?im)^\s*port\s+\d+.*$", "", old)
        sshchange(f"Port {p}\nPort {ports[0]}\n" + clean, (p, f"Port {p}\n" + clean))
        prune("ssh", [(p, "tcp")])
    if i in (2, 4):
        lines = AUTH.read_text().splitlines() if AUTH.exists() else []
        if i == 2:
            print("Windows 用 ssh-keygen -t ed25519 -a 64 生成，粘贴 .pub 单行，不能粘贴私钥")
            key = ask("公钥")
            require(
                key.startswith(("ssh-ed25519 ", "ssh-rsa ", "ecdsa-sha2-")) and len(key.split()) >= 2,
                "格式错误",
            )
            call("ssh-keygen", "-lf", "-", data=key + "\n")
            require(not any(key.split()[1] in l for l in lines), "公钥已存在")
            lines.append(key)
        else:
            for n, l in enumerate(lines, 1):
                print(n, l[:18], l[-24:])
            n = int(ask("删除行号"))
            require(0 < n <= len(lines), "行号无效")
            lines.pop(n - 1)
            require(any(l.startswith(("ssh-", "ecdsa-")) for l in lines), "禁止删除最后一把可识别密钥")
            confirm("确认其他密钥已验证可登录")
        AUTH.parent.mkdir(mode=0o700, exist_ok=True)
        snapshot(AUTH)
        write(AUTH, "\n".join(lines) + "\n")
    if i == 3:
        call("ssh-keygen", "-lf", AUTH)
    if i == 5:
        require("permitrootlogin no" not in out("sshd", "-T"), "禁止 root 登录，请保留现有云账号")
        require(AUTH.exists() and ok("ssh-keygen", "-lf", AUTH), "先添加公钥")
        confirm("已从新窗口确认 root 公钥可用，切换全局仅公钥")
        sshchange(
            "PubkeyAuthentication yes\nPasswordAuthentication no\nKbdInteractiveAuthentication no\nAuthenticationMethods publickey\n"
            + old
        )
    if i == 6:
        data = (BACK / "etc/ssh/sshd_config").read_text()
        confirm("确认旧端口已放行并恢复上次 sshd_config")
        sshchange(data)
    if i == 7:
        call("journalctl", "-u", "ssh", "-n", "30", "--no-pager")
    if i == 8:
        require(
            "permitrootlogin no" not in out("sshd", "-T") and out("passwd", "-S", "root").split()[1] == "P",
            "root 已禁用或没有可用密码",
        )
        confirm("放宽 SSH 安全策略，允许 root 密码登录，确保已设置强密码")
        sshchange("PermitRootLogin yes\nPasswordAuthentication yes\nAuthenticationMethods any\n" + old)


def clean():
    call("du", "-sh", "/var/cache/apt/archives")
    confirm("清理 APT 缓存")
    call("apt-get", "clean")


def logs(auto=False):
    call("journalctl", "--disk-usage")
    i = 1 if auto else menu("配置轮转与容量", "查看服务日志", "清理过期日志", "清理 APT 缓存", "撤销 Journal 设置", "查看磁盘与备份", "检查轮转")
    p = P("/etc/systemd/journald.conf.d/90-xizi.conf")
    if i == 1:
        apt("logrotate")
        call("systemctl", "enable", "--now", "logrotate.timer")
        m = int(ask("日志上限 MiB", 200))
        days = int(ask("保留天数", 30))
        require(20 <= m <= 4096 and 1 <= days <= 365, "超出范围")
        write(
            p,
            f"[Journal]\nSystemMaxUse={m}M\nSystemMaxFileSize=20M\nMaxRetentionSec={days}day\nCompress=yes\n",
            0o644,
        )
    if i == 5:
        p.unlink(missing_ok=True)
    if i in (1, 5):
        call("systemctl", "restart", "systemd-journald")
    if i == 2:
        call("journalctl", "--no-pager", "-n", "40", "-u", ask("服务", "nginx"))
    if i == 3:
        confirm("清除超过30天的归档")
        call("journalctl", "--vacuum-time=30d")
    if i == 4:
        clean()
    if i == 6:
        call("du", "-h", "--max-depth=1", BACK, "/var/log")
    if i == 7:
        call("logrotate", "-d", "/etc/logrotate.conf")
