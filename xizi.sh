#!/usr/bin/env bash
set -u
cd "$(dirname "$(readlink -f "$0")")" || exit
umask 077
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
choose(){
  local mode=$1 title=$2 key seq i pos=0 n item digits=''
  shift 2
  local -a options=("$@") marks=()
  n=$#
  for ((i=0;i<n;i++)); do marks[i]=' '; [[ ${options[i]} == +* ]] && marks[i]=✓; done
  while :; do
    if [[ -t 0 && ${TERM:-dumb} != dumb ]]; then printf '\033[H\033[2J'; fi
    printf '\n  %s\n──────────────────────────────────\n' "$title"
    for ((i=0;i<n;i++)); do
      item=${options[i]#+}
      [[ $mode == multi ]] && item="[${marks[i]}] $item"
      if ((i==pos)); then printf ' >'; else printf '  '; fi
      printf ' %2d  %s\n' "$((i+1))" "$item"
    done
    echo '  编号 + 回车   ↑↓ 移动   0 + 回车返回（主菜单退出）'
    [[ $mode == multi ]] && echo '  空格或编号切换    A 全选   N 清空   S 继续'
    printf '  选择 > %s' "$digits"
    if [[ -t 0 && ${TERM:-dumb} != dumb ]]; then
      while :; do
        IFS= read -rsn1 key || return 1
        case $key in
          [0-9]) if (( ${#digits}<2 )); then digits+=$key; printf '%s' "$key"; fi;;
          $'\177'|$'\b')
            [[ -n $digits ]] || continue
            digits=${digits%?}; printf '\b \b';;
          '') key=$digits; digits=''; break;;
          *) digits=''; break;;
        esac
      done
      if [[ $key == $'\e' ]]; then
        IFS= read -rsn2 -t .25 seq || continue
        case $seq in '[A') pos=$(((pos+n-1)%n));; '[B') pos=$(((pos+1)%n));; esac
        continue
      fi
    else IFS= read -r key || return 1; fi
    echo
    case $key in
      0|q|Q) return 1;;
      [1-9]|1[0-9]) ((key<=n)) || continue; pos=$((key-1));;
      ''|s|S)
        if [[ $mode == multi ]]; then
          PICKS=()
          for ((i=0;i<n;i++)); do [[ ${marks[i]} == ✓ ]] && PICKS+=("$i"); done
          return 0
        fi;;
      a|A|n|N) if [[ $mode == multi ]]; then
        for ((i=0;i<n;i++)); do if [[ ${key,,} == a ]]; then marks[i]=✓; else marks[i]=' '; fi; done
      fi; continue;;
      ' ') [[ $mode == multi ]] || continue;;
      *) continue;;
    esac
    if [[ $mode != multi ]]; then RESULT=$pos; return 0; fi
    if [[ ${marks[pos]} == ✓ ]]; then marks[pos]=' '; else marks[pos]=✓; fi
  done
}
finish_menu(){
  if [[ -t 1 ]]; then
    if [[ ${TERM:-dumb} != dumb ]]; then printf '\033[2J\033[H'; else printf '\n'; fi
  fi
}
[[ ${BASH_SOURCE[0]} != "$0" ]] && return
case ${1:-} in
version) cat VERSION; exit;;
help|-h|--help) echo 'xizi [status|check|version|help|update [--force]|uninstall]'; exit;;
esac
[[ $EUID == 0 && -d /run/systemd/system ]] || { echo '请在 Debian 12/13 使用 root 运行'; exit 1; }
py(){ python3 -I -c 'import sys;sys.path.insert(0,".");import manager;manager.main()' "$@"; }
exec 9>/run/xizi.lock
if [[ ${1:-} != status && ${1:-} != check ]]; then
  flock -n 9 || { echo '已有管理操作'; exit 1; }
fi
case ${1:-} in
update)
  [[ $# == 1 || ( $# == 2 && ${2:-} == --force ) ]] || { echo '用法：xizi update [--force]'; exit 2; }
  bash install.sh "$(cat repo)" update "${2:-}"
  exit;;
status|check|uninstall) py "$1"; exit;;
'') ;;
*) exit 2;;
esac
menus=(系统信息与资源 系统更新 网络与诊断 SSH安全 UFW防火墙 网站与证书 Xray节点 Telegram代理 Beszel监控 综合健康检查 日志与磁盘 软件更新中心 脚本与卸载 新服务器引导部署)
while :; do
  title=$(py status) || exit 1
  choose one "$title" "${menus[@]}" || break
  case $RESULT in
    13)
      if py resume; then py run
      else
        choose multi 引导部署 +系统更新 +Swap +BBR +防火墙 +安全更新 +网站证书 +Xray +Beszel +日志 SSH密钥 || continue
        py plan "${PICKS[@]}"
      fi;;
    6)
      if py newnode; then
        choose multi 选择协议 '+VLESS Reality Vision' '+Hysteria2' || continue
        py nodes "${PICKS[@]}"
      else py 6; fi;;
    *) py "$RESULT";;
  esac
  rc=$?
  if [[ $rc == 11 ]]; then break; fi
  [[ -f ./manager.py ]] || break
  if [[ $rc != 10 ]]; then
    while :; do
      read -rp '0 + 回车返回主菜单 > ' reply || break 2
      [[ $reply == 0 || ! -t 0 ]] && break
    done
  fi
done
finish_menu
