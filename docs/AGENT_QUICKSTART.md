# Agent Quickstart — Руководство быстрого входа для агента в новом чате

Этот документ предназначен для **быстрого запуска AI-агента в новом чате** (Antigravity / MCP). Прочитав его, агент за 1 минуту понимает, как проверить среду, как опросить пользователя или разобрать готовое ТЗ, какие параметры передать в **State Machine (`BuildStateMachine`)**, как делать откаты на стадии и какой итоговый результат выдать.

> Связанные документы: [README.md](../README.md) · [settings.yaml](../settings.yaml) · [SETTINGS_AND_PROMPTS.md](./SETTINGS_AND_PROMPTS.md) · [AGENTS.md](../AGENTS.md) · [BUILD_PIPELINE.md](./BUILD_PIPELINE.md) · [poe2-build-synthesis SKILL](../.agents/skills/poe2-build-synthesis/SKILL.md) · [poe2-synergy-seeding SKILL](../.agents/skills/poe2-synergy-seeding/SKILL.md) · [poe2-price-sync SKILL](../.agents/skills/poe2-price-sync/SKILL.md)

---

## 1. Быстрый вход (30-секундный preflight)

Перед началом синтеза нового билда в новом чате агент выполняет **3 лёгких вызова** (без чтения сырых файлов в `vendor/`):

1. `workbench_status()` (`poe2-mechanics`) — проверить актуальный коммит PoB2, кол-во сущностей, `unobtainable_uniques_count`, активные правила из корневого `settings.yaml` (`stage_budgets`, `synergy_recall_mode`) и свободную RAM WSL2.
2. `research_ledger(action="get_comfort_profile")` + `synergy_lab(action="query", ...)` (если `recall_mode != "off"`) — загрузить веса триады и посмотреть проверенные гипотезы/ловушки по архетипу как **подсказки (НЕ догму)**.
3. `research_ledger(action="list", limit=10)` + `hypothesis_lab(action="economy_prices", limit=5)` — проверить актуальность цен уников (`poe2scout` + `poe.ninja`) и калибровку рыночных множителей для рарок (`rare_slot_market_multipliers`). *(Если пользователь просит «обнови цены» — следуй `.agents/skills/poe2-price-sync/SKILL.md`; если просит «прогрей Qdrant» — следуй `.agents/skills/poe2-synergy-seeding/SKILL.md`.)*

*(Если Qdrant или сервисы не запущены — попросить пользователя выполнить `.\scripts\start_llama_embeddings.ps1` на Windows и `make up && uv run workbench doctor` в WSL2.)*

---

## 2.1 Анти-ловушка «удобных механик» (Правило 70/30: Эксплуатация vs Исследование)

Чтобы агент **обновлял сильные механики**, но **не скатывался в копипасту одних и тех же «удобных костылей»** (одинаковый шлем/пояс/защитный пакет на каждом билде):

- **Память = бейзлайн, который нужно побить.** Записи из `research_ledger`, `poe2_build_states` и `poe2_repair_patterns` используются для ускорения старта и проверки гипотез, но запрещено копировать старый пакет механик без свежих замеров.
- **Обязательная квота свежего исследования на КАЖДЫЙ новый билд (≥ 30% работы):**
  1. Минимум **1 свежий запрос `query_mechanics_graph`** (поиск новых синергий по тегам/концептам, включая проверку `PARTIAL`/красных модов, которые PoB2 мог недооценить).
  2. Минимум **1 изолированный `probe_mechanic`** на специфичную гипотезу скейлинга, конверсии или защитной механики именно этого билда.
  3. Минимум **2 новых/непроверенных кандидата** в `sweep_candidates` (уник, keystone, саппорт или защитный слой, которых НЕ было в прошлых сохранённых билдах).
