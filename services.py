from host import *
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


def dns(d):
    ip = out("ip", "-4", "route", "get", "1.1.1.1").split("src ")[1].split()[0]
    if not ipaddress.ip_address(ip).is_global:
        ip = str(ipaddress.IPv4Address(ask("请从云控制台填写公网 IPv4（本机为内网）")))
    print(f"请在 DNS 控制台添加 A 记录 {d} → {ip}，仅 DNS，关闭 CDN。云防火墙放行 TCP 80、443。")
    while True:
        require(ask("回车查询，0 稍后继续") != "0", "暂缓")
        try:
            ips = {r[4][0] for r in socket.getaddrinfo(d, None)}
            print("本地解析", ips)
            if ips == {ip}:
                return
            print("请检查 A 和 AAAA 记录，首版网站只监听 IPv4")
        except socket.gaierror:
            print("解析尚未成功")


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


def nginx(d, https=True, local=False):
    version = call("nginx", "-v", capture=True).stderr
    parts = re.search(r"nginx/(\d+)\.(\d+)\.(\d+)", version)
    require(parts, "无法识别 Nginx 版本")
    h2 = " ssl;\n http2 on;" if tuple(map(int, parts.groups())) >= (1,25,1) else " ssl http2;"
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
    d = domain(ask("主域名", S.get("domain", "")))
    dns(d)
    prev = S.get("domain")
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
    elif prev != d:
        applyweb(nginx(prev, True, local) + nginx(d, False))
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
    if prev and prev != d:
        call(ACME, "--remove", "-d", prev, "--ecc")
        if S.get("nodes"):
            deploy(S["nodes"])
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
    candidate = candidate_path(XR)
    running = active("xray")
    old = S.copy()
    try:
        write(candidate, json.dumps(with_strategy(data, strategy), indent=2), 0o640, "xray")
        call("runuser", "-u", "xray", "--", BIN / "xray", "run", "-test", "-config", candidate)
        backup = snapshot(XR)
        try:
            candidate.replace(XR)
            if running:
                call("systemctl", "restart", "xray")
                time.sleep(2)
                require(active("xray"), "Xray 启动失败")
            S.update(strategy=strategy, xrhash=digest(XR))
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
    print("已应用", STRATEGIES[strategy])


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
    return with_strategy(dict(log=dict(access="none", loglevel="warning"), inbounds=ins),
                         S.get("strategy", "AsIs"))


def link(k, n, d):
    if k == "v":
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
    old = S.get("nodes", {})
    require(not XR.exists() or S.get("xrhash") == digest(XR), "非托管配置或配置被手动修改")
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
    if keys is None:
        i = menu("仅 VLESS", "仅 HY2", "两者")
        require(i, "取消")
        keys = ["", "v", "h", "vh"][i]
    require(keys, "请选择协议")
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
        steps += [k + "name", k + "port"]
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
    ns = S["nodes"]
    for k, n in ns.items():
        print(k, n["name"], n["port"], n.get("hop", ""))
    i = menu("查看链接", "导出全部到 /root/xizi-links.txt", "改名称", "重置单个凭据", "重新选择协议、端口及跳跃")
    if i == 5:
        nodes()
    if i == 2:
        write("/root/xizi-links.txt", "\n".join(link(k, n, S["domain"]) for k, n in ns.items()) + "\n")
    if i in (1, 3, 4):
        k = ask("协议 v 或 h", next(iter(ns)))
        n = ns[k]
        if i == 1:
            print(link(k, n, S["domain"]))
        if i == 3:
            n["name"] = ask("名称", n["name"])
            save()
        if i == 4:
            confirm("旧凭据将失效")
            updated = json.loads(json.dumps(ns))
            updated[k].update(credentials(k))
            deploy(updated)
