# PoE2 Research Workbench — Living Tuning & Expertise Roadmap

> **Назначение:** Дочерний живой Roadmap постоянного тюнинга, углубления игровой экспертизы Path of Exile 2 и проверки новых гипотез. Основной [ROADMAP.md](./ROADMAP.md) отслеживает архитектурные фазы платформы; этот документ ведёт непрерывные направления улучшений и экспериментов, которые можно включать и выключать через изолированный контекст **`hypothesis_lab`** (`src/poe2_workbench/hypotheses/`).

---

## Управление модулями гипотез (`hypothesis_lab`)

Все экспериментальные советники и эвристики вынесены в изолированный реестр (`hypothesis_flags` в SQLite) и управляются без правки ядра:
```text
hypothesis_lab(action="list_modules")
hypothesis_lab(action="toggle_module", module_name="unique_experiments", enabled=True/False)
```

| Модуль | Статус по умолчанию | Назначение |
|---|---|---|
| `tree_alternatives` | ON | Советник альтернативных нод дерева (1–5 поинтов от текущего дерева) и аноинтов под защиту/анти-стан/ману/удобство. |
| `unique_experiments` | ON | Поиск и A/B-тест бюджетных, оптимальных и защитно-комфортных уников (включая красные моды). |
| `gear_realism_guard` | ON | Контроль реалистичности рарных вещей и джевелов по тирам SQLite (защита от 6×T1 PoB-воинов). |
| `poeninja_calibration` | ON | Опциональный разбор паттернов `poe.ninja` на этапе калибровки (`extract_patterns` < 600 токенов). |
| `weapon_swap_combos` | **OFF (opt-in)** | Отключено по фидбэку пользователя (переключение Weapon Set неудобно). Включать только вручную при явном запросе. |

---

## Трек 1 — Реализм рарных вещей, крафта и экономики дропа (`gear_realism_guard`)
- [x] **v1 (Deep Phase 4):** Валидатор тиров `ModItem`/`ModJewel` из SQLite (`gear_realism.py`), бюджеты `budget` / `comfort` / `endgame`, лимиты `<=3P/<=3S` (вещи) и `<=2P/<=2S` (джевелы), жёсткий потолок `<=2×T1` на Endgame, генератор реалистичных ролов `suggest_affix`.
- [ ] **v2 — Слоты и базы по весам (`weight_keys`):** точнее различать локальные и глобальные пулы аффиксов для щитов, фокусов, колчанов, жезлов, скипетров и двуручного оружия (в т.ч. `Essence` / `Desecrated` / `Fractured` крафт-пути).
- [ ] **v3 — Практичные крафт-рецепты PoE2:** короткие компактные карточки в `research_ledger(category="gear_pattern")` для реалистичного крафта (Essences, Omens, Recombinator/Chaos/Exalt компромиссы, какие 3–4 аффикса ловить сначала, а какие добирать рунами).
- [ ] **v4 — Опциональный прайс-тег (Phase 5+):** read-only интеграция цен на ключевые базы/уники/Soul Cores для автоматической классификации `Budget (<1 div)` / `Comfort (2–15 div)` / `Endgame (30+ div)`.

## Трек 2 — Лаборатория уников: бюджетные, оптимальные и utility/defense (`unique_experiments`)
> *Ключевое требование пользователя:* обязательно тестировать разные механики с уникальными вещами — не только топовые DPS-уники, но и **бюджетные** и **малооптимальные по чистому ДПС, но сильно повышающие удобство или защиту**!
- [x] **v1 (Deep Phase 4):** Поиск кандидатов `find_unique_candidates` по фокусам (`defense`, `comfort`, `budget_enabler`, `spirit`, `ailment_immunity`, `offense_synergy`) с тегами тира (`budget_utility`, `comfort_enabler`, `endgame_chase`) и явным счётчиком красных модов.
- [ ] **v2 — Матрица «Уник vs Реалистичная рарка»:** автоматический A/B-прогон через `sweep_candidates`, который показывает не только `Δ Full DPS`, но и `Δ EHP`, `Δ Phys/Ele/Chaos Max Hit`, `Δ Spirit`, `Δ Movement Speed`, `Δ Comfort Score` и цену компромисса (например, `-12% DPS`, но `+45% EHP` или авто-Shatter клир как с `Polcirkeln`, `Ghostwrithe`, `Atziri's Disdain`, `Beacon of Azis`, `Sacrosanctum`).
- [ ] **v3 — Каталог проверенных уников по архетипам в `research_ledger`:**
  - *Защита / EHP:* конверсия Life→ES (`Ghostwrithe`, `Atziri's Disdain`), макс. резисты (`Loreweave`, `Sunsplinter`, `Oaksworn`), recoup/guard/stun-иммунитет.
  - *Удобство / Клир:* взрывы/shatter (`Polcirkeln`, `Herald` синергии), скорость бега, автоматизация зарядов, решение маны (`Lavianga's Spirits`).
  - *Скрытые «красные» уники:* регулярный аудит `UNSUPPORTED_EXPLICIT` уников, которые PoB2 показывает как `0%`, но в игре дают решающий буст (моделировать с тегом `ESTIMATED`).

