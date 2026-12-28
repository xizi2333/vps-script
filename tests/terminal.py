"""Exercise navigation through a PTY without modifying the host."""
import os, pty, select, subprocess, time

master, slave = pty.openpty()
proc = subprocess.Popen(["bash", "-c", """export TERM=xterm
source ./xizi.sh
choose one Main {1..14} || exit 2
echo result=$RESULT
python3 -B -c 'from manager import page, manage, S; S["xrayHash"]="fake"; page(manage); print("done")'
python3 -B -c 'from services import S,after_cdn_switch; S.update(domain="main.example.org",cdn=dict(host="edge.example.org",name="CDN")); after_cdn_switch(); print("guide-done")'
choose one Main a b && exit 3
finish_menu
echo shell-ready
"""], stdin=slave, stdout=slave, stderr=slave)
os.close(slave)
pending = b""


def expect(text):
    global pending
    end = time.monotonic() + 5
    while text.encode() not in pending:
        remaining = end - time.monotonic()
        assert remaining > 0 and select.select([master], [], [], remaining)[0], (text, pending)
        pending += os.read(master, 4096)
    pending = pending.split(text.encode(), 1)[1]


try:
    expect("选择 > ")
    os.write(master, b"\x7f\x08" * 10 + b"1")
    time.sleep(.85)
    os.write(master, b"3\x7f2\r")
    expect("result=11")
    for label, keys in [("服务控制", b"1\r"), ("xray", b"1\r"),
                        ("停止", b"\x7f\x08" * 8 + b"\r"), ("编号无效", b"0\r"),
                        ("xray", b"0\r"), ("服务控制", b"0\r")]:
        expect(label)
        expect(" > ")
        os.write(master, keys)
    expect("done")
    expect("Cloudflare 控制台设置")
    expect("Full (strict)")
    for label, keys in [("绕过缓存", b"4\r"), ("客户端复测说明", b"7\r"),
                        ("服务器未保存", b"n\r"), ("客户端复测说明", b"0\r"),
                        ("Cloudflare 控制台设置", b"0\r")]:
        expect(label)
        expect(" > ")
        os.write(master, keys)
    expect("guide-done")
    expect("选择 > ")
    os.write(master, b"0\r")
    expect("\x1b[2J\x1b[Hshell-ready")
    assert proc.wait(timeout=3) == 0
    print("PTY navigation OK")
finally:
    os.close(master)
    if proc.poll() is None:
        proc.kill()
        proc.wait()
