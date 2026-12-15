"""Слой 2 колоды «ФАКТ | спринт»: слепок мнения PO-агента по направлениям (ADR 0004, docs/interpretation-layer.md).

Слой 1 — данные (снимок сборщиков, business.py facts, карта целей) — детерминированный и здесь не меняется.
Слой 2 — `reports/sprint-interpretation.json` (contract/interpretation.schema.json): по направлению «Итог спринта»
по ToneOfVoice (docs/sprint-result-tone.md), «Дальше», формулировка эскалации и опора — на каких данных и чьём
ответе он написан. Пишется только здесь, с проверками, слоем в истории версий (layers.py).

Источник мнения — ответ PO-агента зоны на вопрос координатора (collect.py): эксперт отвечает из своей памяти
(дейли, встречи, рефлексии, замечания PO). `from_answers` переносит ответ в слой 2 без модели-редактора:
business_effect → «Итог спринта», next → «Дальше», risk → эскалация. Направление, которое не прошло проверки,
на колоду не идёт — остаётся прежний итог или автотекст слоя 1.

Колода (business.py render) берёт «Итог спринта» отсюда, пока данные эпика не изменились после записи
(basis.epicHash); иначе — текст слоя 1 и пометка «данные свежее итога».

Только stdlib, Python 3.9+.
"""
import hashlib
import json
import re
import sys
import uuid
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'sprint-insights'))
import insights as ins  # noqa: E402,F401  — ставит пути runner (schema)
import schema as schema_mod  # noqa: E402
import layers as layers_mod  # noqa: E402
import quality as quality_mod  # noqa: E402

FILE = 'sprint-interpretation.json'
SCHEMA_PATH = HERE / 'contract' / 'interpretation.schema.json'
NO_EPIC = 'no-epic'
KEYED, NESTED = (), ('directions',)
PO = 'PO'


class InterpretError(Exception):
    pass


def path_for(business_data):
    return Path(business_data).parent / FILE


def store(path):
    return layers_mod.Store(path, keyed=KEYED, nested=NESTED)


def current(path):
    """Итог истории версий слоя 2 (или сам файл, или пустой документ)."""
    st = store(path)
    if st.exists():
        return st.materialize() or {'version': 1, 'teams': {}}
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {'version': 1, 'teams': {}}


def _now():
    return datetime.now().astimezone().isoformat(timespec='seconds')


def _epic_stories(team, epic):
    for e in team.get('epics') or []:
        if (e.get('epicKey') or NO_EPIC) == epic:
            return e.get('stories') or []
    return None


def epic_hash(team, epic):
    """Отпечаток данных направления в снимке: ключи, статусы и даты смены статуса историй и подзадач спринта.
    Изменился — итог агента написан по другим данным («данные свежее итога»). Нет эпика в спринте — None."""
    stories = _epic_stories(team, epic)
    if stories is None:
        return None
    rows = sorted([s.get('key'), s.get('status'), s.get('statusChanged'),
                   sorted([x.get('key'), x.get('status')] for x in s.get('subtasks') or [])] for s in stories)
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode('utf-8')).hexdigest()[:16]


def sprint_epics(team):
    return [e.get('epicKey') or NO_EPIC for e in team.get('epics') or [] if e.get('stories')]


def closed_keys(team, epic):
    out = []
    for s in _epic_stories(team, epic) or []:
        if quality_mod._bucket(s.get('status'), team.get('statusMap'), s.get('category')) == 'done':
            out.append(s['key'])
    return out


DUE_PREFIX = re.compile(r'^\s*(?:до|к)\s+', re.I)


def next_text(nxt):
    """«Дальше» из ответа эксперта: шаг и срок. Срок «до 29.12» не даёт «— до до 29.12»."""
    what, due = (nxt or {}).get('what') or '', DUE_PREFIX.sub('', (nxt or {}).get('due') or '').strip()
    return what + (f' — до {due}' if due else '') if what else ''


def escalation_text(esc):
    """Эскалация слоя 2 → строка «Блокер» ячейки колоды."""
    if not esc:
        return ''
    by = DUE_PREFIX.sub('', esc.get('by') or '').strip()
    text = f"{esc['what']} — ждём {esc['who']}" + (f' до {by}' if by else '')
    return text + (f"; иначе {esc['ifNot']}" if esc.get('ifNot') else '')


