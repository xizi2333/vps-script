"""Exercise installer switching with disposable paths and a local GitHub fixture."""
from pathlib import Path
import subprocess
import tempfile

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    base = root / "usr/local/lib/xizi"
    script = Path("install.sh").read_text()
    script = script[script.index("umask 077"):]
    script = script.replace("/usr/local", tmp + "/usr/local").replace("/run/", tmp + "/run/")
    (root / "run").mkdir()
    stub = """
set -euo pipefail
curl() {
    if [[ $* == *api.github.com* ]]; then
        printf '{"sha":"%040d"}' 1
    else
        [[ ${FAIL:-} != 1 ]] || return 1
        local url="${@: -3:1}"
        cp "${url##*/}" "${!#}"
    fi
}
"""
    # Run both modes against the same fixture.
    script = stub + script

    def run(*args, success=True, fail=False):
        result = subprocess.run(["bash", "-c", ("FAIL=1\n" if fail else "") + script, "./install.sh", *args],
                                capture_output=True, text=True)
        assert (result.returncode == 0) == success, result

    repo = "example/vps-script"
    run(repo, "--from-local", success=False)
    run("--local", "update")
    old = (base / "current").resolve()
    run(repo, "update", success=False)
    run(repo, "--from-local", success=False, fail=True)
    assert (base / "current").resolve() == old
    run(repo, "--from-local")
    assert (base / "previous").resolve() == old
    assert (base / "current/repo").read_text().strip() == repo
    run(repo, "--from-local", success=False)
    run(repo, "update")
    assert (base / "previous/repo").read_text().strip() == repo
    print("migration OK")
