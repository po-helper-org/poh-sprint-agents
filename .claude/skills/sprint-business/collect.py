"""Координатор «Собираю отчёт»: опрос PO-агентов зон по A2A — «что прошло за период» по каждому направлению.

Решение владельца 01.12.2026: в памяти PO-агента команды лежит весь актуальный контекст её направлений (дейли,
встречи, рефлексии, замечания PO), поэтому бизнес-отчёт пишется по ответам экспертов, а не по пересказу Jira.
Координатор — код, не модель: кого спросить, вопрос, ожидание, проверка ответа и запись делаются здесь;
модель работает дважды — эксперт отвечает, редактор (/sprint-business) пишет строки колоды по ответам.

- Направления команды — эпики спринта из снимка (facts) с целью и KR из карты целей sprint-goals.json.
- Эксперт — PO-агент зоны: профиль po-<slug> (или --expert slug=профиль). Один вопрос на команду со всеми её
  направлениями: содержание то же, сессий агента в разы меньше (бюджет LLM, poh-hermes-bridge ADR 0026).
- Транспорт — шлюз A2A Hermes (poh-hermes-bridge ADR 0001/0022), свой токен пира координатора: шлюз видит,
  кто спрашивает. Токен — файл (600), его кладёт установщик моста; в аргументах и выводе значения нет.
- Ответ — JSON по схеме ниже. У каждого факта — дата и источник; нарушения — один уточняющий вопрос в том же
  разговоре. Эксперт не ответил — сохраняется прошлый ответ с пометкой stale, отчёт не встаёт.
- Ответы лежат рядом с колодой: expert-answers/<slug>/<until>.json — вход редактора и след «откуда текст».
- Эксперт без агентного цикла (Direct, с 07.12.2026 — по умолчанию): память PO-агента собирает код
  (`agent-reflection memory <team>` poh-widget-call-reflection: цели, блокаторы, лента, рефлексии и замечания PO,
  кортекс, дейли по целям, релизы), модель glm-5.4 отвечает одним вызовом, уточнение — вторым в том же разговоре.
  Замер 01–07.12: A2A-сессии экспертов ~12 тыс. кредитов в неделю (память агент дочитывал инструментами); прямой
  вызов ~20–40 кредитов на команду. A2A остаётся: `collect --via a2a` или нет ключа/памяти на машине.

Только stdlib, Python 3.9+.
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path

A2A_URL = 'http://127.0.0.1:9900'
TOKEN_FILE = '~/.config/poh-sprint-report/a2a-token'
PEER = 'sprint-report'           # имя пира координатора в шлюзе (A2A_PEER_TOKENS основного профиля)
ANSWERS_DIR = 'expert-answers'
SOURCES = ('daily', 'meeting', 'release', 'reflection', 'po', 'jira')
REPLY_TIMEOUT = 900              # как у шлюза (A2A_REPLY_TIMEOUT): исследование агента — до 15 мин
DEFAULT_DAYS = 14                # спринт — две недели
DATE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
KEY = re.compile(r'\b[A-Z][A-Z0-9]{1,11}-\d{1,6}\b')

SCHEMA = """{"team": "<slug>", "directions": [{
  "epic": "<ключ эпика из списка>",
  "happened": [{"what": "что произошло — результат, а не перечень задач", "date": "ГГГГ-ММ-ДД",
                "source": "daily|meeting|release|reflection|po|jira", "ref": "id дейли или встречи, релиз, ключ — по желанию"}],
  "business_effect": "что бизнес получил или получит от этой работы — словами заказчика, одно-два предложения",
  "next": {"what": "следующий шаг", "due": "срок"},
  "risk": null или {"what": "что мешает", "need_from": "чьё решение или помощь нужна", "due": "к какому сроку"},
  "unknown": ["чего ты не знаешь по направлению"],
  "reasoning": ["шаг рассуждения: на какой факт опираешься → что из него следует для бизнеса (2–4 шага, итог — вывод из них)"]}]}"""
ZAI_BASE = 'https://api.z.ai/api/coding/paas/v4'
KEY_FILE = '~/.config/poh-widget-inbox/zai-keys'       # ключи z.ai по строке; 401/403 — следующий
MEMORY_BIN = '~/Projects/poh-widget-call-reflection/bin/agent-reflection'
MODEL = 'glm-5.4'
RATES = {'glm-5.4': (4.6, 1.1, 16.0), 'glm-5.3': (6.9, 1.7, 24.0)}   # кредиты z.ai: вход, кэш, выход на 10 000
REASONING_MAX, REASONING_LEN = 5, 240     # «Почему такой итог» на колоде: ход рассуждения эксперта


class CollectError(RuntimeError):
    pass


# ------------------------------------------------------------------ направления и вопрос

def directions(facts_team, goals_team, block_team=None):
    """Направления команды: эпики спринта с целью и KR. → [{epic, title, obj, kr, done, total, due}]."""
    goals_team, block_team = goals_team or {}, block_team or {}
    gmap, krs = goals_team.get('epics') or {}, goals_team.get('kr') or {}
    streams = block_team.get('streams') or {}
    out = []
    for e in facts_team.get('epics') or []:
        key = e.get('key')
        if not key:
            continue
        st = streams.get(key) or {}
        out.append({'epic': key, 'title': e.get('title') or '', 'obj': gmap.get(key) or st.get('obj') or '',
                    'kr': krs.get(key) or st.get('kr') or '', 'done': e.get('sprintDone'),
                    'total': e.get('sprintTotal'), 'due': e.get('due') or ''})
    return out


def question(team_name, slug, since, until, dirs, objectives=None, voice=None):
    objectives = objectives or {}
    lines = []
    for d in dirs:
        obj = d['obj'] and f"цель {d['obj']}" + (f": {objectives[d['obj']]}" if objectives.get(d['obj']) else '')
        prog = d.get('total') and f"в спринте закрыто {d['done']} из {d['total']}"
        due = d.get('due') and f"срок эпика {d['due']}"
        lines.append(f"- {d['epic']} — {d['title']}" + ''.join(f'; {x}' for x in (d['kr'], obj, prog, due) if x))
        # слой 2 (interpret.py): что говорили бизнесу раньше и замечания PO к итогу — продолжай историю, учти замечания
        for said in d.get('said') or []:
            lines.append(f"    говорили бизнесу {said['at']}: «{said['summary']}»")
        for r in d.get('remarks') or []:
            lines.append(f"    замечание PO к итогу: «{r}» — учти в business_effect")
    return f"""Координатор «Собираю отчёт» (бизнес-отчёт спринта, /sprints → «Бизнес»). Ты — эксперт зоны {team_name}.

