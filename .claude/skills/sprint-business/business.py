#!/usr/bin/env python3
"""Бизнес-отчёт «ФАКТ | спринт»: детерминированная обвязка навыка sprint-business.

Данные — тот же снимок, что у отчёта PO (runner actual-sprint собирает их скриптом,
без модели). Страница и генерация — свои: агент пишет бизнес-блок, скрипт держит его
в рамках и собирает sprint-business.html.

    business.py facts [--team slug]          факты из снимка (те же, что у sprint-insights)
    business.py check [--file путь]          схема, хеш данных, эпики и истории, длины, числа
    business.py apply [--file путь]          check, новый слой в истории блока, затем render
        --draft черновик                     блок — из черновика, история и итог — у основного блока
                                             (--file или business_data): так пишет правки PO виджет колоды
    business.py history [--file путь]        версии блока: кто, когда, сколько полей поменял
    business.py render [--output путь]       sprint-business.html из снимка, без JIRA
    business.py risk-todo [--team slug]      строки «Рисков и проблем» без свежего комментария агента
    business.py risk-put --team slug --author кто --file черновик   комментарии к ним (risk_notes.py)
    business.py collect [--team slug] [--dry-run] [--via auto|direct|a2a]   координатор «Собираю отчёт»: эксперты зон —
                                             «что прошло за период» по каждому направлению (collect.py)
    business.py answers --team slug          последние ответы экспертов — вход редактора колоды

Коды выхода: 0 — успех, 1 — блок не принят, 2 — нет конфига или снимка.
"""
import argparse
import fcntl
import os
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'sprint-insights'))
import insights as ins  # noqa: E402  факты, конфиг и проверка чисел — общие с sprint-insights

import build as build_mod  # noqa: E402
import buckets as buckets_mod  # noqa: E402
import schema as schema_mod  # noqa: E402
import validate as validate_mod  # noqa: E402
import risk_notes as notes_mod  # noqa: E402
import layers as layers_mod  # noqa: E402
import quality as quality_mod  # noqa: E402
import interpret as interp_mod  # noqa: E402

SCHEMA_PATH = HERE / 'contract' / 'business.schema.json'
TEMPLATE_PATH = HERE / 'resources' / 'business_template.html'
EXIT_OK, EXIT_ERROR, EXIT_CONFIG = ins.EXIT_OK, ins.EXIT_ERROR, ins.EXIT_CONFIG
# поле → предел длины: слайд не резиновый
LIMITS = {'objective': 100, 'kr': 120, 'promise': 160, 'shown': 160, 'done': 140, 'next': 100, 'blocker': 120,
          'stream_done': 180, 'stream_next': 100, 'stream_blocker': 140,
          'affected': 80, 'before': 120, 'after': 120, 'outcome': 200, 'what': 120, 'title': 80, 'text': 280,
          'plan_title': 80, 'plan_text': 160, 'escalate': 60, 'escalation': 60, 'roadmap_title': 80}
# ключ строки «Вне эпиков» в streams: истории спринта без эпика (как в шаблоне страницы)
NO_EPIC = 'no-epic'


class BusinessError(ins.InsightsError):
    pass


# ------------------------------------------------------------------ проверка

def check(doc, teams):
    """(ошибки, предупреждения). Ошибка — блок на страницу не пускаем."""
    errors, warnings = [], []
    root = schema_mod.load_schema(SCHEMA_PATH)
    for err in schema_mod.validate(doc, root, root):
        errors.append(f'схема: {err.path}: {err.message}')
    if errors:
        return errors, warnings
    by_slug = {t['slug']: t for t in teams}
    rules = buckets_mod.load()
    for slug, entry in doc['teams'].items():
        team = by_slug.get(slug)
        if team is None:
            errors.append(f'[{slug}] такой команды нет в снимке; есть: {", ".join(by_slug)}')
            continue
        if entry['dataHash'] != build_mod.team_digest(team):
            # не ошибка: observe пересобирает снимок несколько раз в день, а цели и формулировки
            # от этого не устаревают; ключи и числа ниже сверяются с текущим снимком
            warnings.append(f'[{slug}] блок написан по прошлому снимку (dataHash другой) — '
                            f'проверьте тексты по свежим фактам: business.py facts')
        allowed = ins._numbers(ins.team_facts(team, rules), set())
        check_team(slug, entry, team, ins.team_keys(team), allowed, errors, warnings)
    return errors, warnings


