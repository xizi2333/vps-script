"""Use disposable files and mock service operations. No production state is loaded."""
import contextlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import core
import host
import manager as m


class Maintenance(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.base = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        m.S.clear()
        for mod in (core, m):
            for name in ("BIN", "BACK", "UNIT"):
                self.stack.enter_context(patch.object(mod, name, self.base / name))
        for d in (m.BIN, m.BACK, m.UNIT):
            d.mkdir()
        for name in ("call", "save", "confirm", "prune"):
            self.stack.enter_context(patch.object(m, name))

    def test_mtg_defaults(self):
        with patch.object(m, "out") as lookup:
            for invalid in ("10.0.0.1", "224.0.0.1", "::1", "bad"):
                lookup.return_value = invalid
                self.assertEqual(m.mtg_public_ipv4(), "")
            lookup.side_effect = m.subprocess.CalledProcessError(28, "curl")
            self.assertEqual(m.mtg_public_ipv4(), "")
        m.S["domain"] = "example.org"
        for value in ("", "proxy.example.org", "192.0.2.1"):
            with (
                patch.object(m, "out", return_value="1.1.1.1"),
                patch.object(m, "menu", return_value=1),
                patch.object(core, "prompt", side_effect=[value, ""]),
                patch.object(m, "chooseport", return_value=9443),
                patch.object(m, "mtg_apply") as apply,
            ):
                m.telegram()
                apply.assert_called_once_with(value or "1.1.1.1", 9443, "example.org", True)

    def test_mtg_lifecycle(self):
        for name, value in dict(MTG=self.base / "mtg.toml", MTG_UNIT=m.UNIT / "mtg.service").items():
            self.stack.enter_context(patch.object(m, name, value))
        for name in ("rule", "account", "release", "active", "mtg_listens"):
            self.stack.enter_context(patch.object(m, name, return_value=True))
        self.stack.enter_context(patch.object(m, "ok", return_value=False))
        self.stack.enter_context(patch.object(m.shutil, "which", return_value=None))
        self.stack.enter_context(patch.object(core.os, "chown"))
        self.stack.enter_context(patch.object(core.shutil, "chown"))

        def install(*args):
            path = m.BIN / "mtg"
            path.write_text("binary")
            m.S.update(mtgHash=m.digest(path), mtgVersion="v2.3.0")

        self.stack.enter_context(patch.object(m, "binary", side_effect=install))
        unit = self.stack.enter_context(patch.object(m, "service"))
        unit.side_effect = lambda *args: m.MTG_UNIT.write_text("# xizi\n")
        args = ("192.0.2.1", 9443, "example.org")
        m.mtg_apply(*args, True)
        secret = m.mtg_secret()
        self.assertEqual(bytes.fromhex(secret)[17:], b"example.org")
        self.assertNotIn(secret, str(m.S))
        self.assertEqual(m.MTG.stat().st_mode & 0o777, 0o640)
        with patch("builtins.print") as show:
            m.mtg_link()
            self.assertIn("tg://proxy?server=192.0.2.1&port=9443&secret=", str(show.call_args_list))
        with patch.object(m, "mtg_listens", return_value=False), patch.object(m.time, "sleep"):
            with self.assertRaises(ValueError):
                m.mtg_apply(*args, True)
        self.assertEqual(secret, m.mtg_secret())
        m.mtg_apply(args[0], 9444, args[2], False)
        self.assertEqual(secret, m.mtg_secret())
        m.mtg_apply(*args, True)
        self.assertNotEqual(secret, m.mtg_secret())
        m.remove("mtg")
        self.assertFalse(m.MTG.exists())
        self.assertNotIn("mtg", m.S)
        m.MTG.write_text("external")
        with self.assertRaises(ValueError):
            m.mtg_apply(*args, True)
        self.assertEqual(m.MTG.read_text(), "external")

    def test_switch_twice(self):
        for name in ("current", "previous"):
            d = self.base / ("build." + name)
            d.mkdir()
            (d / "xizi.sh").touch()
            (self.base / name).symlink_to(d)
        for target in ("previous", "current"):
            m.rollback_manager(self.base)
            self.assertEqual((self.base / "current").resolve().name, "build." + target)

    def test_rollback_requires_compatible_manager(self):
        for name, version in (("current", "1.3.1"), ("previous", "1.2.0")):
            path = self.base / ("build." + name)
            path.mkdir()
            (path / "xizi.sh").touch()
            (path / "VERSION").write_text(version)
            (self.base / name).symlink_to(path)
        for key in ("cdnPending", "cdn"):
            with patch.dict(m.S, {key: {"host": "edge.example.org"}}):
                with self.assertRaisesRegex(ValueError, "备用入口"):
                    m.rollback_manager(self.base)
                self.assertEqual((self.base / "current").resolve().name, "build.current")
        (self.base / "previous" / "VERSION").write_text("1.3.0")
        m.S["cdn"] = {"host": "edge.example.org"}
        m.rollback_manager(self.base)
        self.assertEqual((self.base / "current").resolve().name, "build.previous")

    def test_update_reverts_when_cdn_listener_fails(self):
        exe = m.BIN / "xray"
        exe.write_bytes(b"old")
        m.S.update(xrayHash=m.digest(exe), xrayVersion="old", cdn={"host": "edge.example.org"})
        old = m.S.copy()

        def replace(*args, **kwargs):
            exe.write_bytes(b"new")
            m.S.update(xrayHash=m.digest(exe), xrayVersion="new")

        with (
            patch.object(m, "release", return_value={"tag_name": "new"}),
            patch.object(m, "ask", return_value="latest"),
            patch.object(m, "binary", side_effect=replace),
            patch.object(m, "active", return_value=True),
            patch.object(m, "cdn_verify", side_effect=ValueError("listener")),
            patch.object(m.time, "sleep"),
        ):
            with self.assertRaisesRegex(ValueError, "listener"):
                m.updatebin("xray")
        self.assertEqual(exe.read_bytes(), b"old")
        self.assertEqual(m.S, old)
        self.assertEqual(sum(item.args == ("systemctl", "restart", "xray")
                             for item in m.call.call_args_list), 2)

    def test_versions_and_nginx(self):
        m.S.update(mtgVersion="v2.2.8", **{"beszel-agentVersion": "v0.1.0"})
        with patch.object(m, "release", side_effect=[OSError(), {"tag_name": "v0.2.0"},
                                                     {"tag_name": "v2.3.0"}, {"tag_name": "3.1.8"}]), patch("builtins.print") as show:
            m.service_versions()
            for text in ("查询失败", "v0.1.0", "v0.2.0", "v2.2.8", "v2.3.0"):
                self.assertIn(text, str(show.call_args_list))
        with patch.object(m, "menu", return_value=8), patch.object(m, "active", return_value=True):
            with self.assertRaises(ValueError):
                m.center()
            m.call.assert_not_called()
            m.S["web"] = True
            m.center()
            m.call.assert_any_call("apt-get", "install", "--only-upgrade", "--no-remove", "nginx")

    def test_incomplete_update(self):
        exe = m.BIN / "xray"
        exe.write_bytes(b"old")
        m.S.update(xrayHash=m.digest(exe), xrayVersion="old")
        def interrupted(*args, **kwargs):
            exe.write_bytes(b"new")
            m.S["xrayVersion"] = "new"
            raise OSError("write interrupted")
        with patch.object(m, "ask", return_value="latest"), patch.object(m, "release", return_value={"tag_name":"new"}), patch.object(m, "binary", side_effect=interrupted):
            with self.assertRaises(OSError):
                m.updatebin("xray")
        self.assertEqual(exe.read_bytes(), b"old")
        self.assertEqual(m.S["xrayVersion"], "old")

    def test_uninstall_preflight(self):
        for name in ("beszel-agent", "beszel"):
            exe = m.BIN / name
            exe.write_bytes(b"old")
            m.S[name + "Hash"] = m.digest(exe)
        (m.UNIT / "beszel.service").write_text("external")
        with self.assertRaises(ValueError):
            m.remove("beszel")
        self.assertTrue((m.BIN / "beszel-agent").exists())
        m.call.assert_not_called()

    def test_remove_managed_agent(self):
        exe = m.BIN / "beszel-agent"
        exe.touch()
        (m.UNIT / "beszel-agent.service").write_text("# xizi\n")
        m.S.update({"beszel-agentHash":m.digest(exe), "beszel-agentVersion":"1","mode":2})
        with patch.object(m, "ROOT", self.base), patch.object(m, "yes", return_value=False):
            m.remove("beszel")
        self.assertFalse(exe.exists())
        self.assertNotIn("mode", m.S)

    def test_site_rollback(self):
        p = self.base / "site"
        p.write_text("# xizi\noriginal")
        m.S.update(web=True, domain="example.org")
        m.call.side_effect = OSError("syntax")
        with patch.object(m, "CONF", p), patch.object(m, "SITE", self.base):
            with self.assertRaises(OSError):
                m.remove("website")
        self.assertEqual(p.read_text(), "# xizi\noriginal")
        self.assertIn("domain", m.S)

    def test_ufw_exact_match(self):
        rules = ("ufw allow 443/tcp comment 'xizi-https'\n"
                 "ufw allow proto tcp from 192.0.2.10 to any port 45876 comment 'xizi-agent'\n")
        self.assertEqual(host.find_rule(rules, 443, "tcp", "any"), "xizi-https")
        self.assertIsNone(host.find_rule(rules, 443, "udp", "any"))
        self.assertIsNone(host.find_rule(rules, 45876, "tcp", "192.0.2.1"))
        self.assertEqual(host.find_rule(rules, 45876, "tcp", "192.0.2.10"), "xizi-agent")

    def test_manual_rule_preserved(self):
        m.S["rules"] = [["allow","from","any","to","any","port","443","proto","tcp","comment","xizi-https"]]
        with patch.object(host,"out",return_value="ufw allow 443/tcp comment 'manual'"), \
             patch.object(host,"call") as run, patch.object(host,"save"):
            host.prune("https")
            run.assert_not_called()

    def test_no_ssh_detected(self):
        with patch.object(host,"apt"), patch.object(host,"out",return_value="inactive"), \
             patch.object(host,"active",return_value=False), patch.object(host,"sshports",return_value=[]), \
             patch.object(host,"call") as run:
            with self.assertRaises(ValueError):
                host.enable()
            run.assert_not_called()

    def test_ssh_cancel_restores(self):
        ssh = self.base / "sshd_config"
        ssh.write_text("Port 22\n")
        def run(*cmd, **kwargs):
            if cmd[0] == self.base / "rollback-ssh":
                ssh.write_text("Port 22\n")
        with patch.dict(host.os.environ, {"SSH_CONNECTION": "192.0.2.1 50000 192.0.2.10 22"}), \
             patch("builtins.print"), patch.multiple(host, SSH=ssh, ROOT=self.base), \
             patch.object(host, "active",side_effect=lambda n: n=="ssh"), \
             patch.object(host, "out",return_value=""), patch.object(host, "call",side_effect=run) as mock, \
             patch.object(host, "confirm",side_effect=core.Back), \
             patch.object(host, "write",side_effect=lambda p,d,*a:p.write_text(d)), \
             patch.object(host.P,"glob",return_value=[]):
            with self.assertRaises(core.Back):
                host.sshchange("Port 2222\nPort 22\n")
            mock.assert_any_call(self.base / "rollback-ssh")
            self.assertEqual(ssh.read_text(),"Port 22\n")

    def test_node_back_preserves_live_state(self):
        m.S["nodes"] = {"h": {"port":443, "hop":"20000-20099", "name":"test"}}
        with patch.object(core, "prompt", side_effect=["", "", "", "", core.Back(), "21000-21099", "y"]), \
             patch("services.busy", return_value=False):
            result = m.node_form("h")
        self.assertEqual(result["h"]["hop"], "21000-21099")
        self.assertEqual(m.S["nodes"]["h"]["hop"], "20000-20099")

    def test_field_back(self):
        with patch.object(core, "prompt", side_effect=["80", core.Back(), "443", "tcp"]):
            self.assertEqual(core.fields(("port","",core.port),("protocol","",str)),["443","tcp"])


if __name__ == "__main__":
    unittest.main()
