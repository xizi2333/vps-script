import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import host

with patch.object(host, "call") as run, patch.object(host, "out", return_value="peer\n mss:1400 pmtu:1440"), patch("builtins.print") as show:
    host.mtu_info()
    show.assert_any_call(1, "条", "mss:1400 pmtu:1440")
    assert "peer" not in str(show.call_args_list)
with patch.object(host.shutil, "which", return_value="/usr/bin/tracepath"), patch.object(host, "ask") as ask, patch.object(host, "call") as run:
    run.return_value.returncode = 0
    for target in ["example.org", "192.0.2.1", "2001:db8::1"]:
        ask.return_value = target
        host.path_mtu()
        assert run.call_args.args[4:7] == ("stdbuf", "-oL", "tracepath")
        assert run.call_args.args[-1] == target
    for target in ["-m.example", "a;id.org", ""]:
        ask.return_value = target
        try:
            host.path_mtu()
        except ValueError:
            continue
        raise AssertionError(target)
    assert run.call_count == 3

import services
import subprocess

with patch.object(host, "out", side_effect=["bad", "1.1.1.1", "::1", "2606:4700:4700::1111"]):
    assert host.ip_probe(4) == "1.1.1.1"
    assert host.ip_probe(6) == "2606:4700:4700::1111"
with patch.object(host, "out", side_effect=subprocess.CalledProcessError(28, "curl")):
    assert not host.ip_probe(4)
with patch.object(host, "ipv6_flags", return_value={"all": "0", "default": "0"}), \
     patch.object(host, "IPV6_CONF", Path("/nonexistent/xizi-test")), \
     patch.dict(host.os.environ, SSH_CONNECTION="::1 1234 ::1 22"):
    try:
        host.set_ipv6(True)
    except ValueError as exc:
        assert "IPv4 SSH" in str(exc)
    else:
        raise AssertionError("IPv6 SSH lockout")
for strategy in services.STRATEGIES:
    cfg = services.with_strategy({}, strategy)
    if strategy == "AsIs":
        assert cfg == {"outbounds": [{"protocol": "freedom"}]}
    else:
        assert cfg["outbounds"][0]["streamSettings"]["sockopt"]["domainStrategy"] == strategy
    assert ("routing" in cfg) == strategy.startswith("Force")

import core
import tempfile
import json

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    xr = root / "config.json"
    xr.write_text(json.dumps(services.with_strategy({"inbounds": []}, "AsIs")))
    with (
        patch.object(services, "XR", xr),
        patch.object(core, "BACK", root / "backup"),
        patch.object(core, "STATE", root / "state"),
        patch.object(core.os, "chown"),
        patch.object(core.shutil, "chown"),
        patch.dict(core.S, {"nodes": {"v": {}}, "xrhash": core.digest(xr)}),
        patch.object(services, "confirm"),
        patch.object(services, "menu", side_effect=[2, 3, 1]),
        patch.object(services, "ip_probe", return_value="1.1.1.1"),
        patch.object(services, "active", side_effect=[True, False, False, False]),
        patch.object(services.time, "sleep"),
        patch.object(services, "call") as cmd,
    ):
        original = xr.read_bytes()
        try:
            services.strategy_menu()
        except ValueError as error:
            assert "启动失败" in str(error)
        else:
            raise AssertionError("restart failure")
        assert xr.read_bytes() == original and "strategy" not in core.S
        assert cmd.call_count == 3
        services.strategy_menu()
        assert json.loads(xr.read_text())["routing"]["rules"][0]["ip"] == ["::/0"]
        services.strategy_menu()
        assert json.loads(xr.read_text()) == json.loads(original)
        assert not services.candidate_path(xr).exists()
