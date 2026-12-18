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

    def test_switch_twice(self):
        for name in ("current", "previous"):
            d = self.base / ("build." + name)
            d.mkdir()
            (d / "xizi.sh").touch()
            (self.base / name).symlink_to(d)
        for target in ("previous", "current"):
            m.rollback_manager(self.base)
            self.assertEqual((self.base / "current").resolve().name, "build." + target)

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

    def test_field_back(self):
        with patch.object(core, "prompt", side_effect=["80", core.Back(), "443", "tcp"]):
            self.assertEqual(core.fields(("port","",core.port),("protocol","",str)),["443","tcp"])


if __name__ == "__main__":
    unittest.main()