- **Авто-обновление и защита от зацикливания в коде:**
  - `poe2_repair_patterns` обновляет успешные патчи **in-place** по детерминированному `pattern_id` (с тегом `pob2_commit`), без спама дубликатами.
  - При выборке подсказок действует **novelty decay `1 / (1 + 0.15 * usage_count)`**, дедупликация одинаковых `action_summary` и штраф `0.80` + пометка `[STALE_PATCH]` для паттернов со старых коммитов PoB2.
  - Если новая механика побила старый бейзлайн или сломалась после патча — агент **обновляет** соответствующую запись в `research_ledger`.

---

## 2. Два режима старта в новом чате

### Режим A — Пользователь дал размытый запрос («собери сильный билд», «хочу билд на Монка»)
Агент задаёт **один компактный блок из 5 стартовых вопросов** (не растягивать на 5 сообщений!), используя значения по умолчанию для пропущенных пунктов:

1. **Архетип / стиль игры:** класс/асценданси, оружие или главный скилл (или тип: melee slam / fast strike / bow / caster / minion)?
2. **Этап прогрессии:** `budget` (старт лиги), `comfort` (T15+ / вход в Pinnacle), `endgame` (оптимум) или полная 3-ступенчатая кривая `Budget → Comfort → Endgame`?
3. **Баланс весов и целевые рамки:**
   - Дефолт `endgame`: веса **35% DPS / 35% Defense / 30% Comfort**, пол DPS `>= 1M` (цель `5–6M+`), EHP `>= 25k` (цель `50k`), Phys Max Hit `>= 8k` (цель `14k`), Ele Max Hit `>= 25k`, Chaos Res `>= 20%`, 1–4 активных кнопки.
   - Нужно ли сместить упор в «танк / ХК» (напр. 50% Defense) или «босс-киллер» (напр. 50% DPS)?
4. **Политика уников и лиги:** по умолчанию **только доступные текущие уники (`only_obtainable=True`, без легаси)** и не более **3 слотов (`max_unique_items=3`)**, чтобы не ломать резисты/статы. Есть ли любимый уник-энейблер или фильтр по лиге?
5. **Опционально:** есть ли ссылка `poe.ninja` / `pobb.in` для калибровки ориентиров и нужен ли лут-фильтр NeverSink поверх билда?

### Режим B — Пользователь сразу дал описание билда («Сделай Warbringer Sunder на 5M DPS, с бронёй/ES, макс 2 уника, без свапа оружия»)
Агент **НЕ задаёт лишних вопросов**, сразу извлекает параметры в `BuildTargets` + `BuildBlueprint`, коротко фиксирует принятые допущения (1 абзац) и запускает пайплайн State Machine.

---

## 3. Параметризация сборки (`BuildTargets` и аргументы)

### Пресеты рамок по этапам (`BuildTargets.for_stage(stage)`)

