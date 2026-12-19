# Build Synthesis Pipeline & State Machine Architecture

Полная техническая спецификация пайплайна построения билдов, циклов возврата (`BACKTRACK`), системы весов, фильтра легаси-уников и 3-коллекционной памяти Qdrant.

> Для быстрого старта в новом чате см. [AGENT_QUICKSTART.md](./AGENT_QUICKSTART.md).

---

## 1. Архитектура State Machine (`BuildStateMachine`)

Конечный автомат реализован в [state_machine.py](../src/poe2_workbench/synthesis/state_machine.py) и опирается на 4 компонента:
- [models.py](../src/poe2_workbench/synthesis/models.py) — `BuildStage`, `BuildTargets`, `DiagnosisItem`, `EvaluationResult`, `StageSnapshot`, `TransitionRecord`, `BuildBlueprint`, `SynthesisResult`.
- [evaluator.py](../src/poe2_workbench/synthesis/evaluator.py) — `WeightedBuildEvaluator` (полный аудит + диагностика корневых причин).
- [repairs.py](../src/poe2_workbench/synthesis/repairs.py) — `StageRepairEngine` (точечные ремонты + greedy rollback + Qdrant hints).
- [archetypes.py](../src/poe2_workbench/synthesis/archetypes.py) + `synthesis/blueprints/` — каталог готовых чертежей и калибровка с `poe.ninja`.

### Диаграмма переходов и циклов возврата

```mermaid
stateDiagram-v2
    [*] --> INIT
    INIT --> CONCEPT: Create character + 17 Quest Rewards + Boss Preset
    CONCEPT --> SKILLS: Equip Main & Secondary Skill Groups
    SKILLS --> PASSIVE_TREE: Steiner Tree + 8/8 Ascendancy + TreeEfficiency + Sorted Node Combos
    PASSIVE_TREE --> UNIQUE_GEAR: Mechanic-Enabling Obtainable Uniques FIRST (Budget Cap, Low Resist Weight)
    UNIQUE_GEAR --> RARE_GEAR: Realistic Rares Patch Holes (Res/Attrs/Mana/Optional Chaos) + 2-3 Affix Combo Guard
    RARE_GEAR --> BUFFS_CONFIG: Spirit Buffs + Debuff Kit + Honest Combat Config
    BUFFS_CONFIG --> EVALUATE: Full Weighted Triad + EconomyScore + Value-Adjusted Score + Mandatory Combo/Price Pass

    EVALUATE --> FINALIZE: passed_hard_gates AND passed_all_targets
    EVALUATE --> BACKTRACK: Any HARD_FAIL / OVER_BUDGET / UNREALISTIC_AFFIX_COMBO / SOFT_TARGET

    BACKTRACK --> FINALIZE: Anti-Loop Guard (max_iterations / stagnation_limit / slot_cooldowns)
    BACKTRACK --> SKILLS: skill_invalid / dps_deficit
    BACKTRACK --> PASSIVE_TREE: tree_dead_ends / attr_deficit / compensate_downgraded_gear / ehp / dps
    BACKTRACK --> UNIQUE_GEAR: legacy_unique / unique_cap / unique_over_budget / mechanic_synergy
    BACKTRACK --> RARE_GEAR: unrealistic_affix_combo / item_over_budget / res / mana / dps / ehp
    BACKTRACK --> BUFFS_CONFIG: spirit_deficit / life_regen / button_economy

    SKILLS --> EVALUATE: Value-Aware Checkpoint + Mandatory Combo/Price Pass
    PASSIVE_TREE --> EVALUATE: Value-Aware Checkpoint + Mandatory Combo/Price Pass
    UNIQUE_GEAR --> EVALUATE: Value-Aware Checkpoint (Keep or Rollback)
    RARE_GEAR --> EVALUATE: Value-Aware Checkpoint (Accept Cheap Concession or Rollback)
    BUFFS_CONFIG --> EVALUATE: Value-Aware Checkpoint + Mandatory Combo/Price Pass

    FINALIZE --> [*]: Restore Best Value-Adjusted Snapshot + Save SQLite/Qdrant (poe2_gear_combos) + Export
```

