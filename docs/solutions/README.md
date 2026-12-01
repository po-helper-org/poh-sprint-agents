# Кейсы доработок — `docs/solutions/`

Что ломалось или чего не хватало в poh-sprint-agents (отчёты спринта для PO: сбор данных из трекера, страница отчёта, PDF-статус, бизнес-колода «ФАКТ | спринт», блокеры, риски квартала), почему и как решили. Кейсы помечены `source: retro` — восстановлены агентом по истории PR и могут быть неточны в деталях.

Соглашение о кейсах — [SOLUTIONS.md](https://github.com/po-helper-org/.github/blob/main/SOLUTIONS.md).

| Дата | Кейс | Вид | Область | PR |
|---|---|---|---|---|
| 2026-12-01 | [Координатор «Собираю отчёт» — тексты колоды по ответам PO-агентов зон, а не пересказ Jira](2026-12-01-koordinator-sobirayu-otchet.md) | feature | sprint-business | 53 |
| 2026-11-27 | [Ваншот-качество колоды — в business.py check/apply, а не только в виджете](2026-11-27-vanshot-kachestvo-v-business-check.md) | feature | sprint-business | 51 |
| 2026-11-18 | [Недельный снимок рисков хранит расчёт рядом с оценкой PO](2026-11-18-snimok-riskov-raschet-i-ocenka-po.md) | feature | quarter-risks | 49 |
| 2026-11-12 | [Риски квартала и комментарии к рискам спринта учитывают рефлексию агента (team-pulse)](2026-11-12-riski-uchityvayut-refleksiyu.md) | feature | sprint-business | 42 |
| 2026-10-21 | [«Риски и проблемы» — инициатива · история · комментарий агента](2026-10-21-riski-tri-stolbca.md) | feature | sprint-business | 34 |
| 2026-10-19 | [Тексты рисков квартала пишут агенты команд по понедельникам — put под замком](2026-10-19-teksty-riskov-agenty-ponedelnik.md) | ops | quarter-risks | 30 |
| 2026-10-19 | [Главный экран отчёта PO — сводка «успеваем ли спринт» и эпики полосой](2026-10-19-glavnyy-ekran-uspevaem-li.md) | feature | actual-sprint | 29 |
| 2026-10-19 | [Роадмап без агента угадывал фазы — нейтральное «в работе»](2026-10-19-roadmap-neytralnoe-v-rabote.md) | bug | sprint-business | 28 |
| 2026-10-19 | [Риски квартала — Монте-Карло, эскалации, страница без встроенного JS](2026-10-19-riski-kvartala-monte-karlo.md) | feature | quarter-risks | 27 |
| 2026-10-19 | [Шапка отчётов съедала 200 px на телефоне — бургер «☰ команда · спринт»](2026-10-19-burger-shapka-otchetov.md) | feature | actual-sprint | 26 |
| 2026-10-19 | [Аудит нашёл в эталоне квартала названия — обезличены условными](2026-10-19-audit-obezlichivanie-etalona.md) | ops | quarter-retro | 25 |
| 2026-10-19 | [Блокаторы первым разделом отчёта PO — по дням, с комментарием агенту](2026-10-19-blokatory-pervym-v-otchete.md) | feature | actual-sprint | 24 |
| 2026-10-15 | [Роадмап «Инициативы по спринтам» и «Риски и проблемы» вместо «Планов»](2026-10-15-roadmap-riski-komandy.md) | feature | sprint-business | 22, 23 |
| 2026-10-15 | [«Что сделали за итерацию (+n%)» и комментарий к задаче в сайдбаре](2026-10-15-iteraciya-plus-procenty.md) | feature | sprint-business | 21 |
| 2026-10-15 | [Прогресс инициативы в строке — весь эпик и дата из Target end](2026-10-15-progress-initsiativy-target-end.md) | feature | sprint-business | 18, 20 |
| 2026-10-15 | [Отчёт по блокерам за квартал — рабочие дни, MCP-транспорт, разбор агентом](2026-10-15-blokery-komandy-za-kvartal.md) | feature | sprint-blockers | 19 |
| 2026-10-12 | [«[EXT]» пропадал после пересбора снимка — состав не зависит от данных](2026-10-12-ext-propadaet-pri-peresbore.md) | bug | sprint-business | 17 |
| 2026-10-12 | [Cycle time на операционный, «Участники» в три столбца, без «Сроков»](2026-10-12-cycletime-uchastniki-tri-stolbca.md) | feature | sprint-business | 16 |
| 2026-10-07 | [Оценка готовности эпика со слов PO — «80%: остался релизный цикл»](2026-10-07-ocenka-po-readiness.md) | feature | sprint-business | 14 |
| 2026-10-07 | [Тулбар колоды не влезал в 375 px — «PDF» было не нажать](2026-10-07-tulbar-375px.md) | bug | sprint-business | 15 |
| 2026-10-06 | [Бизнес-колода на реальном спринте — строка = эпик, блокеры отдельно](2026-10-06-kolda-stroka-epik.md) | feature | sprint-business | 13 |
| 2026-10-06 | [Порог входа агента — сухой прогон и атомарная сборка страницы](2026-10-06-porog-vhoda-agenta.md) | ops | actual-sprint | 12 |
| 2026-10-06 | [Конвейер из четырёх навыков — данные, отчёт, инсайды, колода](2026-10-06-konveyer-chetyreh-navykov.md) | feature | actual-sprint | 12 |
| 2026-09-30 | [Корзина заметок, приоритеты в отчёте и эталон разбора квартала](2026-09-30-korzina-zametok-prioritety.md) | feature | actual-sprint | 11 |
| 2026-09-30 | [Статус спринта одним PDF — числа из снимка, а не из модели](2026-09-30-status-sprinta-pdf.md) | feature | sprint-status | 11 |
| 2026-09-30 | [Текст из трекера закрывал script-блок страницы отчёта](2026-09-30-xss-script-blok-otcheta.md) | security | actual-sprint | 10 |
| 2026-09-30 | [Сайдкары команд, merge и Python 3.9+](2026-09-30-saydkary-merge-bez-trekera.md) | feature | actual-sprint | 9 |
| 2026-09-28 | [Первая отладка на живом трекере — doctor и понятные отказы](2026-09-28-doctor-i-ponyatnye-otkazy.md) | ops | actual-sprint | 6 |
| 2026-09-28 | [ИИ не источник данных отчёта — контракт, runner и проверяемые сборщики](2026-09-28-ai-ne-istochnik-dannyh.md) | feature | actual-sprint | 5 |