def check_team(slug, biz, team, keys, allowed, errors, warnings):
    """Бизнес-блок презентации: KR — эпики команды, строки — истории её спринта, цели —
    из списка objectives, длины — под слайд, ключи задач — из данных. Числа сверяются с
    фактами там, где они из данных (строки, Sprint Goal); цели OKR, риски и договорённости
    приходят из документов PO — их числа с фактами спринта не сверить.

    Стрим (kind=stream) — раздел без Jira-операций: цели, «Открытые ожидания», риски и
    roadmap приходят целиком из блока (пишет профиль-наблюдатель), числовых сверок нет —
    проверки только формы и длин."""
    if biz.get('kind') == 'stream':
        return check_stream(slug, biz, errors, warnings)
    epics = {e['epicKey'] for e in team['epics'] if e.get('epicKey')}
    no_epic = any(not e.get('epicKey') and e['stories'] for e in team['epics'])
    stories = {st['key'] for e in team['epics'] for st in e['stories']}
    objectives = biz.get('objectives', {})
    texts = [(f'objectives.{k}', v, LIMITS['objective'], False) for k, v in objectives.items()]
    for key, st in biz.get('streams', {}).items():
        if key == NO_EPIC:
            if not no_epic:
                errors.append(f'[{slug}] streams.{NO_EPIC}: историй без эпика в спринте нет')
            if 'obj' in st or 'kr' in st:
                errors.append(f'[{slug}] streams.{NO_EPIC}: у строки «Вне эпиков» нет цели и KR — только done/next/blocker')
        elif key not in epics:
            errors.append(f'[{slug}] streams: эпика {key} нет в спринте команды; есть: {", ".join(sorted(epics))}')
        if 'obj' in st and st['obj'] not in objectives:
            warnings.append(f'[{slug}] streams.{key}: цели {st["obj"]} нет в objectives — заголовок слайда будет без названия')
        texts += [(f'streams.{key}.kr', st['kr'], LIMITS['kr'], False)] if 'kr' in st else []
        texts += [(f'streams.{key}.{f}', st[f], LIMITS[f], True) for f in ('promise', 'shown') if f in st]
        texts += [(f'streams.{key}.{f}', st[f], LIMITS['stream_' + f], True) for f in ('done', 'next', 'blocker') if f in st]
    for key, row in biz.get('rows', {}).items():
        if key not in stories:
            errors.append(f'[{slug}] rows: истории {key} нет в спринте команды')
        texts += [(f'rows.{key}.{f}', row[f], LIMITS[f], True) for f in ('done', 'next', 'blocker') if f in row]
        texts += [(f'rows.{key}.escalate', row['escalate'], LIMITS['escalate'], False)] if 'escalate' in row else []
    for key in biz.get('hide', []):
        if key not in stories:
            errors.append(f'[{slug}] hide: задачи {key} нет в спринте команды')
    texts += [('escalation', biz['escalation'], LIMITS['escalation'], False)] if 'escalation' in biz else []
    for i, c in enumerate(biz.get('changes', []), 1):
        texts += [(f'changes #{i}.{f}', c[f], LIMITS[f], False) for f in ('affected', 'before', 'after', 'outcome') if f in c]
    texts += [(f'demo #{i}', d['what'], LIMITS['what'], False) for i, d in enumerate(biz.get('demo', []), 1)]
    for i, r in enumerate(biz.get('risks', []), 1):
        texts += [(f'risks #{i}.title', r['title'], LIMITS['title'], False),
                  (f'risks #{i}.text', r['text'], LIMITS['text'], False)]
    for i, r in enumerate(biz.get('roadmap', {}).get('rows', []), 1):
        if 'epic' in r and r['epic'] not in epics:
            errors.append(f'[{slug}] roadmap #{i}: эпика {r["epic"]} нет в данных команды; есть: {", ".join(sorted(epics))}')
        if 'epic' not in r and 'title' not in r:
            errors.append(f'[{slug}] roadmap #{i}: нужен epic (эпик команды) или title (своя строка)')
        if 'obj' in r and r['obj'] not in objectives:
            warnings.append(f'[{slug}] roadmap #{i}: цели {r["obj"]} нет в objectives')
        texts += [(f'roadmap #{i}.title', r['title'], LIMITS['roadmap_title'], False)] if 'title' in r else []
    for col, cards in biz.get('plans', {}).items():
        for i, c in enumerate(cards, 1):
            texts += [(f'plans.{col} #{i}.title', c['title'], LIMITS['plan_title'], True)]
            texts += [(f'plans.{col} #{i}.text', c['text'], LIMITS['plan_text'], True)] if 'text' in c else []
            for key in c.get('keys', []):
                if key not in keys:
                    errors.append(f'[{slug}] plans.{col} #{i}: задачи {key} нет в данных команды')
    for where, text, limit, numbers in texts:
        where = f'[{slug}] {where}'
        if len(text) > limit:
            errors.append(f'{where}: длиннее {limit} знаков ({len(text)}) — на слайд не влезет')
        for key in sorted(set(ins.KEY_RE.findall(text))):
            if key not in keys:
                errors.append(f'{where}: задачи {key} нет в данных команды')
        for raw, num in (ins.text_numbers(text) if numbers else ()):
            small = num.isdigit() and int(num) <= ins.FREE_INTS
            if not small and num not in allowed:
                warnings.append(f'{where}: числа {raw} нет в фактах — проверьте, откуда оно')
    from_okr = objectives or any('kr' in st for st in biz.get('streams', {}).values()) or biz.get('risks') or biz.get('roadmap')
    if from_okr and not biz.get('goalsSource'):
        warnings.append(f'[{slug}] цели OKR и риски без goalsSource — укажите, откуда они (OKR, roadmap, со слов PO)')


# лимиты полей «Открытых ожиданий» и стрим-строк: слайд не резиновый, числа — из блока
STREAM_LIMITS = {'objective': 100, 'kr': 120, 'stream_done': 180, 'stream_next': 100,
                 'stream_blocker': 140, 'meta': 80, 'what': 160, 'age': 60}


def check_stream(slug, biz, errors, warnings):
    """Стрим (kind=stream) в бизнес-блоке: формы общие (схема уже прошла), здесь — длины
    и обязательный состав. Числа из данных не сверяются: у стрима нет Jira-фактов, всё
    содержимое пишет профиль-наблюдатель по своим дайджестам."""
    objectives = biz.get('objectives', {})
    texts = [(f'objectives.{k}', v, STREAM_LIMITS['objective'], False) for k, v in objectives.items()]
    for key, st in biz.get('streams', {}).items():
        if 'obj' in st and st['obj'] not in objectives:
            warnings.append(f'[{slug}] streams.{key}: цели {st["obj"]} нет в objectives — заголовок слайда будет без названия')
        texts += [(f'streams.{key}.kr', st['kr'], STREAM_LIMITS['kr'], False)] if 'kr' in st else []
        for f in ('done', 'next', 'blocker'):
            if f in st:
                texts += [(f'streams.{key}.{f}', st[f], STREAM_LIMITS['stream_' + f], False)]
    for i, x in enumerate(biz.get('expectations', []), 1):
        if not x.get('what') or not str(x.get('what', '')).strip():
            errors.append(f'[{slug}] expectations #{i}: what пуст — нет данных пиши текстом, пустых строк не бывает')
        texts += [(f'expectations #{i}.who', x['who'], 80, False)]
        if 'meta' in x:
            texts += [(f'expectations #{i}.meta', x['meta'], STREAM_LIMITS['meta'], False)]
        texts += [(f'expectations #{i}.what', x['what'], STREAM_LIMITS['what'], False)]
        if 'age' in x:
            texts += [(f'expectations #{i}.age', x['age'], STREAM_LIMITS['age'], False)]
    if not objectives and not biz.get('streams'):
        warnings.append(f'[{slug}] у стрима нет ни целей, ни строк — раздел будет пустым')
    for where, text, limit, _numbers in texts:
        where = f'[{slug}] {where}'
        if len(text) > limit:
            errors.append(f'{where}: длиннее {limit} знаков ({len(text)}) — на слайд не влезет')


# ------------------------------------------------------------------ страница

def read_doc(path, required=True):
    path = Path(path)
    if not path.is_file():
        if required:
            raise BusinessError(f'файла бизнес-блока нет: {path}. Сначала facts, затем запишите файл')
        return None
    try:
        doc = json.loads(path.read_text(encoding='utf-8'))
    except json.JSONDecodeError as exc:
        raise BusinessError(f'{path} не разбирается как JSON ({exc})') from exc
    if not isinstance(doc, dict) or not isinstance(doc.get('teams'), dict):
        raise BusinessError(f'{path}: ожидается объект с полем teams — см. contract/business.schema.json')
    return doc


