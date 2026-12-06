#!/usr/bin/env bash
# Навык quarter-risks и задача cron «тексты рисков квартала» в Hermes-профилях PO-агентов.
#
#   hermes/install-quarter-risks.sh [--check | --remove | --replace] [профиль:команда:"cron" …]
#
# Без аргументов — строки из hermes/quarter-risks.specs (не в git; образец — quarter-risks.specs.example):
# агенты команд по понедельникам в 09:00 / 09:15 / 09:30
# (после сбора эпиков квартала таймером виджета в 08:45, до синка с CPO; агенты идут по очереди —
# одновременная запись в quarter-risks.json всё равно защищена замком quarter.py put).
# Навык ставится копией (install -m 644) в ~/.hermes/profiles/<профиль>/skills/quarter-risks/ с подставленными
# командой и путями; задача cron — `hermes -p <профиль> cron create` (уже есть — пропуск, --replace — пересоздать).
# Запись в Jira, сообщения людям и ✅ PO навык не делает. Повторный запуск безопасен.
#
# Пути — переменными окружения:
#   AGENTS_DIR   клон poh-sprint-agents                 (по умолчанию ~/Projects/poh-sprint-agents)
#   WIDGET_CONFIG настройки виджета poh-widget-sprint-business — из них умолчания REPORTS_DIR и CONFIG
#                (по умолчанию ~/.config/poh-widget-sprint-business/config.json: observe_workspace, workspace)
#   REPORTS_DIR  reports снимка PO-Sprint-observe       (<observe_workspace>/reports; нет настроек —
#                ~/Projects/poh-widget-sprint-observe/workspace/reports)
#   CONFIG       sprint-report.config.toml колоды       (<workspace>/sprint-report.config.toml; нет настроек —
#                $WIDGET_DIR/workspace/sprint-report.config.toml)
#   WIDGET_DIR   клон poh-widget-sprint-business       (по умолчанию ~/Projects/poh-widget-sprint-business)
#   PAGE_URL     адрес страницы для ответа агента       (по умолчанию /business/risks)
#   HERMES_HOME  каталог Hermes                         (по умолчанию ~/.hermes)
#   HERMES       команда hermes                         (по умолчанию hermes из PATH)
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AGENTS_DIR="${AGENTS_DIR:-$HOME/Projects/poh-sprint-agents}"
WIDGET_DIR="${WIDGET_DIR:-$HOME/Projects/poh-widget-sprint-business}"
WIDGET_CONFIG="${WIDGET_CONFIG:-$HOME/.config/poh-widget-sprint-business/config.json}"
widget_path() { # ключ настроек виджета → путь (или пусто): на сервере данные не в клоне, а в ~/.local/share
  python3 - "$WIDGET_CONFIG" "$1" <<'PY'
import json, os, sys
try:
    v = json.load(open(sys.argv[1], encoding='utf-8')).get(sys.argv[2]) or ''
except (OSError, ValueError):
    v = ''
print(os.path.expanduser(v) if isinstance(v, str) else '')
PY
}
OBS_WS="$(widget_path observe_workspace)"
BIZ_WS="$(widget_path workspace)"
REPORTS_DIR="${REPORTS_DIR:-${OBS_WS:+$OBS_WS/reports}}"
REPORTS_DIR="${REPORTS_DIR:-$HOME/Projects/poh-widget-sprint-observe/workspace/reports}"
CONFIG="${CONFIG:-${BIZ_WS:+$BIZ_WS/sprint-report.config.toml}}"
CONFIG="${CONFIG:-$WIDGET_DIR/workspace/sprint-report.config.toml}"
PAGE_URL="${PAGE_URL:-/business/risks}"
HERMES_HOME="${HERMES_HOME:-$HOME/.hermes}"
HERMES="${HERMES:-hermes}"
TEMPLATE="$HERE/quarter-risks/SKILL.md"

