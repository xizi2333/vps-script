import os, sys, json, subprocess, tempfile, shutil, re, time, ipaddress, hashlib, tarfile, zipfile, pwd, grp
from pathlib import Path as P

ROOT = P("/etc/xizi")
STATE = ROOT / "state.json"
BACK = P("/var/backups/xizi")
UNIT = P("/etc/systemd/system")
BIN = P("/usr/local/bin")
S = {}


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def call(*args, check=True, capture=False, data=None):
    return subprocess.run(
        list(map(str, args)),
        check=check,
        text=True,
        input=data,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
    )


def out(*args):
    return call(*args, capture=True).stdout.strip()


def ok(*args):
    return call(*args, capture=True, check=False).returncode == 0


class Back(Exception):
    pass


class LeaveMenu(Back):
    pass


def prompt(label, secret=False):
    if not sys.stdin.isatty():
        if secret:
            import getpass
            return getpass.getpass(label)
        return input(label)
    import termios, tty, unicodedata
    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    chars = []
    try:
        tty.setcbreak(fd, termios.TCSANOW)
        print(label, end="", flush=True)
        while True:
            ch = sys.stdin.read(1)
            if ch in ("", "\x04"):
                raise EOFError
            if ch in ("\r", "\n"):
                return "".join(chars)
            if ch in ("\b", "\x7f"):
                if not chars:
                    continue
                old = chars.pop()
                if not secret:
                    width = 2 if unicodedata.east_asian_width(old) in ("W", "F") else 1
                    print("\b \b" * width, end="", flush=True)
            elif ch.isprintable():
                chars.append(ch)
                if not secret:
                    print(ch, end="", flush=True)
    finally:
        termios.tcsetattr(fd, termios.TCSANOW, saved)
        print()


def ask(title, default=""):
    value = prompt(f"{title} [{default}] > ").strip()
    if value == "0" and sys.stdin.isatty():
        raise Back
    return value or str(default)


def fields(*steps):
    """Collect values without replaying side effects when going back."""
    answers = {}
    index = 0
    while index < len(steps):
        label, default, validate = steps[index]
        try:
            value = ask(label, answers.get(index, default))
            validate(value)
            answers[index] = value
            index += 1
        except Back:
            if not index:
                raise
            index -= 1
        except ValueError as exc:
            print(exc)
    return list(answers.values())


def page(action):
    """Only re-enter menu screens. Never replay a submitted operation."""
    while True:
        try:
            action()
        except LeaveMenu:
            return
        except Back:
            continue
        if not sys.stdin.isatty():
            return


def yes(title):
    return ask(title + " 确认输入 y", "N").lower() == "y"


def confirm(title):
    require(yes(title), "已取消")


def menu(*items):
    for i, t in enumerate(items, 1):
        print(f"{i:2}. {t}")
    while True:
        v = prompt("编号 + 回车，0 + 回车返回 > ").strip()
        if v == "0" and sys.stdin.isatty():
            raise LeaveMenu
        if v.isdecimal() and len(v) <= 2 and 0 <= int(v) <= len(items):
            return int(v)
        print("编号无效")


def write(p, data, mode=0o600, group="root"):
    p = P(p)
    p.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
    with tempfile.NamedTemporaryFile(dir=p.parent, delete=False) as f:
        f.write(data if isinstance(data, bytes) else data.encode())
    try:
        shutil.chown(f.name, "root", group)
        os.chmod(f.name, mode)
        os.replace(f.name, p)
    finally:
        P(f.name).unlink(missing_ok=True)


def save():
    write(STATE, json.dumps(S, ensure_ascii=False, indent=2))


def digest(p):
    return hashlib.sha256(P(p).read_bytes()).hexdigest()


def snapshot(p):
    p = P(p)
    if not p.exists():
        return None
    b = BACK / p.relative_to("/")
    b.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(p, b)
    st = p.stat()
    os.chown(b, st.st_uid, st.st_gid)
    return b


def restore(p, b):
    p = P(p)
    if b:
        tmp = p.with_name(p.name + ".restore")
        shutil.copy2(b, tmp)
        st = b.stat()
        os.chown(tmp, st.st_uid, st.st_gid)
        os.replace(tmp, p)
    else:
        p.unlink(missing_ok=True)


def apt(*names):
    if all(
        call("dpkg-query", "-W", "-f=${Status}", x, capture=True, check=False).stdout
        == "install ok installed"
        for x in names
    ):
        return
    call("apt-get", "update")
    call("apt-get", "install", "--no-remove", "-y", *names)


def port(v):
    require(re.fullmatch("[0-9]{1,5}", str(v)) and 0 < int(v) < 65536, "端口应在 1–65535")
    return int(v)


