#!/usr/bin/env bash
set -euo pipefail
[[ $EUID == 0 && -d /run/systemd/system ]] || { echo '需要 root 和 systemd'; exit 1; }
. /etc/os-release
[[ $ID == debian && ( $VERSION_ID == 12 || $VERSION_ID == 13 ) && $(dpkg --print-architecture) == amd64 ]] || { echo '仅支持 Debian 12/13 amd64'; exit 1; }
umask 077
repo=${1:-}
if [[ $repo == --local ]]; then
  cd "$(dirname "$(readlink -f "$0")")"
  repo=local
fi
base=/usr/local/lib/xizi
bin=/usr/local/bin/xizi
[[ $repo == local || $repo =~ ^[a-zA-Z0-9_-]+/vps-script$ ]] || { echo '请传入 GitHub用户名/vps-script'; exit 1; }
exec 8>/run/xizi-install.lock
flock -n 8 || exit 1
if [[ ${2:-} == --from-local ]]; then
  exec 9>/run/xizi.lock
  flock -n 9 || { echo '请退出 xizi 后再迁移'; exit 1; }
  [[ ! -L $base ]] || exit 1
  current=$(readlink "$base/current" || true)
  [[ $repo != local && $(readlink "$bin") == "$base/current/xizi.sh" &&
     $current =~ ^/usr/local/lib/xizi/build\.[a-zA-Z0-9]{8}$ && ! -L $current &&
     -f $current/xizi.sh && $(cat "$current/repo") == local && $(cat "$current/rev") == local ]] ||
    { echo '仅支持从标准本地安装迁移到 GitHub'; exit 1; }
elif [[ -e $bin || -L $bin || -e $base || -L $base ]]; then
  [[ $(readlink "$bin") == "$base/current/xizi.sh" && $(cat "$base/current/repo") == "$repo" ]] || { echo '已有其他安装，停止'; exit 1; }
fi
if ! command -v python3 >/dev/null || ! command -v curl >/dev/null || ! command -v ss >/dev/null; then
  apt-get update
  apt-get install -y python3 curl ca-certificates iproute2
fi
first=0
if [[ ! -d $base ]]; then first=1; fi
mkdir -p "$base" /usr/local/bin
old=$(readlink "$base/current" || true)
oldrev=$(cat "$base/current/rev" 2>/dev/null || true)
oldver=$(cat "$base/current/VERSION" 2>/dev/null || true)
dir=$(mktemp -d "$base/build.XXXXXXXX")
cleanup(){
  if [[ $(readlink "$base/current" || true) == "$dir" ]]; then return; fi
  rm -rf -- "$dir"
  if [[ $first == 1 ]]; then rmdir "$base" 2>/dev/null || true; fi
  if [[ -n $old ]]; then echo '更新未完成，当前版本未切换。' >&2; fi
}
trap cleanup EXIT
files=(VERSION xizi.sh install.sh core.py host.py services.py manager.py themes.json)
if [[ $repo == local ]]; then
  rev=local
  [[ ${1:-} == --local ]] || { echo '请重新上传完整目录，运行 bash install.sh --local'; exit 1; }
  cp "${files[@]}" "$dir/"
  cp -R websites "$dir/"
else
  echo "正在检查 GitHub main，当前版本：${oldver:-未安装或未知}"
  python3 -I -u - "$repo" "$dir" "$oldrev" "${3:-}" "${files[@]}" <<'PY'
import hashlib, json, re, subprocess, sys, time
from pathlib import Path

repo, dest, current, force, *files = sys.argv[1:]
root = Path(dest)
api = f"https://api.github.com/repos/{repo}"

def fetch(label, url, path):
    for attempt in range(4):
        result = subprocess.run(["curl", "-q", "-fsSL", "--proto", "=https", "--proto-redir", "=https",
                                 "--connect-timeout", "12", "--max-time", "120", "--max-filesize", "8388608",
                                 "-o", str(path), "-w", "%{http_code}", url], capture_output=True)
        code = result.stdout.decode("ascii", "replace")
        if not result.returncode and code == "200":
            if attempt:
                print(f"{label} 重试成功")
            return
        http = result.returncode in (0, 22)
        reason = f"HTTP {code}" if http else f"curl 错误 {result.returncode}"
        transient = code in ("408", "500", "502", "503", "504") if http else result.returncode in (6, 7, 18, 28, 52, 55, 56)
        if not transient or attempt == 3:
            hint = "请检查 GitHub 访问权限或限流，稍后再试" if code in ("403", "429") else "请检查网络或稍后重试"
            sys.exit(f"下载失败：{label}，{reason}。{hint}。")
        print(f"{label} {reason}，正在重试 ({attempt+1}/3)")
        time.sleep(2 ** attempt)

