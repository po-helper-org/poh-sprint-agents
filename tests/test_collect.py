"""Координатор «Собираю отчёт» (collect.py): опрос PO-агентов зон по A2A — без сети к Hermes.

Проверяется код вокруг экспертов: направления и вопрос, разбор и проверка ответа, один уточняющий вопрос,
прошлый ответ при молчании эксперта, период, протокол A2A на локальном HTTP-сервере и CLI collect --dry-run.
"""
import io
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
from unittest import mock
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import support
from test_sprint_business import BizWorkspace, BUSINESS_DIR

sys.path.insert(0, str(BUSINESS_DIR))
import collect as C  # noqa: E402

DIRS = [{'epic': 'GDSLV-1', 'title': 'Витрина TicketsCloud', 'obj': 'OBJ 1', 'kr': 'KR 1.5 — витрина продаёт TC',
         'done': 3, 'total': 5, 'due': '2026-12-15'},
        {'epic': 'GDSLV-2', 'title': 'Переезд web_db', 'obj': 'OBJ 1', 'kr': '', 'done': 0, 'total': 2, 'due': ''}]


def good_answer():
    return {'team': 'gds', 'directions': [
        {'epic': 'GDSLV-1', 'happened': [{'what': 'продажа TC проверена на стенде', 'date': '2026-11-28',
                                          'source': 'daily', 'ref': '900'}],
         'business_effect': 'покупатели смогут купить билеты TicketsCloud на витрине с 15.12',
         'next': {'what': 'выпуск для покупателей', 'due': '15.12'}, 'risk': None, 'unknown': []},
        {'epic': 'GDSLV-2', 'happened': [], 'business_effect': '', 'next': {}, 'risk': None,
         'unknown': ['за период на дейли не обсуждали']}]}


class FakeClient:
    def __init__(self, replies):
        self.replies, self.calls = list(replies), []

    def ask(self, agent, message, context_id=None, timeout=0):
        self.calls.append((agent, message, context_id))
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r, context_id


class ValidateTest(unittest.TestCase):
    def test_good_answer_passes(self):
        got, problems = C.validate(good_answer(), DIRS)
        self.assertEqual([], problems)
        self.assertEqual('daily', got['GDSLV-1']['happened'][0]['source'])
        self.assertEqual(['за период на дейли не обсуждали'], got['GDSLV-2']['unknown'])

    def test_problems_are_named(self):
        bad = good_answer()
        d = bad['directions'][0]
        d['happened'].append({'what': 'кластер закрыт', 'date': 'вчера', 'source': 'чат'})
        d['business_effect'] = 'закрыли GDSLV-2313'
        d['risk'] = {'what': 'нет контракта TC'}
        bad['directions'].pop(1)
        bad['directions'].append({'epic': 'XYZ-9', 'happened': []})
        _, problems = C.validate(bad, DIRS)
        text = '\n'.join(problems)
        for part in ('нет даты', 'источник не из', 'ключ задачи', 'от кого нужно решение', 'XYZ-9 нет в списке',
                     'нет ответа по направлениям: GDSLV-2'):
            self.assertIn(part, text)

    def test_extract_json_fenced_and_plain(self):
        doc = good_answer()
        self.assertEqual(doc, C.extract_json('Вот ответ:\n```json\n' + json.dumps(doc) + '\n```'))
        self.assertEqual(doc, C.extract_json('Warning: Unknown toolsets: a2a\n' + json.dumps(doc)))
        with self.assertRaises(C.CollectError):
            C.extract_json('не знаю')


class CollectTeamTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.biz = self.tmp / 'reports' / 'sprint-business.json'
        self.biz.parent.mkdir()
        self.team = {'slug': 'gds', 'team': 'GDS', 'dataHash': 'h'}

    def test_question_lists_directions_and_rules(self):
        q = C.question('GDS', 'gds', '2026-11-17', '2026-12-01', DIRS, {'OBJ 1': 'Отделение витрины'})
        self.assertIn('- GDSLV-1 — Витрина TicketsCloud; KR 1.5 — витрина продаёт TC; цель OBJ 1: Отделение витрины; '
                      'в спринте закрыто 3 из 5; срок эпика 2026-12-15', q)
        self.assertIn('Jira не открывай', q)
        self.assertIn('2026-11-17 — 2026-12-01', q)

    def test_followup_once_then_saved(self):
        bad = good_answer()
        bad['directions'][0]['happened'][0]['date'] = ''
        client = FakeClient([json.dumps(bad), '```json\n' + json.dumps(good_answer()) + '\n```'])
        doc = C.collect_team(client, self.biz, self.team, DIRS, 'po-gds', '2026-11-17', '2026-12-01')
        self.assertEqual(('ok', 2, []), (doc['status'], doc['attempts'], doc['problems']))
        self.assertIn('нет даты', client.calls[1][1])
        self.assertEqual(client.calls[0][2], client.calls[1][2], 'уточнение — в том же разговоре')
        saved = json.loads(Path(doc['path']).read_text(encoding='utf-8'))
        self.assertEqual('po-gds', saved['expert'])
        self.assertEqual(saved, C.latest(self.biz, 'gds'))

    def test_still_bad_after_followup_is_partial(self):
        bad = good_answer()
        bad['directions'].pop(1)
        doc = C.collect_team(FakeClient([json.dumps(bad), json.dumps(bad)]), self.biz, self.team, DIRS,
                             'po-gds', '2026-11-17', '2026-12-01')
        self.assertEqual('partial', doc['status'])
        self.assertIn('GDSLV-1', doc['directions'])

    def test_silent_expert_keeps_previous_answer(self):
        C.collect_team(FakeClient([json.dumps(good_answer())]), self.biz, self.team, DIRS, 'po-gds',
                       '2026-11-03', '2026-11-17')
        doc = C.collect_team(FakeClient([C.CollectError('po-gds: поручение в состоянии failed')]), self.biz,
                             self.team, DIRS, 'po-gds', '2026-11-17', '2026-12-01')
        self.assertEqual(('no_answer', '2026-11-17'), (doc['status'], doc['staleFrom']))
        self.assertEqual('2026-11-17', doc['directions']['GDSLV-1']['stale'])

    def test_period_continues_from_previous_answer(self):
        self.assertEqual(('2026-11-17', '2026-12-01'), C.period(self.biz, 'gds', until='2026-12-01'))
        C.save(self.biz, 'gds', {'until': '2026-11-20', 'directions': {}})
        self.assertEqual(('2026-11-20', '2026-12-01'), C.period(self.biz, 'gds', until='2026-12-01'))

    def test_missing_token_explains_where_from(self):
        with self.assertRaises(C.CollectError) as ctx:
            C.load_token(str(self.tmp / 'нет-файла'))
        self.assertIn('install-server.py', str(ctx.exception))


class A2AProtocolTest(unittest.TestCase):
    """Тот же протокол, что у моста: SendMessage, затем GetTask, пока поручение в работе; токен — Bearer."""

    def test_send_then_poll_until_completed(self):
        seen = []

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                seen.append((self.path, body['method'], self.headers['Authorization']))
                state = 'TASK_STATE_WORKING' if body['method'] == 'SendMessage' else 'TASK_STATE_COMPLETED'
                task = {'id': 't1', 'contextId': 'ctx-1', 'status': {'state': state},
                        'artifacts': [{'parts': [{'text': '{"ok": 1}'}]}] if state.endswith('COMPLETED') else []}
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
        client = C.A2A(f'http://127.0.0.1:{srv.server_port}', 'T', sleep=lambda s: None)
        text, ctx = client.ask('po-gds', 'вопрос', 'ctx-1', timeout=30)
        self.assertEqual(('{"ok": 1}', 'ctx-1'), (text, ctx))
        self.assertEqual([('/po-gds/', 'SendMessage', 'Bearer T'), ('/po-gds/', 'GetTask', 'Bearer T')], seen)


