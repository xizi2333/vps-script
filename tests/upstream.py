"""可选，下载正式版，在临时目录用随机本地证书做配置预检。"""
from pathlib import Path
import tempfile, sys, json, zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import services as m

with tempfile.TemporaryDirectory() as path:
    d = Path(path)
    meta = m.release("XTLS/Xray-core")
    a = next(x for x in meta["assets"] if x["name"] == "Xray-linux-64.zip")
    m.get(a["browser_download_url"], d / "a")
    m.require("sha256:" + m.digest(d / "a") == a["digest"], "SHA256")
    with zipfile.ZipFile(d / "a") as z:
        z.extract("xray", d)
    (d / "xray").chmod(0o700)
    m.CERT = m.BIN = d
    m.call(
        "openssl",
        "req",
        "-newkey",
        "ec",
        "-pkeyopt",
        "ec_paramgen_curve:P-384",
        "-nodes",
        "-x509",
        "-subj",
        "/CN=example.org",
        "-out",
        d / "fullchain.pem",
        "-keyout",
        d / "privkey.pem",
    )
    v = dict(m.credentials("v"), port=443)
    h = dict(m.credentials("h"), port=8443)
    for ns in [dict(v=v), dict(h=h), dict(v=v, h=h)]:
        candidate = m.candidate_path(d / "config.json")
        candidate.write_text(json.dumps(m.config(ns, "example.org", 8443)))
        m.call(d / "xray", "run", "-test", "-config", candidate)