# от снимка не зависят: состав команды ([EXT] на «Участниках»), скрытые PO ключи, кто эскалирует
ROSTER_FIELDS = ('members', 'hide', 'escalation')


def read_goals(path):
    """Кэш целей и состава команд (sprint-goals.json рядом с блоком). Нет или битый — пусто."""
    try:
        doc = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    teams = doc.get('teams') if isinstance(doc, dict) else None
    return teams if isinstance(teams, dict) else {}


def team_keys(team):
    """Эпики и истории спринта команды: к ним привязаны строки блока."""
    epics = {e['epicKey'] for e in team['epics'] if e.get('epicKey')}
    if any(not e.get('epicKey') and e['stories'] for e in team['epics']):
        epics.add(NO_EPIC)
    return epics, {st['key'] for e in team['epics'] for st in e['stories']}


def prune(doc, teams, keep=()):
    """Блок под текущий снимок: строки эпиков и историй, которых в спринте уже нет, — прочь.

    Они остаются в истории версий и вернутся, если задача снова в спринте. keep — пути,
    которые автор пишет прямо сейчас: их не трогаем, о них скажет check."""
    keep = {tuple(p) for p in keep}
    kept_teams = {p[1] for p in keep if p[0] == 'teams'}
    by_slug = {t['slug']: t for t in teams}
    out = {k: v for k, v in (doc or {}).items() if k != 'teams'}
    out['teams'] = {}
    for slug, entry in ((doc or {}).get('teams') or {}).items():
        team = by_slug.get(slug)
        if team is None:
            if slug in kept_teams:
                out['teams'][slug] = entry
            continue
        epics, stories = team_keys(team)
        entry = dict(entry)
        for field, known in (('streams', epics), ('rows', stories)):
            if isinstance(entry.get(field), dict):
                entry[field] = {k: v for k, v in entry[field].items()
                                if k in known or any(p[:4] == ('teams', slug, field, k) for p in keep)}
        if isinstance(entry.get('hide'), list) and ('teams', slug, 'hide') not in keep:
            entry['hide'] = [k for k in entry['hide'] if k in stories]
        if isinstance(entry.get('roadmap'), dict) and ('teams', slug, 'roadmap') not in keep:
            entry['roadmap'] = dict(entry['roadmap'], rows=[r for r in entry['roadmap'].get('rows', [])
                                                            if 'epic' not in r or r['epic'] in epics])
        if isinstance(entry.get('plans'), dict) and ('teams', slug, 'plans') not in keep:
            known = ins.team_keys(team)
            entry['plans'] = {col: [dict(c, keys=[k for k in c['keys'] if k in known]) if 'keys' in c else c
                                    for c in cards] for col, cards in entry['plans'].items()}
        out['teams'][slug] = entry
    return out


def attach(teams, doc, goals=None):
    """Блок — в поле business команды, даже если observe с тех пор пересобрал снимок.

    Цели, KR, оценки PO и формулировки от пересборки данных не устаревают: раньше блок
    с чужим dataHash выбрасывался целиком, и колода «теряла» направления после каждого
    сбора. Строки эпиков и историй, которых в спринте уже нет, отсеивает prune.
    → (с блоком, из них написанные по прошлому снимку)."""
    attached, stale = [], []
    doc = prune(doc, teams) if doc else None
    for team in teams:
        team.pop('business', None)
        entry = (doc or {}).get('teams', {}).get(team['slug'])
        entry = entry if isinstance(entry, dict) else None
        biz = {k: v for k, v in (entry or {}).items() if k != 'dataHash'}
        if entry:
            attached.append(team['slug'])
            if entry.get('dataHash') != build_mod.team_digest(team):
                stale.append(team['slug'])
        cached = ((goals or {}).get(team['slug']) or {}).get('members')
        if not biz.get('members') and cached:
            biz['members'] = cached
        if not biz:
            continue
        if (doc or {}).get('jiraNative'):
            biz['jiraNative'] = doc['jiraNative']
        team['business'] = biz
    return attached, stale


METRICS = ('readiness', 'initiativeProgress')


def scoped_ratings(doc, teams, path):
    """Раньше сохраняли только число. Для таких записей проверяем дату изменения именно этого поля."""
    if not doc:
        return doc
    dates = {}
    for version in layers_mod.Store(path).versions():
        for field, _ in version['patch']:
            if field[-1] in METRICS:
                dates[tuple(field)] = version['at'][:10]
    for team in teams:
        slug = team['slug']
        entry = doc.get('teams', {}).get(slug, {})
        period = team.get('burndown') or {}
        for epic, stream in entry.get('streams', {}).items():
            for metric in METRICS:
                if metric not in stream:
                    continue
                scope = stream.get(metric + 'Sprint')
                date = dates.get(('teams', slug, 'streams', epic, metric))
                if scope:
                    active = scope == team.get('sprintName')
                else:
                    active = date and period.get('start') and period['start'][:10] <= date <= (period.get('end') or '')[:10]
                if not active:
                    stream.pop(metric)
    return doc


def current_block(path):
    """Итог слоёв, если история есть; иначе — сам файл (блок до версий)."""
    store = layers_mod.Store(path)
    if store.exists():
        return store.materialize()
    return read_doc(path, required=False)


def load_snapshot(path):
    teams = ins.load_teams(path)
    for team in teams:
        core = {k: v for k, v in team.items() if k not in build_mod.OVERLAY_FIELDS}
        report = validate_mod.check(core)
        if not report.ok:
            raise BusinessError(f'[{team.get("slug", "?")}] снимок не прошёл валидацию: {path}\n' +
                                '\n'.join(report.lines()))
    return teams


def render(cfg, data=None, file=None, output=None):
    # Один издатель на выходной HTML: поздний рендер перечитает уже записанные правки.
    dest = Path(output).resolve() if output else cfg.business
    dest.parent.mkdir(parents=True, exist_ok=True)
    with (dest.parent / (dest.name + '.lock')).open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return _render(cfg, data, file, dest)