Вопрос: что прошло за период {since} — {until} по каждому направлению твоей зоны ниже. Ответ пойдёт в отчёт для
бизнеса: «чем занималась команда для достижения целей OKR» и «какие риски есть для целей квартала».

Направления:
{chr(10).join(lines)}

Правила:
- Источники — твоя память, рефлексии (твои reflection и замечания PO к ним), дейли команды («Дейли по целям»),
  встречи, релизы. Jira не открывай: цифры у координатора есть. Других агентов не зови, в Jira и людям не пиши.
- Каждый факт — с датой и источником. Не знаешь — запиши в unknown, не выдумывай.
- business_effect — что бизнес получил или получит, словами заказчика: без ключей задач, «RC», «MR», «релиз»,
  названий технологий и дробей вида «27/37». Пример: не «кластер web закрыт (план-011)», а «сайт переведён на
  новую базу на три четверти».
- business_effect — это «Итог спринта» на слайде (docs/sprint-result-tone.md): по итогам спринта понятным для
  бизнеса языком — что сделали для направления, что изменилось для пользователя или бизнеса и на каком этапе;
  одно-два предложения, до 180 знаков; без счётчиков задач («3 из 9»), жаргона трекера (ревью, стенд, MR, QA)
  и времени по часам. Есть «говорили бизнесу раньше» — продолжи историю («было X — теперь Y»), не повторяй.
- next.what + next.due — «Дальше» на слайде: шаг для бизнеса и срок, вместе до 100 знаков.
- reasoning — как ты пришёл к business_effect: 2–4 коротких шага «факт (дата, источник) → что это значит для
  бизнеса», последний — почему итог сформулирован именно так. PO читает их на колоде во вкладке «Почему такой итог».
- risk — только реальный: что мешает (до 100 знаков), от кого нужно решение (человек или роль, до 60), к какому
  сроку (дата или день, до 30).