| Параметр | `budget` | `comfort` | `endgame` (по умолч.) | Тип гейта |
|---|---:|---:|---:|---|
| `min_full_dps` | `150 000` | `500 000` | **`1 000 000`** | `HARD_FAIL` (пол) |
| `target_full_dps` | `500 000` | `2 000 000` | **`5 500 000`** | `SOFT_TARGET` (цель 5–6M+) |
| `min_ehp` / `target_ehp` | `15k` / `25k` | `20k` / `38k` | **`25k` / `50k`** | `HARD_FAIL` / шкала |
| `min_phys_max_hit` / `target` | `5.5k` / `8k` | `7k` / `11k` | **`8k` / `14k`** | `HARD_FAIL` / шкала |
| `min_ele_max_hit` / `target` | `16k` / `24k` | `20k` / `35k` | **`25k` / `45k`** | `HARD_FAIL` / шкала |
| `require_chaos_res` / `min_chaos_res` | `False` (`0%`) | `False` (опц. `0–15%`) | **`True` (`>= 50%`)** | Настраивается (`HARD`/`SOFT`) |
| `min_ele_res` | `75%` | `75%` | **`75%`** | `HARD_FAIL` |
| `max_build_budget_divines` | **`10 Div`** | **`25 Div`** | **`150 Div`** | `HARD_FAIL` (редактируется в `settings.yaml`) |
| `max_single_item_divines` / `unique` | `2.5` / `2.5 Div` | `6.0` / `6.0 Div` | **`40` / `45 Div`** | `HARD_FAIL` (`ITEM_OVER_BUDGET` / `UNIQUE_OVER_BUDGET`) |
| Запрещённые 2–3 аффикс джекпоты | `0` (2-mod и 3-mod) | `0` тройных (`+5+170%+50%`) | `0` mirror-tier | `HARD_FAIL` (`UNREALISTIC_AFFIX_COMBO`) |
| `max_unique_items` | `2` | `3` | **`3`** | `HARD_FAIL` |
| `combo_search_passes_per_iter` | `1` (`>= 1`) | `1` (`>= 1`) | **`1` (`>= 1`)** | Обязательный проход поиска комбо и цены на каждой итерации |
| `max_triad_concession` | `2.5` | `2.5` | **`2.5`** | Допустимая уступка Triad ради удешевления гира |
| `require_obtainable_uniques` | `True` | `True` | **`True`** | `HARD_FAIL` (без легаси) |
| `max_active_buttons` | `4` | `4` | **`4`** | `HARD_FAIL` (без пасс. Spirit) |
| `min_triad_score` | `70.0` | `74.0` | **`78.0`** | `SOFT_TARGET` |
| `min_dps_score` / `def` / `comf` | `65 / 65 / 65` | `70 / 68 / 68` | **`72 / 70 / 70`** | `SOFT_TARGET` |
| `triad_weights` | `0.35 / 0.35 / 0.30` | `0.35 / 0.35 / 0.30` | **`0.35 / 0.35 / 0.30`** | Веса итоговой оценки |

### Параметры управления циклами и анти-зацикливанием

| Параметр `BuildStateMachine` | По умолчанию | Назначение |
|---|---:|---|
| `max_iterations` | `12` | Верхний предел циклов `EVALUATE → BACKTRACK` |
| `max_backtracks_per_stage` | `4` | Максимум возвратов на одну стадию (`SKILLS`/`UNIQUE_GEAR`/`RARE_GEAR`/`PASSIVE_TREE`/`BUFFS_CONFIG`) |
| `stagnation_limit` | `3` | Остановка, если 3 возврата подряд не улучшили ранг / не применились |
| `failed_pairs` / `slot_cooldowns` | авто | Запрет повтора `(stage, diagnosis_code)` после `No-op` и анти-пинг-понг слота после удешевления |

### Быстрая справка по ценам и экономике для агента
- **Обновить цены уников + валюты (~10 сек):** `.venv/bin/workbench prices-sync` (или `hypothesis_lab(action="economy_prices", query="sync")`).
- **Обновить + откалибровать 6 рыночных якорей рарок через GGG Trade2 API (раз в 1–3 дня):** `.venv/bin/workbench prices-sync --calibrate-rares` (или `hypothesis_lab(action="economy_prices", query="sync_all")`).
- **Проверить веса аффиксов, 2–3 комбо и сильные ноды:** `hypothesis_lab(action="economy_weights", stage="comfort")` и `hypothesis_lab(action="rank_node_combos", goals=["res", "mana"])`.
- **Редактируемый конфиг весов, фазы лиги и якоря `100 Div = 100.0`:** [config/economy_weights.yaml](../config/economy_weights.yaml).
- **Креды Steam для Trade2 (`POE2_TRADE_POESESSID`):** хранятся в `.env` (см. `.env.example` и `.agents/skills/poe2-price-sync/SKILL.md`), **никогда не выводятся в чат**.

---

## 4. Два пути запуска для агента

### Путь 1 — Готовый архетип через `synthesize_build` (1 вызов MCP)
```json
synthesize_build(
  archetype="warbringer_sunder_slam",   // или "invoker_ice_strike" | "deadeye_lightning_arrow"
  stage="endgame",
  min_full_dps=1000000,
  target_full_dps=5500000,
  min_ehp=25000,
  min_phys_max_hit=8000,
  max_unique_items=3,
  triad_weights={"dps": 0.35, "defense": 0.35, "comfort": 0.30},
  poeninja_reference_url="https://poe.ninja/poe2/pob/2835c",  // опционально
  max_iterations=12,
  export_build=true,
  to_windows_pob2=true
)
```

