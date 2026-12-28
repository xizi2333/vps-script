from host import *
from contextlib import contextmanager
import socket, uuid, urllib.parse, getpass

SITE = P("/var/www/xizi")
CONF = P("/etc/nginx/conf.d/xizi.conf")
CERT = P("/etc/ssl/xizi")
ACME = P("/root/.acme.sh/acme.sh")
WEB = P("/var/www/acme")
XR = P("/usr/local/etc/xray/config.json")
HOOK = P("/etc/ufw/after.init")
THEMES = ["still-roads", "north-frame", "paper-trail", "small-garden", "quiet-desk"]


def domain(v):
    v = v.lower().strip(".")
    require(
        len(v) <= 253
        and "." in v
        and all(re.fullmatch("[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", x) for x in v.split(".")),
        "请填写完整英文域名",
    )
    return v


def cf_networks(timeout="4"):
    result = call("curl", "-q", "-fsS", "--max-time", timeout, "--max-filesize", "65536",
                  "https://api.cloudflare.com/client/v4/ips", capture=True, check=False)
    if result.returncode:
        return []
    try:
        data = json.loads(result.stdout)
        ranges = data["result"]
        if data["success"] is True:
            return [ipaddress.ip_network(net) for net in ranges["ipv4_cidrs"] + ranges.get("ipv6_cidrs", [])]
    except (ValueError, TypeError, KeyError, AttributeError):
        pass
    return []


def dns_problem(ips, expected, networks):
    extra = {ipaddress.ip_address(addr) for addr in ips - {expected}}
    proxies = {addr for addr in extra if any(addr in net for net in networks)}
    if proxies:
        print("检测到 Cloudflare 地址。请检查同名记录是否都为灰云。刚关闭橙云时可能仍有旧缓存。")
        print("代理返回的 IPv6 不一定是手动设置的 AAAA，无需关闭系统 IPv6。")
    if any(addr.version == 4 for addr in extra - proxies):
        print("A 记录与目标不符或有多个地址，请核对公网 IPv4 和权威 DNS。")
    if any(addr.version == 6 for addr in extra - proxies):
        print("发现额外的 IPv6 解析，请核查 AAAA 记录及缓存。")
    if expected not in ips:
        print("尚未解析到目标 IPv4", expected)
    if extra and not networks:
        print("未获取到 Cloudflare 官方地址范围，无法判断是否为代理地址。")


def dns(d):
    ip = out("ip", "-4", "route", "get", "1.1.1.1").split("src ")[1].split()[0]
    if not ipaddress.ip_address(ip).is_global:
        ip = str(ipaddress.IPv4Address(ask("请从云控制台填写公网 IPv4（本机为内网）")))
    print(f"请在 DNS 控制台添加 A 记录 {d} → {ip}，仅 DNS，关闭 CDN。云防火墙放行 TCP 80、443。")
    networks = None
    require(ask("回车查询，0 稍后继续") != "0", "暂缓")
    while True:
        try:
            ips = {r[4][0] for r in socket.getaddrinfo(d, None)}
        except socket.gaierror:
            ips = set()
        print("本地解析", ", ".join(sorted(ips)) or "暂无结果")
        if ips == {ip}:
            return
        if ips:
            if networks is None:
                networks = cf_networks()
            dns_problem(ips, ip, networks)
        else:
            print("未解析到地址，可能尚未生效或解析器暂时不可用。")
        print("连续回车可能命中相同缓存。上游缓存需等待 TTL 到期。")
        can_flush = shutil.which("resolvectl") and active("systemd-resolved")
        prompt_text = "回车重查，" + ("1 清理整机 DNS 缓存后重查，" if can_flush else "") + "0 稍后继续"
        while True:
            choice = ask(prompt_text)
            require(choice != "0", "暂缓")
            if not choice:
                break
            if choice == "1" and can_flush:
                if ok("resolvectl", "flush-caches"):
                    print("已清理本机 systemd-resolved 缓存，正在重新查询。")
                else:
                    print("清理缓存失败，仍按原 DNS 设置重新查询。")
                break
            print("请选择列出的操作")


def templates():
    i = menu(*THEMES, "导入本地 tar.gz", "保留当前网站")
    require(i, "已取消")
    if i == 7:
        require((SITE / "index.html").is_file(), "缺少首页")
        return
    require(not SITE.exists() or S.get("theme"), "已有未托管网站")
    with tempfile.TemporaryDirectory(dir="/var/www") as d:
        root = P(d) / "site"
        if i == 6:
            extract(P(ask("压缩包绝对路径")).resolve(), root)
            label = "custom"
        else:
            label = THEMES[i - 1]
            root.mkdir()
            repo = P("repo").read_text().strip()
            rev = P("rev").read_text().strip()
            files = json.loads(P("themes.json").read_text())[label]
            for name, h in files.items():
                require(re.fullmatch("[a-z0-9.-]+", name) and name not in (".", ".."), "路径异常")
                if repo == "local":
                    shutil.copyfile(P("websites") / label / name, root / name)
                else:
                    get(
                        f"https://raw.githubusercontent.com/{repo}/{rev}/websites/{label}/{name}",
                        root / name,
                    )
                require(digest(root / name) == h, "网站校验失败")
        require((root / "index.html").is_file(), "压缩包根目录必须含 index.html")
        root.chmod(0o755)
        for p in root.rglob("*"):
            require(
                not p.name.startswith(".")
                and (
                    p.is_dir()
                    or p.suffix.lower()
                    in ".html .css .js .svg .webp .png .jpg .jpeg .ico .woff2 .txt".split()
                ),
                "不支持此类文件",
            )
            p.chmod(0o755 if p.is_dir() else 0o644)
        if SITE.exists():
            prev = BACK / "website"
            if prev.exists():
                shutil.rmtree(prev)
            shutil.move(SITE, prev)
        root.rename(SITE)
        S["theme"] = label
        save()


def nginx_tls():
    version = call("nginx", "-v", capture=True).stderr
    parts = re.search(r"nginx/(\d+)\.(\d+)\.(\d+)", version)
    require(parts, "无法识别 Nginx 版本")
    return " ssl;\n http2 on;" if tuple(map(int, parts.groups())) >= (1, 25, 1) else " ssl http2;"


def nginx(d, https=True, local=False):
    h2 = nginx_tls()
    public = S.get("public", 443)
    suffix = "" if public == 443 else ":" + str(public)
    listen = "127.0.0.1:" + str(S.get("backend", 8443)) if local else str(public)
    return f"""# xizi
server {{
 listen 80;
 server_name {d};
 location ^~ /.well-known/acme-challenge/ {{ root {WEB}; }}
 location / {{ return 301 https://{d}{suffix}$request_uri; }}
}}
""" + (
        f"""server {{
 listen {listen}{h2}
 server_name {d};
 ssl_certificate {CERT}/fullchain.pem;
 ssl_certificate_key {CERT}/privkey.pem;
 ssl_protocols TLSv1.2 TLSv1.3;
 root {SITE};
 index index.html;
 access_log off;
 error_log /var/log/nginx/xizi-error.log warn;
 error_page 404 /404.html;
 location / {{ try_files $uri $uri/ =404; }}
}}
"""
        if https
        else ""
    )


