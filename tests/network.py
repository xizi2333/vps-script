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