### Путь 2 — Произвольный билд с нуля (пошаговый FSM в чате через MCP)
Когда пользователь просит новый/нестандартный архетип, агент вручную проходит те же стадии State Machine:

1. **CONCEPT & RESEARCH:**
   - `search_entities(query=..., only_obtainable=True)` + `query_mechanics_graph(action="synergies", concepts=[...])` + `audit_unsupported_mods(...)`.
   - Опционально `probe_mechanic(...)` для проверки формул урона/конверсии и `build_session(action="load", xml_or_code=<poe.ninja_url>)` → `extract_patterns()` для калибровки.
2. **SKILLS:**
   - `build_session(action="create", level=..., class_name=..., ascendancy_name=..., ops=[set_quest_rewards, set_config(preset="pinnacle_boss")])`
   - `build_patch(ops=[set_main_skill, add_skill_group...])` → **обязательно** `build_session(action="validate_skills")` (`valid: true`, 0 ошибок!).
   - **Честный Full DPS:** только **1 основной активный скилл** в `include_in_full_dps=True` (запрещено складывать два конкурирующих каста вроде `Firestorm + Flameblast`! Совместно в Full DPS допускаются только асинхронные/триггерные скиллы: Totem, Minion, Cast on Crit/Shock/Freeze, Tempest Bell, Lightning Rod, Orb of Storms, Solar Orb).
   - `sweep_candidates(category="support", metric="offence.full_dps")` для отбора лучших саппортов.
3. **PASSIVE_TREE:**
   - Стартовый черновик: `tree_plan(action="optimize", start=..., point_budget=..., goals=[...], required_targets=[...], min_jewel_sockets=2)` + 8/8 Ascendancy.
   - **Живой инструмент эффективности дерева (`tree_efficiency` на `pob2-engine-mcp`):** после экипировки скиллов и гира ОБЯЗАТЕЛЬНО прогнать **`tree_efficiency(session_id=..., action="optimize", stage=...)`** и **`tree_efficiency(action="audit")`**! Инструмент вычисляет **динамические веса** прямо из реального скилла/гира/дефицитов билда (без жёстких таблиц), проверяет реальные class-override ноды PoB2 (напр. Witch `Living Death`/миньоны vs Sorceress `Pure Energy`), срезает нулевые/вредные ветки, обменивает слабейшие ветки на сильнейшие по реальному `%ΔDPS / %ΔEHP` в LuaJIT с квотой 30% свежих кандидатов и сохраняет успешную стратегию в Qdrant с novelty decay.
   - Требования: **`dead_end_points == 0`**, **`redundant_cycle_points == 0`**, **`dead_weight_count == 0`**, **`off_archetype_count == 0`**, **`unspent_passive_points <= 2`**.
4. **GEAR & SELECTIVE UNIQUES:**
   - Подбирать роллы через `hypothesis_lab(action="suggest_affix", stage=..., slot=...)`.
   - Подбирать уники через `hypothesis_lab(action="unique_candidates", only_obtainable=True, focus=...)` и проверять через `sweep_candidates(category="unique")` — **не больше `max_unique_items` (<= 3), 0 легаси-уников**.
   - **Обязательно** `build_session(action="audit_gear", stage=...)` (0 нарушений миррор-гира!).
5. **BUFFS_CONFIG:**
   - Настроить пассивные Spirit-баффы, дебаффы (Curse / Mark / Exposure) в пределах **1–4 активных кнопок**.
   - Проверить `build_session(action="get_config", only_non_default=True)` — только честные боевые флаги.
6. **EVALUATE ⇄ BACKTRACK:**
   - `compare_builds(session_ids=[...], triad_weights=..., include_audits=True, stage=...)`.
   - Если провален любой инвариант или целевой порог (DPS / EHP / Max Hit / Res / Mana / Attributes / Tree / Skills) — **вернуться на ответственную стадию**, исправить и переоценить (см. таблицу маршрутизации в [BUILD_PIPELINE.md](./BUILD_PIPELINE.md)).