def _render(cfg, data, file, output):
    teams = load_snapshot(Path(data).resolve() if data else cfg.data)
    path = Path(file).resolve() if file else cfg.business_data
    block = scoped_ratings(current_block(path), teams, path)
    attached, stale = attach(teams, block, read_goals(path.parent / 'sprint-goals.json'))
    interpreted = interp_mod.attach(teams, interp_mod.current(interp_mod.path_for(path)), interp_mod.po_slide_edits(path),
                                   interp_mod.path_for(path))
    notes_mod.attach(teams, notes_mod.path_for(cfg.business_data))
    out = build_mod.write_page(teams, TEMPLATE_PATH, Path(output).resolve() if output else cfg.business)
    parts = [f'бизнес-отчёт из снимка: команд {len(teams)}']
    if attached:
        parts.append(f'цели и формулировки агента: {", ".join(attached)}')
    if stale:
        parts.append(f'тексты по прошлому снимку: {", ".join(stale)} — /sprint-business освежит')
    if interpreted:
        parts.append(f'итоги спринта — мнение PO-агентов (слой 2): {", ".join(interpreted)}')
    if not attached and not stale and not interpreted:
        parts.append(f'блока агента нет ({path.name}) — текст строк из данных')
    print('   '.join(parts))
    print(f'→ {out}')
    return EXIT_OK


# ------------------------------------------------------------------ команды

def cmd_facts(args, cfg):
    teams = ins.load_teams(Path(args.data).resolve() if args.data else cfg.data)
    text = json.dumps(ins.facts(teams, args.team), ensure_ascii=False, indent=1)
    if args.out:
        Path(args.out).write_text(text + '\n', encoding='utf-8')
        print(f'факты → {args.out}')
    else:
        print(text)
    return EXIT_OK


def prepare(teams, path, draft=None):
    """Запись агента → слой: что он поменял к своей базе, итог всех слоёв, ошибки и предупреждения.

    draft — запись лежит в отдельном файле (черновик), а история и итог — у основного блока path:
    так правку PO на слайде пишет виджет колоды, не трогая файл, который читают агенты."""
    doc = read_doc(draft or path)
    store = layers_mod.Store(path)
    patch, merged, overridden, base_n, no_base = store.plan(doc)
    # первая запись (истории ещё нет): весь файл — «изменение», в том числе строки прошлых
    # спринтов; их отсеиваем молча, как при сборке, а не отказываем в записи
    keep = [p for p, _ in patch] if store.exists() else []
    view = prune(merged, teams, keep)
    errors, warnings = check(view, teams)
    if not errors:
        # Привязка на том же слое, что и изменённое число. Повторная публикация текста оценку не продлевает.
        by_slug = {t['slug']: t for t in teams}
        scopes = {}
        has_history = store.exists()
        for field, value in patch:
            if len(field) == 5 and field[2] == 'streams' and field[-1] in METRICS:
                team = by_slug.get(field[1])
                if not team or field[3] not in view['teams'][field[1]].get('streams', {}):
                    continue
                key = field[:-1] + (field[-1] + 'Sprint',)
                entry = doc['teams'][field[1]]
                specified = entry.get('streams', {}).get(field[3], {}).get(key[-1])
                scope = team['sprintName'] if entry.get('dataHash') == build_mod.team_digest(team) else specified
                if value is not None and has_history and scope != team['sprintName']:
                    errors.append(f'[{field[1]}] {field[3]}: для оценки нужен актуальный снимок спринта')
                if value is None or scope:
                    scopes[key] = scope if value is not None else None
                    if scope and value is not None:
                        view['teams'][field[1]]['streams'][field[3]][key[-1]] = scope
        # Метаданные оценок обновляются вместе с числом. Устаревший черновик без этих полей
        # не может снять привязку уже сохранённой оценки.
        scope_fields = {m + 'Sprint' for m in METRICS}
        patch = [(k, v) for k, v in patch if len(k) != 5 or k[-1] not in scope_fields] + list(scopes.items())
        errors += quality_errors(scoped_ratings(view, teams, path), teams, path, patch, doc.get('author'))
    if not keep:
        gone = sorted({f'{slug}:{k}' for slug, t in (merged.get('teams') or {}).items() for f in ('streams', 'rows')
                       for k in (t.get(f) or {}) if k not in ((view['teams'].get(slug) or {}).get(f) or {})})
        if gone:
            warnings.append(f'первая версия: строк нет в спринте — на колоду не идут: {", ".join(gone)}')
    if no_base and store.exists():
        warnings.append(f'в файле нет revision — правки наложены поверх последней версии v{base_n}, '
                        f'ничего не удалено; читайте {path.name} перед записью и не трогайте revision')
    for n, author in overridden:
        warnings.append(f'перекрыта правка v{n} ({author}) — те же поля поменяли и вы; '
                        f'история: business.py history')
    return store, doc, patch, base_n, errors, warnings


def quality_errors(view, teams, path, patch, author):
    """Ваншот-качество (quality.py) полей, которые меняет запись: риск без «от кого» и срока, служебные метки
    модели, цель не по карте целей, «закрыто» без закрытой задачи… Правки PO не проверяются (его слова —
    достоверны); старые огрехи соседних полей запись не держат. → строки ошибок."""
    if quality_mod.is_po(author):
        return []
    only = {tuple(p) for p, v in patch if v is not None}
    if not only:
        return []
    goals = quality_mod.load(Path(path).parent / 'sprint-goals.json', {})
    res = quality_mod.assess(view, teams, goals, quality_mod.last_authors(path), only=only)
    return [f'[{slug}] {r.key} · {field}: {msg} [ваншот: {code}]'
            for slug, rows in res.items() for r in rows for code, field, msg in r.errors]


def cmd_quality(args, cfg):
    """Ваншот-качество опубликованной колоды: доля строк без правок PO, явные эскалации, замечания."""
    if args.eval:
        ev = quality_mod.evaluate()
        print(f'кейсы из замечаний PO: поймано {ev["caught"]}/{ev["total"]}, '
              f'чистые без ложных срабатываний {ev["cleanOk"]}/{ev["clean"]}')
        for m in ev['misses']:
            print(f'  ✗ {m["id"]}: ждали {m["want"]}, получили {m["got"]}')
        return EXIT_OK if not ev['misses'] else EXIT_ERROR
    teams = ins.load_teams(Path(args.data).resolve() if args.data else cfg.data)
    path, draft = _paths(args, cfg)
    doc = read_doc(draft, required=True) if draft else (current_block(path) or {})
    goals = quality_mod.load(Path(path).parent / 'sprint-goals.json', {})
    res = quality_mod.assess(scoped_ratings(doc, teams, path), teams, goals, quality_mod.last_authors(path), team=args.team)
    if args.json:
        print(json.dumps(quality_mod.to_json(res), ensure_ascii=False, indent=1))
    else:
        print(quality_mod.format_text(res, warnings=not args.errors))
    return EXIT_OK


