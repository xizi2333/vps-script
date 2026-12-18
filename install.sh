#!/usr/bin/env bash
set -euo pipefail
[[ $EUID == 0 && -d /run/systemd/system ]] || { echo '需要 root 和 systemd'; exit 1; }
. /etc/os-release
[[ $ID == debian && $VERSION_ID == 13 && $(dpkg --print-architecture) == amd64 ]] || { echo '仅支持 Debian 13 amd64'; exit 1; }
umask 077
repo=${1:-}
base=/usr/local/lib/xizi
bin=/usr/local/bin/xizi
[[ $repo =~ ^[a-zA-Z0-9_-]+/vps-script$ ]] || { echo '请传入 GitHub用户名/vps-script'; exit 1; }
if [[ -e $bin || -L $bin || -e $base ]]; then
  [[ $(readlink "$bin") == "$base/current/xizi.sh" && $(cat "$base/current/repo") == "$repo" ]] || { echo '已有其他安装，停止'; exit 1; }
fi
if ! command -v python3 >/dev/null || ! command -v curl >/dev/null || ! command -v ss >/dev/null; then
  apt-get update
  apt-get install -y python3 curl ca-certificates iproute2
fi
mkdir -p "$base" /usr/local/bin
exec 8>/run/xizi-install.lock
flock -n 8 || exit 1
get(){ curl -fsSL --proto '=https' --proto-redir '=https' --retry 2 --connect-timeout 12 --max-time 120 "$@"; }
rev=$(get "https://api.github.com/repos/$repo/commits/main" | python3 -c 'import json,sys;print(json.load(sys.stdin)["sha"])')
[[ $rev =~ ^[0-9a-f]{40}$ ]]
dir=$(mktemp -d "$base/build.XXXXXXXX")
trap 'rm -rf -- "$dir"' EXIT
for file in VERSION xizi.sh install.sh core.py host.py services.py manager.py themes.json; do
  get "https://raw.githubusercontent.com/$repo/$rev/$file" -o "$dir/$file"
  case "$file" in
    *.sh) bash -n "$dir/$file";;
    *.py) python3 -m py_compile "$dir/$file";;
  esac
done
echo "$repo" > "$dir/repo"
echo "$rev" > "$dir/rev"
chmod 700 "$dir/xizi.sh"
old=$(readlink "$base/current" || true)
ln -s "$dir" "$base/new.$$"
mv -Tf "$base/new.$$" "$base/current"
trap - EXIT
[[ -L $bin ]] || ln -s "$base/current/xizi.sh" "$bin"
if [[ $old == "$base"/build.???????? ]]; then
  prev=$(readlink "$base/previous" || true)
  ln -sfn "$old" "$base/previous"
  if [[ $prev == "$base"/build.???????? && $prev != "$old" && $prev != "$dir" ]]; then rm -rf -- "$prev"; fi
fi
echo "xizi $(cat "$dir/VERSION") 安装完成"
exec 8>&-
if [[ ${2:-} != update ]]; then exec "$bin"; fi
