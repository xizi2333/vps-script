"""离线验证备用入口的生成、安装、故障恢复和移除。"""
import json
import io
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import core
import services as m
import manager


class DNS(unittest.TestCase):
    def run_dns(self, answers, choices, resolved=True, flush=True):
        responses = [a if isinstance(a, Exception) else [(0, 0, 0, "", (ip, 0)) for ip in a]
                     for a in answers]
        output = io.StringIO()
        with (patch.object(m, "out", return_value="dev eth0 src 1.1.1.1"),
              patch.object(m, "ask", side_effect=choices) as ask,
              patch.object(m.socket, "getaddrinfo", side_effect=responses) as lookup,
              patch.object(m.shutil, "which", return_value="resolvectl"),
              patch.object(m, "active", return_value=resolved),
              patch.object(m, "ok", return_value=flush) as clear,
              patch.object(m, "cf_networks", return_value=[m.ipaddress.ip_network(net) for net in
                           ("192.0.2.0/24", "2001:db8::/32")]) as ranges,
              redirect_stdout(output)):
            m.dns("edge.example.org")
        self.assertEqual(lookup.call_count, len(answers))
        self.assertLessEqual(ranges.call_count, 1)
        return output.getvalue(), clear, ask

    def test_cached_cloudflare(self):
        stale = ["192.0.2.3", "2001:db8::5"]
        output, clear, _ = self.run_dns([stale, stale, ["1.1.1.1"]], ["", "", "1"])
        self.assertIn("检测到 Cloudflare", output)
        self.assertNotIn("额外的 IPv6", output)
        clear.assert_called_once_with("resolvectl", "flush-caches")

    def test_retry_unresolved_and_mixed(self):
        output, clear, prompt = self.run_dns([m.socket.gaierror(), ["198.51.100.1", "::1"],
                                             ["1.1.1.1", "::1"], ["1.1.1.1"]], ["", "", "", ""], False)
        for msg in ["未解析到地址", "A 记录与目标不符", "额外的 IPv6"]:
            self.assertIn(msg, output)
        self.assertNotIn("清理整机", str(prompt.call_args_list))
        clear.assert_not_called()

    def test_failed_flush(self):
        output, clear, _ = self.run_dns([["::1"], ["1.1.1.1"]], ["", "1"], flush=False)
        self.assertIn("清理缓存失败", output)
        clear.assert_called_once()

    def test_ranges_optional(self):
        with patch.object(m, "call") as cmd:
            for data in ["invalid", "null", '{"success":false}', '{"success":true,"result":{}}']:
                cmd.return_value = subprocess.CompletedProcess([], 0, data)
                self.assertEqual(m.cf_networks(), [])
            data = json.dumps(dict(success=True, result=dict(ipv4_cidrs=["192.0.2.0/24"],
                                                              ipv6_cidrs=["2001:db8::/32"])))
            cmd.return_value = subprocess.CompletedProcess([], 0, data)
            self.assertEqual([n.version for n in m.cf_networks()], [4, 6])