def _report(errors, warnings):
    for line in errors:
        print(f'✗ {line}')
    for line in warnings:
        print(f'⚠ {line}')


def _paths(args, cfg):
    """(основной блок — его история и итог, файл записи: черновик из --draft или сам блок)."""
    path = Path(args.file).resolve() if args.file else cfg.business_data
    draft = Path(args.draft).resolve() if getattr(args, 'draft', None) else None
    return path, draft


def cmd_check(args, cfg, quiet=False):
    teams = ins.load_teams(Path(args.data).resolve() if args.data else cfg.data)
    path, draft = _paths(args, cfg)
    _, _, patch, _, errors, warnings = prepare(teams, path, draft)
    _report(errors, warnings)
    if errors:
        print(f'бизнес-блок не принят: ошибок {len(errors)}. Поправьте {(draft or path).name} и проверьте снова.')
        return EXIT_ERROR
    if not quiet:
        print(f'бизнес-блок ✓   полей изменено {len(patch)}   предупреждений {len(warnings)}   ← {draft or path}')
    return EXIT_OK


def cmd_apply(args, cfg):
    """check → слой в историю → итог в файл блока → страница. Под замком: записи по очереди."""
    teams = ins.load_teams(Path(args.data).resolve() if args.data else cfg.data)
    path, draft = _paths(args, cfg)
    store = layers_mod.Store(path)
    with store.lock():
        store, doc, patch, base_n, errors, warnings = prepare(teams, path, draft)
        _report(errors, warnings)
        if errors:
            print(f'бизнес-блок не принят: ошибок {len(errors)}. Поправьте {(draft or path).name} и проверьте снова. '
                  f'Колода и история не тронуты.')
            return EXIT_ERROR
        n = store.record(patch, base_n, doc.get('author'), doc.get('generatedAt'))
        store.write_block(store.materialize())
    print(f'версия v{n:04d}: полей изменено {len(patch)}' if patch else f'изменений нет — версия v{n:04d}')
    return render(cfg, args.data, path, getattr(args, 'output', None))


def cmd_history(args, cfg):
    path = Path(args.file).resolve() if args.file else cfg.business_data
    vs = layers_mod.Store(path).versions()
    if not vs:
        print(f'истории нет: {path.name} ещё не применялся через apply')
    for v in vs[-args.last:]:
        teams = sorted({p[1] for p, _ in v['patch'] if p[0] == 'teams'})
        print(f'v{v["n"]:04d}  {v["at"][:16]}  {v.get("author", "?"):<20} база v{v["base"]:04d}  '
              f'полей {len(v["patch"]):>3}  {", ".join(teams)}')
    return EXIT_OK


def cmd_render(args, cfg):
    return render(cfg, args.data, args.file, args.output)


def _risk_rows(cfg, args, slug):
    teams = load_snapshot(Path(args.data).resolve() if args.data else cfg.data)
    attach(teams, read_doc(cfg.business_data, required=False))
    rules = buckets_mod.load()
    team = next((t for t in teams if t['slug'] == slug), None) if slug else None
    if slug and team is None:
        raise BusinessError(f'команды {slug} нет в снимке; есть: {", ".join(t["slug"] for t in teams)}')
    return teams, {t['slug']: notes_mod.candidates(t, rules) for t in ([team] if team else teams)}


def cmd_risk_todo(args, cfg):
    _, rows = _risk_rows(cfg, args, args.team)
    doc = notes_mod.read(notes_mod.path_for(cfg.business_data))
    out = {}
    for slug, items in rows.items():
        have = (doc['teams'].get(slug) or {}).get('notes') or {}
        for r in items:
            n = have.get(r['key'])
            r['note'] = n['text'] if n and n.get('sig') == r['sig'] else None
        out[slug] = [r for r in items if args.all or not r['note']]
    print(json.dumps({'teams': out, 'limit': {'chars': notes_mod.TEXT_LIMIT, 'sentences': notes_mod.SENTENCES}},
                     ensure_ascii=False, indent=1))
    return EXIT_OK


def cmd_risk_put(args, cfg):
    _, rows = _risk_rows(cfg, args, args.team)
    try:
        draft = json.loads(Path(args.file).read_text(encoding='utf-8'))
        n, errors = notes_mod.put(notes_mod.path_for(cfg.business_data), args.team, args.author, draft, rows[args.team])
    except (OSError, ValueError, notes_mod.NotesError) as exc:
        print(f'✗ {exc}')
        return EXIT_ERROR
    for line in errors:
        print(f'✗ {line}')
    if errors:
        print('комментарии не приняты — файл не изменён')
        return EXIT_ERROR
    print(f'комментарии к рискам ✓   {args.team}: {n}   → {notes_mod.path_for(cfg.business_data)}')
    return EXIT_OK


def _collect_jobs(args, cfg):
    """Команды, их направления, эксперты и периоды для координатора «Собираю отчёт»."""
    import collect as collect_mod
    teams = ins.load_teams(Path(args.data).resolve() if args.data else cfg.data)
    facts = {f['slug']: f for f in ins.facts(teams, args.team)['teams']}
    goals = read_goals(Path(cfg.business_data).parent / 'sprint-goals.json')
    block = (current_block(cfg.business_data) or {}).get('teams') or {}
    experts = dict(x.split('=', 1) for x in args.expert or [] if '=' in x)
    jobs = []
    ipath = interp_mod.path_for(cfg.business_data)
    idoc = interp_mod.current(ipath)
    snap = {t['slug']: t for t in teams}
    for slug, f in facts.items():
        dirs = collect_mod.directions(f, goals.get(slug), block.get(slug))
        if getattr(args, 'changed', False):   # только где итога нет, данные изменились или есть замечание PO
            dirs = [d for d in dirs if interp_mod.needs_update(snap[slug], idoc, d['epic'])]
            if not dirs:
                continue
        remarks = interp_mod.open_remarks(idoc, slug, snap[slug].get('sprintName'))
        for d in dirs:     # слой 2: что говорили бизнесу раньше и замечания PO к итогу — в вопрос эксперту
            d['said'] = interp_mod.history(ipath, slug, d['epic'], 2)
            d['remarks'] = [r['text'] for r in remarks if r.get('epic') == d['epic']]
        since, until = collect_mod.period(cfg.business_data, slug, args.since, args.until)
        jobs.append(({'slug': slug, 'team': f.get('team'), 'dataHash': f.get('dataHash'),
                      'voice': interp_mod.voice(idoc, slug)}, dirs,
                     experts.get(slug) or f'po-{slug}', since, until, (goals.get(slug) or {}).get('objectives')))
    return collect_mod, jobs


