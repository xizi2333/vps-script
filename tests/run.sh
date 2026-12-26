#!/usr/bin/env bash
set -eo pipefail
cd "$(dirname "$0")/.."
bash -n xizi.sh
bash -n install.sh
python3 -B tests/test.py
python3 -B tests/network.py
python3 -B tests/cdn.py
python3 -B tests/migration.py
python3 -B tests/maintenance.py
python3 -B tests/terminal.py
bash xizi.sh help
source ./xizi.sh
choose multi title +a b +c <<< $'n\n2\ns' >/dev/null
[[ ${PICKS[*]} == 1 ]]
choose one title a b c <<< 3 >/dev/null
[[ $RESULT == 2 ]]
echo 'menu OK'