---

## 2. Подробное описание стадий прямого прохода

| Стадия | Что выполняется | Ключевые инварианты |
|---|---|---|
| **1. `CONCEPT`** | Создание PoB2-сессии (`level`, `class_name`, `ascendancy_name`), включение всех 17 `set_quest_rewards(preset="endgame_balanced")`, установка честного босс-пресета `pinnacle_boss` (`enemyLevel=82`, `resistancePenalty=-60`). | Полные квестовые награды, единый стандарт босса. |
| **2. `SKILLS`** | Установка основного скилла (`include_in_full_dps=True`), мультихит/комбо-групп с честным `count` (напр. `Tempest Bell x2`, `Lightning Rod x5`, `Ancestral Warrior Totem + Sunder x3`). | Валидность тегов и оружия (`validate_skills`). |
| **3. `PASSIVE_TREE`** | Стартовый черновик `PassiveTreeOptimizer` + **живой инструмент эффективности `TreeEfficiencyEngine` (`tree_efficiency` MCP)** с нативным LuaJIT `evaluate_tree_power` и динамическими весами `DynamicBuildWeightProfile` (ловит class-override ноды вроде Witch `Living Death`/миньоны, нулевые тотем/броня-ветки и минусовые нотаблы прямо в PoB2, с квотой 30% новых кандидатов и записью стратегий в Qdrant с novelty decay). | `dead_end_points == 0`, `redundant_cycle_points == 0`, `dead_weight_count == 0`, `off_archetype_count == 0`, `unspent <= 2`. |
| **4a. `UNIQUE_GEAR`** | Подбор и экипировка доступных по бюджету механик-образующих уников **в первую очередь** (усиление связок скиллов, нестандартная защита, синергии DPS; низкий вес на базовые резисты). | `is_obtainable == True`, `uniques <= max_unique_items`, цена `<= max_unique_price_divines`. |
| **4b. `RARE_GEAR`** | Заполнение оставшихся слотов реалистичными жёлтыми рарками (закрытие дыр по Ele Res ≥75%, мане, атрибутам, пулу и настраиваемому Chaos Res: опционально `0–20%` на comfort, `50%+` на endgame) + контроль 2–3 аффикс-комбинаций по `weightVal` и `config/economy_weights.yaml`. | `audit_gear != unrealistic_mirror`, **0 запрещённых 2–3 аффикс джекпотов**, бюджет `<= 10 / 25 / 150 Div`. |
| **5. `BUFFS_CONFIG`** | Подключение Spirit-баффов (`Herald`, `Ghost Dance`, `Wind Dancer`, `Scavenged Plating`, `Time of Need`), дебаффов (`Curse`, `Mark`, `Exposure`) и только доказуемых боевых флагов `Configuration`. | `1–4` активные кнопки, `Spirit Unreserved >= 0`. |
| **6. `EVALUATE`** | Полный прогон `WeightedBuildEvaluator`: `BuildComfortEvaluator` + `validate_skills` + `audit_gear` + `audit_tree` + проверка политики уников. | Расчёт `objective_rank = (-hard_fail_count, passed_all_targets, triad_score, full_dps)`. |

---

## 3. Приоритеты диагностики и таблица маршрутизации возврата (`BACKTRACK`)

`WeightedBuildEvaluator` сортирует все найденные проблемы в **3 строгих приоритетных эшелона** — сначала чинятся структурные поломки, затем пробиваются минимальные полы DPS/выживаемости, и только потом идёт тюнинг под веса и целевой sweet spot:

