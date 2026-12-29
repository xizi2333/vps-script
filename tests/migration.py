"""Exercise installer switching with disposable paths and a local GitHub fixture."""
from pathlib import Path
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
import hashlib
import json
import subprocess
import tempfile


class Github(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        name = self.path.split("/")[-1]
        requests.append(name)
        if name == target and errors:
            self.send_error(errors.pop())
            return
        if name == "main":
            data = json.dumps(dict(sha=rev, commit=dict(tree=dict(sha=tree)))).encode()
        elif name == tree:
            data = json.dumps(dict(sha=tree, truncated=False, tree=entries)).encode()
        elif self.path == f"/{repo}/{rev}/{name}" and name in files:
            data = files[name]
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"invalid" if name == corrupt else data)


with tempfile.TemporaryDirectory() as tmp, HTTPServer(("127.0.0.1", 0), Github) as server:
    Thread(target=server.serve_forever, daemon=True).start()
    root = Path(tmp)
    base = root / "usr/local/lib/xizi"
    script = Path("install.sh").read_text()
    script = script[script.index("umask 077"):]
    script = script.replace("/usr/local", tmp + "/usr/local").replace("/run/", tmp + "/run/")
    (root / "run").mkdir()
    for host in ("api.github.com", "raw.githubusercontent.com"):
        script = script.replace("https://" + host, f"http://127.0.0.1:{server.server_port}")
    script = script.replace('"=https"', '"=http"').replace('"-fsSL"', '"--noproxy", "*", "-fsSL"')
    script = script.replace("time.sleep(2 ** attempt)", "time.sleep(0)").replace("apt-get ", "false ")
    script = "set -euo pipefail\n" + script
    files = {f: Path(f).read_bytes() for f in "VERSION xizi.sh install.sh core.py host.py services.py manager.py themes.json".split()}
    entries = [dict(path=k, type="blob", sha=hashlib.sha1(b"blob %d\0" % len(v) + v).hexdigest())
               for k, v in files.items()]
    rev, tree = "1" * 40, "a" * 40
    requests = []

    def run(*args, success=True, fail="", codes=(), bad=""):
        global errors, target, corrupt
        requests.clear()
        errors, target, corrupt = list(codes), fail, bad
        before = [(base / k).resolve() for k in ("current", "previous")]
        result = subprocess.run(["bash", "-c", script, "./install.sh", *args],
                                capture_output=True, text=True, timeout=15)
        assert (result.returncode == 0) == success, result
        assert "Traceback" not in result.stderr, result
        if not success:
            assert before == [(base / k).resolve() for k in ("current", "previous")]
            assert "更新成功" not in result.stdout
        return result.stdout + result.stderr

    repo = "example/vps-script"
    run(repo, "update", success=False, bad="VERSION")
    assert not base.exists()
    run(repo, "--from-local", success=False)
    run("--local", "update")
    old = (base / "current").resolve()
    run(repo, "update", success=False)
    run(repo, "--from-local", success=False, fail="VERSION", codes=[404])
    assert (base / "current").resolve() == old
    output = run(repo, "--from-local", fail="main", codes=[503, 503])
    assert requests.count("main") == 3 and "重试成功" in output
    assert (base / "previous").resolve() == old
    assert (base / "current/repo").read_text().strip() == repo
    run(repo, "--from-local", success=False)
    assert "无需更新" in run(repo, "update") and requests == ["main"]
    assert (base / "previous").resolve() == old
    # Exercise the actual CLI dispatcher against the sandbox installer.
    cli = Path("xizi.sh").read_text()
    cli = cli[:cli.index("[[ $EUID")] + cli[cli.index("py(){"):]
    cli = cli.replace("/run/xizi.lock", tmp + "/run/xizi.lock")
    (base / "current/xizi.sh").write_text(cli)
    (base / "current/install.sh").write_text(script)

    def update(option):
        return subprocess.run(["bash", str(root / "usr/local/bin/xizi"), "update", option],
                              text=True, capture_output=True, timeout=15)

    invalid = update("--unknown")
    assert invalid.returncode == 2, invalid
    (base / "current/core.py").write_text("broken")
    result = update("--force")
    assert result.returncode == 0, result
    assert (base / "current/core.py").read_bytes() == files["core.py"]
    assert (base / "previous").resolve() == old and len(list(base.glob("build.*"))) == 2
    online = (base / "current").resolve()
    rev = "2" * 40
    for name in ("main", "services.py"):
        output = run(repo, "update", success=False, fail=name, codes=[503]*4)
        assert requests.count(name) == 4 and "HTTP 503" in output and "未切换" in output
    assert "限流" in run(repo, "update", success=False, fail="main", codes=[429])
    assert requests == ["main"]
    for name in ("main", tree, "services.py"):
        run(repo, "update", success=False, bad=name)
    missing = entries.pop()
    assert "缺少 themes.json" in run(repo, "update", success=False)
    assert len(list(base.glob("build.*"))) == 2
    entries.append(missing)
    output = run(repo, "update", fail="services.py", codes=[503, 503])
    assert "services.py 重试成功" in output and "更新成功" in output
    assert (base / "previous").resolve() == online and (base / "current/rev").read_text().strip() == rev
    assert not old.exists()
    server.shutdown()
    print("migration OK")