def cmd_collect(args, cfg):
    """Координатор «Собираю отчёт»: спросить PO-агента каждой зоны «что прошло за период» по её направлениям."""
    collect_mod, jobs = _collect_jobs(args, cfg)
    if args.dry_run:
        for team, dirs, profile, since, until, objectives in jobs:
            print(f'=== {team["slug"]} → {profile} · направлений {len(dirs)}\n')
            print(collect_mod.question(team.get('team') or team['slug'], team['slug'], since, until, dirs, objectives,
                                       team.get('voice')))
            print()
        return EXIT_OK
    if not jobs:
        print('спрашивать некого: итоги свежие, замечаний к итогам нет')
        return EXIT_OK
    try:
        client = collect_mod.client_for(args.via, args.a2a_url, args.token_file)
    except collect_mod.CollectError as exc:
        print(f'✗ {exc}')
        return EXIT_CONFIG
    docs = collect_mod.collect(client, cfg.business_data, jobs)
    teams = ins.load_teams(Path(args.data).resolve() if args.data else cfg.data) if args.apply else []
    applied = False
    for doc in docs:
        print(collect_mod.summary(doc))
        if doc.get('path'):
            print(f'  → {doc["path"]}')
        if args.apply and doc.get('status') in ('ok', 'partial') and doc.get('directions'):
            ref = f"{collect_mod.ANSWERS_DIR}/{doc['team']}/{doc['until']}.json"
            kept, skipped, n = interp_mod.from_answers(teams, interp_mod.path_for(cfg.business_data), doc['team'], doc, ref)
            print(f'  слой 2: записано {len(kept)}, не принято {len(skipped)}' + (f' → версия v{n:04d}' if n else ''))
            for epic, why in skipped.items():
                print(f'    ✗ {epic}: {why[0]}')
            applied = applied or bool(kept)
    if applied:
        render(cfg, args.data, None, None)
    return EXIT_OK if all(d.get('status') in ('ok', 'no_directions') for d in docs) else EXIT_ERROR


def edit_percentage(cfg, slug, epic, request):
    metric = request.get('metric')
    if metric not in METRICS or (metric == 'initiativeProgress' and epic == NO_EPIC):
        raise ValueError('Неизвестный показатель направления.')
    for key in ('value', 'expected'):
        if key not in request or (request[key] is not None and
                                  (type(request[key]) is not int or not 0 <= request[key] <= 100)):
            raise ValueError('Введите целый процент от 0 до 100.')
    path = cfg.business_data
    store = layers_mod.Store(path)
    with store.lock():
        teams = ins.load_teams(cfg.data)
        team = next((t for t in teams if t['slug'] == slug), {})
        if team.get('sprintName') != request['sprint'] or epic not in interp_mod.sprint_epics(team):
            raise ValueError('Спринт или направление изменились. Обновите отчёт.')
        doc = scoped_ratings(current_block(path), teams, path) or {}
        entry = doc.get('teams', {}).get(slug, {})
        previous = entry.get('streams', {}).get(epic, {}).get(metric)
        if previous != request['expected']:
            raise ValueError('Оценка уже изменилась. Обновите отчёт перед сохранением.')
        if not store.exists() and path.is_file():
            original = read_doc(path)
            patch, _, _, base, _ = store.plan(original)
            store.record(patch, base, original.get('author'), original.get('generatedAt'))
        base = store.latest()
        prefix = ('teams', slug, 'streams', epic)
        value = request['value']
        patch = [(prefix + (metric,), value), (prefix + (metric + 'Sprint',), request['sprint'] if value is not None else None)]
        if not entry.get('dataHash'):
            patch.append((('teams', slug, 'dataHash'), build_mod.team_digest(team)))
        revision = store.record(patch, base, interp_mod.PO)
        store.write_block(store.materialize())
    render(cfg)
    return {'revision': revision, 'value': value}


def edit_outcome(cfg, teams, slug, epic, request):
    """Запись редактора или направленная переработка одного итога экспертом команды."""
    import collect
    import uuid

    if request.get('mode') == 'percentage':
        return edit_percentage(cfg, slug, epic, request)
    path = interp_mod.path_for(cfg.business_data)
    team = next((t for t in teams if t['slug'] == slug), None)
    if not team or team.get('sprintName') != request['sprint'] or epic not in interp_mod.sprint_epics(team):
        raise interp_mod.InterpretError('Направления нет в этом спринте. Обновите отчёт.')
    doc = interp_mod.current(path)
    cur = doc.get('teams', {}).get(slug, {})
    old = cur.get('directions', {}).get(epic, {}) if cur.get('sprint') == request['sprint'] else {}
    version = interp_mod.outcome_version(team, epic, old)
    text = request['text'].strip()
    if not 1 <= len(text) <= 600:
        raise ValueError('Введите от 1 до 600 знаков.')
    basis = {'epicHash': interp_mod.epic_hash(team, epic),
             'collectedAt': team['_meta']['collectedAt'], 'closed': interp_mod.closed_keys(team, epic)}
    feedback = None
    if request['mode'] == 'edit':
        if request.get('expected') != version:
            raise ValueError('Итог изменился. Обновите отчёт перед сохранением.')
        entry = {'summary': text, 'author': interp_mod.PO, 'edited': True, 'basis': basis}
    elif request['mode'] == 'revise':
        attach(teams, current_block(cfg.business_data))
        interp_mod.attach(teams, doc, interp_mod.po_slide_edits(cfg.business_data))
        stream = team.get('business', {}).get('streams', {}).get(epic, {})
        before = (old if old.get('edited') and old.get('basis', {}).get('epicHash') == basis['epicHash']
                  else {k: stream.get(k) for k in ('kr', 'done', 'next', 'blocker')})
        author = 'po-' + slug
        question = (f'Отредактируй итог спринта {request["sprint"]} направления {epic} для бизнеса. '
                    'Учти замечание, сохрани остальные факты. Используй память команды. '
                    'Верни JSON с summary (что изменилось для бизнеса и на каком этапе, 5–180 знаков), '
                    'необязательными next (следующий шаг и срок, 5–100 знаков) и escalation '
                    '(what, who, by — срок в формате ДД.ММ, при необходимости ifNot). Пустые поля пропусти. '
                    'Не упоминай ключи Jira, счётчики задач и технический жаргон. '
                    'Не выполняй других действий.\n' + json.dumps(
                        {'текущий итог': before, 'замечание': text, 'примеры тона': interp_mod.voice(doc, slug)},
                        ensure_ascii=False))
        client = collect.client_for()
        try:
            reply, _ = client.ask(author, question, uuid.uuid4().hex)
            parsed = collect.extract_json(reply)
        except collect.CollectError as exc:
            raise interp_mod.InterpretError(str(exc)) from exc
        if not isinstance(parsed, dict) or not isinstance(parsed.get('summary'), str):
            raise ValueError('Эксперт не вернул текст итога.')
        entry = {k: parsed[k] for k in ('summary', 'next', 'escalation') if parsed.get(k)}
        if ('next' in entry and (not isinstance(entry['next'], str) or len(entry['next']) > 100)
                or 'escalation' in entry and not isinstance(entry['escalation'], dict)):
            raise ValueError('Эксперт вернул неверную структуру следующего шага или блокера.')
        escalation = entry.get('escalation', {})
        for field, limit in [('what', 100), ('who', 60), ('by', 30), ('ifNot', 100)]:
            if field in escalation and (not isinstance(escalation[field], str) or len(escalation[field]) > limit):
                raise ValueError(f'Эксперт вернул неверное поле блокера: {field}')
        rid = 'r' + uuid.uuid4().hex
        basis['remarks'] = [rid]
        entry.update(author=author, basis=basis, edited=True)
        feedback = {'id': rid, 'epic': epic, 'text': text, 'by': request['who'], 'at': interp_mod._now(),
                    'state': 'applied', 'reply': entry['summary']}
    else:
        raise ValueError('Неизвестная операция с итогом.')
    # Снимок мог смениться, пока отвечал эксперт.
    latest = ins.load_teams(cfg.data)
    live = next((t for t in latest if t['slug'] == slug), {})
    if live.get('sprintName') != request['sprint']:
        raise ValueError('Спринт сменился. Обновите отчёт.')
    errors, _, n = interp_mod.write(latest, path, slug, {epic: entry}, entry['author'],
                                    expected=version, feedback=feedback)
    if errors:
        raise interp_mod.InterpretError('; '.join(errors))
    render(cfg)
    return {'revision': n, 'text': '\n'.join(filter(None, [entry['summary'],
        'Дальше: ' + entry['next'] if entry.get('next') else '',
        'Блокер: ' + interp_mod.escalation_text(entry['escalation']) if entry.get('escalation') else '']))}