### Tier 0 — Структурные `HARD_FAIL` (чинятся в первую очередь)
| Код диагноза | Условие срабатывания | Основная стадия | Запасная ротация | Автоматическая починка в `StageRepairEngine` |
|---|---|---|---|---|
| `INVALID_SKILLS` | `validate_skills.valid == False` | `SKILLS` | — | Удаление несовместимых саппортов + пересборка чистой связки |
| `FULL_DPS_DOUBLE_COUNTING` | `> 1` конкурирующий self-cast/attack скилл в `Full DPS` | `SKILLS` | — | Оставить 1 основной скилл в Full DPS (только асинхронные тотемы/триггеры/сферы могут суммироваться) |
| `LEGACY_UNIQUE_EQUIPPED` | Уник с `is_obtainable == False` | `GEAR` | — | Авто-выброс легаси-уника и замена на актуальный редкий предмет |
| `TOO_MANY_UNIQUES` | `len(uniques) > max_unique_items` | `GEAR` | — | Замена наименее эффективного уника на реалистичную рарку |
| `TREE_DEAD_ENDS` | `dead_end_points > 0` | `PASSIVE_TREE` | — | Авто-деаллокация висящих travel-нод |
| `TREE_REDUNDANT_CYCLE` | `redundant_cycle_points > 0` (петля лишних `+5 Attribute`) | `PASSIVE_TREE` | — | Авто-прунинг лишних рёбер цикла (`PassiveTreeOptimizer.prune_tree`) |
| `UNSPENT_PASSIVE_POINTS` | `unspent_passive_points > 2` | `PASSIVE_TREE` | — | Доинвестирование свободных поинтов в ближайшие high-ROI нотаблы |
| `ATTR_DEFICIT` | Нехватка `STR / DEX / INT` | `PASSIVE_TREE` | `GEAR` | Переключение `attribute_cycle` на travel-нодах в сторону дефицита |
| `SPIRIT_DEFICIT` | `spirit_unreserved < 0` | `BUFFS_CONFIG` | `GEAR` | Коррекция резерваций Spirit или добор `+Spirit` на слотах |
| `ELE_RES_UNCAP` | `min(Fire, Cold, Light) < 75%` | `GEAR` | `PASSIVE_TREE` | Добор резистов / рун на броне и кольцах |
| `CHAOS_RES_LOW` | `chaos_res < min_chaos_res` | `GEAR` | `PASSIVE_TREE` | Добор Chaos Res на кольцах/поясе/шлеме |
| `MANA_UNSUSTAINABLE` | `mana_regen + mana_leech < 0.95 * cost/s` | `GEAR` | `PASSIVE_TREE`, `SKILLS` | Mana Leech / Mana Regen / weapon DPS upgrade / мана-ноды |
| `NEGATIVE_LIFE_REGEN` | `NetLifeRegen < 0` | `BUFFS_CONFIG` | `GEAR`, `PASSIVE_TREE` | Балансировка дегена (напр. Berserk) и регена |
| `TOO_MANY_BUTTONS` | `active_buttons > max_active_buttons` | `BUFFS_CONFIG` | — | Сокращение активных кнопок до `<= 4` |
| `UNREALISTIC_GEAR` | `audit_gear == unrealistic_mirror` | `GEAR` | — | Приведение аффиксов к реалистичным тирам (<=3P/<=3S, chase-cap) |

### Tier 1 — Минимальные полы производительности (`HARD_FAIL`)
| Код диагноза | Дефолт (`endgame`) | Основная стадия | Запасная ротация |
|---|---:|---|---|
| `DPS_BELOW_FLOOR` | `Full DPS < 1 000 000` | `GEAR` | `SKILLS` → `PASSIVE_TREE` → `BUFFS_CONFIG` |
| `EHP_BELOW_FLOOR` | `Total EHP < 25 000` | `GEAR` | `PASSIVE_TREE` → `BUFFS_CONFIG` |
| `PHYS_MAX_HIT_BELOW_FLOOR` | `Phys Max Hit < 8 000` | `GEAR` | `PASSIVE_TREE` → `BUFFS_CONFIG` |
| `ELE_MAX_HIT_BELOW_FLOOR` | `Ele Max Hit < 25 000` | `GEAR` | `PASSIVE_TREE` → `BUFFS_CONFIG` |