def applyweb(text):
    b = snapshot(CONF)
    write(CONF, text, 0o644)
    try:
        call("nginx", "-t")
        call("systemctl", "reload-or-restart", "nginx")
        time.sleep(1)
    except BaseException:
        restore(CONF, b)
        call("systemctl", "reload", "nginx", check=False)
        raise


def renewal():
    token = "xizi-acme"
    write(
        "/usr/local/sbin/xizi-cert-load",
        """#!/bin/sh
set -eu
cd /etc/ssl/xizi
chgrp xizi-cert privkey.pem fullchain.pem
chmod 640 privkey.pem
chmod 644 fullchain.pem
nginx -t
systemctl reload nginx
if systemctl is-active --quiet xray && grep -q '"/etc/ssl/xizi/privkey.pem"' /usr/local/etc/xray/config.json; then
  systemctl restart xray
fi
""",
        0o700,
    )
    write(
        UNIT / (token + ".service"),
        f"[Service]\nType=oneshot\nExecStart={ACME} --cron --home /root/.acme.sh\n",
        0o644,
    )
    write(
        UNIT / (token + ".timer"),
        "[Timer]\nOnCalendar=*-*-* 03:00:00 UTC\nPersistent=true\nRandomizedDelaySec=1h\n[Install]\nWantedBy=timers.target\n",
        0o644,
    )
    call("systemctl", "daemon-reload")
    call("systemctl", "enable", "--now", token + ".timer")


def web(local=None):
    require(not S.get("domainMove"), "请先完成域名迁移")
    d = domain(ask("主域名", S.get("domain", "")))
    require(d != cdn_record().get("host"), "备用域名不能作为主域名")
    prev = S.get("domain")
    if prev and prev != d:
        return move_domain(d, False)
    dns(d)
    require(not CONF.exists() or S.get("web"), "已有 Nginx 配置")
    if not S.get("web"):
        require(
            not ok("systemctl", "cat", "nginx")
            and not busy("tcp", 80, 80)
            and not CERT.exists()
            and not ACME.parent.exists()
            and not ok("getent", "group", "xizi-cert"),
            "已有外部 Nginx、80 占用或证书环境，停止接管",
        )
        S["public"] = chooseport("公网 HTTPS", 443, exclude=[80])
        S["backend"] = chooseport("回环 HTTPS", 8443, exclude=[80, S["public"]])
        S["web"] = True
        save()
    if local is None:
        local = "v" in S.get("nodes", {})
    apt("nginx", "openssl", "tar", "gzip")
    call("systemctl", "enable", "--now", "nginx")
    default = P("/etc/nginx/sites-enabled/default")
    if default.is_symlink() and default.resolve() == P("/etc/nginx/sites-available/default"):
        default.unlink()
    if not S.get("theme"):
        templates()
    WEB.mkdir(parents=True, exist_ok=True)
    (WEB / ".well-known/acme-challenge").mkdir(parents=True, exist_ok=True)
    for p in [WEB / ".well-known", WEB / ".well-known/acme-challenge"]:
        p.chmod(0o755)
    WEB.chmod(0o755)
    rule("http", 80)
    rule("https", S["public"])
    if not prev:
        applyweb(nginx(d, False))
    if not ACME.exists():
        with tempfile.TemporaryDirectory() as td:
            p = P(td) / "acme.tar.gz"
            get("https://github.com/acmesh-official/acme.sh/archive/refs/heads/master.tar.gz", p)
            extract(p, P(td) / "code")
            src = next((P(td) / "code").glob("*/acme.sh"))
            subprocess.run(
                ["sh", "acme.sh", "--install", "--nocron", "--noprofile"], cwd=src.parent, check=True
            )
    if not ok("getent", "group", "xizi-cert"):
        call("groupadd", "--system", "xizi-cert")
    CERT.mkdir(exist_ok=True)
    shutil.chown(CERT, "root", "xizi-cert")
    CERT.chmod(0o750)
    renewal()
    if prev != d or not (CERT / "fullchain.pem").exists():
        r = call(
            ACME,
            "--issue",
            "--server",
            "letsencrypt",
            "-w",
            WEB,
            "-d",
            d,
            "--keylength",
            "ec-384",
            check=False,
        )
        require(r.returncode in (0, 2), "签发失败，请检查外网 80 和 DNS")
        call(
            ACME,
            "--install-cert",
            "--ecc",
            "-d",
            d,
            "--key-file",
            CERT / "privkey.pem",
            "--fullchain-file",
            CERT / "fullchain.pem",
            "--reloadcmd",
            "/usr/local/sbin/xizi-cert-load",
        )
    applyweb(nginx(d, True, local))
    S["domain"] = d
    save()
    testweb()


def testweb():
    d = S["domain"]
    p = S["backend"] if "v" in S.get("nodes", {}) else S["public"]
    call(
        "curl",
        "--noproxy",
        "*",
        "--max-time",
        "8",
        "-fsSI",
        "--resolve",
        f"{d}:{p}:127.0.0.1",
        f"https://{d}:{p}/",
    )


def website():
    if S.get("domainMove"):
        return move_menu()
    print(S.get("domain", "未安装"), S.get("theme", ""))
    i = menu("安装或更换主域名", "检查解析", "更换网站", "证书详情", "续期日志", "执行续期检查", "HTTPS 验收", "网站日志", "备份网站")
    if i == 1:
        web()
    if i == 2:
        dns(S["domain"])
    if i == 3:
        templates()
    if i == 4:
        call("openssl", "x509", "-in", CERT / "fullchain.pem", "-noout", "-subject", "-issuer", "-dates")
    if i == 5:
        call("journalctl", "-u", "xizi-acme", "-n", "20", "--no-pager")
    if i == 6:
        call("systemctl", "start", "xizi-acme.service")
    if i == 7:
        testweb()
    if i == 8:
        call("tail", "-n", "40", "/var/log/nginx/xizi-error.log")
    if i == 9:
        call("tar", "-czf", BACK / "site.tar.gz", "-C", SITE, ".")


STRATEGIES = {"AsIs": "自动", "UseIPv4v6": "IPv4 优先", "ForceIPv4": "仅 IPv4",
              "UseIPv6v4": "IPv6 优先", "ForceIPv6": "仅 IPv6"}