class Probe(unittest.TestCase):
    @patch.object(m, "call")
    def test_edges(self, cmd):
        cmd.return_value = subprocess.CompletedProcess([], 0, "1.1.1.0/24\n")
        self.assertEqual(m.edge_addresses("1.1.1.1，1.1.1.2, 1.1.1.1"), ["1.1.1.1", "1.1.1.2"])
        for bad in ["", "127.0.0.1", "1.1.2.1", "example.org", "1.1.1.1:443", "::1",
                    " ".join(f"1.1.1.{i}" for i in range(51))]:
            with self.assertRaises(ValueError):
                m.edge_addresses(bad)
        cmd.return_value.returncode = 28
        with self.assertRaisesRegex(ValueError, "无法获取"):
            m.edge_addresses("1.1.1.1")
        response = json.dumps(dict(success=True, result=dict(ipv4_cidrs=["1.1.1.0/24"])))
        cmd.side_effect = [cmd.return_value, subprocess.CompletedProcess([], 0, response)]
        self.assertEqual(m.edge_addresses("1.1.1.1"), ["1.1.1.1"])

    @patch.object(m, "call")
    def test_edge_headers(self, cmd):
        n = dict(host="edge.example.org")
        cmd.return_value = subprocess.CompletedProcess([], 0, "HTTP/2 200\n")
        self.assertTrue(m.cdn_probe(n))
        self.assertIn("edge.example.org:443:127.0.0.1", cmd.call_args.args)
        self.assertFalse(m.cdn_probe(n, True))
        self.assertNotIn("--resolve", cmd.call_args.args)
        cmd.return_value.stdout += "CF-Ray: test\n"
        self.assertTrue(m.cdn_probe(n, True))
        cmd.return_value.stdout = "HTTP/2 403\nCF-Ray: test\n"
        self.assertFalse(m.cdn_probe(n, True))