def metadata(label, endpoint):
    path = root / ".metadata"
    fetch(label, api + endpoint, path)
    try:
        return json.loads(path.read_bytes())
    except ValueError:
        sys.exit(f"{label} 响应不是有效的 JSON，请稍后重试。")

try:
    commit = metadata("GitHub 提交信息", "/commits/main")
    rev = commit["sha"]
    if not re.fullmatch("[0-9a-f]{40}", rev):
        sys.exit("GitHub 提交号无效")
    if rev == current and force != "--force":
        (root / "unchanged").touch()
        sys.exit(0)
    tree = commit["commit"]["tree"]["sha"]
    if not re.fullmatch("[0-9a-f]{40}", tree):
        sys.exit("GitHub 文件树编号无效")
    data = metadata("GitHub 文件清单", "/git/trees/" + tree)
    if data["sha"] != tree or data["truncated"]:
        sys.exit("GitHub 文件清单不完整或与提交不符")
    blobs = {item["path"]: item["sha"] for item in data["tree"] if item["type"] == "blob"}
    (root / ".metadata").unlink()
    for i, name in enumerate(files, 1):
        if name not in blobs:
            sys.exit(f"GitHub 文件清单缺少 {name}")
        path = root / name
        fetch(name, f"https://raw.githubusercontent.com/{repo}/{rev}/{name}", path)
        content = path.read_bytes()
        digest = hashlib.sha1(f"blob {len(content)}\0".encode() + content).hexdigest()
        if digest != blobs[name]:
            sys.exit(f"{name} 与目标提交不一致，已停止安装。")
        print(f"[{i}/{len(files)}] {name} 下载及校验通过")
    (root / "rev").write_text(rev + "\n")
except (KeyError, TypeError, IndexError):
    sys.exit("GitHub 提交信息或文件清单格式异常")
except OSError as exc:
    sys.exit(f"下载或写入失败：{exc}")
PY
  if [[ -f $dir/unchanged ]]; then
    trap - EXIT
    rm -rf -- "$dir"
    echo "已是最新提交 ${oldrev:0:8}，无需更新。可用 xizi update --force 重新安装。"
    if [[ ${2:-} != update ]]; then exec 8>&-; exec "$bin"; fi
    exit 0
  fi
  rev=$(cat "$dir/rev")
fi
for file in "${files[@]}"; do
  case "$file" in
    *.sh) bash -n "$dir/$file";;
    *.py) python3 -m py_compile "$dir/$file";;
  esac
done
echo '脚本语法检查通过'
echo "$repo" > "$dir/repo"
echo "$rev" > "$dir/rev"
chmod 700 "$dir/xizi.sh"
ln -s "$dir" "$base/new.$$"
mv -Tf "$base/new.$$" "$base/current"
trap - EXIT
[[ -L $bin ]] || ln -s "$base/current/xizi.sh" "$bin"
if [[ $old == "$base"/build.???????? && $rev != local && $rev == "$oldrev" ]]; then
  [[ $(readlink "$base/previous" || true) == "$old" ]] || rm -rf -- "$old"
elif [[ $old == "$base"/build.???????? ]]; then
  prev=$(readlink "$base/previous" || true)
  ln -sfn "$old" "$base/previous"
  if [[ $prev == "$base"/build.???????? && $prev != "$old" && $prev != "$dir" ]]; then rm -rf -- "$prev"; fi
fi
if [[ -n $old ]]; then
  echo "xizi 更新成功：${oldver:-未知} → $(cat "$dir/VERSION") (${rev:0:8})"
  if [[ -L $base/previous ]]; then echo '已保留回退版本。'; fi
else
  echo "xizi $(cat "$dir/VERSION") 安装完成"
fi
exec 8>&-
if [[ ${2:-} == --from-local ]]; then echo "已切换至 $repo，后续使用 xizi update"; exit 0; fi
if [[ ${2:-} != update ]]; then exec "$bin"; fi
