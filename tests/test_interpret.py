"""Слой 2 «Интерпретация» (interpret.py, ADR 0004): итог спринта — мнение PO-агента поверх данных.

Ответ эксперта зоны переносится в слой 2 без модели-редактора и с проверками; колода показывает свежий итог с
меткой автора, устаревший (данные эпика изменились) — не показывает; принятый PO итог агент не переписывает без
замечания; замечание к итогу попадает в вопрос эксперту. Демо-данные, без сети.
"""
import json
import re
import sys
import threading
import unittest
from unittest import mock
from http.server import BaseHTTPRequestHandler, HTTPServer

import support  # noqa: F401
from test_sprint_business import BizWorkspace, BUSINESS_DIR, business_mod

sys.path.insert(0, str(BUSINESS_DIR))
import interpret as interp  # noqa: E402
import collect as collect_mod  # noqa: E402

GOOD = 'Партнёры передают заказы без ручного ввода: приём событий проверен и включён для первых клиентов.'
BAD = '3 из 9 (33%); тест (INIT-132) закрыт, релиз сегодня 10:00'


class InterpretTest(unittest.TestCase):
    def setUp(self):
        self.ws = BizWorkspace()
        self.addCleanup(self.ws.cleanup)
        self.team = self.ws.teams[0]
        self.slug = self.team['slug']
        epics = [e['epicKey'] for e in self.team['epics'] if e.get('epicKey') and e.get('stories')]
        self.e1, self.e2 = epics[0], epics[1]
        self.path = interp.path_for(self.ws.biz_file)

    def answer(self, **dirs):
        return {'expert': f'po-{self.slug}', 'until': '2026-12-02',
                'directions': {k: {'happened': [{'what': 'приём событий включён', 'date': '2026-12-01',
                                                 'source': 'daily'}], **v} for k, v in dirs.items()}}

    def page_team(self):
        return next(t for t in self.ws.page_teams_of(self.ws.biz_page) if t['slug'] == self.slug)

    def test_editor_then_agent_revise_only_interpretation(self):
        cfg = business_mod.ins.load_config(self.ws.config)
        original_data = cfg.data.read_bytes()
        manual = "Проверяем оформление заказа.\nБлокер: Замены QA нет."
        request = {'mode': 'edit', 'text': manual, 'sprint': self.team['sprintName'],
                   'expected': interp.outcome_version(self.team, self.e1, {})}
        def edit(body):
            return business_mod.edit_outcome(cfg, business_mod.ins.load_teams(cfg.data), self.slug, self.e1, body)

        self.assertEqual(manual, edit(request)['text'])
        with self.assertRaisesRegex(ValueError, 'Итог изменился'):
            edit(dict(request, text='Чужой устаревший черновик'))
        with self.assertRaisesRegex(ValueError, '600'):
            edit(dict(request, text='я' * 601))
        expert = mock.Mock()
        expert.ask.return_value = (json.dumps({'summary': GOOD}), 'test')
        with mock.patch.object(collect_mod, 'client_for', return_value=expert):
            result = edit({'mode': 'revise', 'text': 'Убери фразу «Замены QA нет».',
                           'who': 'Тимур', 'sprint': self.team['sprintName']})
        self.assertIn(manual.splitlines()[0], expert.ask.call_args.args[1])
        self.assertEqual(GOOD, result['text'])
        row = self.page_team()['business']['interpretation'][self.e1]
        self.assertEqual(GOOD, row['editedText'])
        state = interp.current(self.path)['teams'][self.slug]
        self.assertEqual('applied', state['remarks'][0]['state'])
        self.assertEqual('po-' + self.slug, state['directions'][self.e1]['author'])
        self.assertEqual(original_data, cfg.data.read_bytes())
        self.assertFalse(self.ws.biz_file.exists())

    def test_answer_to_layer2_and_deck(self):
        """business_effect → «Итог спринта» на колоде с меткой «мнение агента»; язык трекера не проходит."""
        ans = self.answer(**{self.e1: {'business_effect': GOOD, 'next': {'what': 'включить всем партнёрам', 'due': '15.12'}},
                             self.e2: {'business_effect': BAD}})
        kept, skipped, n = interp.from_answers(self.ws.teams, self.path, self.slug, ans, 'expert-answers/x.json')
        self.assertEqual([self.e1], kept)
        self.assertIn(self.e2, skipped)
        self.assertTrue(any('[tone]' in w for w in skipped[self.e2]), skipped)
        d = interp.current(self.path)['teams'][self.slug]['directions'][self.e1]
        self.assertEqual('published', d['status'])
        self.assertEqual('включить всем партнёрам — до 15.12', d['next'])
        self.assertEqual('expert-answers/x.json', d['basis']['answer'])
        self.assertEqual(0, self.ws.bcli('render').returncode)
        t = self.page_team()
        self.assertEqual(GOOD, t['business']['streams'][self.e1]['done'])
        self.assertFalse(t['business']['interpretation'][self.e1]['stale'])
        self.assertIn('interpMark', self.ws.biz_page.read_text(encoding='utf-8'))

    def test_why_chain_on_deck(self):
        """«Почему такой итог»: на колоде — период вопроса, данные координатора, факты памяти с источником,
        неизвестное, ход рассуждения агента, прошлый итог, вывод и файл ответа."""
        old = 'Партнёры видят статус заказа в личном кабинете без звонка в поддержку.'
        interp.from_answers(self.ws.teams, self.path, self.slug, self.answer(**{self.e1: {'business_effect': old}}))
        ans = self.answer(**{self.e1: {'business_effect': GOOD, 'unknown': ['дата включения всем партнёрам'],
                                       'reasoning': ['дейли 01.12: приём событий включён → партнёры шлют заказы сами',
                                                     'поэтому итог — про партнёров, а не про задачи'],
                                       'next': {'what': 'включить всем партнёрам', 'due': 'до 15.12'}}})
        ans.update(since='2026-11-23', askedAt='2026-12-02T10:00:00+03:00', attempts=2, clarified=['нет даты у факта'],
                   asked={self.e1: {'done': 2, 'total': 5, 'due': '2026-12-20', 'kr': 'KR 1.4'}}, voice=['Образец PO.'])
        ref = f'expert-answers/{self.slug}/2026-12-02.json'
        f = self.path.parent / ref
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(ans, ensure_ascii=False), encoding='utf-8')
        kept, _, _ = interp.from_answers(self.ws.teams, self.path, self.slug, ans, ref)
        self.assertEqual([self.e1], kept)
        self.assertEqual(0, self.ws.bcli('render').returncode)
        w = self.page_team()['business']['interpretation'][self.e1]['why']
        self.assertEqual({'since': '2026-11-23', 'until': '2026-12-02', 'askedAt': '2026-12-02T10:00:00+03:00'}, w['period'])
        self.assertEqual({'done': 2, 'total': 5, 'due': '2026-12-20', 'kr': 'KR 1.4'}, w['asked'])
        self.assertEqual([{'what': 'приём событий включён', 'date': '2026-12-01', 'source': 'daily'}], w['facts'])
        self.assertEqual(['дата включения всем партнёрам'], w['unknown'])
        self.assertEqual(2, len(w['reasoning']))
        self.assertEqual(['нет даты у факта'], w['clarified'])
        self.assertEqual(['Образец PO.'], w['voice'])
        self.assertEqual([old], [x['summary'] for x in w['said']])
        self.assertEqual(GOOD, w['result']['summary'])
        self.assertEqual('включить всем партнёрам — до 15.12', w['result']['next'])   # без «до до»
        self.assertEqual(ref, w['source'])
        self.assertFalse(w['stale'])
        self.assertIn('Почему такой итог', self.ws.biz_page.read_text(encoding='utf-8'))

    def test_why_without_answer_file_uses_basis(self):
        """Файла ответа нет (перенос, старый ответ) — опора из basis.memory, без выдумок."""
        interp.from_answers(self.ws.teams, self.path, self.slug, self.answer(**{self.e1: {'business_effect': GOOD}}),
                            'expert-answers/нет/файла.json')
        self.assertEqual(0, self.ws.bcli('render').returncode)
        w = self.page_team()['business']['interpretation'][self.e1]['why']
        self.assertEqual([{'date': '2026-12-01', 'source': 'daily', 'what': 'приём событий включён'}], w['facts'])
        self.assertEqual([], w['reasoning'])
        self.assertNotIn('period', w)

    def test_why_for_answer_not_on_slide(self):
        """Эксперт ответил, но итог не прошёл проверки: во вкладке — его цепочка, предложенный итог и причина;
        метки «мнение агента» нет (на слайде текст не агента)."""
        ans = self.answer(**{self.e2: {'business_effect': BAD, 'reasoning': ['тест закрыт → релиз сегодня']}})
        ans.update(since='2026-11-23', askedAt='2026-12-02T10:00:00+03:00')
        ref = f'expert-answers/{self.slug}/2099-12-02.json'
        f = self.path.parent / ref
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(ans, ensure_ascii=False), encoding='utf-8')
        kept, skipped, _ = interp.from_answers(self.ws.teams, self.path, self.slug, ans, ref)
        self.assertIn(self.e2, skipped)
        self.assertEqual(0, self.ws.bcli('render').returncode)
        m = self.page_team()['business']['interpretation'][self.e2]
        self.assertTrue(m['rejected'])
        self.assertEqual(BAD, m['why']['result']['summary'])
        self.assertEqual(['тест закрыт → релиз сегодня'], m['why']['reasoning'])
        self.assertTrue(any('[tone]' in r for r in m['why']['rejected']), m['why']['rejected'])

    def test_due_with_do_prefix_not_doubled(self):
        """Срок агента «до 29.12» — на слайде «до 29.12», а не «до до 29.12» (и в «Дальше», и в блокере)."""
        self.assertEqual('X — до 29.12', interp.next_text({'what': 'X', 'due': 'до 29.12'}))
        self.assertEqual('X — до 15.12', interp.next_text({'what': 'X', 'due': 'к 15.12'}))
        self.assertEqual('стоит — ждём PMO до 29.12',
                         interp.escalation_text({'what': 'стоит', 'who': 'PMO', 'by': 'до 29.12'}))

    def test_later_po_slide_edit_wins(self):
        """Правка PO на слайде (версия бизнес-блока с автором PO) позже итога агента — на колоде слово PO."""
        interp.from_answers(self.ws.teams, self.path, self.slug, self.answer(**{self.e1: {'business_effect': GOOD}}))
        doc = {'version': 1, 'author': 'PO', 'generatedAt': '2099-01-01T10:00:00+03:00',
               'teams': {self.slug: {'dataHash': 'a' * 64, 'streams': {self.e1: {'done': 'Текст PO со слайда.'}}}}}
        draft = self.ws.dir / 'po-edit.json'
        draft.write_text(json.dumps(doc, ensure_ascii=False), encoding='utf-8')
        proc = self.ws.bcli('apply', '--draft', str(draft))
        self.assertEqual(0, proc.returncode, proc.stdout)
        self.assertEqual('Текст PO со слайда.', self.page_team()['business']['streams'][self.e1]['done'])

    def test_changed_data_marks_stale_and_falls_back_to_layer1(self):
        interp.from_answers(self.ws.teams, self.path, self.slug, self.answer(**{self.e1: {'business_effect': GOOD}}))
        data = json.loads(self.ws.data.read_text(encoding='utf-8'))
        t = next(x for x in data if x['slug'] == self.slug)
        story = next(e for e in t['epics'] if e.get('epicKey') == self.e1)['stories'][0]
        story['statusChanged'] = '2026-09-01T10:00:00.000+0300'  # данные эпика изменились (дата смены статуса)
        self.ws.data.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        self.assertEqual(0, self.ws.bcli('render').returncode)
        pt = self.page_team()
        self.assertTrue(pt['business']['interpretation'][self.e1]['stale'])
        self.assertNotEqual(GOOD, (pt['business'].get('streams', {}).get(self.e1) or {}).get('done'),
                            'устаревший итог не выдаётся за текущий')

    def test_accepted_is_kept_until_remark(self):
        interp.from_answers(self.ws.teams, self.path, self.slug, self.answer(**{self.e1: {'business_effect': GOOD}}))
        interp.accept(self.path, self.slug, self.e1)
        other = 'Партнёры видят статус заказа в личном кабинете без звонка в поддержку.'
        kept, skipped, _ = interp.from_answers(self.ws.teams, self.path, self.slug,
                                               self.answer(**{self.e1: {'business_effect': other}}))
        self.assertEqual([], kept)
        self.assertEqual(GOOD, interp.current(self.path)['teams'][self.slug]['directions'][self.e1]['summary'])
        interp.remark(self.path, self.slug, self.e1, 'добавь, для кого включили', 'PO')
        kept, _, _ = interp.from_answers(self.ws.teams, self.path, self.slug,
                                         self.answer(**{self.e1: {'business_effect': other}}))
        self.assertEqual([self.e1], kept, 'замечание PO — повод переписать принятый итог')

    def test_escalation_needs_owner_and_due(self):
        bad = self.answer(**{self.e1: {'business_effect': GOOD, 'risk': {'what': 'нет доступа к очереди',
                                                                         'need_from': 'кто-то', 'due': 'потом'}}})
        kept, skipped, _ = interp.from_answers(self.ws.teams, self.path, self.slug, bad)
        self.assertEqual([], kept)
        self.assertTrue(any('risk_owner' in w for w in skipped[self.e1]) and any('risk_due' in w for w in skipped[self.e1]))
        ok = self.answer(**{self.e1: {'business_effect': GOOD, 'risk': {'what': 'нет доступа к очереди',
                                                                        'need_from': 'DevOps', 'due': '05.12'}}})
        kept, _, _ = interp.from_answers(self.ws.teams, self.path, self.slug, ok)
        self.assertEqual([self.e1], kept)
        self.assertEqual(0, self.ws.bcli('render').returncode)
        self.assertEqual('нет доступа к очереди — ждём DevOps до 05.12',
                         self.page_team()['business']['streams'][self.e1]['blocker'])

    def test_remark_and_history_reach_expert_question(self):
        interp.from_answers(self.ws.teams, self.path, self.slug, self.answer(**{self.e1: {'business_effect': GOOD}}))
        interp.accept(self.path, self.slug, self.e1)
        interp.remark(self.path, self.slug, self.e1, 'не упоминай внутренние стенды', 'PO')
        proc = self.ws.bcli('collect', '--dry-run', '--team', self.slug)
        self.assertEqual(0, proc.returncode, proc.stdout + proc.stderr)
        self.assertIn(f'говорили бизнесу', proc.stdout)
        self.assertIn('замечание PO к итогу: «не упоминай внутренние стенды»', proc.stdout)
        self.assertIn('образец тона', proc.stdout)
        self.assertIn('«Итог спринта» на слайде', proc.stdout)

    def test_expert_answer_tone_problems_go_to_followup(self):
        dirs = [{'epic': self.e1}]
        _, problems = collect_mod.validate({'directions': [{'epic': self.e1, 'business_effect': '3 из 9 (33%), в ревью',
                                                            'happened': [{'what': 'x', 'date': '2026-12-01',
                                                                          'source': 'daily'}]}]}, dirs)
        self.assertTrue(any('3 из 9' in p for p in problems), problems)

    def test_cli_status_and_put(self):
        h = interp.epic_hash(self.team, self.e1)
        draft = self.ws.dir / 'interp-draft.json'
        draft.write_text(json.dumps({'directions': {self.e1: {
            'summary': GOOD, 'basis': {'epicHash': h, 'collectedAt': '2026-12-02T08:30'}}}}, ensure_ascii=False),
            encoding='utf-8')
        proc = self.ws.bcli('interpret', 'put', '--team', self.slug, '--author', f'po-{self.slug}', '--file', str(draft))
        self.assertEqual(0, proc.returncode, proc.stdout)
        proc = self.ws.bcli('interpret', 'status', '--team', self.slug)
        self.assertRegex(proc.stdout, re.escape(self.e1) + r'\s+мнение агента')
        self.assertIn('нет итога', proc.stdout)

    def test_migrate_keeps_po_words_and_clean_texts_only(self):
        """Перенос в слой 2: правка PO на слайде — «принято PO», чистый итог агента — «мнение агента»,
        итог на языке трекера остаётся в бизнес-блоке; повторный перенос ничего не трогает."""
        doc = {'version': 1, 'author': 'po-agent', 'generatedAt': '2026-12-01T09:00:00+03:00',
               'teams': {self.slug: {'dataHash': 'a' * 64, 'streams': {self.e2: {'done': GOOD}}}}}
        draft = self.ws.dir / 'agent.json'
        draft.write_text(json.dumps(doc, ensure_ascii=False), encoding='utf-8')
        proc = self.ws.bcli('apply', '--draft', str(draft))
        self.assertEqual(0, proc.returncode, proc.stdout)
        po = {'version': 1, 'author': 'PO', 'generatedAt': '2026-12-02T09:00:00+03:00',
              'teams': {self.slug: {'dataHash': 'a' * 64, 'streams': {self.e1: {'done': 'Партнёры подключаются сами, без звонка в поддержку.'}}}}}
        draft.write_text(json.dumps(po, ensure_ascii=False), encoding='utf-8')
        self.assertEqual(0, self.ws.bcli('apply', '--draft', str(draft)).returncode)
        proc = self.ws.bcli('interpret', 'migrate', '--dry-run')
        self.assertEqual(0, proc.returncode, proc.stdout)
        self.assertIn('пробный прогон', proc.stdout)
        self.assertFalse(self.path.exists(), 'dry-run слой 2 не создаёт')
        proc = self.ws.bcli('interpret', 'migrate')
        self.assertEqual(0, proc.returncode, proc.stdout)
        dirs = interp.current(self.path)['teams'][self.slug]['directions']
        self.assertEqual('accepted', dirs[self.e1]['status'])
        self.assertEqual('PO', dirs[self.e1]['author'])
        self.assertIn(self.e2, dirs)
        self.assertEqual('published', dirs[self.e2]['status'])
        self.assertEqual(['Партнёры подключаются сами, без звонка в поддержку.'], interp.voice(interp.current(self.path), self.slug))
        n = len(interp.store(self.path).versions())
        self.ws.bcli('interpret', 'migrate')
        self.assertEqual(n, len(interp.store(self.path).versions()), 'повторный перенос не пишет')

    def test_migrate_leaves_tracker_language_in_block(self):
        block = {'teams': {self.slug: {'streams': {self.e1: {'done': BAD}}}}}
        rep = interp.migrate(self.ws.teams, self.path, block, self.ws.biz_file, self.slug)
        self.assertIn(self.e1, rep[self.slug]['skipped'])
        self.assertFalse(self.path.exists())

    def test_collect_changed_asks_only_what_needs_update(self):
        """collect --changed: свежий итог без замечаний — не спрашиваем; замечание PO или изменившиеся данные — спрашиваем."""
        interp.from_answers(self.ws.teams, self.path, self.slug, self.answer(**{self.e1: {'business_effect': GOOD}}))
        proc = self.ws.bcli('collect', '--dry-run', '--changed', '--team', self.slug)
        self.assertEqual(0, proc.returncode, proc.stdout + proc.stderr)
        self.assertNotIn(f'- {self.e1} —', proc.stdout, 'свежий итог не переспрашиваем')
        self.assertIn(f'- {self.e2} —', proc.stdout, 'итога нет — спрашиваем')
        interp.remark(self.path, self.slug, self.e1, 'добавь, для кого включили', 'PO')
        proc = self.ws.bcli('collect', '--dry-run', '--changed', '--team', self.slug)
        self.assertIn(f'- {self.e1} —', proc.stdout, 'замечание PO к итогу — повод спросить')

    def test_collect_without_token_fails_clearly(self):
        proc = self.ws.bcli('collect', '--changed', '--apply', '--team', self.slug,
                            '--token-file', str(self.ws.dir / 'нет-токена'))
        self.assertNotEqual(0, proc.returncode)
        self.assertIn('✗', proc.stdout)

    def test_collect_apply_end_to_end(self):
        """collect --changed --apply: эксперт (поддельный шлюз A2A) отвечает — итог в слое 2 и на колоде, без редактора."""
        e1 = self.e1
        reply = json.dumps({'team': self.slug, 'directions': [{
            'epic': e1, 'happened': [{'what': 'приём событий включён', 'date': '2026-12-01', 'source': 'daily'}],
            'business_effect': GOOD, 'next': {'what': 'включить всем партнёрам', 'due': '15.12'}, 'risk': None,
            'unknown': [], 'reasoning': ['дейли 01.12 → партнёры шлют заказы сами']}]}, ensure_ascii=False)

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                task = {'id': 't1', 'contextId': 'ctx-1', 'status': {'state': 'TASK_STATE_COMPLETED'},
                        'artifacts': [{'parts': [{'text': reply}]}]}
                out = json.dumps({'jsonrpc': '2.0', 'id': body['id'], 'result': {'task': task}}).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            def log_message(self, *a):
                pass

        srv = HTTPServer(('127.0.0.1', 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        token = self.ws.dir / 'a2a-token'
        token.write_text('T')
        token.chmod(0o600)
        # в спринте одно направление нуждается в итоге — остальные уже свежие
        others = {e: {'business_effect': 'Партнёры видят статус заказа в личном кабинете.'}
                  for e in interp.sprint_epics(self.team) if e != e1}
        interp.from_answers(self.ws.teams, self.path, self.slug, self.answer(**others))
        proc = self.ws.bcli('collect', '--changed', '--apply', '--team', self.slug,
                            '--a2a-url', f'http://127.0.0.1:{srv.server_port}', '--token-file', str(token))
        self.assertIn('слой 2: записано 1', proc.stdout, proc.stdout + proc.stderr)
        self.assertEqual(GOOD, self.page_team()['business']['streams'][e1]['done'])
        saved = collect_mod.latest(self.ws.biz_file, self.slug)
        self.assertIn(e1, saved['asked'])                       # что координатор дал эксперту — сохранено
        w = self.page_team()['business']['interpretation'][e1]['why']
        self.assertEqual(['дейли 01.12 → партнёры шлют заказы сами'], w['reasoning'])
        self.assertIn('since', w['period'])

    def test_legacy_percentage_uses_date_of_the_field(self):
        path = self.ws.biz_file
        st = business_mod.layers_mod.Store(path)
        prefix = ('teams', self.slug, 'streams', self.e1)
        self.team['burndown'] = {'start': '2026-12-02', 'end': '2026-12-16'}
        with st.lock():
            st.record([(prefix + ('readiness',), 95)], 0, 'PO', '2026-10-07T12:00:00+03:00')
            st.record([(prefix + ('kr',), 'Текущая цель')], 1, 'PO', '2026-12-10T12:00:00+03:00')
        def visible():
            return business_mod.scoped_ratings(st.materialize(), [self.team], path)['teams'][self.slug]['streams'][self.e1]
        self.assertNotIn('readiness', visible())
        with st.lock():
            st.record([(prefix + ('readiness',), 12)], 2, 'PO', '2026-12-11T12:00:00+03:00')
        self.assertEqual(12, visible()['readiness'])

    def test_percentages_follow_sprint_even_for_same_epic(self):
        cfg = business_mod.ins.load_config(self.ws.config)
        original_data = cfg.data.read_bytes()
        request = {'mode': 'percentage', 'sprint': self.team['sprintName'], 'expected': None}
        def edit(metric, value, **extra):
            return business_mod.edit_percentage(cfg, self.slug, self.e1, dict(request, metric=metric, value=value, **extra))
        def stream():
            return self.page_team()['business']['streams'].get(self.e1, {})
        edit('readiness', 0)
        edit('initiativeProgress', 100)
        self.assertEqual((0, 100), (stream()['readiness'], stream()['initiativeProgress']))
        with self.assertRaisesRegex(ValueError, 'изменилась'):
            edit('readiness', 90)
        edit('readiness', None, expected=0)
        self.assertNotIn('readiness', stream())
        self.assertEqual(100, stream()['initiativeProgress'])
        edit('readiness', 95)
        self.assertEqual(original_data, cfg.data.read_bytes())
        updated = json.dumps(self.team, ensure_ascii=False).replace(json.dumps(request['sprint'], ensure_ascii=False),
                                                                   '"Следующий спринт"')
        cfg.data.write_text(json.dumps([json.loads(updated), *self.ws.teams[1:]]))
        business_mod.render(cfg)
        self.assertNotIn('readiness', stream())
        self.assertNotIn('initiativeProgress', stream())
        with self.assertRaisesRegex(ValueError, 'Спринт'):
            edit('initiativeProgress', 17, expected=100)

    def test_new_sprint_starts_clean(self):
        interp.from_answers(self.ws.teams, self.path, self.slug, self.answer(**{self.e1: {'business_effect': GOOD}}))
        interp.remark(self.path, self.slug, self.e1, 'замечание прошлого спринта', 'PO',
                      sprint=self.team['sprintName'])
        self.team['sprintName'] = 'Следующий спринт'
        self.assertEqual([], interp.open_remarks(interp.current(self.path), self.slug, self.team['sprintName']))
        other = 'Партнёры видят статус заказа в личном кабинете без звонка в поддержку.'
        interp.from_answers(self.ws.teams, self.path, self.slug, self.answer(**{self.e2: {'business_effect': other}}))
        cur = interp.current(self.path)['teams'][self.slug]
        self.assertEqual('Следующий спринт', cur['sprint'])
        self.assertEqual([], cur.get('remarks', []))
        self.assertEqual([self.e2], list(cur['directions']))
        self.assertEqual(GOOD, interp.history(self.path, self.slug, self.e1)[0]['summary'], 'прошлый итог — в истории')


if __name__ == '__main__':
    unittest.main()
