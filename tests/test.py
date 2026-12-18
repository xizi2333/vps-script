import io, sys, tarfile, unittest, tempfile, json, hashlib, re
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import manager as m


class Suite(unittest.TestCase):
    def setUp(self):
        m.S.clear()

    def test_ports(self):
        self.assertEqual(m.ranges("443，80,443, 90-100,95-120"), [(80, 80), (90, 120), (443, 443)])
        for s in ("-1", "0", "65536", "8080-1", "1,,3", "1;rm", "80:443"):
            with self.assertRaises(ValueError):
                m.ranges(s)

    def test_injection(self):
        for s in ("a.com;exit", "*", "a..b", "a.b/", "a.-b"):
            with self.assertRaises(ValueError):
                m.domain(s)

    @patch("services.call")
    def test_web(self, cmd):
        cmd.return_value.stderr = "nginx version: nginx/1.22.1"
        self.assertIn("ssl http2;", m.nginx("example.org"))
        cmd.return_value.stderr = "nginx version: nginx/1.26.3"
        self.assertIn("http2 on;", m.nginx("example.org"))
        m.S.update(public=444, backend=8001)
        t = m.nginx("example.org", True, True)
        self.assertIn("127.0.0.1:8001", t)
        self.assertIn("example.org:444", t)
        self.assertNotIn("ssl_certificate", m.nginx("example.org", False))

    def test_nodes(self):
        v = dict(port=443, name="中文 #", uuid="id", public="pk", private="hidden", sid="abcd")
        h = dict(port=8443, password="abc", hop="20000-20099", name="h")
        for nodes in [dict(v=v), dict(h=h), dict(v=v, h=h)]:
            obj = m.config(nodes, "example.org", 8443)
            self.assertEqual(len(obj["inbounds"]), len(nodes))
            self.assertEqual(obj["outbounds"][0]["protocol"], "freedom")
        self.assertNotIn("hidden", m.link("v", v, "example.org"))
        self.assertIn("%20%23", m.link("v", v, "example.org"))
        self.assertIn("mport=20000-20099", m.link("h", h, "example.org"))

    def test_archive(self):
        for name, kind in (("../x", tarfile.REGTYPE), ("/x", tarfile.REGTYPE), ("x", tarfile.SYMTYPE)):
            with tempfile.TemporaryDirectory() as d:
                src = Path(d) / "x.tar.gz"
                with tarfile.open(src, "w:gz") as t:
                    a = tarfile.TarInfo(name)
                    a.type = kind
                    t.addfile(a)
                with self.assertRaises(ValueError):
                    m.extract(src, Path(d) / "out")

    def test_sites(self):
        themes = json.loads(Path("themes.json").read_text())
        self.assertEqual(set(themes), set(m.THEMES))
        for theme, files in themes.items():
            for f, h in files.items():
                p = Path("websites") / theme / f
                self.assertEqual(m.digest(p), h, f)
                if f.endswith("html"):
                    for name in re.findall(r'(?:src|href)="([^"]+)"', p.read_text()):
                        if name != "/":
                            self.assertTrue((p.parent / name.lstrip("/")).exists(), name)

    def test_wizard(self):
        with patch("manager.confirm"), patch("manager.save"), patch(
            "manager.enable", side_effect=ValueError
        ):
            with self.assertRaises(ValueError):
                m.wizard(["6"])
            self.assertEqual(m.S["pending"], [3, 5, 6])

    def test_diagnostics(self):
        m.S.update(domain="secret.example", public=443)
        with patch("manager.active", return_value=True), patch("manager.ok", return_value=True), patch(
            "manager.out", return_value="yes"
        ), patch("sys.stdout", new_callable=io.StringIO) as log:
            m.checks()
            self.assertNotIn("secret.example", log.getvalue())


if __name__ == "__main__":
    unittest.main()