def with_strategy(data, strategy):
    require(strategy in STRATEGIES, "未知出站策略")
    direct = dict(protocol="freedom")
    data["outbounds"] = [direct]
    if strategy != "AsIs":
        direct["streamSettings"] = dict(sockopt=dict(domainStrategy=strategy))
    if strategy in ("ForceIPv4", "ForceIPv6"):
        blocked = "::/0" if strategy == "ForceIPv4" else "0.0.0.0/0"
        data["outbounds"].append(dict(protocol="blackhole", tag="ip-denied"))
        data["routing"] = dict(domainStrategy="AsIs", rules=[
            dict(type="field", ip=[blocked], outboundTag="ip-denied")])
    return data


def strategy_menu():
    require(not S.get("domainMove"), "请先在菜单 6 完成域名迁移")
    require(S.get("nodes") and XR.is_file() and digest(XR) == S.get("xrhash"), "需要未被修改的托管 Xray")
    current = S.get("strategy", "AsIs")
    print("当前策略", STRATEGIES[current], "。优先仅指域名解析顺序，不保证连接失败后切换。")
    choice = menu(*STRATEGIES.values())
    if not choice:
        return
    strategy = list(STRATEGIES)[choice - 1]
    if current == strategy:
        return
    if strategy.startswith("Force"):
        require(ip_probe(int(strategy[-1])), "目标地址族 HTTPS 出口探测失败，取消强制切换")
    confirm("应用 " + STRATEGIES[strategy] + "，运行中的 Xray 会重启，已有连接将中断")
    data = json.loads(XR.read_text())
    expected = with_strategy({}, current)
    require(data.get("routing") == expected.get("routing") and data.get("outbounds") == expected["outbounds"],
            "存在其他路由或出站配置，停止覆盖")
    data.pop("routing", None)
    apply_xray(with_strategy(data, strategy), dict(strategy=strategy))
    print("已应用", STRATEGIES[strategy])


def apply_xray(data, changes):
    candidate = candidate_path(XR)
    running = active("xray")
    if changes.get("cdn"):
        require(running, "Xray 已停止，取消启用备用入口")
    old = S.copy()
    try:
        write(candidate, json.dumps(data, indent=2), 0o640, "xray")
        call("runuser", "-u", "xray", "--", BIN / "xray", "run", "-test", "-config", candidate, capture=True)
        backup = snapshot(XR)
        try:
            candidate.replace(XR)
            if running:
                call("systemctl", "restart", "xray")
                time.sleep(2)
                require(active("xray"), "Xray 启动失败")
                cdn = changes.get("cdn", S.get("cdn"))
                if cdn:
                    cdn_verify(cdn)
            for key, value in changes.items():
                if value is None:
                    S.pop(key, None)
                else:
                    S[key] = value
            S["xrhash"] = digest(XR)
            save()
        except BaseException:
            restore(XR, backup)
            S.clear()
            S.update(old)
            if running:
                call("systemctl", "restart", "xray")
            raise
    finally:
        candidate.unlink(missing_ok=True)


def config(nodes, d, backend):
    ins = []
    if "v" in nodes:
        n = nodes["v"]
        ins.append(
            dict(
                port=n["port"],
                protocol="vless",
                settings=dict(clients=[dict(id=n["uuid"], flow="xtls-rprx-vision")], decryption="none"),
                streamSettings=dict(
                    network="raw",
                    security="reality",
                    realitySettings=dict(
                        target=f"127.0.0.1:{backend}",
                        serverNames=[d],
                        privateKey=n["private"],
                        shortIds=[n["sid"]],
                    ),
                ),
            )
        )
    if "h" in nodes:
        n = nodes["h"]
        ins.append(
            dict(
                port=n["port"],
                protocol="hysteria",
                settings=dict(version=2, users=[dict(auth=n["password"])]),
                streamSettings=dict(
                    network="hysteria",
                    hysteriaSettings=dict(version=2),
                    security="tls",
                    tlsSettings=dict(
                        alpn=["h3"],
                        certificates=[
                            dict(
                                certificateFile=str(CERT / "fullchain.pem"),
                                keyFile=str(CERT / "privkey.pem"),
                            )
                        ],
                    ),
                ),
            )
        )
    if S.get("cdn"):
        ins.append(cdn_inbound(S["cdn"]))
    return with_strategy(dict(log=dict(access="none", loglevel="warning"), inbounds=ins),
                         S.get("strategy", "AsIs"))


def link(k, n, d, *, edge=None):
    if k == "c":
        host = n["host"]
        uri = f"vless://{n['uuid']}@{edge or host}:443"
        params = dict(encryption="none", security="tls", type="xhttp", mode="packet-up",
                      host=host, sni=host, path=n["path"], alpn="h2", fp="chrome")
    elif k == "v":
        uri = f"vless://{n['uuid']}@{d}:{n['port']}"
        params = dict(
            encryption="none",
            security="reality",
            type="tcp",
            flow="xtls-rprx-vision",
            sni=d,
            fp="chrome",
            pbk=n["public"],
            sid=n["sid"],
        )
    else:
        uri = f"hysteria2://{n['password']}@{d}:{n['port']}"
        params = dict(sni=d, alpn="h3")
        if n.get("hop"):
            params["mport"] = n["hop"]
    return uri + "?" + urllib.parse.urlencode(params) + "#" + urllib.parse.quote(n["name"], safe="")


def hop(n):
    if not S.get("hook") and not n.get("hop"):
        return
    ufwsnap()
    base = ROOT / "ufw-original"
    if not S.get("hook"):
        require(HOOK.is_file() and not os.access(HOOK, os.X_OK), "已有自定义可执行钩子")
        shutil.copy2(HOOK, base)
    else:
        require(digest(HOOK) == S["hook"], "UFW 钩子已被外部修改")
        call(HOOK, "stop")
    if not n.get("hop"):
        shutil.copy2(base, HOOK)
        S.pop("hook", None)
        save()
        return
    iface = out("ip", "-4", "route", "get", "1.1.1.1").split("dev ")[1].split()[0]
    require(re.fullmatch(r"[\w.:-]+", iface), "接口错误")
    write(
        HOOK,
        f"""#!/bin/sh
set -eu
rule() {{
 /usr/sbin/iptables -w 5 -t nat "$1" PREROUTING -i {iface} -p udp --dport {n['hop'].replace('-',':')} -m comment --comment XIZI-HY2 -j REDIRECT --to-ports {n['port']}
}}
case "$1" in
 start) rule -C 2>/dev/null || rule -A;;
 stop|flush-all) while rule -C 2>/dev/null; do rule -D; done;;
esac
""",
        0o750,
    )
    S["hook"] = digest(HOOK)
    save()
    call(HOOK, "start")


def candidate_path(path):
    return path.with_suffix(".new.json")