### Tier 2 — Целевая оптимизация по весам (`SOFT_TARGET`)
| Код диагноза | Дефолт (`endgame`) | Основная стадия | Запасная ротация |
|---|---:|---|---|
| `DPS_BELOW_TARGET` | `Full DPS < 5 500 000` | `SKILLS` | `GEAR` → `PASSIVE_TREE` → `BUFFS_CONFIG` |
| `DEFENSE_SCORE_LOW` | `defense_score < 70.0` | `PASSIVE_TREE` | `GEAR` → `BUFFS_CONFIG` |
| `DPS_SCORE_LOW` | `dps_score < 72.0` | `GEAR` | `SKILLS` → `PASSIVE_TREE` → `BUFFS_CONFIG` |
| `TRIAD_SCORE_LOW` | `triad_score < 78.0` | Слабейшая ось | `GEAR` / `PASSIVE_TREE` / `SKILLS` |

---

## 4. Greedy Checkpoint Guard и защита от зацикливания

1. **Изоляция каждой правки (`_try_candidate_ops`):** перед применением любого ремонта сохраняются `(backup_xml, backup_scorecard)`. После расчёта в PoB2 мутация **принимается только если**:
   - уменьшила `hard_fail_count` (без обвала `triad_score` более чем на 8 баллов), **ИЛИ**
   - улучшила `objective_rank` / `triad_score` / целевой DPS или EHP (`>= +4%`) при `hard_fail_count <= baseline` и `triad_score >= baseline - 0.5`.
   - Иначе состояние мгновенно откатывается к `backup_xml`!
2. **Анти-зацикливание:**
   - `failed_pairs`: пара `(stage, diagnosis.code)`, вернувшая `No-op`, исключается из дальнейшего выбора — автомат мгновенно переходит к следующей стадии ротации или следующему диагнозу.
   - `max_backtracks_per_stage` (по умолчанию `4`) ограничивает количество возвратов в одну и ту же стадию.
   - `stagnation_limit` (по умолчанию `3`) и `max_iterations` (по умолчанию `12`) гарантируют детерминированное завершение.
3. **Монотонность финала (`best_snapshot`):** стадия `FINALIZE` всегда восстанавливает глобально лучший снапшот по `objective_rank`, поэтому итог никогда не бывает хуже лучшей найденной промежуточной итерации.

---

## 5. Политика уников и фильтр текущей лиги

- **В Lua ETL** ([etl/helpers.lua](../engine/lua/etl/helpers.lua), [etl/exporters.lua](../engine/lua/etl/exporters.lua)):
  - Помечены `is_obtainable = false` все уники с `Source: No longer obtainable` (сейчас 10 шт., включая `The Deepest Tower`, `Infernoclasp`, `Wylund's Stake`).
  - Для уников с историей версий (`Pre 0.2.0 / 0.3.0 / 0.5.0 / Current`) индексируются **только моды `Current`-варианта**.
- **В Lua RPC** ([rpc/patcher.lua](../engine/lua/rpc/patcher.lua), [rpc/validators.lua](../engine/lua/rpc/validators.lua)):
  - `equip_item(unique_name=...)` автоматически выставляет `Current`-вариант и отклоняет недоступные легаси-уники (если не передан `allow_legacy=True`).
  - `extract_build_patterns` возвращает `is_obtainable` и `league` для каждого надетого уника.
- **В Python** (`UniqueAdvisor`, `HybridSearcher`, `GearRealismAuditor`, `WeightedBuildEvaluator`):
  - По умолчанию `only_obtainable=True` и лимит уников `max_unique_items` (`2` на budget, `3` на comfort/endgame).
  - Поддерживается опциональный фильтр `league="Runes of Aldur"` (пропускает `Core` + указанную лигу).

---

## 6. Пятиколлекционная архитектура Qdrant (`QdrantKnowledgeStore` + `SynergyKnowledgeStore`)

