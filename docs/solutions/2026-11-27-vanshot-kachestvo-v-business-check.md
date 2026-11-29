---
title: Ваншот-качество колоды — в business.py check/apply, а не только в виджете
date: 2026-11-27
kind: feature
area: sprint-business
prs: [51]
tags: [качество, риски, эскалация, гейт, рефлексия]
source: session
---

# Ваншот-качество колоды — в business.py check/apply, а не только в виджете

## Ситуация

Колоду «ФАКТ | спринт» PO правил руками: за 30 дней 263 замечания. Сроки к блокерам, «[УТОЧНИТЬ]» на слайде, не та
цель, ложные блокеры (разбор — `docs/oneshot-quality.md`). 25.11 проверка ваншот-качества появилась в
`python3 -m business publish` виджета (poh-widget-sprint-business #22). Замер 27.11: метрика не выросла (без правок
51% → 53%, явные эскалации 60% → 44%), 11 из 13 записей с ошибками прошли.

## Причина

Колоду каждое утро пишет `agent-reflection publish` (poh-widget-call-reflection) через `business.py apply --draft`
напрямую. Гейт виджета стоял на пути, которым никто не пишет.

## Решение

`quality.py` — в навыке. `business.py check/apply` (`prepare`) отказывает записи, если в меняемых полях есть
ошибки: риск без «от кого» и срока, служебные метки модели, цель не по `sprint-goals.json`, «закрыто» без закрытой
задачи. Правки PO не проверяются. `business.py quality` — метрика опубликованной колоды, `--eval` — регрессия на
`examples/quality-cases.json`. В рефлексии (#108 там) `agent-reflection check` называет эти ошибки до публикации,
правила — в части 0 инструкции агента.

## Как проверить

`business.py quality --eval` → «поймано 16/16, чистые … 3/3». `business.py quality --errors` на живом конфиге —
доля строк без ошибок и явных эскалаций; тест `test_apply_refuses_risk_without_owner_and_slop`.