def deploy(nodes):
    if cdn_record():
        require(nodes.get("v", {}).get("port") == 443, "请先从菜单 7 → 6 移除备用入口，再更改 Reality 443")
        cdn_check_files()
    else:
        require(not XR.exists() or S.get("xrhash") == digest(XR), "非托管配置或配置被手动修改")
    old = S.get("nodes", {})
    for k, n in nodes.items():
        rule("https" if k == "v" else "hy2", n["port"], "tcp" if k == "v" else "udp")
    d = S["domain"]
    candidate = candidate_path(XR)
    if not XR.parent.parent.exists():
        XR.parent.parent.mkdir()
        XR.parent.parent.chmod(0o755)
    XR.parent.mkdir(parents=True, exist_ok=True)
    shutil.chown(XR.parent, "root", "xray")
    XR.parent.chmod(0o750)
    write(candidate, json.dumps(config(nodes, d, S["backend"]), indent=2), 0o640, "xray")
    cmd = [BIN / "xray", "run", "-test", "-config"]
    call("runuser", "-u", "xray", "--", *cmd, candidate)
    b = snapshot(XR)
    prev = S["public"]
    S["public"] = nodes.get("v", {}).get("port", prev)
    try:
        if "v" not in nodes and "v" in old:
            call("systemctl", "stop", "xray")
        applyweb(nginx(d, True, "v" in nodes))
        candidate.replace(XR)
        service(
            "xray",
            "xray",
            f"{BIN}/xray run -config {XR}",
            f"ExecStartPre={BIN}/xray run -test -config {XR}\nAmbientCapabilities=CAP_NET_BIND_SERVICE\nCapabilityBoundingSet=CAP_NET_BIND_SERVICE",
        )
        if S.get("cdn"):
            cdn_verify(S["cdn"])
        hop(nodes.get("h", {}))
    except BaseException:
        S["public"] = prev
        restore(XR, b)
        call("systemctl", "stop", "xray", check=False)
        applyweb(nginx(d, True, "v" in old))
        if old:
            call("systemctl", "start", "xray")
        hop(old.get("h", {}))
        raise
    S.update(nodes=nodes, xrhash=digest(XR))
    save()
    prune("https", [(S["public"], "tcp")])
    prune("hy2", [(nodes.get("h", {}).get("port", 0), "udp")])
    testweb()


def credentials(k):
    if k == "h":
        return dict(password=secrets.token_urlsafe(24))
    vals = [l.split(":", 1)[1].strip() for l in out(BIN / "xray", "x25519").splitlines() if ":" in l]
    require(len(vals) >= 2 and all(len(x) == 43 for x in vals[:2]), "无法解析 X25519")
    return dict(uuid=str(uuid.uuid4()), private=vals[0], public=vals[1], sid=secrets.token_hex(8))


def nodes(keys=None):
    require(not S.get("domainMove"), "请先在菜单 6 完成域名迁移")
    if keys is None:
        i = menu("仅 VLESS", "仅 HY2", "两者")
        require(i, "取消")
        keys = ["", "v", "h", "vh"][i]
    require(keys, "请选择协议")
    if cdn_record():
        require("v" in keys, "请先从菜单 7 → 6 移除备用入口，再移除 Reality")
    if not S.get("domain"):
        web()
    if "h" in keys:
        enable()
    account("xray")
    if "h" in keys:
        call("usermod", "-aG", "xizi-cert", "xray")
    if not S.get("xrayHash"):
        binary("xray", release("XTLS/Xray-core", ask("Xray 版本 latest 或 v版本号", "latest")))
    selected = node_form(keys)
    if selected is None:
        print("已取消，未应用节点配置")
        return False
    deploy(selected)
    print("可从节点菜单查看或导出链接")


def node_form(keys):
    old = S.get("nodes", {})
    result = {k: old[k].copy() if k in old else credentials(k) for k in keys}
    prefix = "xizi"
    steps = ["prefix"] if any(k not in old for k in keys) else []
    for k in keys:
        steps.append(k + "name")
        if k == "v" and cdn_record():
            print("备用入口共用 Reality TCP 443，保留该端口")
        else:
            steps.append(k + "port")
    hopping = bool(old.get("h", {}).get("hop"))
    if "h" in keys:
        steps.append("toggle")
    index = 0
    while True:
        sequence = steps + (["range"] if hopping and "h" in keys else []) + ["confirm"]
        step = sequence[index]
        try:
            if step == "prefix":
                prefix = ask("新增节点前缀", prefix)
            elif step.endswith("name"):
                n = result[step[0]]
                label = "VLESS" if step[0] == "v" else "HY2"
                n["name"] = ask(label + " 名称", n.get("name", prefix + "-" + label))
            elif step == "vport":
                result["v"]["port"] = chooseport("VLESS TCP", result["v"].get("port", S["public"]),
                                                  "tcp", S["public"], [80, S["backend"]])
            elif step == "hport":
                result["h"]["port"] = chooseport("HY2 UDP", result["h"].get("port", 8443),
                                                  "udp", old.get("h", {}).get("port"))
            elif step == "toggle":
                v = ask("启用端口跳跃 y/n", "y" if hopping else "n").lower()
                require(v in ("y", "n"), "请输入 y 或 n")
                hopping = v == "y"
            elif step == "range":
                n = result["h"]
                choices = ranges(ask("单个连续范围，如 20000-20099", n.get("hop") or "20000-20099"))
                require(len(choices) == 1, "只支持一个连续范围")
                a, b = choices[0]
                require(a < b and not a <= n["port"] <= b and not busy("udp", a, b), "范围冲突，请更换")
                n["hop"] = f"{a}-{b}"
            else:
                if "h" in result and not hopping:
                    result["h"]["hop"] = ""
                print("保留以下入站", [(v["name"], v["port"], v.get("hop")) for v in result.values()])
                if not yes("应用并重启 Xray，未选择的协议会被移除"):
                    return None
                return result
            index += 1
        except Back:
            if not index:
                raise
            index -= 1
        except ValueError as exc:
            print(exc)


def xmenu():
    if S.get("domainMove"):
        return move_menu()
    ns = S["nodes"]
    for k, n in ns.items():
        print(k, n["name"], n["port"], n.get("hop", ""))
    if S.get("cdn"):
        print("c", S["cdn"]["name"], "443 (CF + XHTTP)")
    i = menu("查看链接", "导出全部到 /root/xizi-links.txt", "改名称", "重置单个凭据",
             "重新选择协议、端口及跳跃", "Cloudflare + XHTTP 备用入口")
    if i == 6:
        page(cdn_menu)
        return
    entries = dict(ns)
    if S.get("cdn"):
        entries["c"] = S["cdn"]
    if i == 5:
        nodes()
    if i == 2:
        export_links()
    if i in (1, 3, 4):
        k = ask("协议 " + " 或 ".join(entries), next(iter(ns)))
        require(k in entries, "没有此节点")
        n = entries[k]
        if i == 1:
            print(link(k, n, S["domain"]))
        if i == 3:
            n["name"] = ask("名称", n["name"])
            save()
        if i == 4:
            confirm("旧凭据将失效")
            if k == "c":
                cdn_change(dict(n, uuid=str(uuid.uuid4())))
                return
            updated = json.loads(json.dumps(ns))
            updated[k].update(credentials(k))
            deploy(updated)