| Коллекция | Источник | Payload-индексы | Роль в пайплайне |
|---|---|---|---|
| `poe2_entities` | `EntityVectorIndexer` (SQLite `embed_eligible=1`) | `entity_type`, `slot`, `support_status`, `tags`, `league`, `is_obtainable` | Гибридный RU/EN поиск механик, скиллов, нотаблов и актуальных уников (`Recall@15 = 0.938`, ~15 мс). |
| `poe2_synergies` | `SynergyLab` (тесты на стендах `BenchmarkRig` + перепроверка `revalidate` в реальных билдах) | `synergy_id`, `role`, `archetype`, `rig_name`, `price_tier`, `verdict`, `status`, `league`, `pob2_commit`, `cost_divines`, `synergy_bonus_pct` | Каталог проверенных **гипотез-связок** (`hints_only` в `settings.yaml`) и ловушек (`REJECTED`) с живым пересчётом цен, 4 флагами устаревания и замкнутым обновлением. |
| `poe2_build_states` | `BuildStateMachine.FINALIZE` | `run_id`, `archetype`, `stage`, `stage_preset`, `class_name`, `passed_hard_gates`, `triad_score`, `full_dps` | Семантический кэш успешных состояний и чекпоинтов билдов для быстрого warm-start и сравнения. |
| `poe2_repair_patterns` | Сид-паттерны + in-place автообучение при каждом успешном бэктреке FSM (`pob2_commit`, `usage_count`) | `deficit_kind`, `target_stage`, `archetype`, `source`, `tags` | Семантический советник для `StageRepairEngine` с защитой от «эхо-камеры удобных механик» (см. ниже). |
| `poe2_gear_combos` | `GearComboExplorer`, `RareMarketCalibrator`, `SynergyLab` & `ItemEconomyValuator` | `item_kind`, `slot`, `stage_preset`, `archetype`, `league`, `estimated_divines`, `price_weight`, `value_per_divine` | Семантический поиск **похожих** редких аффикс-комбинаций (калибровка цены при промахе SQLite) и память дешёвых high-ROI связок с novelty decay. |

### 6.1 Четырёхуровневый каскад оценки редких вещей (миллионы комбинаций + плавное затухание кэша)
Чтобы оценивать любые из миллионов возможных жёлтых комбинаций за `< 1 ms` и не ломаться при устаревании кэша:
1. **Точный кэш SQLite (`rare_combo_prices`) с экспоненциальным Time-Decay:** свежий (`<= 24 ч`) имеет вес `1.0`; от `24 ч` до `7 дн` вес плавно затухает `exp(-(age - 24) / 72)` и смешивается с аналитической моделью (никогда не падает в ноль!).
2. **Семантически похожая комбинация в Qdrant (`poe2_gear_combos`):** находит ближайший оцененный предмет того же слота (`similarity >= 0.80`), даже если отличается стихия.
3. **Откалиброванная формула `weightVal × combo_mult × slot_market_mult`:** 6 эталонных якорей (`workbench prices-sync --calibrate-rares`) калибруют рыночные множители по 5 категориям слотов (`caster_weapon`, `attack_weapon`, `amulet`, `boots`, `armour`) через GGG Trade2 API под `RateLimitGovernor`; сами множители тоже плавно затухают к `1.0` за 14 дней при отсутствии обновления.
4. **Непрерывный вес цены (`price_weight`):** настраиваемый якорь `100 Divine = 100.0` (float/double) с автоконвертацией `Exalted / Chaos / Alchemy / Regal / Vaal` по живым курсам `poe.ninja`.