def ranges(v):
    result = []
    for part in v.replace("，", ",").replace(" ", "").split(","):
        pair = part.split("-")
        require(len(pair) <= 2, "格式错误")
        a, b = port(pair[0]), port(pair[-1])
        require(a <= b, "端口范围顺序错误")
        result.append((a, b))
    merged = []
    for a, b in sorted(result):
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
        else:
            merged.append((a, b))
    return merged


def busy(proto, a, b):
    return any(
        a <= int(line.split()[3].rsplit(":", 1)[1]) <= b
        for line in out("ss", "-Hln" + proto[0]).splitlines()
    )


def chooseport(label, default, proto="tcp", old=None, exclude=()):
    while True:
        try:
            p = port(ask(label, default))
            if p not in exclude and (p == old or not busy(proto, p, p)):
                return p
            print("端口占用或冲突，请更换")
        except ValueError as e:
            print(e)


def active(name):
    return ok("systemctl", "is-active", "--quiet", name)


def get(url, dest):
    call(
        "curl",
        "-fsSL",
        "--proto",
        "=https",
        "--proto-redir",
        "=https",
        "--retry",
        "2",
        "--connect-timeout",
        "12",
        "--max-time",
        "180",
        url,
        "-o",
        dest,
    )


def extract(src, dest):
    dest = P(dest)
    dest.mkdir(parents=True, exist_ok=True)
    total = 0
    with tarfile.open(src, "r:gz") as t:
        for m in t:
            total += m.size
            require(total <= 100 * 1024**2 and len(t.members) <= 3000, "压缩包过大")
            require(
                not m.name.startswith("/") and ".." not in P(m.name).parts and "\\" not in m.name, "危险路径"
            )
            path = dest / m.name
            if m.isdir():
                path.mkdir(parents=True, exist_ok=True)
                continue
            require(m.isfile() and not path.exists(), "不支持链接或重名文件")
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as f:
                shutil.copyfileobj(t.extractfile(m), f)


def release(repo, tag="latest"):
    require(re.fullmatch(r"[\w.-]+", tag), "版本无效")
    with tempfile.TemporaryDirectory() as d:
        p = P(d) / "meta"
        get(
            f"https://api.github.com/repos/{repo}/releases/"
            + ("latest" if tag == "latest" else "tags/" + tag),
            p,
        )
        meta = json.loads(p.read_text())
        require(not meta["prerelease"] and not meta["draft"], "仅支持正式版")
        return meta


def binary(name, meta, backed_up=False):
    target = BIN / name
    require(not target.exists() or S.get(name + "Hash") == digest(target), f"{name} 非托管或已更改")
    asset = "Xray-linux-64.zip" if name == "xray" else name + "_linux_amd64.tar.gz"
    if name == "mtg":
        version = meta["tag_name"].removeprefix("v")
        require(re.fullmatch(r"2\.\d+\.\d+", version), "仅支持 mtg 2.x 稳定版")
        asset = f"mtg-{version}-linux-amd64.tar.gz"
    a = next((i for i in meta["assets"] if i["name"] == asset), None)
    require(a, "找不到 amd64 资产")
    with tempfile.TemporaryDirectory() as d:
        p = P(d) / asset
        get(a["browser_download_url"], p)
        require(a.get("digest") == "sha256:" + digest(p), "缺少 SHA256 或校验失败")
        if name == "xray":
            with zipfile.ZipFile(p) as z:
                data = z.read("xray")
        else:
            extract(p, P(d) / "unpack")
            data = next((P(d) / "unpack").rglob(name)).read_bytes()
        if not backed_up:
            snapshot(target)
        write(target, data, 0o755)
        S[name + "Hash"] = digest(target)
        S[name + "Version"] = meta["tag_name"]
        save()


def account(user):
    if ok("getent", "passwd", user):
        u = pwd.getpwnam(user)
        require(S.get("uid" + user) == u.pw_uid and u.pw_shell.endswith("/nologin"), "已有其他同名账户")
    else:
        call(
            "useradd",
            "--system",
            "--user-group",
            "-M",
            "-d",
            "/nonexistent",
            "-s",
            "/usr/sbin/nologin",
            user,
        )
        S["uid" + user] = pwd.getpwnam(user).pw_uid
        save()


def service(name, user, cmd, extra=""):
    p = UNIT / (name + ".service")
    require(
        not ok("systemctl", "cat", name) or (p.exists() and p.read_text().startswith("# xizi\n")),
        "已有其他服务 " + name,
    )
    snapshot(p)
    write(
        p,
        f"""# xizi
[Unit]
Description=xizi {name}
After=network.target
[Service]
User={user}
Group={user}
ExecStart={cmd}
Restart=on-failure
RestartSec=5
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
UMask=0077
{extra}
[Install]
WantedBy=multi-user.target
""",
        0o644,
    )
    call("systemctl", "daemon-reload")
    call("systemctl", "enable", name)
    call("systemctl", "restart", name)
    time.sleep(1)
    require(active(name), name + " 未启动")