CDN_CONF = P("/etc/nginx/conf.d/zz-xizi-cdn.conf")
CDN_CERT = P("/etc/ssl/xizi-cdn")


def export_links():
    links = [link(k, n, S["domain"]) for k, n in S.get("nodes", {}).items()]
    if S.get("cdn"):
        links.append(link("c", S["cdn"], S["domain"]))
        links.extend(edge_links(S["cdn"]))
    require(links, "尚未部署节点")
    write("/root/xizi-links.txt", "\n".join(links) + "\n")
    print("已导出到 /root/xizi-links.txt（含凭据，仅 root 可读）")


CDN_TAG = "xizi-xhttp"


def cdn_record():
    return S.get("cdn") or S.get("cdnPending") or {}


def cdn_inbound(n):
    return dict(
        tag=CDN_TAG, listen="127.0.0.1", port=n["port"], protocol="vless",
        settings=dict(clients=[dict(id=n["uuid"])], decryption="none"),
        streamSettings=dict(network="xhttp", security="none",
                            xhttpSettings=dict(host=n["host"], path=n["path"], mode="packet-up")),
    )


def cdn_nginx(n, tls):
    d = n["host"]
    http = f"""# xizi
server {{
 listen 80;
 server_name {d};
 access_log off;
 location ^~ /.well-known/acme-challenge/ {{ root {WEB}; }}
 location / {{ return 404; }}
}}
"""
    if not tls:
        return http
    return http + f"""server {{
 listen 127.0.0.1:{S['backend']}{nginx_tls()}
 server_name {d};
 ssl_certificate {CDN_CERT}/{d}/fullchain.pem;
 ssl_certificate_key {CDN_CERT}/{d}/privkey.pem;
 ssl_protocols TLSv1.2 TLSv1.3;
 access_log off;
 root {SITE};
 location ^~ /.well-known/acme-challenge/ {{ root {WEB}; }}
 location ^~ {n['path']} {{
  proxy_pass http://127.0.0.1:{n['port']};
  proxy_http_version 1.1;
  proxy_set_header Host $host;
  proxy_set_header Connection "";
  proxy_buffering off;
  proxy_request_buffering off;
  proxy_cache off;
  proxy_read_timeout 1h;
  proxy_send_timeout 1h;
  client_max_body_size 2m;
  gzip off;
  add_header Cache-Control "no-store" always;
 }}
 location / {{ try_files $uri $uri/ =404; }}
}}
"""


def cdn_check_files():
    require(XR.is_file() and not XR.is_symlink() and digest(XR) == S.get("xrhash"),
            "需要未被修改的托管 Xray")
    require(not CDN_CONF.is_symlink(), "备用站点配置不能是链接")
    if cdn_record():
        require(CDN_CONF.is_file() and digest(CDN_CONF) == cdn_record()["confHash"], "备用站点配置被修改")
    else:
        require(not CDN_CONF.exists(), "备用站点配置冲突")


@contextmanager
def cdn_site(n, tls=False):
    """调用方负责提交状态。出错时恢复此前生效的虚拟主机。"""
    running = active("nginx")
    if tls:
        require(running, "Nginx 已停止，取消启用备用入口")
    previous = S.copy()
    backup = snapshot(CDN_CONF)
    try:
        if n:
            write(CDN_CONF, cdn_nginx(n, tls))
            n["confHash"] = digest(CDN_CONF)
        else:
            CDN_CONF.unlink()
        check = call("nginx", "-t", capture=True)
        if n:
            require(f'conflicting server name "{n["host"]}"' not in check.stderr.lower(),
                    "Nginx 备用域名冲突，请检查其他站点")
        if running:
            call("systemctl", "reload", "nginx")
            time.sleep(1)
        yield
    except BaseException:
        S.clear()
        S.update(previous)
        restore(CDN_CONF, backup)
        if running:
            call("systemctl", "reload", "nginx", check=False)
        raise


def cdn_probe(n, edge=False):
    d = n["host"]
    resolve = [] if edge else ["--resolve", f"{d}:443:127.0.0.1"]
    r = call("curl", "--noproxy", "*", "--max-time", "8", "-sSI", *resolve,
             f"https://{d}/", capture=True, check=False)
    return (r.returncode == 0 and re.search(r"^HTTP/\S+ 200\b", r.stdout) is not None
            and (not edge or re.search(r"(?im)^cf-ray:", r.stdout) is not None))


def cdn_listens(n):
    listeners = out("ss", "-Hlntp", "sport = :" + str(n["port"])).splitlines()
    return (len(listeners) == 1 and listeners[0].split()[3] == "127.0.0.1:" + str(n["port"])
            and '"xray"' in listeners[0])


def cdn_verify(n):
    require(cdn_listens(n) and cdn_probe(n),
            "备用入口监听或本机 443 回源验收失败")
    require(cdn_probe(dict(host=S["domain"])), "主站 443 验收失败")


def cdn_change(new):
    cdn_check_files()
    if new:
        require(active("xray") and active("nginx"), "请先恢复 Xray 和 Nginx")
    data = json.loads(XR.read_text())
    ins = data["inbounds"]
    old = S.get("cdn")
    found = [item for item in ins if item.get("tag") == CDN_TAG]
    require(found == ([cdn_inbound(old)] if old else []), "备用入站归属异常")
    if old:
        ins.remove(found[0])
    if new:
        ins.append(cdn_inbound(new))
    if old and new:
        apply_xray(data, dict(cdn=new))
        return
    record = dict(new or old)
    with cdn_site(record, bool(new)):
        changes = dict(cdn=record if new else None, cdnPending=None if new else record)
        apply_xray(data, changes)


def cdn_acme_conf(d):
    return ACME.parent / (d + "_ecc") / (d + ".conf")


def cdn_prepare():
    cdn_check_files()
    require(S.get("web") and S.get("nodes", {}).get("v", {}).get("port") == 443
            and active("xray") and active("nginx") and active("xizi-acme.timer"),
            "请先部署托管网站、续期定时器和 TCP 443 的 Reality 节点")
    print("仅在 Cloudflare 服务许可允许时使用。主域名保持仅 DNS，另准备一个独立子域名。")
    d = domain(ask("备用域名"))
    require(d != S["domain"] and not re.fullmatch(r"[0-9.]+", d), "请使用独立的备用域名")
    require(not (CDN_CERT / d).exists() or d in S.get("cdnCertificates", []), "该域名的证书目录已存在")
    require(not cdn_acme_conf(d).exists() and not (ACME.parent / d / (d + ".conf")).exists(),
            "该域名已有 ACME 配置，不能接管")
    existing = out("nginx", "-T")
    require(not any(d in names.lower().split() for names in re.findall(r"\bserver_name\s+([^;]+);", existing)),
            "该域名已有站点")
    name = ask("备用节点名称", "xizi-CF-XHTTP")
    p = chooseport("XHTTP 回环 TCP（无需放行）", 10085)
    dns(d)
    confirm("建立备用站点，签发独立证书并重启 Xray，已有连接将短暂中断")
    n = dict(host=d, name=name, port=p, uuid=str(uuid.uuid4()), path="/" + secrets.token_hex(16) + "/")
    with cdn_site(n):
        S["cdnPending"] = n
        S["cdnCertificates"] = sorted(set(S.get("cdnCertificates", [])) | {d})
        save()