## Трек 3 — Баффы, дебаффы, чары, руны, фласки, чармы и честная Configuration Tab
- [x] **v1 (Deep Phase 4):** Полная поддержка в `rpc_worker.lua` для `quality`, `sockets`, `runes` (авто-привязка через `Item:UpdateRunes()` к базе `data.itemMods.Runes`), `anoint` (`Allocates <Notable>`), `corrupted`, `equip_jewel`, `Flask 1..2`, `Charm 1..3`, `Weapon 1/2 Swap`.
- [ ] **v2 — Библиотека компактных Buff/Debuff-китов (`research_ledger(category="buff_debuff_kit")`):**
  - *Cold / Freeze:* `Freezing Mark` + `Frostbite` / `Hypothermia` + Cold Exposure + `Herald of Ice`.
  - *Lightning / Shock:* `Voltaic Mark` + `Conductivity` + Lightning Exposure + `Herald of Thunder`.
  - *Fire / Ignite:* `Flammability` + Fire Exposure + `Herald of Ash`.
  - *Chaos / Phys:* `Despair` + Wither stacks (`Withering Presence` / `Dark Effigy`), `Vulnerability` + Armour Break.
- [ ] **v3 — Аудит честности Configuration Tab:** авто-детектор «накрученных» галочек (проверять, что `usePowerCharges`, `conditionEnemyShocked`, `multiplierRage` и т.п. имеют реальный источник в скиллах/дереве/предметах).
- [ ] **v4 — Чармы и фласки под конкретные угрозы:** стандартизованные пресеты `Charm 1..3` (Freeze / Stun / Chaos / Bleed / Poison) и сустейн-фласок для маппинга и пинакл-боссов.

## Трек 4 — Нестандартные связки скиллов, проверка тегов и мета-триггеры (Single Weapon Set I)
> *Фидбэк пользователя:* переключение `Weapon Set` неудобно в геймплее — по умолчанию `weapon_swap_combos = OFF` и `avoid_weapon_swap = True` в Comfort Profile (всё должно работать на одном Weapon Set I без свапа оружия).
- [x] **v1 (Deep Phase 4):** Нативная проверка `validate_skills` через `calcLib.canGrantedEffectSupportActiveSkill` + проверка `weaponTypes`; штраф в Comfort Score (`clunk_penalty`) и инвариант `no_weapon_swap` при случайном использовании Weapon Set II.
- [ ] **v2 — Нестандартные саппорты и мета-триггеры на одном Weapon Set I:** систематический свип неочевидных саппортов (utility, ailment buildup, Pin, Electrocute, Blind, Armour Break, Cast on Freeze / Cast on Crit / Cast on Shock / Blasphemy) с проверкой бюджета Spirit — без переключения оружия.
- [ ] **v3 (только opt-in, если когда-либо понадобится):** `weapon_swap_combos` остаётся в движке выключенным по умолчанию.

## Трек 5 — Альтернативные ноды дерева, защита от механик и баланс Защита × ДПС × Удобство (`tree_alternatives`)
- [x] **v1 (Deep Phase 4):** Multi-source BFS советник `find_alternative_nodes` (1–5 поинтов от текущего дерева + Аноинты) по 6 целям (`stun_ailment`, `phys_mitigation`, `chaos_dot`, `mana_spirit`, `comfort_mobility`, `offense_pivot`).
- [ ] **v2 — «Свап-оценщик» (Swap ROI):** для каждой рекомендованной альтернативной ноды автоматически рассчитывать в `sweep_candidates`, какую самую слабую DPS-ноду дерева снять, чтобы уложиться в лимит очков, и какой будет точный обмен (`-X% DPS` ↔ `+Y% EHP / Stun Threshold / Mana Sustain`).
- [ ] **v3 — Расширенная защита от специфических угроз PoE2:** дегенерация/DoT, хаос-хиты, наземные эффекты, пробитие брони, стан-лок (Stun Threshold от ES vs Life), заморозка и шок на пинакл-боссах.
- [ ] **v4 — Персонализация под живой фидбэк (`comfort_feedback`):** регулярное уточнение весов триады и порогов удобства после реальных игровых сессий пользователя.

## Трек 6 — Опциональная калибровка по лучшим практикам `poe.ninja` (`poeninja_calibration`)
> *Принцип:* `poe.ninja` используется **только опционально при старте тюнинга или когда это реально помогает** — никогда для слепого копирования билдов 1-в-1.
- [x] **v1 (Deep Phase 4):** Компактный экстрактор `extract_patterns` (`< 600` токенов) из любой ссылки `poe.ninja/poe2/pob/...` / `pobb.in/...` и сохранение сжатых инсайтов в `research_ledger(category="poeninja_insight")`.
- [ ] **v2 — Сравнительный срез архетипов:** периодически (по запросу пользователя) разбирать 1–2 эталонных билда нового архетипа, чтобы проверить:
  - Какие новые руны/Soul Cores/джевелы/аноинты реально дают максимальный прирост?
  - Какие `Full DPS` и `Max Hit` пороги актуальны в текущем патче PoE2?
  - Какие защитные слои и Buff/Debuff-связки работают без просадки удобства?

## Трек 7 — Экономия токенов, чистота базы знаний и качество поиска
- [x] **v1 (Deep Phase 4):** Жёсткий лимит длины `summary <= 900 chars` и категоризация в `research_ledger`, компактный `extract_patterns` без сырого XML и длинных массивов.
- [ ] **v2 — Дедупликация и ревизия `research_ledger`:** периодическая чистка устаревших (`is_stale = 1`) и дублирующих заметок после каждого крупного патча PoE2, чтобы контекст оставался компактным.
- [ ] **v3 — Расширение `evals/golden_queries.yaml`:** добавлять сложные запросы по уникам-утилитам, чармам, рунам, защитным слоям и новым патчам (`Recall@15 >= 0.93`).
