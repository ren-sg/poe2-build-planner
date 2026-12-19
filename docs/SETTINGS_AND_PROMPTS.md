# Настройка YAML-конфигов и примеры инструкций для агента

Короткий справочник: **какой файл за что отвечает** и **как формулировать запросы агенту** в новом чате.

---

## 1. Карта конфигурационных файлов

| Файл | За что отвечает | Когда редактировать |
|---|---|---|
| **[`settings.yaml`](../settings.yaml)** *(корень проекта)* | **Главная панель управления:** активная лига и фаза, дефолтная стадия и веса триады, бюджеты стадий (`10 / 25 / 150 Div`), политика Chaos Res, лимиты уников, циклы State Machine, настройки Qdrant-связок (`recall_mode`, перепроверка, квота 70/30, лимиты прогрева `SynergyLab`). | Когда меняешь правила под себя: бюджеты, лигу, режим использования Qdrant, пороги прогрева. |
| **[`.env`](../.env)** *(по шаблону `.env.example`)* | **Секреты и локальная среда:** `POE2_TRADE_POESESSID` (сессия Steam для Trade2), `TRADE2_LIVE_MODE`, URL Qdrant/эмбеддингов, пути к папкам Windows PoB2 и PoE2. Не коммитится в git. | При первичной настройке или обновлении истёкшей сессии Steam. |
| **[`config/economy_weights.yaml`](../config/economy_weights.yaml)** | **Справочник экономики:** множители фаз лиги, оффлайн-курсы валют, тиры базовых цен уников (`always_chase_meta` / `meta_high` / `comfort_mid`), веса редких аффиксов (`0..100`), правила 2–3 аффикс-комбинаций, награды за дешёвые находки (`tradeoff_rewards`). | Если хочешь подкрутить вес конкретных аффиксов, добавить уник в `always_chase_meta` или поменять правила джекпотов. |
| **[`config/economy_anchors.yaml`](../config/economy_anchors.yaml)** | **Якоря живой калибровки рарок через GGG Trade2 API:** 26 эталонных запросов по слотам (`melee_2h`, `melee_1h`, `quarterstaff`, `spear`, `bow`, `caster_weapon`, `amulet`, `boots`, `armour`, `ring`, `gloves`, `shield`) и период обновления `refresh_hours`. | Если нужно добавить новый эталонный слот или подправить пороги `pdps/edps` под мету лиги. |
| **[`config/rigs/*.yaml`](../config/rigs/melee.yaml)** (`_common.yaml`, `melee.yaml`, `range.yaml`, `caster.yaml`, `summon.yaml`) | **Модульные манекены (`BenchmarkRig`) для `SynergyLab`:** компактные (~25 строк) YAML-стенды по архетипам для быстрого тестирования связок без правки Python-кода. | Агент сам добавляет сюда недостающий стенд через `synergy_lab(action="save_rig")` во время прогрева Qdrant. |

---

## 2. Подробный разбор секций `settings.yaml`

### `league`
- `active`: `"auto"` (подхватит актуальную лигу с `poe.ninja`/`poe2scout`) или явное имя, например `"Conquerors of Wraeclast"`.
- `phase`: `"day1_3"` | `"week1_2"` | `"mid_league"` | `"late_league"` — влияет на базовую оценку цен при отсутствии живого листинга.

### `build_defaults`
- `stage`: пресет по умолчанию (`budget` | `comfort` | `endgame`).
- `triad_weights`: баланс оценки билда (`dps: 0.35`, `defense: 0.35`, `comfort: 0.30`).
- `max_active_buttons`: максимум активных кнопок (`4`, пассивные Spirit-баффы не считаются).
- `max_unique_items`: лимит слотов под уники на каждую стадию (`budget: 2`, `comfort: 3`, `endgame: 3`).