def cdn_activate():
    cdn_check_files()
    n = S["cdnPending"]
    d = n["host"]
    require(active("xizi-acme.timer"), "请先恢复续期定时器")
    require(not busy("tcp", n["port"], n["port"]), "回环端口已被占用，请取消准备后重新选择")
    directory = CDN_CERT / d
    require(not CDN_CERT.is_symlink() and not directory.is_symlink()
            and not any((directory / f).is_symlink() for f in ("privkey.pem", "fullchain.pem")),
            "证书路径异常")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory.chmod(0o700)
    result = call(ACME, "--issue", "--server", "letsencrypt", "-w", WEB,
                  "-d", d, "--keylength", "ec-384", check=False, capture=True)
    require(result.returncode in (0, 2), "签发失败，请检查仅 DNS 解析和 HTTP-01 后从菜单 7 → 6 重试")
    call(ACME, "--install-cert", "--ecc", "-d", d, "--key-file", directory / "privkey.pem",
         "--fullchain-file", directory / "fullchain.pem", "--reloadcmd",
         "nginx -t && systemctl reload nginx", capture=True)
    (directory / "privkey.pem").chmod(0o600)
    cdn_change(n)
    after_cdn_switch()


def cdn_discard():
    cdn_check_files()
    d = S["cdnPending"]["host"]
    if cdn_acme_conf(d).is_file():
        call(ACME, "--remove", "--ecc", "-d", d, capture=True)
    with cdn_site(None):
        S.pop("cdnPending")
        save()
    print("已移除备用配置，保留证书文件。请删除不再使用的 DNS 记录和缓存规则。")


def edge_addresses(raw):
    values = list(dict.fromkeys(re.split(r"[\s,，]+", raw.strip(" ,，"))))
    require(1 <= len(values) <= 50 and all(values), "请输入 1 至 50 个 IPv4 地址")
    addresses = [ipaddress.IPv4Address(v) for v in values]
    curl = ("curl", "-q", "-fsS", "--max-time", "10", "--max-filesize", "65536")
    result = call(*curl, "https://www.cloudflare.com/ips-v4", capture=True, check=False)
    if result.returncode == 0:
        ranges = [ipaddress.IPv4Network(line) for line in result.stdout.split()]
    else:
        ranges = [net for net in cf_networks("10") if net.version == 4]
    require(ranges, "无法获取 Cloudflare 官方 IPv4 范围，请稍后重试")
    for addr in addresses:
        require(addr.is_global and not addr.is_multicast and any(addr in net for net in ranges),
                f"{addr} 不在 Cloudflare 公网 IPv4 范围内")
    return values


def edge_links(n):
    prefix = n.get("edgePrefix") or n["name"]
    for i, addr in enumerate(n.get("edges", []), 1):
        yield link("c", dict(n, name=f"{prefix}-{i:02d}"), n["host"], edge=ipaddress.IPv4Address(addr))


def edge_retest(n):
    saved = n.get("edges", [])
    if saved:
        print("服务器已保存的候选 IPv4（不代表已通过测试）")
        print(",".join(saved))
    else:
        print("服务器未保存优选 IPv4。可直接用域名节点，客户端单独修改的地址不会同步到服务器。")
    print("可选复测：在 Windows cf-optimizer 中粘贴当前域名节点，选择 Xray 和实际网卡。")
    print("粘贴已有 IP 或在线获取，测试通过后可直接复制到 v2rayN。无需在 VPS 保存。")
    print("只在客户端替换地址时，Host 和 SNI 均应为", n["host"])
    if yes("显示当前域名节点链接（含凭据）？"):
        print(link("c", n, n["host"]))


def edge_menu():
    n = S["cdn"]
    old = n.get("edges", [])
    print("优选地址仅用于导出，原域名节点保留。名称前缀", n.get("edgePrefix") or n["name"])
    for i, addr in enumerate(old, 1):
        print(f"{i:2}. {addr}")
    action = menu("查看已保存的优选链接", "临时生成链接", "追加地址", "替换地址及前缀",
                  "删除指定地址", "清空优选地址", "客户端复测说明与候选 IP")
    if action == 7:
        return edge_retest(n)
    if action == 1:
        require(old, "尚未保存优选地址")
        print("\n".join(edge_links(n)))
        return
    updated = dict(n)
    if action in (2, 3, 4):
        print("一行输入，空格、逗号均可分隔，最多 50 个。格式示例 192.0.2.1,192.0.2.2")
        addresses = edge_addresses(ask("Cloudflare IPv4"))
        if action == 3:
            addresses = list(dict.fromkeys(old + addresses))
            require(len(addresses) <= 50, "合计超过 50 个地址")
        updated["edges"] = addresses
        if action != 3 or not old:
            prefix = ask("名称前缀（- 跟随备用节点名称）", n.get("edgePrefix") or "-")
            updated["edgePrefix"] = "" if prefix == "-" else prefix
        if action == 2:
            print("\n".join(edge_links(updated)))
            return
        if action == 4 and old:
            confirm("替换已保存的优选地址及前缀")
    elif action == 5:
        require(old, "尚未保存优选地址")
        index = int(ask("要删除的地址编号"))
        require(1 <= index <= len(old), "编号无效")
        updated["edges"] = old[:index-1] + old[index:]
    elif action == 6:
        confirm("清空已保存的优选地址及前缀")
        updated["edges"] = []
    else:
        return
    if not updated["edges"]:
        updated.pop("edges")
        updated.pop("edgePrefix", None)
    S["cdn"] = updated
    save()
    print("已保存。菜单 7 → 2 可重新导出全部链接。")


def cdn_checklist(n):
    print("\n========== Cloudflare 控制台设置 ==========")
    print("源站已启用。请在备用域名所属区域完成以下设置。")
    print("1. 仅将", n["host"], "切到已代理（橙云）。主域名", S["domain"], "保持仅 DNS（灰云）。")
    print("2. 为备用主机启用 Full (strict)（完全严格），注意同区域其他站点。")
    print('3. 缓存规则选择绕过缓存，匹配 (http.host eq "' + n["host"] + '")')
    print("4. 保持 HTTP-01 验证路径可达，等待边缘证书生效，再测试客户端。")
    print("服务器无法核实控制台的加密模式、缓存规则或客户端连接。优选 IP 可选。")
    print("==========================================")