7. **FINALIZE, PoB2 NOTES & EXPORT:**
   - Протестировать **2–3 альтернативных main-скилла** (DPS vs AoE/комфорт).
   - **Обязательно заполнить вкладку `Notes` в PoB2** (`build_session(action="export", ..., notes=...)` или `set_notes`): итоги, ключевые механики, приоритет статов/гира/камней, план левелинга `1 lvl → переход в билд` и альтернативы скиллов.
   - `build_session(action="export", to_windows_pob2=True, notes=...)` → сохранить в `builds/YYYY-MM-DD/<Имя>/` и Windows PoB2.
   - Опционально: `filter_manager(action="draft_from_build", ..., compile_after_draft=True, export_to_poe2=True)`.
   - Зафиксировать ключевые выводы в `research_ledger(action="save", ...)` и обновить использованные Qdrant-связки через `synergy_lab(action="revalidate", ...)`.

---

## 5. Контракт ожидаемого результата (что агент ОБЯЗАН выдать пользователю)

Итоговый ответ агента по завершении синтеза всегда содержит:

1. **Итоговую карточку метрик (на `pinnacle_boss`, lvl 82, res penalty `-60`):**
   - `Status` (`CONVERGED` / `BEST_EFFORT_*`), `Triad Score` (`DPS × Defense × Comfort`), использованные веса.
   - `Full DPS` и `Combined DPS` (с указанием `count` для мультихит-скиллов).
   - `Total EHP`, `Phys / Ele / Chaos Max Hit`, резисты `Fire / Cold / Light / Chaos`, `Spirit Unreserved`, `Mana Net Sustain`, `Net Life Regen`, `AoE Radius`, `Active Buttons`.
   - Число уников (`X/3`), подтверждение **0 легаси-уников** и **0 ошибок `validate_skills` / `audit_tree` / `audit_gear`**.
2. **Архитектуру защиты + честные оговорки по EHP:**
   - Разбор по 4 опорам: **Pool** (Life/ES), **Avoidance** (Evasion/Block/Deflect), **Mitigation** (Armour/PDR/MaxRes/Phys-as-Ele), **Recovery** (Regen/Leech/ES Recharge).
   - Явное пояснение ограничений сырого `Total EHP` (ваншоты решаются `Max Hit`, деградация Armour на больших слэмах, DoT игнорирует Block/Evasion/Armour).
3. **Лог циклов State Machine (какие откаты сработали):**
   - Таблица переходов `Iter | From → To | Причина / Починка | Triad | Full DPS | EHP`.
   - Если остались незакрытые цели (`Remaining Open Diagnoses`) — честно показать их и объяснить компромисс.
4. **Конкретную сборку по стадиям (`Budget → Comfort → Endgame`):**
   - Связки скиллов (1–4 активных кнопки + Spirit-баффы + дебаффы).
   - **2–3 альтернативных основных атакующих скилла** с замером DPS vs AoE/комфорт.
   - Экипировку (реалистичные рарки + 1–3 актуальных уника + руны/Soul Cores + Anoint + джевелы + фласки + чармы).
   - Альтернативные ноды дерева (1–5 поинтов на защиту/сустейн/комфорт) и красные моды (`ESTIMATED`, если есть).
5. **Новые исследования и отброшенные гипотезы (Anti-Comfort-Trap аудит):**
   - Что нового было проверено с нуля (`query_mechanics_graph`, `probe_mechanic`, минимум 2 свежих кандидата в `sweep_candidates`), что реально побило прежний бейзлайн и было обновлено в `research_ledger`, а какие популярные/«удобные» механики были осознанно отброшены с цифрами PoB2.
6. **Готовые артефакты для импорта:**
   - Путь к экспортированному `.xml` в Windows PoB2, локальному `_share_code.txt`, Markdown-отчёту и (если запрошено) `.filter` NeverSink с отчётом «Что добавлено / Что скрыто».