### Защита от «ловушки удобных механик» (Exploration vs Exploitation)
1. **Детерминированное in-place обновление (`upsert_repair_pattern`):** `BuildStateMachine` формирует детерминированный `pattern_id = learned:{archetype}:{stage}:{code}:{sha1(desc)[:8]}` и записывает текущий `pob2_commit`. Повторно подтверждённая механика **обновляет** существующую точку (инкрементируя `usage_count` и `updated_at`), а не засоряет коллекцию копиями.
2. **Novelty Decay + дедупликация (`query_repair_patterns(..., diversify=True)`):**
   - Одинаковые `action_summary` дедуплицируются.
   - Итоговый ранг считается как `adjusted_score = similarity × (1 / (1 + 0.15 × usage_count)) × freshness_mult`. Часто используемые «костыли» постепенно теряют приоритет, освобождая место свежим и недоисследованным решениям.
3. **Устаревание патчей (`pob2_commit` freshness):** если паттерн подтверждён на старом коммите `PathOfBuilding-PoE2` (`pat_commit != current_commit`), применяется штраф `freshness_mult = 0.80`, а в подсказке ставится флаг `[STALE_PATCH]` (`is_stale_commit=True`), сигнализирующий агенту о необходимости перепроверить механику на новом патче.
4. **Квота свежего исследования агента (Правило 70/30):** на каждый новый билд агент обязан провести свежее исследование (`query_mechanics_graph` + `probe_mechanic` + ≥ 2 новых кандидата в `sweep_candidates`) и обновить `research_ledger`, если найдена лучшая механика или патч-регрессия.

Дополнительно каждый запуск и все промежуточные чекпоинты пишутся в SQLite (`synthesis_runs` и `synthesis_checkpoints` в [schema.py](../src/poe2_workbench/db/schema.py)).

---

## 7. Карта модулей OOP-архитектуры (все файлы `< 1000` строк)

```text
engine/lua/
  export_data.lua           # Тонкий оркестратор ETL (71L)
  etl/helpers.lua           # Санитайзер, ModParser аудит, Current/League/Legacy фильтр
  etl/exporters.lua         # Экспорт uniques, bases, skills, affixes, passive tree
  rpc_worker.lua            # Тонкий NDJSON JSON-RPC сервер (219L)
  rpc/utils.lua             # Индексы уников/рун/конфигов, резолверы классов/нод
  rpc/scorecard.lua         # Компактный scorecard и CalcBreakdown
  rpc/patcher.lua           # Атомарные патчи билда + Current-variant & legacy-guard
  rpc/validators.lua        # validate_skills, extract_build_patterns, get_config, quest_rewards
  rpc/tree_power.lua        # Нативный LuaJIT evaluate_tree_power (реальные %ΔDPS/%ΔEHP и class-override ноды)

src/poe2_workbench/
  db/schema.py              # WorkbenchDatabase + SQLite Schema v3 (FTS5 + synthesis_runs)
  etl/                      # WorkbenchSyncer, SqliteGameDataLoader, SnapshotDiffer, PatchNotesIngestor
  graphs/                   # PassiveTreeGraph, PassiveTreeOptimizer (PCST + cycle pruner), MechanicsGraph
  search/                   # EmbeddingClient, EntityVectorIndexer, HybridSearcher, QdrantKnowledgeStore
  engine/                   # PoB2WorkerPool, BuildSessionManager, TreeEfficiencyEngine (live PoB2 audit/optimize),
                            # AffixCatalog, GearRealismAuditor, BuildComfortEvaluator, PoB2ShareCodeCodec, BuildImporter
  hypotheses/               # DynamicBuildWeightProfile, HypothesisRegistry, PassiveTreeAdvisor, UniqueAdvisor
  filters/                  # NeverSinkRepository, OverlayValidator, OverlayCompiler, BuildOverlayDrafter
  synthesis/                # BuildStateMachine, WeightedBuildEvaluator, StageRepairEngine,
                            # ArchetypeCatalog, blueprints/{warbringer,deadeye,invoker}.py
  mcp/                      # MechanicsService, LedgerAndHypothesisService, EngineService + тонкие FastMCP серверы
  cli.py                    # Typer CLI (doctor, sync, index-qdrant, qdrant-stats, synthesize, search, filter-*)
```