MODE=install
case "${1:-}" in --check|--remove|--replace) MODE="${1#--}"; shift ;; esac
SPECS=("$@")
CONF="$HERE/quarter-risks.specs"
if [ ${#SPECS[@]} -eq 0 ]; then
  [ -f "$CONF" ] || { echo "✗ нет $CONF — скопируй $CONF.example и впиши профили или передай профиль:команда:\"cron\" аргументами" >&2; exit 2; }
  while IFS= read -r line || [ -n "$line" ]; do case "$line" in ''|'#'*) ;; *) SPECS+=("$line") ;; esac; done <"$CONF"
  [ ${#SPECS[@]} -gt 0 ] || { echo "✗ в $CONF нет ни одной строки профиль:команда:cron" >&2; exit 2; }
fi

job_id() { # профиль имя → id задачи cron с этим именем (или пусто)
  python3 - "$HERMES_HOME/profiles/$1/cron/jobs.json" "$2" <<'PY'
import json, sys
try:
    doc = json.load(open(sys.argv[1], encoding='utf-8'))
except (OSError, ValueError):
    sys.exit(0)
jobs = doc.get('jobs', []) if isinstance(doc, dict) else doc
print(next((j.get('id') or '' for j in jobs if isinstance(j, dict) and j.get('name') == sys.argv[2]), ''))
PY
}

team_name() { # команда → имя из sprint-goals.json (или заглавными)
  python3 - "$REPORTS_DIR/sprint-goals.json" "$1" <<'PY'
import json, sys
try:
    t = json.load(open(sys.argv[1], encoding='utf-8'))['teams'][sys.argv[2]]
    print(t.get('name') or sys.argv[2].upper())
except (OSError, ValueError, KeyError):
    print(sys.argv[2].upper())
PY
}

prompt_for() { # профиль команда
  cat <<EOF
Риски квартала для синка PO с CPO, команда $2. Навык quarter-risks в профиле — пройди его шаги 1–7 целиком.
Коротко: quarter.py facts --team $2 → по каждой 🔴/🟡 инициативе и кандидату сверка с Jira ТОЛЬКО ЧТЕНИЕМ (jira_get_issue/jira_search) → черновик → quarter.py put --team $2 --author $1 → python3 -m business risks --no-fetch.
Оценку PO (override) не ставь, ✅ не ставь, в Jira и людям не пиши. Ответ — 2–4 строки: что предлагаешь поднять CPO и ссылка на страницу.
EOF
}

fail=0
for spec in "${SPECS[@]}"; do
  IFS=: read -r profile team schedule <<<"$spec"
  pdir="$HERMES_HOME/profiles/$profile"
  skill="$pdir/skills/quarter-risks/SKILL.md"
  name="quarter-risks-$team"
  if [ ! -d "$pdir" ]; then echo "✗ $profile: нет профиля $pdir"; fail=1; continue; fi
  id="$(job_id "$profile" "$name")"
  case "$MODE" in
    check)
      [ -f "$skill" ] && grep -q -- "--team $team " "$skill" && s="навык ✓" || { s="навыка нет"; fail=1; }
      [ -f "$skill" ] && ! grep -q "skills/team-pulse/SKILL.md" "$skill" && { s="навык устарел (нет team-pulse) — переустановить без ключей"; fail=1; }
      [ -n "$id" ] && c="cron $name ✓ ($id)" || { c="cron $name нет"; fail=1; }
      echo "$profile: $s, $c"
      ;;
    remove)
      if [ -n "$id" ]; then "$HERMES" -p "$profile" cron remove "$id" >/dev/null; echo "$profile: cron $name снят"; fi
      if [ -f "$skill" ]; then rm -f "$skill"; rmdir "$(dirname "$skill")" 2>/dev/null || true; fi
      echo "$profile: навык снят"
      ;;
    install|replace)
      tmp="$(mktemp)"
      python3 - "$TEMPLATE" "$tmp" TEAM_NAME="$(team_name "$team")" TEAM="$team" PROFILE="$profile" \
        AGENTS="$AGENTS_DIR" REPORTS="$REPORTS_DIR" WIDGET="$WIDGET_DIR" PAGE_URL="$PAGE_URL" CONFIG="$CONFIG" \
        PULSE="$pdir/skills/team-pulse" <<'PY'
import sys
text = open(sys.argv[1], encoding='utf-8').read()
for pair in sys.argv[3:]:
    k, v = pair.split('=', 1)
    text = text.replace('{{' + k + '}}', v)
assert '{{' not in text, 'в шаблоне осталась подстановка'
open(sys.argv[2], 'w', encoding='utf-8').write(text)
PY
      install -d -m 755 "$(dirname "$skill")"
      install -m 644 "$tmp" "$skill"; rm -f "$tmp"
      echo "$profile: навык → $skill"
      if [ -n "$id" ] && [ "$MODE" = install ]; then
        echo "$profile: cron $name уже есть ($id) — пропуск (--replace — пересоздать)"; continue
      fi
      if [ -n "$id" ]; then  # не снялся — set -e остановит до create: двух задач не будет
        "$HERMES" -p "$profile" cron remove "$id" >/dev/null; echo "$profile: старый cron $name снят"
      fi
      "$HERMES" -p "$profile" cron create "$schedule" "$(prompt_for "$profile" "$team")" \
        --name "$name" --skill quarter-risks --deliver local \
        --workdir "$AGENTS_DIR/.claude/skills/sprint-business" >/dev/null
      id="$(job_id "$profile" "$name")"
      [ -n "$id" ] && echo "$profile: cron $name «$schedule» ✓ ($id)" || { echo "✗ $profile: cron $name не появился"; fail=1; }
      ;;
  esac
done
exit $fail