### `defense_policy` (Life ИЛИ ES без неуправляемого гибрида + Diminishing Returns)
- `pool_mode`:
  - `"auto_no_hybrid"` *(дефолт)* — выбирать **один** основной пул для **любого архетипа** (`melee`, `range`, `caster`, `summon` — все полноценно играют через Pure Life, включая большинство range/caster билдов на `poe.ninja`); Pure ES выбирается только при явной ставке на ES (`>= 70%` пула в ES или CI) с активным ES-сустейном (`Essentia Sanguis`, `Eternal Youth`, `Zealot's Oath`, быстрый `ES Recharge`) или безопасной дистанцией;
  - `"pure_life"` — строго Pure Life (ES только побочный остаток `< 22%`);
  - `"pure_es"` — строго Pure ES;
  - `"hybrid"` — разрешить гибрид Life + ES.
- `hybrid_forbidden_es_share_range` (`[0.22, 0.72]`): если ES попал в середину пула без активного ES-сустейна → диагноз `UNCONTROLLED_HYBRID_POOL`.
- `allow_base_compromise_for_affixes` (`true`): придерживаться защитной механики билда по слотам гира, но допускать компромисс по базе ради сильного уника (напр. `Cloak of Flame`) или удачных аффиксов.
- `diminishing_returns`: затухание веса новых вложений после `soft_cap` (`×0.45`) и `hard_cap` (`×0.12`) для `evade_chance_pct` (`72→84%`), `armour` (`15k→28k`), `pure_life`, `pure_es` и доли защитных нод дерева (`38→48%`).

### `stage_budgets` (единый источник правды для бюджетов и Chaos Res)
- Задаёт для `budget` (`10 Div`), `comfort` (`25 Div`) и `endgame` (`150 Div`):
  - `max_build_div` — потолок стоимости всего билда;
  - `max_single_item_div` / `max_unique_div` — потолок одного слота и одного уника;
  - `max_expensive_2mod_combos` / `max_expensive_3mod_combos` — лимит дорогих 2–3 аффикс-джекпотов на редких вещах;
  - `require_chaos_res`, `min_chaos_res`, `target_chaos_res` — жёсткость требований по хаос-резисту (на `comfort` опционально `0–15%`, на `endgame` обязательно `>= 50%`).

### `synthesis`
- `max_iterations` (`12`), `max_backtracks_per_stage` (`4`), `stagnation_limit` (`3`) — защита `BuildStateMachine` от зацикливания.
- `combo_search_passes_per_iter` (`1`) — минимум проходов поиска дешёвых комбо и цен на каждой итерации.
- `max_triad_concession` (`2.5`) — на сколько баллов триады можно уступить, если замена заметно удешевляет билд.

### `synergies` (Qdrant `poe2_synergies` + анти-догма + `SynergyLab`)
- `enabled`: включить/выключить работу с `poe2_synergies`.
- `recall_mode`:
  - `"off"` — полностью игнорировать сохранённые связки, собирать строго с нуля;
  - `"hints_only"` *(по умолчанию)* — агент читает связки как **гипотезы**, но строит билд сам, перепроверяет в живом PoB2 и сравнивает со свежими альтернативами;
  - `"warm_start"` — разрешить брать свежую связку как стартовый черновик (с обязательной живой перепроверкой).
- `require_live_recheck`: `true` — запрещает верить старым цифрам `%ΔDPS / %ΔEHP` из Qdrant без замера в текущем билде.
- `auto_update_on_recheck`: `true` — после проверки в реальном билде агент автоматически обновляет запись в Qdrant (`confirmed`, `DEGRADED` / `REJECTED` в родном архетипе, `incompatible_archetypes` для чужого архетипа, или `supersedes`, если нашёл вариант лучше).
- `fresh_exploration_quota`: правило 70/30 — минимум свежих граф-поисков (`1`), изолированных проб (`1`) и новых кандидатов вне Qdrant (`2`) на каждый билд.
- `novelty_decay_alpha` (`0.15`): чем чаще связка использовалась, тем ниже её приоритет в выдаче (`1 / (1 + alpha * usage_count)`).
- `freshness`:
  - `max_age_days` (`14`) — флаг `NEEDS_RECHECK`;
  - `stale_patch_penalty` (`0.65`) — штраф при смене коммита PoB2 (`STALE_PATCH`);
  - `price_drift_warn_pct` (`50.0`) — живая цена уников из SQLite выросла на >50% (`PRICE_DRIFTED`);
  - `degrade_ratio` (`0.50`) — если в родном архетипе реальный прирост упал ниже 50% от записанного, статус понижается до `DEGRADED`.