{_voice(voice)}Ответь ОДНИМ JSON без пояснений по схеме (все направления из списка, team = "{slug}"):
{SCHEMA}"""


def _voice(voice):
    if not voice:
        return ''
    rows = '\n'.join(f'  «{v}»' for v in voice)
    return f'Итоги, которые PO принял или написал сам, — образец тона для business_effect:\n{rows}\n\n'


def followup(problems):
    return ('Координатор «Собираю отчёт»: ответ не принят. Исправь и пришли JSON целиком заново:\n'
            + '\n'.join(f'- {p}' for p in problems))


# ------------------------------------------------------------------ разбор и проверка ответа

def extract_json(text):
    """JSON-объект из ответа агента: блок ```json …``` или от первой { до последней }."""
    text = text or ''
    m = re.search(r'```(?:json)?\s*(\{.*\})\s*```', text, re.S)
    raw = m.group(1) if m else text[text.find('{'):text.rfind('}') + 1] if '{' in text else ''
    if not raw:
        raise CollectError('в ответе нет JSON')
    try:
        doc = json.loads(raw)
    except ValueError as exc:
        raise CollectError(f'JSON не разбирается: {exc}') from exc
    if not isinstance(doc, dict):
        raise CollectError('ответ — не JSON-объект')
    return doc


def _tone(text):
    """Нарушения тона «Итога спринта» (quality.py навыка); без модуля — пусто."""
    try:
        import quality
    except ImportError:
        return []
    return quality.tone_issues(text)


def _s(v):
    return re.sub(r'\s+', ' ', str(v or '')).strip()


def validate(doc, dirs):
    """(направления по ключу эпика, проблемы). Проблема — повод для одного уточняющего вопроса."""
    want = [d['epic'] for d in dirs]
    got, problems = {}, []
    for item in doc.get('directions') or []:
        if not isinstance(item, dict):
            continue
        epic = _s(item.get('epic'))
        if epic not in want:
            problems.append(f'направления {epic or "без epic"} нет в списке — убери или укажи ключ из списка')
            continue
        happened = []
        for h in item.get('happened') or []:
            if not isinstance(h, dict) or not _s(h.get('what')):
                continue
            fact = {'what': _s(h.get('what')), 'date': _s(h.get('date')), 'source': _s(h.get('source')).lower(),
                    'ref': _s(h.get('ref'))}
            if fact['source'] not in SOURCES:
                problems.append(f'{epic}: у факта «{fact["what"][:60]}» источник не из {"|".join(SOURCES)}')
            if not DATE.match(fact['date']):
                problems.append(f'{epic}: у факта «{fact["what"][:60]}» нет даты ГГГГ-ММ-ДД')
            happened.append(fact)
        effect = _s(item.get('business_effect'))
        unknown = [_s(u) for u in item.get('unknown') or [] if _s(u)]
        if happened and not effect:
            problems.append(f'{epic}: нет business_effect — что бизнес получил или получит')
        if not happened and not unknown:
            problems.append(f'{epic}: нет ни фактов, ни unknown — если за период ничего не было, так и напиши в unknown')
        if KEY.search(effect):
            problems.append(f'{epic}: в business_effect ключ задачи — опиши суть словами')
        for frag, why in _tone(effect):
            if not KEY.search(frag):
                problems.append(f'{epic}: business_effect «{frag}» — {why}')
        if len(effect) > 180:
            problems.append(f'{epic}: business_effect длиннее 180 знаков ({len(effect)}) — на слайд не влезет')
        nxt = item.get('next') if isinstance(item.get('next'), dict) else {}
        risk = item.get('risk') if isinstance(item.get('risk'), dict) else None
        nxt_line = _s(nxt.get('what')) + (f" — до {_s(nxt.get('due'))}" if _s(nxt.get('due')) else '')
        if len(nxt_line) > 100:
            problems.append(f'{epic}: next.what и next.due вместе длиннее 100 знаков ({len(nxt_line)})')
        if risk is not None:
            risk = {'what': _s(risk.get('what')), 'need_from': _s(risk.get('need_from')), 'due': _s(risk.get('due'))}
            if not risk['what']:
                risk = None
            elif not risk['need_from'] or not risk['due']:
                problems.append(f'{epic}: у риска нет «от кого нужно решение» или «к какому сроку»')
        reasoning = [_s(r)[:REASONING_LEN] for r in item.get('reasoning') or [] if isinstance(r, str) and _s(r)]
        got[epic] = {'epic': epic, 'happened': happened, 'business_effect': effect,
                     'next': {'what': _s(nxt.get('what')), 'due': _s(nxt.get('due'))}, 'risk': risk,
                     'unknown': unknown, 'reasoning': reasoning[:REASONING_MAX]}
    missing = [e for e in want if e not in got]
    if missing:
        problems.append(f'нет ответа по направлениям: {", ".join(missing)}')
    return got, problems


# ------------------------------------------------------------------ транспорт A2A

class A2A:
    """Клиент A2A v1.0 шлюза Hermes (тот же протокол, что у моста poh-hermes-bridge bridge/a2a.py)."""

    def __init__(self, url, token, sleep=time.sleep):
        self.url, self.token, self.sleep, self._id = url.rstrip('/'), token, sleep, 0

    def _call(self, agent, method, params, timeout):
        self._id += 1
        body = json.dumps({'jsonrpc': '2.0', 'id': self._id, 'method': method, 'params': params}, ensure_ascii=False)
        req = urllib.request.Request(f'{self.url}/{agent}/', data=body.encode('utf-8'), method='POST', headers={
            'Content-Type': 'application/json', 'A2A-Version': '1.0', 'Authorization': f'Bearer {self.token}'})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode('utf-8', errors='replace'))
        except urllib.error.HTTPError as exc:
            raise CollectError(f'A2A {agent}: HTTP {exc.code} {exc.reason}') from exc
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as exc:
            raise CollectError(f'A2A {agent}: {getattr(exc, "reason", exc)}') from exc
        except ValueError as exc:
            raise CollectError(f'A2A {agent}: ответ не JSON') from exc
        if not isinstance(data, dict) or 'error' in data:
            raise CollectError(f'A2A {agent}: {json.dumps((data or {}).get("error"), ensure_ascii=False)[:200]}')
        task = (data.get('result') or {})
        task = task.get('task', task)
        status = task.get('status') or {}
        state = str(status.get('state', '')).replace('TASK_STATE_', '').lower()
        parts = [p for a in task.get('artifacts') or [] for p in a.get('parts') or []] or \
            ((status.get('message') or {}).get('parts') or [])
        text = '\n'.join(p['text'] for p in parts if isinstance(p, dict) and isinstance(p.get('text'), str)).strip()
        return state, text, str(task.get('contextId') or ''), str(task.get('id') or '')

    def ask(self, agent, message, context_id=None, timeout=REPLY_TIMEOUT):
        """Вопрос агенту; ждёт ответа до timeout (поручение в работе — опрос GetTask). → (текст, context_id)."""
        msg = {'messageId': uuid.uuid4().hex, 'role': 'ROLE_USER', 'parts': [{'text': message}]}
        if context_id:
            msg['contextId'] = context_id
        deadline = time.monotonic() + timeout
        state, text, ctx, task_id = self._call(agent, 'SendMessage', {'message': msg}, timeout)
        while state in ('working', 'submitted') and time.monotonic() < deadline:
            self.sleep(10)
            state, text, ctx2, _ = self._call(agent, 'GetTask', {'id': task_id}, 60)
            ctx = ctx2 or ctx
        if state != 'completed':
            raise CollectError(f'{agent}: поручение в состоянии {state or "?"}{": " + text[:200] if text else ""}')
        return text, ctx or context_id


EXPERT_SYSTEM = """Ты — {agent}, PO-агент зоны {team}: эксперт по её направлениям. Ниже — твоя память на сегодня,
собранная кодом из тех же источников, что ты читаешь утром: цели и бизнес-колода с правками PO, блокаторы и риски,
лента команды и рефлексии созвонов, твоя прошлая рефлексия и замечания PO к ней, кортекс, дейли по целям, релизы.
Инструментов нет: отвечай только по этой памяти и по вопросу координатора; чего в ней нет — в unknown.