def cmd_interpret(args, cfg):
    """Слой 2 «Интерпретация» (interpret.py): итоги спринта — мнение PO-агентов, отдельно от данных."""
    teams = ins.load_teams(Path(args.data).resolve() if args.data else cfg.data)
    path = interp_mod.path_for(cfg.business_data)
    try:
        if args.action == 'edit':
            result = edit_outcome(cfg, teams, args.team, args.epic, json.loads(Path(args.file).read_text()))
            print(json.dumps(result, ensure_ascii=False))
            return EXIT_OK
        if args.action == 'status':
            for r in interp_mod.status_rows([t for t in teams if not args.team or t['slug'] == args.team],
                                            interp_mod.current(path)):
                print(f"{r['team']:<12} {r['epic']:<14} {r['state']:<28} {r.get('author') or '':<14} {r.get('summary') or ''}")
            return EXIT_OK
        if args.action == 'migrate':
            block_path = cfg.business_data
            rep_ = interp_mod.migrate(teams, path, current_block(block_path) or {}, block_path, args.team, args.dry_run)
            for slug, r in rep_.items():
                print(f"[{slug}] принято PO {len(r['accepted'])} · мнение агента {len(r['published'])} · "
                      f"осталось в бизнес-блоке {len(r['skipped'])}" + (f" → версия v{r['version']:04d}" if r['version'] else ''))
                for epic, why in r['skipped'].items():
                    print(f'  · {epic}: {why[0]}')
            if args.dry_run:
                print('пробный прогон: слой 2 не менялся')
            elif any(r['version'] for r in rep_.values()):
                render(cfg, args.data, None, None)
            return EXIT_OK
        if args.team is None:
            print('✗ нужна --team')
            return EXIT_ERROR
        if args.action == 'from-answers':
            import collect as collect_mod
            ans = collect_mod.latest(cfg.business_data, args.team)
            if not ans:
                print(f'✗ ответов эксперта по {args.team} нет — сначала: business.py collect --team {args.team}')
                return EXIT_ERROR
            ref = f"{collect_mod.ANSWERS_DIR}/{args.team}/{ans.get('until')}.json"
            kept, skipped, n = interp_mod.from_answers(teams, path, args.team, ans, ref)
            for epic, why in skipped.items():
                for w in why:
                    print(f'✗ {epic}: {w}')
            print(f'итоги из ответа {ans.get("expert")} ({ans.get("until")}): записано {len(kept)}, '
                  f'пропущено {len(skipped)}' + (f' → версия v{n:04d}' if n else ''))
            if kept:
                render(cfg, args.data, None, None)
            return EXIT_OK if kept or not skipped else EXIT_ERROR
        if args.action == 'put':
            draft = json.loads(Path(args.file).read_text(encoding='utf-8'))
            errors, warnings, n = interp_mod.write(teams, path, args.team, draft.get('directions') or {},
                                                   args.author, draft.get('remarks'))
            _report(errors, warnings)
            if errors:
                print(f'итоги не приняты: ошибок {len(errors)}. Поправьте {args.file} и повторите.')
                return EXIT_ERROR
            print(f'итоги записаны → версия v{n:04d}')
            return render(cfg, args.data, None, None)
        if args.action == 'accept':
            n = interp_mod.accept(path, args.team, args.epic, args.author or interp_mod.PO)
            print(f'итог {args.epic} принят → версия v{n:04d}')
            return render(cfg, args.data, None, None)
        if args.action == 'remark':
            team = next((t for t in teams if t['slug'] == args.team), {})
            rid = interp_mod.remark(path, args.team, args.epic, args.text, args.author or interp_mod.PO,
                                    args.field, sprint=team.get('sprintName') or '')
            print(f'замечание {rid} к итогу {args.epic} записано — учтёт следующий опрос эксперта')
            return EXIT_OK
    except (interp_mod.InterpretError, ValueError, OSError) as exc:
        print(f'✗ {exc}')
        return EXIT_ERROR
    return EXIT_ERROR