def cdn_diagnostics(n):
    origin = cdn_probe(n)
    edge = cdn_probe(n, True)
    print("本机 443 回源", "正常" if origin else "失败")
    print("边缘 HTTPS 与 CF-Ray", "通过" if edge else "未确认")
    if not edge:
        print("请核对橙云和边缘证书，刚切换时可等待 DNS 缓存过期后重试。")
        if (sys.stdin.isatty() and shutil.which("resolvectl") and active("systemd-resolved")
                and yes("清理整机 DNS 缓存并重查边缘？")):
            if ok("resolvectl", "flush-caches"):
                print("边缘 HTTPS 与 CF-Ray", "通过" if cdn_probe(n, True) else "未确认")
            else:
                print("清理本机缓存失败，稍后可重试。")
    print("请在实际使用的网络验证 XHTTP。以上检查不代表客户端已通过。")


def cdn_guide():
    n = S["cdn"]
    cdn_checklist(n)
    print("输入 0 返回，稍后可从迁移菜单或 7 → 6 → 6 重新打开。")
    i = menu("检查回源和 Cloudflare 边缘 HTTPS", "查看域名节点链接（含凭据）",
             "导出全部链接", "优选 IPv4 管理与客户端复测（可选）")
    if i == 1:
        cdn_diagnostics(n)
    elif i == 2:
        print(link("c", n, n["host"]))
    elif i == 3:
        export_links()
    elif i == 4:
        page(edge_menu)


def after_cdn_switch():
    if sys.stdin.isatty():
        page(cdn_guide)
    else:
        cdn_checklist(S["cdn"])


@contextmanager
def renewal_pause():
    # The ACME timer is independent of the interactive manager lock.
    call("systemctl", "stop", "xizi-acme.timer")
    try:
        require(out("systemctl", "show", "xizi-acme.service", "-p", "ActiveState", "--value")
                in ("inactive", "failed"), "续期检查仍在执行，请稍后再试")
        yield
    finally:
        call("systemctl", "start", "xizi-acme.timer")


def move_files(m):
    paths = [CDN_CONF if m["cf"] else CONF]
    if not m["cf"]:
        paths.extend([CERT / "privkey.pem", CERT / "fullchain.pem"])
    if S.get("nodes"):
        paths.append(XR)
    return paths


def move_backup(m):
    require(re.fullmatch(r"domain-[a-z0-9_]+", m["backup"]), "迁移备份路径异常")
    return BACK / m["backup"]


def move_finish(m):
    S.pop("domainMove")
    try:
        save()
    except BaseException:
        S["domainMove"] = m
        raise
    shutil.rmtree(move_backup(m))


def stop_renewal(d):
    if cdn_acme_conf(d).is_file():
        call(ACME, "--remove", "-d", d, "--ecc", capture=True)
        require(not cdn_acme_conf(d).exists(), "未能停止该域名续期")


def move_restore(m):
    folder = move_backup(m)
    paths = move_files(m)
    require(all((folder / p.name).is_file() for p in paths), "迁移备份不完整")
    if m["phase"] == "trial":
        require(digest(paths[0]) == m["siteHash"], "站点已被外部修改，停止回退")
        if S.get("nodes"):
            require(digest(XR) == S["xrhash"], "Xray 已被外部修改，停止回退")
    m["phase"] = "rollback"
    save()
    stop_renewal(m["new"])
    conf = cdn_acme_conf(m["old"])
    if (folder / "renewal").exists() and not conf.exists():
        restore(conf, folder / "renewal")
    for p in paths:
        restore(p, folder / p.name)
    if m["cf"]:
        S["cdn"] = dict(S["cdn"], host=m["old"], confHash=digest(CDN_CONF))
    else:
        S["domain"] = m["old"]
    call("nginx", "-t")
    call("systemctl", "reload", "nginx")
    if S.get("nodes"):
        S["xrhash"] = digest(XR)
        if m.get("switching"):
            call("systemctl", "restart", "xray")
            time.sleep(2)
            require(active("xray"), "回退后 Xray 未运行，请检查日志")
    move_finish(m)
    print("已恢复原配置。旧 DNS 或证书失效时仍需更换域名。请重新导出链接。")


def move_verify(m):
    if S.get("nodes"):
        require(active("xray") and digest(XR) == S["xrhash"], "Xray 未运行或配置被修改")
    if m["phase"] == "trial":
        require(digest(move_files(m)[0]) == m["siteHash"], "站点配置已被外部修改")
    if m["cf"]:
        require(cdn_listens(S["cdn"]) and cdn_probe(S["cdn"]), "新备用入口验收失败")
    else:
        testweb()
        if S.get("nodes", {}).get("v", {}).get("port") == 443:
            require(cdn_probe(dict(host=m["new"])), "新主站 443 验收失败")


def move_apply(m):
    d = m["new"]
    site = move_files(m)[0]
    record = dict(S["cdn"], host=d) if m["cf"] else None
    challenge = cdn_nginx(record, False) if record else nginx(d, False)
    write(site, site.read_text() + "\n" + challenge, 0o644)
    check = call("nginx", "-t", capture=True)
    require(f'conflicting server name "{d}"' not in check.stderr.lower(), "新域名已有站点")
    call("systemctl", "reload", "nginx")
    result = call(ACME, "--issue", "--server", "letsencrypt", "-w", WEB,
                  "-d", d, "--keylength", "ec-384", check=False, capture=True)
    require(result.returncode in (0, 2) and cdn_acme_conf(d).is_file(),
            "新证书签发失败，请检查 DNS 和 TCP 80")
    directory = CDN_CERT / d if record else CERT
    reloadcmd = "nginx -t && systemctl reload nginx" if record else "/usr/local/sbin/xizi-cert-load"
    m["switching"] = True
    save()
    # Only one ACME entry may target the shared main certificate files.
    stop_renewal(m["old"])
    call(ACME, "--install-cert", "--ecc", "-d", d, "--key-file", directory / "privkey.pem",
         "--fullchain-file", directory / "fullchain.pem", "--reloadcmd", reloadcmd, capture=True)
    if record:
        (directory / "privkey.pem").chmod(0o600)
        write(site, cdn_nginx(record, True), 0o644)
        record["confHash"] = digest(site)
        S["cdn"] = record
    else:
        write(site, nginx(d, True, "v" in S.get("nodes", {})), 0o644)
        S["domain"] = d
    call("nginx", "-t")
    call("systemctl", "reload", "nginx")
    time.sleep(1)
    if S.get("nodes"):
        data = json.loads(XR.read_text())
        if record:
            targets = [i for i in data["inbounds"] if i.get("tag") == CDN_TAG]
            require(len(targets) == 1, "备用入站异常")
            targets[0]["streamSettings"]["xhttpSettings"]["host"] = d
        elif "v" in S["nodes"]:
            targets = [i for i in data["inbounds"] if i.get("streamSettings", {}).get("security") == "reality"]
            require(len(targets) == 1, "Reality 入站异常")
            targets[0]["streamSettings"]["realitySettings"]["serverNames"] = [d]
        candidate = candidate_path(XR)
        try:
            write(candidate, json.dumps(data, indent=2), 0o640, "xray")
            call("runuser", "-u", "xray", "--", BIN / "xray", "run", "-test", "-config", candidate, capture=True)
            candidate.replace(XR)
        finally:
            candidate.unlink(missing_ok=True)
        call("systemctl", "restart", "xray")
        time.sleep(2)
        require(active("xray"), "Xray 启动失败")
        S["xrhash"] = digest(XR)
    move_verify(m)
    m.update(phase="trial", siteHash=digest(site))
    save()