- `seeding` (автономные настройки прогрева Qdrant — не нужно указывать руками в каждом промпте):
  - `max_candidates_per_run` (`24`) — сколько кандидатов прогнать за один заход;
  - `max_save_per_run` (`10`) — сколько лучших проверенных связок записать за заход;
  - `min_dps_gain_pct` (`10`), `min_ehp_gain_pct` (`12`), `min_synergy_bonus_pct` (`5`) — анти-мусорный порог;
  - `store_rejected_traps` (`true`) — сохранять важные неработающие ловушки PoE2 1.0 с `verdict=REJECTED`;
  - `price_tier_caps_divines` (`budget: 5`, `comfort: 15`, `endgame: 50`, `chase: 150`) — маркировка всех ценовых тиров **без** искусственного отсечения дорогих связок;
  - `rigs_dir: "config/rigs"` — папка с модульными YAML-манекенами по архетипам (`melee.yaml`, `range.yaml`, `caster.yaml`, `summon.yaml`); агенты авто-подгружают их и могут добавлять недостающие через `synergy_lab(action="save_rig")` без правки Python-кода.

### `economy_sync`
- `price_weight_anchor_divines` (`100.0`): якорь непрерывного веса цены (`100 Div = 100.0`).
- `cache_ttl_hours` (`12`), `rare_anchor_ttl_days` (`3`): частота устаревания кэша и якорей Trade2.

### `tree_optimization` — Продвинутые алгоритмы построения пассивного дерева
Модуль [`src/poe2_workbench/graphs/tree_algorithms.py`](../src/poe2_workbench/graphs/tree_algorithms.py) реализует 5 настраиваемых алгоритмов поверх графа дерева и живого PoB2:
- **`jewel_sockets` (дисциплина Jewel Sockets):**
  - `static_reward` (`6.2`, снижено с `11.5`) и `live_roi_multiplier` (`0.65`) — уменьшают перекос в сторону сокетов, чтобы дерево не тратило 5–6 очков через мёртвые нотаблы ради одного джевела.
  - `max_travel_points` (`3`), `dead_bridge_notable_penalty` (`2.5`), `allow_drop_socketed_in_optimize` (`true`) — запрещают дальние обходы ради сокета и позволяют оптимизатору снимать неудачно стоящий сокет целиком с его «мёртвым коридором».
- **`routing` (`ArchetypeWeightedRouter` — взвешенный Штейнер):**
  - `dead_notable_traversal_penalty` (`2.4`) — сильно штрафует прохождение маршрута сквозь нецелевые нотаблы (например, `Harness the Elements`, `Staggering Wounds`, `Unleash Fire` в pure-phys билде).
  - `attr_highway_penalty` (`0.25`), `useful_node_discount` (`0.35`), `starter_zone_discount` (`0.20`) — заставляют маршрут «прилипать» к полезным стартовым и профильным кластерам вместо пустых проходок.
- **`starter_and_comfort` (`StarterComfortScorer` — приоритет 1-очковых и стартовых нодов):**
  - `starter_radius_hops` (`6`), `starter_node_bonus` (`0.40`), `one_point_bonus` (`0.50`), `comfort_stat_bonus` (`0.30`) — поощряют 1-очковые и стартовые ноды комфорта (MS / AS / Cast Speed / Skill Speed / AoE / Accuracy вроде `Primal Instinct`).
  - `guarantee_nearby_hops` (`2`) — гарантированно включает все ближние (1–2 хопа) нотаблы в батч живой проверки PoB2.