class DirectTest(unittest.TestCase):
    """Эксперт без агентного цикла: память агента (agent-reflection memory) + вызов модели; без сети."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.biz = self.tmp / 'reports' / 'sprint-business.json'
        self.biz.parent.mkdir()
        self.sent, self.mem = [], []

    def fake(self, replies, codes=None):
        codes = list(codes or [])

        def urlopen(req, timeout):
            body = json.loads(req.data)
            self.sent.append((req.get_header('Authorization'), body))
            code = codes.pop(0) if codes else 200
            if code != 200:
                raise urllib.error.HTTPError(req.full_url, code, 'x', {}, io.BytesIO(b'expired'))
            out = {'choices': [{'message': {'content': replies.pop(0)}, 'finish_reason': 'stop'}],
                   'usage': {'prompt_tokens': 30000, 'completion_tokens': 2000,
                             'prompt_tokens_details': {'cached_tokens': 10000}}}
            return mock.MagicMock(__enter__=lambda s_: io.BytesIO(json.dumps(out).encode()), __exit__=lambda *a: False)
        return urlopen

    def client(self, keys=('k1',)):
        def memory(team):
            self.mem.append(team)
            return '## 7a. Дейли по целям\n\n28.11 продажа TC проверена на стенде'
        return C.Direct(list(keys), memory=memory)

    def test_memory_once_followup_in_same_conversation_and_credits(self):
        bad = good_answer()
        bad['directions'][0]['happened'][0]['date'] = ''
        with mock.patch('urllib.request.urlopen', self.fake([json.dumps(bad), json.dumps(good_answer())])):
            doc = C.collect_team(self.client(), self.biz, {'slug': 'gds', 'team': 'GDS'}, DIRS, 'po-gds',
                                 '2026-11-17', '2026-12-01')
        self.assertEqual(('ok', 2), (doc['status'], doc['attempts']))
        self.assertEqual(['gds'], self.mem, 'память собирается один раз на разговор')
        first, second = self.sent[0][1], self.sent[1][1]
        self.assertEqual({'type': 'disabled'}, first['thinking'])
        self.assertEqual('glm-5.4', first['model'])
        self.assertIn('продажа TC проверена', first['messages'][0]['content'])
        self.assertIn('Инструментов нет', first['messages'][0]['content'])
        self.assertEqual(['system', 'user', 'assistant', 'user'], [m['role'] for m in second['messages']])
        self.assertIn('ответ не принят', second['messages'][-1]['content'])
        # (20 000 × 4,6 + 10 000 × 1,1 + 2 000 × 16) / 10 000 = 13,5 за вызов
        self.assertEqual(('direct', 27.0), (doc['via'], doc['credits']))
        self.assertIn('direct, кредитов 27.0', C.summary(doc))

    def test_next_key_on_401(self):
        with mock.patch('urllib.request.urlopen', self.fake(['{}'], codes=[401])):
            text, _ = self.client(('old', 'new')).ask('po-gds', 'вопрос', 'c1')
        self.assertEqual('{}', text)
        self.assertEqual(['Bearer old', 'Bearer new'], [a for a, _ in self.sent])

    def test_memory_failure_keeps_previous_answer(self):
        C.save(self.biz, 'gds', {'until': '2026-11-17', 'directions': {'GDSLV-1': {'epic': 'GDSLV-1'}}})

        def broken(team):
            raise C.CollectError('память gds: код 2')
        doc = C.collect_team(C.Direct(['k'], memory=broken), self.biz, {'slug': 'gds'}, DIRS, 'po-gds',
                             '2026-11-17', '2026-12-01')
        self.assertEqual(('no_answer', '2026-11-17'), (doc['status'], doc['staleFrom']))

    def test_client_for_auto_falls_back_to_a2a_without_key(self):
        tok = self.tmp / 'tok'
        tok.write_text('T')
        with mock.patch.dict('os.environ', {'POH_ZAI_KEY_FILE': str(self.tmp / 'нет'),
                                            'POH_AGENT_REFLECTION': str(self.tmp / 'нет-cli')}):
            self.assertIsInstance(C.client_for('auto', token_file=str(tok)), C.A2A)
            with self.assertRaises(C.CollectError):
                C.client_for('direct', token_file=str(tok))
        keys, cli = self.tmp / 'keys', self.tmp / 'agent-reflection'
        keys.write_text('k1\n')
        cli.write_text('')
        with mock.patch.dict('os.environ', {'POH_ZAI_KEY_FILE': str(keys), 'POH_AGENT_REFLECTION': str(cli)}):
            self.assertIsInstance(C.client_for('auto'), C.Direct)
            self.assertIsInstance(C.client_for('a2a', token_file=str(tok)), C.A2A)

    def test_memory_cli_runs_agent_reflection(self):
        cli = self.tmp / 'agent-reflection'
        cli.write_text('import sys\nprint("## память", sys.argv[1:])\n')
        with mock.patch.dict('os.environ', {'POH_AGENT_REFLECTION': str(cli)}):
            self.assertIn("['memory', 'gds']", C.memory_cli('gds'))


class CliTest(unittest.TestCase):
    def setUp(self):
        self.ws = BizWorkspace()
        self.addCleanup(self.ws.cleanup)

    def test_dry_run_shows_one_question_per_team(self):
        proc = self.ws.bcli('collect', '--dry-run', '--until', '2026-12-01', '--expert', 'x=po-x')
        self.assertEqual(0, proc.returncode, proc.stdout + proc.stderr)
        for t in self.ws.teams:
            self.assertIn(f'=== {t["slug"]} → po-{t["slug"]}', proc.stdout)
        self.assertIn('что прошло за период 2026-11-17 — 2026-12-01', proc.stdout)

    def test_collect_without_token_is_config_error(self):
        proc = self.ws.bcli('collect', '--via', 'a2a', '--token-file', str(self.ws.dir / 'нет'))
        self.assertEqual(2, proc.returncode, proc.stdout)
        self.assertIn('нет токена пира', proc.stdout)

    def test_answers_reads_latest(self):
        proc = self.ws.bcli('answers', '--team', self.ws.teams[0]['slug'])
        self.assertEqual(1, proc.returncode)
        C.save(self.ws.biz_file, self.ws.teams[0]['slug'], {'until': '2026-12-01', 'directions': {}, 'status': 'ok'})
        proc = self.ws.bcli('answers', '--team', self.ws.teams[0]['slug'])
        self.assertEqual(0, proc.returncode, proc.stdout)
        self.assertEqual('ok', json.loads(proc.stdout)['status'])


if __name__ == '__main__':
    unittest.main()