{memory}"""


def memory_cli(team, timeout=120):
    """Память PO-агента зоны: `agent-reflection memory <team>` (только чтение). → markdown."""
    exe = Path(os.path.expanduser(os.environ.get('POH_AGENT_REFLECTION') or MEMORY_BIN))
    if not exe.is_file():
        raise CollectError(f'нет {exe} — память агента не собрать')
    try:
        proc = subprocess.run([sys.executable, str(exe), 'memory', team], capture_output=True, text=True,
                              timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CollectError(f'память {team}: {exc}') from exc
    if proc.returncode != 0 or not proc.stdout.strip():
        raise CollectError(f'память {team}: код {proc.returncode} {(proc.stderr or "").strip()[-200:]}')
    return proc.stdout


def key_file(path=None):
    return Path(os.path.expanduser(path or os.environ.get('POH_ZAI_KEY_FILE') or KEY_FILE))


def credits(model, usage):
    k_in, k_cache, k_out = RATES.get(model, RATES['glm-5.3'])
    cache = ((usage or {}).get('prompt_tokens_details') or {}).get('cached_tokens') or 0
    inp = ((usage or {}).get('prompt_tokens') or 0) - cache
    return round((inp * k_in + cache * k_cache + ((usage or {}).get('completion_tokens') or 0) * k_out) / 10_000, 1)


class Direct:
    """Эксперт без агентного цикла: память PO-агента + вызов модели z.ai. Интерфейс как у A2A: ask → (текст, ctx).

    Разговор (context_id) живёт в памяти процесса: уточняющий вопрос идёт вторым сообщением того же разговора."""
    name = 'direct'

    def __init__(self, keys, base=ZAI_BASE, model=MODEL, memory=memory_cli, max_tokens=12000, timeout=300):
        self.keys, self.base, self.model, self.memory = list(keys), base.rstrip('/'), model, memory
        self.max_tokens, self.timeout = max_tokens, timeout
        self.convs, self.spent = {}, {}

    @classmethod
    def from_files(cls, keys_path=None, **kw):
        try:
            keys = [k.strip() for k in key_file(keys_path).read_text(encoding='utf-8').splitlines() if k.strip()]
        except OSError:
            keys = []
        if not keys:
            raise CollectError(f'нет ключей z.ai ({key_file(keys_path)})')
        return cls(keys, **kw)

    def _post(self, messages, timeout):
        body = json.dumps({'model': self.model, 'messages': messages, 'temperature': 0.2,
                           'max_tokens': self.max_tokens, 'thinking': {'type': 'disabled'}}, ensure_ascii=False)
        last = ''
        for key in self.keys:
            req = urllib.request.Request(f'{self.base}/chat/completions', data=body.encode('utf-8'), method='POST',
                                         headers={'Content-Type': 'application/json', 'Authorization': f'Bearer {key}'})
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    data = json.loads(resp.read().decode('utf-8', errors='replace'))
            except urllib.error.HTTPError as exc:
                last = f'HTTP {exc.code} {exc.read()[:200].decode("utf-8", "replace")}'
                if exc.code in (401, 403):
                    continue
                raise CollectError(f'модель: {last}') from exc
            except (urllib.error.URLError, ConnectionError, TimeoutError, OSError, ValueError) as exc:
                raise CollectError(f'модель: {getattr(exc, "reason", exc)}') from exc
            choice = (data.get('choices') or [{}])[0]
            if choice.get('finish_reason') == 'length':
                raise CollectError(f'модель: ответ обрезан на {self.max_tokens} токенах')
            return str((choice.get('message') or {}).get('content') or '').strip(), data.get('usage') or {}
        raise CollectError(f'модель: ни один ключ не подошёл ({last})')

    def ask(self, agent, message, context_id=None, timeout=REPLY_TIMEOUT):
        ctx = context_id or uuid.uuid4().hex
        msgs = self.convs.get(ctx)
        if msgs is None:
            team = agent[3:] if agent.startswith('po-') else agent
            msgs = [{'role': 'system', 'content': EXPERT_SYSTEM.format(agent=agent, team=team,
                                                                      memory=self.memory(team))}]
        msgs = msgs + [{'role': 'user', 'content': message}]
        text, usage = self._post(msgs, min(timeout, self.timeout))
        self.convs[ctx] = msgs + [{'role': 'assistant', 'content': text}]
        self.spent[ctx] = round(self.spent.get(ctx, 0) + credits(self.model, usage), 1)
        return text, ctx


def client_for(via='auto', a2a_url=None, token_file=None, keys_path=None):
    """Эксперт: direct (память + модель), a2a (сессия PO-агента) или auto — direct, если есть ключ и память."""
    if via in ('auto', 'direct'):
        exe = Path(os.path.expanduser(os.environ.get('POH_AGENT_REFLECTION') or MEMORY_BIN))
        if via == 'direct' or (key_file(keys_path).is_file() and exe.is_file()):
            if not exe.is_file():
                raise CollectError(f'нет {exe} — память агента не собрать')
            return Direct.from_files(keys_path)
    return A2A(a2a_url or os.environ.get('POH_A2A_URL') or A2A_URL, load_token(token_file))


def load_token(path=None):
    p = Path(os.path.expanduser(path or os.environ.get('POH_SPRINT_REPORT_A2A_TOKEN_FILE') or TOKEN_FILE))
    try:
        token = p.read_text(encoding='utf-8').strip()
    except OSError:
        token = ''
    if not token:
        raise CollectError(f'нет токена пира «{PEER}» ({p}): его кладёт установщик poh-hermes-bridge '
                           f'(deploy/install-server.py), затем рестарт шлюза')
    return token


# ------------------------------------------------------------------ хранение

def answers_dir(business_data):
    return Path(business_data).parent / ANSWERS_DIR


def latest(business_data, slug, before=None):
    """Последний сохранённый ответ команды (до даты before, если задана) или None."""
    d = answers_dir(business_data) / slug
    files = sorted(p for p in d.glob('????-??-??.json') if not before or p.stem < before) if d.is_dir() else []
    for p in reversed(files):
        try:
            return json.loads(p.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
    return None


def save(business_data, slug, doc):
    d = answers_dir(business_data) / slug
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{doc['until']}.json"
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    tmp.replace(path)
    return path


def period(business_data, slug, since=None, until=None, today=None):
    """Период вопроса: с прошлого ответа (или две недели назад) по сегодня."""
    until = until or (today or date.today()).isoformat()
    if not since:
        prev = latest(business_data, slug, before=until)
        since = (prev or {}).get('until') or (datetime.fromisoformat(until) - timedelta(days=DEFAULT_DAYS)).date().isoformat()
    return since, until


# ------------------------------------------------------------------ опрос

def collect_team(client, business_data, team, dirs, profile, since, until, objectives=None, now=None):
    """Опросить эксперта зоны и сохранить ответ. → документ ответа (status ok | partial | no_answer)."""
    now = now or datetime.now().astimezone().isoformat(timespec='seconds')
    doc = {'version': 1, 'team': team['slug'], 'expert': profile, 'peer': PEER, 'since': since, 'until': until,
           'askedAt': now, 'dataHash': team.get('dataHash'), 'directions': {}, 'problems': [], 'attempts': 0}
    if not dirs:
        doc['status'] = 'no_directions'
        return doc
    q = question(team.get('team') or team['slug'], team['slug'], since, until, dirs, objectives, team.get('voice'))
    # что координатор дал эксперту — колода показывает это во вкладке «Почему такой итог»
    doc['asked'] = {d['epic']: {k: d.get(k) for k in ('title', 'obj', 'kr', 'done', 'total', 'due', 'said', 'remarks')
                                if d.get(k) not in (None, '', [])} for d in dirs}
    if team.get('voice'):
        doc['voice'] = list(team['voice'])
    ctx = f'ctx-sprint-report-{team["slug"]}-{until}'
    try:
        text, ctx = client.ask(profile, q, ctx)
        doc['attempts'] = 1
        try:
            got, problems = validate(extract_json(text), dirs)
        except CollectError as exc:
            got, problems = {}, [str(exc)]
        if problems:
            doc['clarified'] = list(problems)     # уточняющий вопрос координатора — тоже часть контекста итога
            text, ctx = client.ask(profile, followup(problems), ctx)
            doc['attempts'] = 2
            try:
                got2, problems = validate(extract_json(text), dirs)
                got = got2 or got
            except CollectError as exc:
                problems = [str(exc)]
        if getattr(client, 'spent', None) is not None:
            doc['via'], doc['credits'] = client.name, client.spent.get(ctx)
        doc.update(directions=got, problems=problems, contextId=ctx,
                   status='ok' if not problems else ('partial' if got else 'no_answer'))
    except CollectError as exc:
        doc.update(status='no_answer', problems=[str(exc)])
    if doc['status'] == 'no_answer':
        prev = latest(business_data, team['slug'], before=until)
        if prev and prev.get('directions'):
            doc['directions'] = {k: dict(v, stale=prev.get('until')) for k, v in prev['directions'].items()}
            doc['staleFrom'] = prev.get('until')
    doc['path'] = str(save(business_data, team['slug'], doc))
    return doc


def collect(client, business_data, jobs, workers=4):
    """jobs: [(team, dirs, profile, since, until, objectives)] — эксперты отвечают параллельно."""
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(jobs) or 1))) as pool:
        futs = [pool.submit(collect_team, client, business_data, *job) for job in jobs]
        return [f.result() for f in futs]


def summary(doc):
    n, status = len(doc.get('directions') or {}), doc.get('status')
    line = f"{doc['team']}: {status} · эксперт {doc['expert']} · направлений {n} · {doc['since']} — {doc['until']}"
    if doc.get('via'):
        line += f" · {doc['via']}, кредитов {doc.get('credits')}"
    if doc.get('staleFrom'):
        line += f' · взят прошлый ответ от {doc["staleFrom"]}'
    for p in (doc.get('problems') or [])[:5]:
        line += f'\n    ✗ {p}'
    return line