- **`bridge_shortcuts` (`BridgeShortcutRerouter` — 2-opt сжатие развилок и короткие мосты):**
  - Ищет короткие мосты (`max_bridge_points: 3`), соединяющие две ветки дерева на расстоянии `>= min_existing_tree_distance` (`6`), которые позволяют удалить более длинный обход (или потратить `+1` очко `max_net_extra_points: 1`, если мост проходит через сильный стартовый нотабл).
- **`knapsack_swaps` (`KnapsackBranchSwapper` + `SubtreeBranchExtractor` — `k-for-m` рюкзачный своп):**
  - `collapse_dead_corridors` (`true`) — схлопывает цепочки «мёртвый мост-нотабл → сокет/нод» в единую снимаемую ветку с её реальной стоимостью в очках.
  - Точный 0/1-рюкзак (`max_drop_branches: 2`, `max_add_branches: 4`, `max_budget_points: 10`) умеет снять 1–2 дорогие/слабые ветки и оптимально распределить освободившиеся очки сразу в 2–4 компактных сильных нода.

---

## 3. Примеры инструкций для агента (готовые промпты)

### Прогрев Qdrant связками (до сборки билда)
- **По широкому архетипу (лимиты и ценовые тиры берутся из `settings.yaml`):**
  > *«Прогрей Qdrant связками под melee»*
  > *«Прогрей Qdrant под caster»*
  > *«Прогрей базу связок для range и summon»*
- **По защите / сустейну:**
  > *«Найди и протестируй защитные связки (EV/ES, Armour, Block, Phys-as-Ele) и занеси лучшие в Qdrant»*
- **Перепроверка устаревших связок после патча или скачка цен:**
  > *«Перепроверь устаревшие связки в Qdrant (`STALE_PATCH` / `PRICE_DRIFTED`) и обнови базу»*

### Сборка нового билда
- **Свободный запрос (агент сам задаст 1 короткий блок уточняющих вопросов):**
  > *«Хочу собрать сильный melee-билд в PoE2, задай стартовые вопросы»*
- **Сразу с параметрами (без лишних вопросов):**
  > *«Собери билд на Монка с Quarterstaff под comfort (до 25 Div), баланс 35/35/30, проверь свежие связки, заполни PoB2 Notes и экспортируй в Windows PoB2»*
  > *«Собери Warbringer 2H Mace на endgame (до 150 Div), упор в защиту 45% Defense / 35% DPS / 20% Comfort, Chaos Res >= 50%, экспортируй в PoB2»*

### Инструкция по левелингу (1 lvl → переход в билд) + запись в PoB2 Notes
- > *«Напиши инструкцию по левелингу для этого билда с 1 уровня до комфортного перехода на карты: доступные скиллы по уровням, альтернативы скиллов, приоритет поиска гира и камней, и запиши краткую шпаргалку прямо во вкладку Notes в PoB2»*

### Калибровка и разбор чужого билда (`poe.ninja` / PoB2 share code)
- > *«Разбери этот билд `<ссылка poe.ninja/pob или share-код>`, сравни с моим последним билдом по честному Pinnacle Boss, оцени реальную цену и скажи, какие механики стоит забрать»*

### Обновление цен и рынка
- > *«Обнови цены»* *(агент проверит `.env`, обновит курсы с `poe.ninja` и 490+ уников с `poe2scout`)*
- > *«Обнови цены и откалибруй якоря редких вещей через Trade2»*

### Обновление после патча PoE2 / PoB2
- > *«Синхронизируй базу с новым патчем PoB2, переиндексируй Qdrant и покажи, какие записи устарели»*

### Лут-фильтр NeverSink под билд
- > *«Сделай NeverSink лут-фильтр под последний билд, спроси стадию и строгость, и экспортируй в папку PoE2»*
