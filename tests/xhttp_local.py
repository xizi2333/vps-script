"""可选联调。PATH 中需有 xray、nginx、openssl、ss 和 curl，仅监听本机随机端口。"""
import json
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse
import uuid
from contextlib import ExitStack

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import services as m


def ports(count):
    with ExitStack() as stack:
        sockets = [stack.enter_context(socket.socket()) for _ in range(count)]
        for sock in sockets:
            sock.bind(("127.0.0.1", 0))
        return [sock.getsockname()[1] for sock in sockets]


def certificate(directory, host):
    directory.mkdir(parents=True)
    m.call("openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-384",
           "-nodes", "-subj", "/CN=" + host, "-addext", "subjectAltName=DNS:" + host,
           "-days", "1", "-out", directory / "fullchain.pem", "-keyout", directory / "privkey.pem",
           capture=True)
    return (directory / "fullchain.pem").read_bytes()


def start(stack, *args):
    proc = stack.enter_context(subprocess.Popen(args, stdout=subprocess.DEVNULL))
    stack.callback(proc.terminate)
    time.sleep(0.4)
    assert proc.poll() is None, args[0]


with tempfile.TemporaryDirectory() as tmp, ExitStack() as processes:
    root = Path(tmp)
    m.BIN = Path(shutil.which("xray")).parent
    m.SITE = root / "html"
    m.SITE.mkdir()
    (m.SITE / "index.html").write_text("local-origin")
    m.WEB = root / "acme"
    challenge = ".well-known/acme-challenge/local-test"
    (m.WEB / challenge).parent.mkdir(parents=True)
    (m.WEB / challenge).write_text("local-challenge")
    m.CERT, m.CDN_CERT = root / "primary", root / "cdn"
    main, edge = "main.example.org", "edge.example.org"
    ca = root / "ca.pem"
    ca.write_bytes(certificate(m.CERT, main) + certificate(m.CDN_CERT / edge, edge))
    public, backend, inner, socks, http = ports(5)
    n = dict(host=edge, uuid=str(uuid.uuid4()), port=inner, path="/" + secrets.token_hex(16) + "/", name="cf")
    m.S.update(cdn=n, backend=backend)
    sites = m.nginx(main, True, True) + m.cdn_nginx(n, True)
    sites = sites.replace("listen 80;", f"listen 127.0.0.1:{http};")
    sites = sites.replace("/var/log/nginx/xizi-error.log", "stderr")
    paths = "".join(f"{k}_temp_path {root}/{k};" for k in ("client_body", "proxy", "fastcgi", "scgi", "uwsgi"))
    cfg = root / "nginx.conf"
    cfg.write_text(f"pid {root}/pid; error_log stderr; events {{}} http {{ access_log off; {paths} {sites} }}")
    nginx = ["nginx", "-e", "stderr", "-p", root, "-c", cfg]
    m.call(*nginx, "-t")
    start(processes, *nginx, "-g", "daemon off;")
    server = m.config({"v": dict(m.credentials("v"), port=public),
                       "h": dict(m.credentials("h"), port=backend)}, main, backend)
    for inbound in server["inbounds"]:
        inbound["listen"] = "127.0.0.1"
    # 固定由测试服务端返回 HTTP 403，避免对外连接或调整内核的本机访问限制。
    server["outbounds"] = [dict(protocol="blackhole", settings=dict(response=dict(type="http")))]
    parsed = urllib.parse.urlsplit(m.link("c", n, main))
    q = dict(urllib.parse.parse_qsl(parsed.query))
    client = dict(
        inbounds=[dict(listen="127.0.0.1", port=socks, protocol="socks")],
        outbounds=[dict(protocol="vless", settings=dict(
            address="127.0.0.1", port=public, id=parsed.username, encryption=q["encryption"]
        ), streamSettings=dict(network=q["type"], security=q["security"],
            tlsSettings=dict(serverName=q["sni"], alpn=[q["alpn"]], fingerprint=q["fp"],
                             certificates=[dict(usage="verify", certificateFile=str(ca))]),
            xhttpSettings={k: q[k] for k in ("host", "path", "mode")}))],
    )
    for role, obj in [("server", server), ("client", client)]:
        conf = root / (role + ".json")
        conf.write_text(json.dumps(obj))
        m.call("xray", "run", "-test", "-config", conf)
        start(processes, "xray", "run", "-config", conf)
    assert m.cdn_listens(n), "XHTTP listener"
    curl = ["curl", "-fsS", "--max-time", "8"]
    for host in (main, edge):
        assert m.out(*curl, "--noproxy", "*", "--cacert", ca, "--resolve",
                     f"{host}:{public}:127.0.0.1", f"https://{host}:{public}/") == "local-origin"
        assert m.out(*curl, "--noproxy", "*", "--resolve", f"{host}:{http}:127.0.0.1",
                     f"http://{host}:{http}/{challenge}") == "local-challenge"
    assert m.out(*curl, "--noproxy", "*", "--cacert", ca, "--resolve", f"{edge}:{public}:127.0.0.1",
                 f"https://{edge}:{public}/{challenge}") == "local-challenge"
    response = m.out("curl", "-sS", "--max-time", "8", "--noproxy", "", "--socks5", f"127.0.0.1:{socks}",
                     "-o", "/dev/null", "-w", "%{http_code}", "http://192.0.2.1/")
    assert response == "403", response
    print("Local XHTTP and shared TLS ingress OK")