# ------------------------------------------------------------------ проверка записи

def check_direction(slug, epic, d, team, stems=None):
    """Ошибки одной записи направления (кроме схемы). Слова PO не проверяются на тон."""
    errors = []
    where = f'[{slug}] {epic}'
    if epic not in sprint_epics(team):
        return [f'{where}: направления нет в спринте команды']
    if (d.get('basis') or {}).get('epicHash') != epic_hash(team, epic):
        errors.append(f'{where}: данные направления изменились (basis.epicHash) — перечитай факты и перепиши итог')
    limit = 600 if d.get('edited') and d.get('author') == PO else 180
    if not 1 <= len(d.get('summary') or '') <= limit:
        errors.append(f'{where}: итог должен содержать от 1 до {limit} знаков')
    if len(d.get('summary') or '') < 5 and not (d.get('edited') and d.get('author') == PO):
        errors.append(f'{where}: итог короче 5 знаков')
    if d.get('author') == PO:
        return errors
    summary = d.get('summary') or ''
    for frag, why in quality_mod.tone_issues(summary, stems):
        errors.append(f'{where} · summary: «{frag}»: {why} [tone]')
    for f, text in (('summary', summary), ('next', d.get('next') or ''),
                    ('escalation', ' '.join(str(v) for v in (d.get('escalation') or {}).values() if isinstance(v, str)))):
        m = quality_mod.SLOP_RE.search(text)
        if m:
            errors.append(f'{where} · {f}: служебная метка «{m.group(0)}» [slop]')
    claim = quality_mod.CLAIM_RE.search(summary)
    if claim and not quality_mod.NEG_CLAIM_RE.search(summary[:claim.end() + 15]) \
            and not closed_keys(team, epic) and not (d.get('basis') or {}).get('closed'):
        errors.append(f'{where} · summary: «{claim.group(0)}» — в спринте направления нет закрытых задач; '
                      f'итог — о том, что подготовлено, или опора basis.closed [evidence]')
    esc = d.get('escalation')
    if esc:
        if not quality_mod.has_owner(esc.get('who') or '', stems or set()):
            errors.append(f'{where} · escalation.who: «{esc.get("who")}» — не человек и не роль [risk_owner]')
        if not quality_mod.has_due(esc.get('by') or ''):
            errors.append(f'{where} · escalation.by: «{esc.get("by")}» — не срок (дата, день, «на синке») [risk_due]')
    return errors


def _stems(team):
    names = set()
    for e in team.get('epics') or []:
        for s in e.get('stories') or []:
            names.add(s.get('assignee') or '')
    return quality_mod._stems(names)


def validate_doc(doc):
    root = schema_mod.load_schema(SCHEMA_PATH)
    return [f'схема: {e.path}: {e.message}' for e in schema_mod.validate(doc, root, root)]


# ------------------------------------------------------------------ запись