class CDN(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(sys.stdin, "isatty", return_value=False))
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.multiple(m, XR=root / "config.json", CDN_CONF=root / "cdn.conf",
                                           BACK=root / "back", CONF=root / "main.conf", CERT=root / "main",
                                           CDN_CERT=root / "ssl", ACME=root / "acme" / "acme.sh"))
        stack.enter_context(patch.multiple(core, STATE=root / "state", BACK=root / "back"))
        stack.enter_context(patch("core.os.chown"))
        stack.enter_context(patch("core.shutil.chown"))
        stack.enter_context(patch("services.time.sleep"))
        for key, value in dict(active=True, busy=False, chooseport=10085, cdn_listens=True,
                               cdn_probe=True, dns=None, out="", confirm=None).items():
            stack.enter_context(patch.object(m, key, return_value=value))
        stack.enter_context(patch.object(m, "ask", side_effect=["edge.example.org", "备用 #1"]))
        self.cmd = stack.enter_context(patch.object(m, "call", side_effect=self.command))
        self.error = None
        nodes = dict(v=dict(port=443, uuid="main", private="private", sid="abcd", public="public", name="v"),
                     h=dict(port=8443, password="password", hop="20000-20099", name="h"))
        stack.enter_context(patch.dict(m.S, dict(nodes=nodes, web=True, strategy="ForceIPv4",
                                                 domain="main.example.org", backend=8443), clear=True))
        self.base = m.config(nodes, "main.example.org", 8443)
        m.XR.write_text(json.dumps(self.base))
        m.S["xrhash"] = m.digest(m.XR)

    def command(self, *args, **kwargs):
        if args[:2] == (m.ACME, "--issue"):
            cfg = m.cdn_acme_conf(args[args.index("-d") + 1])
            cfg.parent.mkdir(parents=True, exist_ok=True)
            cfg.touch()
            if self.error == "issue":
                return subprocess.CompletedProcess(args, 1)
        if args[:2] == (m.ACME, "--install-cert"):
            key = args[args.index("--key-file") + 1]
            key.write_text("new")
            if self.error == "install":
                raise subprocess.CalledProcessError(1, args)
            args[args.index("--fullchain-file") + 1].write_text("new")
            self.assertEqual(args[-1], "/usr/local/sbin/xizi-cert-load" if key.parent == m.CERT
                             else "nginx -t && systemctl reload nginx")
        if args[:2] == (m.ACME, "--remove"):
            m.cdn_acme_conf(args[args.index("-d") + 1]).unlink()
        if args == self.error:
            self.error = None
            raise subprocess.CalledProcessError(1, args)
        return subprocess.CompletedProcess(args, 0, "", "nginx/1.26.3")

    def setup_move(self):
        m.cdn_prepare()
        m.cdn_activate()
        m.S["cdn"].update(edges=["192.0.2.1"], edgePrefix="CDN")
        m.BACK.mkdir(exist_ok=True)
        m.CONF.write_text(m.nginx(m.S["domain"], True, True))
        m.CERT.mkdir()
        for name in ("privkey.pem", "fullchain.pem"):
            (m.CERT / name).write_text("old")
        cfg = m.cdn_acme_conf(m.S["domain"])
        cfg.parent.mkdir()
        cfg.write_text("renew")
        m.out.side_effect = lambda *args: "inactive" if args[0] == "systemctl" else ""
        m.save()
        self.cmd.reset_mock()

    def test_switch_guide(self):
        output = io.StringIO()
        with (patch.object(sys.stdin, "isatty", return_value=True), redirect_stdout(output),
              patch.object(m, "menu", side_effect=[1, core.LeaveMenu(), core.LeaveMenu()])):
            self.setup_move()
            m.move_domain("fresh.example.net", True)
        for text in ["橙云", "Full (strict)", "绕过缓存", "HTTP-01", "边缘 HTTPS 与 CF-Ray",
                     'http.host eq "edge.example.org"', 'http.host eq "fresh.example.net"']:
            self.assertIn(text, output.getvalue())
        self.assertNotIn("vless://", output.getvalue())
        self.assertEqual(m.S["domainMove"]["phase"], "trial")
        with patch.object(m, "menu", return_value=6), patch.object(m, "edge_menu") as edges:
            m.move_menu()
            edges.assert_called_once()

    def test_client_only_retest(self):
        m.cdn_prepare()
        m.cdn_activate()
        output = io.StringIO()
        before = core.STATE.read_bytes()
        with patch.object(m, "menu", return_value=7), patch.object(m, "yes", return_value=False), redirect_stdout(output):
            m.edge_menu()
            self.assertIn("服务器未保存", output.getvalue())
            m.edge_retest(dict(m.S["cdn"], edges=["192.0.2.1", "192.0.2.2"]))
        self.assertIn("192.0.2.1,192.0.2.2", output.getvalue())
        self.assertNotIn("vless://", output.getvalue())
        self.assertEqual(before, core.STATE.read_bytes())

    def test_edge_recheck(self):
        m.cdn_probe.side_effect = [True, False, True]
        with (patch.object(sys.stdin, "isatty", return_value=True),
              patch.object(m.shutil, "which", return_value="resolvectl"),
              patch.object(m, "yes", return_value=True), patch.object(m, "ok", return_value=True) as clear):
            m.cdn_diagnostics(dict(host="edge.example.org"))
            clear.assert_called_once_with("resolvectl", "flush-caches")
            self.assertEqual(m.cdn_probe.call_count, 3)

    def test_both_moves(self):
        self.setup_move()
        old = json.loads(core.STATE.read_text())
        # Both original domain names are unusable, including the one not being moved.
        m.cdn_probe.side_effect = lambda n: n["host"].endswith(".example.net")
        for cf, new in [(False, "fresh.example.net"), (True, "other.example.net")]:
            with patch.object(m, "yes", return_value=False), patch.object(m, "ask", return_value=new):
                if cf:
                    with patch.object(m, "menu", return_value=5):
                        m.cdn_menu()
                else:
                    m.web()
            self.assertEqual(m.S["nodes"], old["nodes"])
            self.assertEqual(m.S["domainMove"]["phase"], "trial")
            self.assertEqual(json.loads(m.XR.read_text()), m.config(m.S["nodes"], m.S["domain"], 8443))
            self.assertEqual(m.S, json.loads(core.STATE.read_text()))
            with patch.object(m, "write") as w, patch.object(m, "menu", return_value=2):
                m.xmenu()
                links = [urllib.parse.urlsplit(s) for s in w.call_args.args[1].splitlines()]
            self.assertEqual([u.hostname for u in links], ["fresh.example.net"]*2 + [m.S["cdn"]["host"], "192.0.2.1"])
            for u in links[2:]:
                query = dict(urllib.parse.parse_qsl(u.query))
                self.assertEqual(query["sni"], m.S["cdn"]["host"])
                self.assertEqual(query["host"], query["sni"])
                self.assertEqual(query["path"], old["cdn"]["path"])
                self.assertEqual(u.username, old["cdn"]["uuid"])
            with patch.object(m, "menu", return_value=3):
                m.website()
            self.assertNotIn("domainMove", m.S)
            self.assertTrue(m.cdn_acme_conf(new).is_file())
        self.assertFalse(list(m.BACK.glob("domain-*")))
        self.assertEqual(m.S["cdn"]["host"], "other.example.net")
        self.assertEqual(m.S["domain"], "fresh.example.net")
        self.assertEqual(m.S["cdn"]["confHash"], m.digest(m.CDN_CONF))

    def test_move_recovery(self):
        self.setup_move()
        new = "fresh.example.net"
        paths = [m.CONF, m.CDN_CONF, m.XR, m.CERT / "privkey.pem", m.CERT / "fullchain.pem",
                 m.cdn_acme_conf(m.S["domain"]), m.cdn_acme_conf(m.S["cdn"]["host"])]
        before = [p.read_bytes() for p in paths]
        for cf in (False, True):
            for error in ["issue", "install", ("systemctl", "restart", "xray"), "verify", None]:
                self.error = error
                m.cdn_probe.return_value = error != "verify"
                with self.subTest(cf=cf, error=error), patch.object(m, "yes", return_value=False):
                    if error:
                        with self.assertRaises((ValueError, subprocess.CalledProcessError)):
                            m.move_domain(new, cf)
                    else:
                        m.move_domain(new, cf)
                        m.S.clear()
                        m.S.update(json.loads(core.STATE.read_text()))
                        with patch.object(m, "menu", return_value=4):
                            m.move_menu()
                    self.assertEqual([p.read_bytes() for p in paths], before)
                    self.assertFalse(m.cdn_acme_conf(new).exists())
                    self.assertNotIn("domainMove", m.S)
                    self.assertEqual(m.S, json.loads(core.STATE.read_text()))
                    self.assertEqual(self.cmd.call_args.args, ("systemctl", "start", "xizi-acme.timer"))

    def test_move_guards(self):
        self.setup_move()
        for name in ("main.example.org", "edge.example.org", "127.0.0.1"):
            with self.assertRaises(ValueError):
                m.move_domain(name, True)
        m.out.side_effect = lambda *args: "active" if args[0] == "systemctl" else ""
        with self.assertRaisesRegex(ValueError, "续期检查"):
            m.move_domain("fresh.example.net", False)
        self.assertNotIn("domainMove", m.S)

    def test_retry_interrupted_restore(self):
        self.setup_move()
        old = m.XR.read_bytes()
        with patch.object(m, "yes", return_value=False):
            m.move_domain("fresh.example.net", False)
        with self.assertRaises(ValueError):
            manager.uninstall()
        with self.assertRaises(ValueError):
            m.strategy_menu()
        self.error = ("systemctl", "restart", "xray")
        with patch.object(m, "menu", return_value=4), self.assertRaises(subprocess.CalledProcessError):
            m.move_menu()
        m.S.clear()
        m.S.update(json.loads(core.STATE.read_text()))
        self.assertEqual(m.S["domainMove"]["phase"], "rollback")
        m.website()
        self.assertEqual(m.XR.read_bytes(), old)
        self.assertEqual(m.S["domain"], "main.example.org")
        self.assertNotIn("domainMove", m.S)

    def test_website_only_move(self):
        self.setup_move()
        m.cdn_change(None)
        m.cdn_discard()
        m.S.pop("nodes")
        m.S["public"] = 443
        m.move_domain("fresh.example.net", False)
        with patch.object(m, "menu", return_value=1):
            m.website()
        self.assertEqual(m.S["domain"], "fresh.example.net")
        self.assertNotIn("domainMove", m.S)

    def test_edge_management(self):
        m.cdn_prepare()
        m.cdn_activate()
        self.cmd.reset_mock()
        def edit(action, *inputs):
            with patch.object(m, "menu", return_value=action), patch.object(m, "ask", side_effect=inputs), \
                    patch.object(m, "edge_addresses", side_effect=lambda raw: raw.split()), patch("builtins.print"):
                m.edge_menu()
        edit(2, "192.0.2.1", "-")
        self.assertNotIn("edges", m.S["cdn"])
        edit(3, "192.0.2.1", "自选")
        edit(3, "192.0.2.1 192.0.2.2")
        with patch.object(m, "menu", return_value=2), patch.object(m, "write") as export:
            m.xmenu()
        items = export.call_args.args[1].splitlines()
        self.assertEqual(len(items), 5)
        base, one, two = map(urllib.parse.urlsplit, items[2:])
        self.assertEqual((one.hostname, two.hostname), ("192.0.2.1", "192.0.2.2"))
        self.assertEqual(base.query, two.query)
        self.assertEqual(urllib.parse.unquote(two.fragment), "自选-02")
        edit(5, "1")
        self.assertEqual(m.S["cdn"]["edges"], ["192.0.2.2"])
        edit(4, "192.0.2.3", "-")
        self.assertEqual(m.S["cdn"]["edges"], ["192.0.2.3"])
        self.cmd.assert_not_called()
        m.cdn_change(dict(m.S["cdn"], uuid="updated"))
        self.assertEqual(urllib.parse.urlsplit(next(m.edge_links(m.S["cdn"]))).username, "updated")
        edit(6)
        self.assertNotIn("edges", m.S["cdn"])

    def test_lifecycle(self):
        m.cdn_prepare()
        self.assertNotIn("proxy_pass", m.CDN_CONF.read_text())
        m.cdn_activate()
        n = m.S["cdn"]
        self.assertNotIn("cdnPending", m.S)
        cfg = json.loads(m.XR.read_text())
        self.assertEqual(cfg, m.config(m.S["nodes"], m.S["domain"], 8443))
        inbound = cfg["inbounds"].pop()
        self.assertEqual(cfg, self.base)
        self.assertEqual(inbound["listen"], "127.0.0.1")
        settings = inbound["streamSettings"]["xhttpSettings"]
        uri = urllib.parse.urlsplit(m.link("c", n, m.S["domain"]))
        q = dict(urllib.parse.parse_qsl(uri.query))
        self.assertEqual((uri.hostname, uri.port, uri.username), (n["host"], 443, n["uuid"]))
        self.assertEqual((q["type"], q["security"], q["sni"]), ("xhttp", "tls", n["host"]))
        self.assertEqual(settings, {k: q[k] for k in ("path", "host", "mode")})
        self.assertEqual(q["mode"], "packet-up")
        self.assertNotIn("flow", q)
        self.assertEqual(urllib.parse.unquote(uri.fragment), n["name"])
        text = m.CDN_CONF.read_text()
        self.assertIn("listen 127.0.0.1:8443 ssl;", text)
        self.assertIn("location ^~ " + n["path"], text)
        self.assertIn("proxy_pass http://127.0.0.1:10085;", text)
        self.assertNotIn(n["uuid"], text)
        self.assertIn("proxy_buffering off;", text)
        with patch.object(m, "menu", return_value=2), patch.object(m, "write") as export:
            m.xmenu()
            self.assertEqual(len(export.call_args.args[1].splitlines()), 3)
        with patch.object(m, "menu", return_value=4), patch.object(m, "ask", return_value="c"):
            m.xmenu()
            self.assertNotEqual(m.S["cdn"]["uuid"], n["uuid"])
        m.cdn_change(None)
        self.assertEqual(json.loads(m.XR.read_text()), self.base)
        m.cdn_discard()
        self.assertFalse(m.CDN_CONF.exists() or m.cdn_record())
        self.assertEqual(m.S["xrhash"], m.digest(m.XR))
        self.cmd.assert_any_call(m.ACME, "--remove", "--ecc", "-d", n["host"], capture=True)

    def test_rollback(self):
        m.cdn_prepare()
        before = [p.read_bytes() for p in (m.CDN_CONF, m.XR, core.STATE)]
        for error in ["issue", ("nginx", "-t"), ("systemctl", "restart", "xray"), "origin"]:
            self.error = error
            m.cdn_probe.return_value = error != "origin"
            with self.assertRaises((ValueError, subprocess.CalledProcessError)):
                m.cdn_activate()
            self.assertEqual([p.read_bytes() for p in (m.CDN_CONF, m.XR, core.STATE)], before)
            self.assertEqual(m.S, json.loads(core.STATE.read_text()))
            self.assertFalse(m.candidate_path(m.XR).exists())
        m.cdn_probe.return_value = True
        m.cdn_activate()
        self.assertIn("cdn", m.S)

    def test_guards(self):
        m.cdn_prepare()
        with self.assertRaises(ValueError):
            m.deploy({"h": m.S["nodes"]["h"]})
        with self.assertRaises(ValueError):
            manager.remove("xray")
        with patch.object(m, "ask", return_value="edge.example.org"), self.assertRaises(ValueError):
            m.web()
        m.CDN_CONF.write_text("edited")
        with self.assertRaises(ValueError):
            m.cdn_discard()
        self.assertEqual(m.CDN_CONF.read_text(), "edited")

    def test_remove_stopped_services(self):
        m.cdn_prepare()
        m.cdn_activate()
        m.active.return_value = False
        self.cmd.reset_mock()
        m.cdn_change(None)
        m.cdn_discard()
        self.assertFalse(m.cdn_record())
        self.assertEqual(json.loads(m.XR.read_text()), self.base)
        self.assertFalse(any(c.args[0] == "systemctl" for c in self.cmd.call_args_list))

    def test_strategy_rollback_if_cdn_verification_fails(self):
        m.cdn_prepare()
        m.cdn_activate()
        before = m.XR.read_bytes()
        m.cdn_listens.return_value = False
        with patch.object(m, "menu", return_value=1), self.assertRaisesRegex(ValueError, "备用入口"):
            m.strategy_menu()
        self.assertEqual(m.XR.read_bytes(), before)
        self.assertEqual(m.S["strategy"], "ForceIPv4")
        self.assertEqual(m.S, json.loads(core.STATE.read_text()))

    def test_conflicting_nginx_name(self):
        def conflict(*args, **kwargs):
            if args == ("nginx", "-t"):
                return subprocess.CompletedProcess(args, 0, "", 'conflicting server name "edge.example.org"')
            return self.command(*args, **kwargs)

        self.cmd.side_effect = conflict
        with self.assertRaisesRegex(ValueError, "冲突"):
            m.cdn_prepare()
        self.assertFalse(m.cdn_record() or m.CDN_CONF.exists())

    def test_reconfigure_protects_reality_before_changes(self):
        m.cdn_prepare()
        m.S["xrayHash"] = "test"
        with (patch.object(m, "enable") as ufw, patch.object(m, "account") as account,
              patch.object(m, "node_form", return_value=None)):
            with self.assertRaisesRegex(ValueError, "备用入口"):
                m.nodes("h")
            ufw.assert_not_called()
            account.assert_not_called()
        m.ask.side_effect = ["name", "edited"]
        with patch.object(m, "yes", side_effect=[core.Back(), True]):
            result = m.node_form("v")
        self.assertEqual((result["v"]["name"], result["v"]["port"]), ("edited", 443))
        m.chooseport.assert_called_once()

    def test_existing_certificate(self):
        path = m.cdn_acme_conf("edge.example.org")
        path.parent.mkdir(parents=True)
        path.touch()
        with self.assertRaises(ValueError):
            m.cdn_prepare()
        self.assertFalse(m.cdn_record() or m.CDN_CONF.exists())


if __name__ == "__main__":
    unittest.main()