def cmd_answers(args, cfg):
    """Последние ответы экспертов команды — вход редактора колоды."""
    import collect as collect_mod
    doc = collect_mod.latest(cfg.business_data, args.team)
    if not doc:
        print(f'✗ ответов экспертов по {args.team} нет — сначала: business.py collect --team {args.team}')
        return EXIT_ERROR
    print(json.dumps(doc, ensure_ascii=False, indent=1))
    return EXIT_OK


def main(argv=None):
    ap = argparse.ArgumentParser(description='Бизнес-отчёт «ФАКТ | спринт» (навык sprint-business)')
    ap.add_argument('--config', default=ins.DEFAULT_CONFIG, help=f'по умолчанию {ins.DEFAULT_CONFIG}')
    ap.add_argument('--data', default=None, help='снимок данных (по умолчанию data конфига)')
    sub = ap.add_subparsers(dest='cmd', required=True)
    p_facts = sub.add_parser('facts', help='факты из снимка — вход для агента')
    p_facts.add_argument('--team', default=None, help='slug одной команды')
    p_facts.add_argument('--out', default=None, help='записать в файл вместо stdout')
    for name, text in (('check', 'проверить бизнес-блок'), ('apply', 'проверить и собрать страницу'),
                       ('render', 'собрать страницу из снимка')):
        p = sub.add_parser(name, help=text)
        p.add_argument('--file', default=None, help='бизнес-блок (по умолчанию business_data конфига)')
        if name != 'render':
            p.add_argument('--draft', default=None,
                           help='запись из этого файла; история версий и итог — у основного блока (--file)')
        if name != 'check':
            p.add_argument('--output', default=None, help='куда писать HTML (по умолчанию business конфига)')
    p_q = sub.add_parser('quality', help='ваншот-качество колоды: что PO пришлось бы править')
    p_q.add_argument('--file', default=None, help='бизнес-блок (по умолчанию business_data конфига)')
    p_q.add_argument('--draft', default=None, help='проверить черновик, а не опубликованную колоду')
    p_q.add_argument('--team', default=None, help='slug одной команды')
    p_q.add_argument('--json', action='store_true', help='JSON: метрика и замечания')
    p_q.add_argument('--errors', action='store_true', help='только ошибки')
    p_q.add_argument('--eval', action='store_true', help='регрессия на кейсах из замечаний PO')
    p_int = sub.add_parser('interpret', help='слой 2: итоги спринта — мнение PO-агентов (interpret.py)')
    p_int.add_argument('action', choices=('status', 'from-answers', 'put', 'accept', 'remark', 'migrate', 'edit'))
    p_int.add_argument('--dry-run', action='store_true', help='migrate: только отчёт, слой 2 не менять')
    p_int.add_argument('--team', default=None, help='slug команды')
    p_int.add_argument('--epic', default=None, help='направление (ключ эпика или no-epic)')
    p_int.add_argument('--file', default=None, help='put: черновик {"directions": {...}, "remarks": [...]}')
    p_int.add_argument('--author', default=None, help='кто пишет (профиль агента; PO — правка PO)')
    p_int.add_argument('--text', default=None, help='remark: текст замечания к итогу')
    p_int.add_argument('--field', default=None, choices=('summary', 'next', 'escalation'))
    p_hist = sub.add_parser('history', help='версии бизнес-блока: кто, когда, что поменял')
    p_hist.add_argument('--file', default=None, help='бизнес-блок (по умолчанию business_data конфига)')
    p_hist.add_argument('--last', type=int, default=20, help='сколько последних версий')
    p_todo = sub.add_parser('risk-todo', help='строки «Рисков и проблем» без свежего комментария агента')
    p_todo.add_argument('--team', default=None, help='slug одной команды')
    p_todo.add_argument('--all', action='store_true', help='и строки, у которых комментарий уже есть')
    p_put = sub.add_parser('risk-put', help='записать комментарии агента к рискам своей команды')
    p_put.add_argument('--team', required=True, help='slug команды')
    p_put.add_argument('--author', required=True, help='кто пишет (профиль агента)')
    p_put.add_argument('--file', required=True, help='черновик {"КЛЮЧ": "комментарий"}')
    p_col = sub.add_parser('collect', help='координатор «Собираю отчёт»: опрос PO-агентов зон по A2A')
    p_col.add_argument('--team', default=None, help='slug одной команды (по умолчанию все команды снимка)')
    p_col.add_argument('--since', default=None, help='начало периода ГГГГ-ММ-ДД (по умолчанию — с прошлого ответа)')
    p_col.add_argument('--until', default=None, help='конец периода ГГГГ-ММ-ДД (по умолчанию сегодня)')
    p_col.add_argument('--expert', action='append', help='slug=профиль: эксперт не po-<slug>')
    p_col.add_argument('--a2a-url', default=None, help='шлюз A2A (по умолчанию POH_A2A_URL или 127.0.0.1:9900)')
    p_col.add_argument('--token-file', default=None, help='токен пира координатора (по умолчанию '
                                                          '~/.config/poh-sprint-report/a2a-token)')
    p_col.add_argument('--dry-run', action='store_true', help='только показать вопросы, без A2A')
    p_col.add_argument('--via', choices=('auto', 'direct', 'a2a'), default='auto',
                       help='эксперт: direct — память агента + один вызов модели (по умолчанию, если есть ключ z.ai и '
                            'agent-reflection), a2a — сессия PO-агента через шлюз')
    p_col.add_argument('--changed', action='store_true',
                       help='только направления без итога слоя 2, с изменившимися данными или замечанием PO к итогу')
    p_col.add_argument('--apply', action='store_true',
                       help='сразу перенести ответы в слой 2 (interpret from-answers) и пересобрать колоду')
    p_ans = sub.add_parser('answers', help='последние ответы экспертов команды — вход редактора колоды')
    p_ans.add_argument('--team', required=True, help='slug команды')
    args = ap.parse_args(argv)
    try:
        cfg = ins.load_config(args.config)
        return {'facts': cmd_facts, 'check': cmd_check, 'apply': cmd_apply, 'render': cmd_render,
                'history': cmd_history, 'quality': cmd_quality, 'interpret': cmd_interpret, 'collect': cmd_collect, 'answers': cmd_answers,
                'risk-todo': cmd_risk_todo, 'risk-put': cmd_risk_put}[args.cmd](args, cfg)
    except (ins.InsightsError, build_mod.BuildError, layers_mod.LayersError) as exc:
        print(f'✗ {exc}')
        return getattr(exc, 'code', EXIT_ERROR)


if __name__ == '__main__':
    sys.exit(main())