def outcome_version(team, epic, direction):
    raw = json.dumps([team.get('sprintName'), epic_hash(team, epic), direction], sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()[:24]


def write(teams, path, slug, entries, author, remark_updates=None, now=None, expected=None, feedback=None):
    """Записать направления команды. entries: {эпик: {summary, next?, escalation?, basis{…}}}.
    → (ошибки, предупреждения, номер версии). Всё или ничего."""
    by_slug = {t['slug']: t for t in teams}
    team = by_slug.get(slug)
    if team is None:
        return [f'[{slug}] такой команды нет в снимке'], [], None
    now = now or _now()
    st = store(path)
    with st.lock():
        doc = current(path)
        doc.setdefault('teams', {})
        cur = doc['teams'].get(slug) or {}
        sprint = team.get('sprintName') or ''
        if cur.get('sprint') != sprint:            # новый спринт — новые итоги; прошлые остаются в истории
            cur = {'sprint': sprint, 'directions': {}}
        cur.setdefault('directions', {})
        remarks = cur.get('remarks') or []
        open_for = {r['epic'] for r in remarks if r.get('state') == 'open'}
        errors, warnings, stems = [], [], _stems(team)
        for epic, d in (entries or {}).items():
            d = dict(d)
            d.setdefault('basis', {})
            d['author'] = d.get('author') or author
            d['at'] = d.get('at') or now
            if author == PO or d['author'] == PO:
                d['author'], d['status'] = PO, 'accepted'
                d['acceptedBy'], d['acceptedAt'] = PO, now
            else:
                d['status'] = 'published'
                d.pop('acceptedBy', None)
                d.pop('acceptedAt', None)
            old = cur['directions'].get(epic) or {}
            if expected is not None and expected != outcome_version(team, epic, old):
                return ['Итог изменился. Откройте актуальную строку и повторите правку.'], [], None
            if expected is None and old.get('status') == 'accepted' and d['author'] != PO \
                    and (old.get('basis') or {}).get('epicHash') == epic_hash(team, epic) and epic not in open_for:
                warnings.append(f'[{slug}] {epic}: итог принят PO, данные и замечаний нет — не переписан')
                continue
            errs = check_direction(slug, epic, d, team, stems)
            if errs:
                errors += errs
                continue
            cur['directions'][epic] = d
        if feedback:
            remarks = [*remarks, feedback]
        for upd in remark_updates or []:
            r = next((x for x in remarks if x.get('id') == upd.get('id')), None)
            if r is None:
                errors.append(f'[{slug}] замечания {upd.get("id")} нет')
                continue
            for k in ('state', 'reply', 'lesson'):
                if upd.get(k):
                    r[k] = upd[k]
        if errors:
            return errors, warnings, None
        cur['remarks'] = remarks
        if not cur['remarks']:
            cur.pop('remarks')
        doc['teams'][slug] = cur
        doc = {'version': 1, 'revision': doc.get('revision') or 0, 'teams': doc['teams']}
        errs = validate_doc(doc)
        if errs:
            return errs, warnings, None
        patch, _, _, base_n, _ = st.plan(doc)
        n = st.record(patch, base_n, author, now)
        st.write_block(st.materialize())
        return [], warnings, n


def from_answers(teams, path, slug, answer, answer_ref=''):
    """Ответ эксперта зоны (collect.py) → записи слоя 2. Направление, не прошедшее проверки, пропускается.
    → (записано: [эпик], пропущено: {эпик: [причины]}, номер версии)."""
    team = next((t for t in teams if t['slug'] == slug), None)
    if team is None or not answer:
        return [], {}, None
    expert = answer.get('expert') or 'агент'
    entries, skipped = {}, {}
    for epic, a in (answer.get('directions') or {}).items():
        if a.get('stale'):
            skipped[epic] = [f'ответ эксперта прошлый (от {a["stale"]}) — не переносим как новый итог']
            continue
        d, errs = direction_from_answer(team, epic, a, expert, answer_ref)
        if errs:
            skipped[epic] = errs
            continue
        entries[epic] = d
    if not entries:
        return [], skipped, None
    errors, warnings, n = write(teams, path, slug, entries, expert)
    if errors:
        for e in errors:
            skipped.setdefault('*', []).append(e)
        return [], skipped, None
    kept = [e for e in entries if not any(e in w for w in warnings)]
    for w in warnings:
        skipped.setdefault(w.split(']')[1].split(':')[0].strip(), []).append(w)
    return kept, skipped, n


def direction_from_answer(team, epic, a, expert, answer_ref=''):
    """Ответ эксперта по направлению → запись слоя 2 и причины, по которым её нельзя ставить на слайд."""
    slug = team['slug']
    effect = (a.get('business_effect') or '').strip()
    if not effect:
        return None, ['нет business_effect']
    d = {'summary': effect, 'author': expert,
         'basis': {'epicHash': epic_hash(team, epic) or '0' * 16,
                   'collectedAt': ((team.get('_meta') or {}).get('collectedAt') or _now())[:19],
                   'closed': closed_keys(team, epic),
                   'memory': [f"{h.get('date', '')} {h.get('source', '')}: {h.get('what', '')}"[:160]
                              for h in (a.get('happened') or [])][:12]}}
    if answer_ref:
        d['basis']['answer'] = answer_ref
    if next_text(a.get('next')):
        d['next'] = next_text(a.get('next'))
    risk = a.get('risk')
    if risk and risk.get('what'):
        d['escalation'] = {'what': risk['what'], 'who': risk.get('need_from') or '', 'by': risk.get('due') or ''}
    errs = check_direction(slug, epic, d, team, _stems(team))
    for f, lim in (('summary', 180), ('next', 100)):
        if len(d.get(f) or '') > lim:
            errs.append(f'{f}: длиннее {lim} знаков ({len(d[f])})')
    for f, lim in (('what', 100), ('who', 60), ('by', 30)):
        if len((d.get('escalation') or {}).get(f) or '') > lim:
            errs.append(f'escalation.{f}: длиннее {lim} знаков')
    return d, errs


def _field_authors(block_path):
    """Кто последним менял поля строк бизнес-блока: {(slug, эпик, поле): (автор, когда)}."""
    out = {}
    for v in layers_mod.Store(block_path).versions():
        for p, val in v.get('patch') or ():
            if len(p) == 5 and p[0] == 'teams' and p[2] == 'streams':
                out[(p[1], p[3], p[4])] = (v.get('author') or '', v.get('at') or '', val)
    return out


def migrate(teams, path, block_doc, block_path, team=None, dry_run=False):
    """PR 2 (docs/interpretation-layer.md): итоги бизнес-блока → слой 2, только то, что стоит сохранить.
    - «Итог», который последним правил PO на слайде, — status accepted: образец тона команды;
    - итог агента, прошедший проверки слоя 2 (тон, доказательство), — published;
    - остальное остаётся в бизнес-блоке (колода показывает его, как раньше) и попадает в отчёт.
    Направления, у которых в слое 2 уже есть итог, не трогает. → {slug: {'accepted': […], 'published': […],
    'skipped': {эпик: [причины]}, 'version': n}}."""
    authors = _field_authors(block_path)
    cur_doc = current(path)
    report = {}
    for t in teams:
        slug = t['slug']
        if team and slug != team:
            continue
        streams = (((block_doc or {}).get('teams') or {}).get(slug) or {}).get('streams') or {}
        have = ((cur_doc.get('teams') or {}).get(slug) or {})
        have = have.get('directions') or {} if have.get('sprint') == t.get('sprintName') else {}
        rep = {'accepted': [], 'published': [], 'skipped': {}, 'version': None}
        entries = {}
        for epic in sprint_epics(t):
            st = streams.get(epic) or {}
            done = (st.get('done') or '').strip()
            if not done or epic in have:
                continue
            author, at, _ = authors.get((slug, epic, 'done'), ('', '', None))
            d = {'summary': done, 'author': PO if quality_mod.is_po(author) else (author or 'агент'),
                 'at': at or _now(),
                 'basis': {'epicHash': epic_hash(t, epic), 'collectedAt': ((t.get('_meta') or {}).get('collectedAt') or _now())[:19],
                           'closed': closed_keys(t, epic), 'memory': ['бизнес-блок (перенос в слой 2)']}}
            nxt = (st.get('next') or '').strip()
            if nxt and len(nxt) <= 100 and not quality_mod.tone_issues(nxt):
                d['next'] = nxt
            errs = check_direction(slug, epic, d, t, _stems(t))
            if len(done) > 180:
                errs.append(f'итог длиннее 180 знаков ({len(done)})')
            if errs:
                rep['skipped'][epic] = errs
                continue
            entries[epic] = d
            rep['accepted' if d['author'] == PO else 'published'].append(epic)
        if entries and not dry_run:
            errors, warnings, n = write(teams, path, slug, entries, 'перенос из бизнес-блока')
            if errors:
                rep['skipped']['*'] = errors
                rep['accepted'], rep['published'] = [], []
            rep['version'] = n
        report[slug] = rep
    return report


def accept(path, slug, epic, by=PO, now=None):
    """PO принял итог: образец голоса команды, агент его не переписывает без замечания или новых данных."""
    st = store(path)
    with st.lock():
        doc = current(path)
        d = ((doc.get('teams') or {}).get(slug) or {}).get('directions', {}).get(epic)
        if not d:
            raise InterpretError(f'[{slug}] {epic}: итога нет — принимать нечего')
        d.update(status='accepted', acceptedBy=by, acceptedAt=now or _now())
        doc = {'version': 1, 'revision': doc.get('revision') or 0, 'teams': doc['teams']}
        patch, _, _, base_n, _ = st.plan(doc)
        n = st.record(patch, base_n, by, now)
        st.write_block(st.materialize())
        return n


def remark(path, slug, epic, text, by, field=None, now=None, sprint=''):
    """Замечание PO к итогу направления → team.remarks (open): следующий опрос эксперта его учтёт."""
    st = store(path)
    with st.lock():
        doc = current(path)
        doc.setdefault('teams', {})
        cur = doc['teams'].setdefault(slug, {'sprint': sprint, 'directions': {}})
        if sprint and cur.get('sprint') != sprint:
            cur = doc['teams'][slug] = {'sprint': sprint, 'directions': {}}
        r = {'id': 'r' + uuid.uuid4().hex[:8], 'epic': epic, 'text': text.strip(), 'by': by,
             'at': now or _now(), 'state': 'open'}
        if field:
            r['field'] = field
        cur.setdefault('remarks', []).append(r)
        doc = {'version': 1, 'revision': doc.get('revision') or 0, 'teams': doc['teams']}
        errs = validate_doc(doc)
        if errs:
            raise InterpretError('; '.join(errs))
        patch, _, _, base_n, _ = st.plan(doc)
        st.record(patch, base_n, by, now)
        st.write_block(st.materialize())
        return r['id']


# ------------------------------------------------------------------ для колоды и вопроса эксперту

def po_slide_edits(block_path):
    """Правки PO на слайде в бизнес-блоке (версии с автором PO): {(slug, эпик, поле): когда}."""
    out = {}
    for v in layers_mod.Store(block_path).versions():
        if not quality_mod.is_po(v.get('author')):
            continue
        for p, _ in v.get('patch') or ():
            if len(p) == 5 and p[0] == 'teams' and p[2] == 'streams':
                out[(p[1], p[3], p[4])] = v.get('at') or ''
    return out


def _answer(root, ref, cache):
    """Ответ эксперта (expert-answers/<slug>/<дата>.json) по basis.answer; нет файла — None."""
    if not ref or root is None:
        return None
    if ref not in cache:
        p = (Path(root) / ref).resolve()
        try:
            cache[ref] = json.loads(p.read_text(encoding='utf-8')) if p.is_relative_to(Path(root).resolve()) else None
        except (OSError, ValueError, AttributeError):
            cache[ref] = None
    return cache[ref]


def _fact_from_memory(line):
    m = re.match(r'^(\d{4}-\d{2}-\d{2})?\s*([\w-]+)?:\s*(.*)$', line or '')
    if not m:
        return {'what': line}
    return {'date': m.group(1) or '', 'source': m.group(2) or '', 'what': m.group(3)}


def why(team, epic, d, doc=None, path=None, answer=None, po_fields=None):
    """«Почему такой итог»: цепочка, по которой агент пришёл к итогу направления — что спросил координатор и
    за какой период, какие данные и факты памяти были у агента, чего он не знал, что говорили бизнесу раньше,
    какие замечания PO учтены, его ход рассуждения, вывод и проверки. Только то, что сохранено; не выдумывает."""
    basis = d.get('basis') or {}
    a = ((answer or {}).get('directions') or {}).get(epic) or {}
    asked = ((answer or {}).get('asked') or {}).get(epic) or {}
    facts = [{k: h.get(k) for k in ('date', 'source', 'what', 'ref') if h.get(k)} for h in a.get('happened') or []] \
        or [_fact_from_memory(m) for m in basis.get('memory') or []]
    said = [h for h in (history(path, team['slug'], epic, 4) if path else []) if h['summary'] != d.get('summary')][:3]
    if not said:
        said = [{'at': '', 'summary': s} for s in asked.get('said') or [] if isinstance(s, str)]
    remarks = [{k: r.get(k) for k in ('text', 'by', 'at', 'state', 'reply') if r.get(k)}
               for r in (((doc or {}).get('teams') or {}).get(team['slug']) or {}).get('remarks') or []
               if r.get('epic') == epic and doc['teams'][team['slug']].get('sprint') == team.get('sprintName')]
    out = {'author': d.get('author'), 'at': d.get('at'), 'status': d.get('status'),
           'stale': basis.get('epicHash') != epic_hash(team, epic), 'collectedAt': basis.get('collectedAt'),
           'closed': basis.get('closed') or [], 'facts': facts, 'unknown': a.get('unknown') or [],
           'reasoning': a.get('reasoning') or [], 'said': said, 'remarks': remarks,
           'result': {'summary': d.get('summary'), 'next': NEXT_DUP.sub('— до ', d.get('next') or ''),
                      'blocker': escalation_text(d.get('escalation'))},
           'source': basis.get('answer') or ''}
    if answer:
        out['period'] = {'since': answer.get('since'), 'until': answer.get('until'), 'askedAt': answer.get('askedAt')}
        out['clarified'] = answer.get('clarified') or ([] if (answer.get('attempts') or 1) < 2
                                                         else ['ответ не прошёл проверку координатора (причины не сохранены)'])
        if a.get('stale'):
            out['answerStale'] = a['stale']
    if asked:
        out['asked'] = {k: asked[k] for k in ('obj', 'kr', 'done', 'total', 'due') if k in asked}
    if (answer or {}).get('voice'):
        out['voice'] = answer['voice'][:3]
    if d.get('acceptedAt'):
        out['acceptedBy'], out['acceptedAt'] = d.get('acceptedBy'), d['acceptedAt']
    if po_fields:
        out['poEdited'] = po_fields
    return out


def _latest_answer(root, team, cache):
    """Последний ответ эксперта команды в этом спринте (expert-answers/<slug>/<дата>.json) → (ссылка, ответ)."""
    d = Path(root) / 'expert-answers' / team['slug'] if root is not None else None
    files = sorted(d.glob('????-??-??.json')) if d is not None and d.is_dir() else []
    start = ((team.get('burndown') or {}).get('start') or '')[:10]
    if not files or files[-1].stem < start:
        return '', None
    ref = f"expert-answers/{team['slug']}/{files[-1].name}"
    return ref, _answer(root, ref, cache)


NEXT_DUP = re.compile(r'— до\s+(?:до|к)\s+', re.I)


def attach(teams, doc, po_edits=None, path=None):
    """Слой 2 → поля business команд снимка: свежий итог заменяет текст строки, у каждой строки — метка
    (автор, дата, принят ли PO, устарел ли). Устаревший итог текст не заменяет: показывается слой 1.
    Правка PO на слайде позже итога агента (po_edits) остаётся: слова PO — достоверный источник."""
    po_edits = po_edits or {}
    used, cache = [], {}
    root = Path(path).parent if path else None
    for team in teams:
        cur = ((doc or {}).get('teams') or {}).get(team['slug']) or {}
        dirs = cur.get('directions') or {}
        if cur.get('sprint') not in (None, '', team.get('sprintName')):
            dirs = {}
        if path:
            team['outcomeVersions'] = {epic: outcome_version(team, epic, dirs.get(epic) or {})
                                       for epic in sprint_epics(team)}
        _proposed(team, dirs, doc, path, root, cache)
        if not dirs:
            continue
        biz = team.setdefault('business', {})
        streams = biz.setdefault('streams', {})
        marks = biz.setdefault('interpretation', {})
        for epic, d in dirs.items():
            h = epic_hash(team, epic)
            if h is None:
                continue
            fresh = (d.get('basis') or {}).get('epicHash') == h
            at = d.get('at') or ''
            po_fields = {f: w for (s_, e_, f), w in po_edits.items() if s_ == team['slug'] and e_ == epic and w > at}
            marks[epic] = {'author': d.get('author'), 'at': (d.get('at') or '')[:10], 'status': d.get('status'),
                           'stale': not fresh,
                           'why': why(team, epic, d, doc, path, _answer(root, (d.get('basis') or {}).get('answer'), cache),
                                      {f: w[:10] for f, w in po_fields.items()})}
            if fresh and d.get('edited'):
                marks[epic]['editedText'] = '\n'.join(filter(None, [d['summary'],
                    'Дальше: ' + d['next'] if d.get('next') else '',
                    'Блокер: ' + escalation_text(d['escalation']) if d.get('escalation') else '']))
            if not fresh:
                continue
            st = streams.setdefault(epic, {})
            for field, value in (('done', d['summary']), ('next', NEXT_DUP.sub('— до ', d.get('next') or '')),
                                 ('blocker', escalation_text(d.get('escalation')))):
                if value and po_edits.get((team['slug'], epic, field), '') <= at:
                    st[field] = value
        used.append(team['slug'])
    return used


def _proposed(team, dirs, doc, path, root, cache):
    """Направления, где эксперт ответил, а итог на слайд не попал (не прошёл проверки): во вкладке «Почему такой
    итог» — его цепочка, предложенный итог и причины. Метки «мнение агента» нет — на слайде текст не агента."""
    ref, answer = _latest_answer(root, team, cache)
    if not answer:
        return
    marks = None
    for epic, a in (answer.get('directions') or {}).items():
        if epic in dirs or epic_hash(team, epic) is None:
            continue
        d, errs = direction_from_answer(team, epic, a, answer.get('expert') or 'агент', ref)
        if d is None:
            d = {'summary': '', 'author': answer.get('expert') or 'агент', 'basis': {'answer': ref}}
        d.setdefault('at', answer.get('askedAt') or '')
        if a.get('stale'):
            errs = [f'эксперт не ответил вовремя — это его прошлый ответ от {a["stale"]}'] + errs
        w = why(team, epic, d, doc, path, answer)
        w.update(stale=False, rejected=errs or ['итог не перенесён на слайд'])
        if marks is None:
            marks = team.setdefault('business', {}).setdefault('interpretation', {})
        marks[epic] = {'author': d['author'], 'at': (d.get('at') or '')[:10], 'rejected': True, 'why': w}


def needs_update(team, doc, epic):
    """Спрашивать ли эксперта о направлении: итога нет, данные эпика изменились после итога или есть открытое
    замечание PO к итогу. Свежий итог без замечаний — не спрашиваем (бюджет LLM)."""
    cur = ((doc or {}).get('teams') or {}).get(team['slug']) or {}
    if cur.get('sprint') not in (None, '', team.get('sprintName')):
        return True
    if any(r.get('epic') == epic for r in open_remarks(doc, team['slug'])):
        return True
    d = (cur.get('directions') or {}).get(epic)
    return not d or (d.get('basis') or {}).get('epicHash') != epic_hash(team, epic)


def history(path, slug, epic, limit=3):
    """Что говорили бизнесу по направлению раньше: разные итоги из истории версий, новые сначала."""
    out, seen = [], set()
    for v in reversed(store(path).versions()):
        for p, val in v.get('patch') or ():
            if list(p[:2]) == ['teams', slug] and len(p) >= 5 and p[2] == 'directions' and p[3] == epic \
                    and p[4] == 'summary' and val and val not in seen:
                seen.add(val)
                out.append({'at': (v.get('at') or '')[:10], 'author': v.get('author'), 'summary': val})
    return out[:limit]


def voice(doc, slug, limit=3):
    """Итоги, принятые или написанные PO, — образец голоса команды для эксперта."""
    dirs = (((doc or {}).get('teams') or {}).get(slug) or {}).get('directions') or {}
    return [d['summary'] for d in dirs.values() if d.get('status') == 'accepted'][:limit]


def open_remarks(doc, slug, sprint=None):
    cur = ((doc or {}).get('teams') or {}).get(slug) or {}
    if sprint is not None and cur.get('sprint') != sprint:
        return []
    return [r for r in cur.get('remarks') or [] if r.get('state') == 'open']


def status_rows(teams, doc):
    rows = []
    for team in teams:
        cur = ((doc or {}).get('teams') or {}).get(team['slug']) or {}
        dirs = cur.get('directions') or {}
        for epic in sprint_epics(team):
            d = dirs.get(epic)
            if not d:
                rows.append({'team': team['slug'], 'epic': epic, 'state': 'нет итога'})
                continue
            fresh = (d.get('basis') or {}).get('epicHash') == epic_hash(team, epic)
            rows.append({'team': team['slug'], 'epic': epic, 'author': d.get('author'), 'at': (d.get('at') or '')[:16],
                         'state': ('принят PO' if d.get('status') == 'accepted' else 'мнение агента')
                                  + ('' if fresh else ' · данные свежее'), 'summary': d.get('summary')})
    return rows