def move_domain(d, cf):
    require(not S.get("domainMove") and not S.get("cdnPending"), "请先完成现有域名操作")
    require(S.get("web") and active("nginx") and active("xizi-acme.timer"), "请先恢复网站与续期定时器")
    require(d == domain(d) and not re.fullmatch(r"[0-9.]+", d)
            and d not in (S["domain"], cdn_record().get("host")), "请使用不同的新域名")
    if S.get("nodes"):
        cdn_check_files()
        require(active("xray"), "请先启动 Xray")
    old = S["cdn"]["host"] if cf else S["domain"]
    m = dict(old=old, new=d, cf=cf, phase="preparing")
    paths = move_files(m)
    require(all(p.is_file() and not p.is_symlink() for p in paths), "托管文件不完整或含符号链接")
    require(paths[0].read_text().startswith("# xizi\n"), "站点未托管")
    new_conf = cdn_acme_conf(d)
    require(not new_conf.parent.is_symlink() and not new_conf.is_symlink()
            and not new_conf.exists() and not (ACME.parent / d / (d + ".conf")).exists(),
            "新域名已有 ACME 配置，不能接管")
    require(not any(d in names.lower().split() for names in
                    re.findall(r"\bserver_name\s+([^;]+);", out("nginx", "-T"))), "新域名已有站点")
    dns(d)
    confirm(f"{old} → {d}，签发新证书并切换。Xray 连接将短暂中断，请保留 SSH 和旧 DNS")
    with renewal_pause():
        require(not new_conf.exists() and not new_conf.is_symlink(), "新域名已有续期配置")
        if cf:
            directory = CDN_CERT / d
            require(not CDN_CERT.is_symlink() and not directory.is_symlink()
                    and (not directory.exists() or d in S.get("cdnCertificates", []))
                    and all(not (directory / f).is_symlink() for f in ("privkey.pem", "fullchain.pem")),
                    "证书目录异常或未托管")
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            S["cdnCertificates"] = sorted(set(S.get("cdnCertificates", [])) | {d})
        folder = P(tempfile.mkdtemp(prefix="domain-", dir=BACK))
        m["backup"] = folder.name
        try:
            for p in paths:
                restore(folder / p.name, p)
            if cdn_acme_conf(old).is_file():
                restore(folder / "renewal", cdn_acme_conf(old))
            S["domainMove"] = m
            save()
        except BaseException:
            S.pop("domainMove", None)
            shutil.rmtree(folder)
            raise
        try:
            move_apply(m)
        except BaseException:
            move_restore(m)
            raise
    print("已切换，等待客户端验证。菜单 6 或 7 可导出、确认或回退。")
    if cf:
        after_cdn_switch()
        if sys.stdin.isatty():
            return
    if S.get("nodes") and yes("现在导出全部新链接到 /root/xizi-links.txt？"):
        export_links()


def move_menu():
    m = S["domainMove"]
    print("备用域名" if m["cf"] else "主域名", m["old"], "→", m["new"])
    if m["phase"] != "trial":
        confirm("上次切换未完成，恢复原配置")
        with renewal_pause():
            move_restore(m)
        return
    choices = ["确认完成并清理迁移备份", "回退到原域名"]
    if m["cf"]:
        print("请核对橙云、Full (strict) 和绕过缓存，测试新域名节点后再确认。")
        choices.extend(["Cloudflare 设置指引与边缘检查", "优选 IPv4 管理与客户端复测（可选）"])
    if S.get("nodes"):
        i = menu("查看新链接", "导出全部新链接", *choices)
    else:
        i = menu(*choices)
        if not i:
            return
        i += 2
    if i == 1:
        for k, n in S.get("nodes", {}).items():
            print(link(k, n, S["domain"]))
        if S.get("cdn"):
            print(link("c", S["cdn"], S["domain"]))
            print("\n".join(edge_links(S["cdn"])))
    elif i == 2:
        export_links()
    elif i == 3:
        move_verify(m)
        require(active("xizi-acme.timer") and cdn_acme_conf(m["new"]).is_file(), "请先检查新证书续期任务")
        confirm(("已核对橙云、Full (strict)、绕过缓存并通过客户端验证" if m["cf"] else "已通过客户端验证")
                + "，结束迁移并删除此次回退备份")
        move_finish(m)
        print("迁移完成，旧域名已停止续期。可按需清理旧 DNS。")
        if m["cf"]:
            print("可选复测和管理优选地址请进入 7 → 6 → 4。仅在客户端修改的地址无需同步。")
    elif i == 4:
        confirm("恢复原域名和续期配置，已有连接将中断")
        with renewal_pause():
            move_restore(m)
    elif i == 5:
        page(cdn_guide)
    elif i == 6:
        page(edge_menu)


def cdn_menu():
    if S.get("domainMove"):
        return move_menu()
    n = cdn_record()
    if not n:
        if menu("启用 Cloudflare + VLESS + XHTTP"):
            cdn_prepare()
            cdn_activate()
    elif S.get("cdnPending"):
        print("准备中", n["host"], "请先保持仅 DNS")
        i = menu("继续签发并启用", "取消准备并停止该域名续期")
        if i == 1:
            confirm("启用时将重启 Xray")
            cdn_activate()
        elif i == 2:
            confirm("取消准备")
            cdn_discard()
    else:
        print(n["name"], n["host"], "TCP 443 → 127.0.0.1:" + str(n["port"]))
        i = menu("查看 v2rayN 链接", "检查回源和 Cloudflare 边缘 HTTPS", "移除备用入口",
                 f"优选 IPv4 与批量链接（服务器已保存 {len(n.get('edges', []))} 个）", "更换备用域名",
                 "Cloudflare 设置指引与边缘检查")
        if i == 1:
            print(link("c", n, n["host"]))
        elif i == 2:
            cdn_diagnostics(n)
        elif i == 3:
            confirm("移除备用入口并停止该域名续期，Xray 会重启")
            cdn_change(None)
            cdn_discard()
        elif i == 4:
            page(edge_menu)
        elif i == 5:
            move_domain(domain(ask("新备用域名")), True)
        elif i == 6:
            page(cdn_guide)
