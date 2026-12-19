# PoE2 Research Workbench — Living Tuning & Expertise Roadmap

> **Назначение:** Живой список игровых улучшений, тюнинга и оставшихся доработок платформы. Основные настройки вынесены в [`settings.yaml`](./settings.yaml) (подробнее в [`docs/SETTINGS_AND_PROMPTS.md`](./docs/SETTINGS_AND_PROMPTS.md)).

---

## Модули гипотез (`hypothesis_lab`)

| Модуль | Статус | Назначение |
|---|---|---|
| `tree_alternatives` | ON | Советник альтернативных нод дерева (1–5 поинтов от текущего дерева) и аноинтов под защиту/анти-стан/ману/комфорт. |
| `unique_experiments` | ON | Поиск и A/B-тест актуальных уников текущей лиги (`only_obtainable=True`, с учётом красных модов и живых цен). |
| `gear_realism_guard` | ON | Контроль реалистичности рарных вещей, 2–3 аффикс-комбинаций и бюджетов стадий (`10 / 25 / 150 Div`). |
| `poeninja_calibration` | ON | Опциональный разбор паттернов `poe.ninja` / share-кодов (`extract_patterns` < 600 токенов). |

---

## Трек 1 — Экономика, цены и реализм редких вещей (`gear_realism_guard`)
- [x] **v1:** Валидатор тиров SQLite (`gear_realism.py`), лимиты `<=3P/<=3S` (вещи) и `<=2P/<=2S` (джевелы), генератор реалистичных ролов `suggest_affix`.
- [x] **v2 (Phase 8):** Живая синхронизация цен (`poe.ninja` курсы + `poe2scout` 490+ уников + `GGG Trade2` 26 якорей рарок), непрерывный `price_weight` (`100 Div = 100.0`), контроль 2–3 аффикс-джекпотов, перенос главных бюджетов (`10 / 25 / 150 Div`) в корневой [`settings.yaml`](./settings.yaml).
- [ ] **v3 — Слоты и крафт-пути PoE2:** различать локальные и глобальные пулы аффиксов (`weight_keys`) для щитов, фокусов, колчанов, жезлов, скипетров и оружия + короткие практичные карточки крафта (`Essence`, `Omens`, `Recombinator`) в `research_ledger(category="gear_pattern")`.

## Трек 2 — Полигон связок (`SynergyLab`) и лаборатория уников (`unique_experiments`)
- [x] **v1:** Поиск уников по фокусам (`defense`, `comfort`, `offense_synergy`, `spirit`) с фильтром `only_obtainable=True` и разделением FSM на `UNIQUE_GEAR → RARE_GEAR`.
- [x] **v2:** Полигон **`SynergyLab`** + 5-я коллекция Qdrant **`poe2_synergies`** + 10 лёгких стендов (`melee` / `range` / `caster` / `summon`), замер `SynergyBonus = Δ(A+B) - (ΔA + ΔB)`, живой пересчёт цен при запросе, 4 флага устаревания, режим `hints_only` и замкнутый цикл перепроверки `revalidate` (с авто-обновлением/понижением устаревших связок).
- [ ] **v3 — Прогрев Qdrant по всем 4 архетипам:** системно прогнать `SynergyLab` по `melee`, `range`, `caster`, `summon` и общим защитным пакетам across всех ценовых тиров (`budget` / `comfort` / `endgame` / `chase`), включая скрытые «красные» уники (`ESTIMATED`) и важные ловушки (`REJECTED`).

## Трек 3 — Баффы, дебаффы, руны, фласки, чармы и честная Configuration Tab
- [x] **v1:** Полная поддержка в `rpc_worker.lua` для `quality`, `sockets`, `runes`, `anoint`, `corrupted`, `equip_jewel`, `Flask 1..2`, `Charm 1..3`.
- [ ] **v2 — Авто-аудит честности Configuration Tab:** авто-детектор «накрученных» галочек (проверять, что `usePowerCharges`, `conditionEnemyShocked`, `multiplierWitheredStackCount`, `multiplierRage` и т.п. имеют реальный источник в скиллах/дереве/предметах).
- [ ] **v3 — Библиотека компактных Buff/Debuff-китов и пресетов Чармов/Фласок:** проверенные наборы под Cold/Freeze, Lightning/Shock, Fire/Ignite, Chaos/Wither, Phys/Bleed/Armour Break + стандартизированные пресеты `Charm 1..3` (Freeze / Stun / Chaos / Bleed / Poison) для маппинга и пинакл-боссов.

## Трек 4 — Скиллы, нестандартные саппорты и мета-триггеры
- [x] **v1:** Нативная проверка `validate_skills` через `calcLib.canGrantedEffectSupportActiveSkill` + проверка `weaponTypes` + правило одного основного активного скилла в `Full DPS` (совместно считаются только асинхронные/триггерные скиллы).
- [ ] **v2 — Свип нестандартных и Lineage-саппортов + мета-триггеров:** систематическая проверка utility/ailment/Lineage-саппортов (`Pin`, `Electrocute`, `Blind`, `Armour Break`, `Garukhan's Resolve`, `Embitter`, `Remnant Potency`, `Cast on Freeze/Crit/Shock`, `Blasphemy`) с учётом бюджета Spirit и реального влияния на DPS/комфорт.

## Трек 5 — Живое дерево пассивок, защита от механик и баланс Защита × ДПС × Удобство
- [x] **v1:** Multi-source BFS `tree_alternatives` (1–5 поинтов + аноинты) и **живой `TreeEfficiencyEngine`** (`evaluate_tree_power` в LuaJIT с динамическими весами, отловом class-override нод, `0` dead-ends/cycles/dead-weight/off-archetype и памятью стратегий с novelty decay).
- [ ] **v2 — «Свап-оценщик» (Swap ROI):** для каждой рекомендованной альтернативной защитной/комфортной ноды автоматически считать в `sweep_candidates`, какую слабейшую DPS-ноду снять и каков точный обмен (`-X% DPS ↔ +Y% EHP / Stun Threshold / Mana Sustain`).
- [ ] **v3 — Углублённая защита от специфических угроз PoE2:** DoT/дегенерация, пробитие брони на слэмах, Stun Threshold (ES vs Life), заморозка и шок на пинакл-боссах.

## Трек 6 — Опциональная калибровка по `poe.ninja` и качество поиска
- [x] **v1:** Компактный `extract_patterns` (`< 600` токенов) из `poe.ninja/poe2/pob/...`, `pobb.in/...` и share-кодов PoB2 + дистилляция инсайтов в `research_ledger(category="poeninja_insight")`.
- [ ] **v2 — Расширение `evals/golden_queries.yaml` и ревизия `research_ledger`:** периодическая чистка устаревших (`is_stale = 1`) заметок после крупных патчей и пополнение тестовых запросов по новым уникам, рунам, Lineage-саппортам и защитным слоям (`Recall@15 >= 0.93`).
