# PoE2 First-Principles Mechanics Research Workbench

Локальная исследовательская платформа на базе `PathOfBuildingCommunity/PathOfBuilding-PoE2` для **анализа механик Path of Exile 2 с нуля (*first-principles*)**, изолированной проверки гипотез в headless-движке PoB2 и **автоматического синтеза билдов через State Machine с возвратом на стадии (backtracking)** по весам **Защита × ДПС × Удобство**.

> **Документация для быстрого старта:**
> - 🤖 **[docs/AGENT_QUICKSTART.md](./docs/AGENT_QUICKSTART.md)** — быстрый вход для AI-агента в новом чате (2 режима: стартовые вопросы vs готовое описание, таблица параметров, контракт ожидаемого результата).
> - ⚙️ **[docs/BUILD_PIPELINE.md](./docs/BUILD_PIPELINE.md)** — полная схема циклов State Machine, маршрутизация откатов, greedy rollback, фильтр легаси-уников и 3 коллекции Qdrant.
> - 📜 **[AGENTS.md](./AGENTS.md)** — обязательные правила агента и инварианты качества билдов.

---

## Статус проекта (подробнее в [ROADMAP.md](./ROADMAP.md))

| Фаза | Статус | Что работает |
|---|---|---|
| **Фаза 0** — Инфраструктура | ✅ Готово | `Docker Compose` (`Qdrant`, `pob2-worker`), `uv`, `AGENTS.md`, `vendor/` апстримы (`PoB2@01b8050`, `NeverSink@8d52bb0`), `WorkbenchDoctor`. |
| **Фаза 1** — Модульный LuaJIT ETL + SQLite v3 | ✅ Готово | Модульный экспорт (`engine/lua/etl/`), `20 475` сущностей, FTS5 `<2 мс`, аудит красных модов `ModParser`, **авто-фильтр легаси/недоступных уников** (`is_obtainable`, `league`, `Current`-варианты), `SnapshotDiffer`, `PatchNotesIngestor`. |
| **Фаза 2** — 3 коллекции Qdrant + Графы + MCP | ✅ Готово | `poe2_entities` (`9 225` векторов, `Recall@15 = 0.938`, `15 мс`) + **`poe2_build_states`** (чекпоинты билдов) + **`poe2_repair_patterns`** (паттерны починки и самообучение FSM), графы `NetworkX`, `poe2-mechanics-mcp` (`MechanicsService`, `LedgerAndHypothesisService`). |
| **Фаза 3** — Headless PoB2 + MCP | ✅ Готово | Модульный JSON-RPC воркер (`engine/lua/rpc/`), пул воркеров `PoB2WorkerPool`, `pob2-engine-mcp` (`EngineService`), дельта-ответы, параллельный `sweep_candidates`, экспорт в Windows PoB2. |
| **Фаза 4** — Глубокий синтез и реализм | ✅ Готово | `validate_skills`, `GearRealismAuditor` + `AffixCatalog` (без 6×T1 миррор-рарок), руны/аноинты/джевелы/фласки/чармы, `PassiveTreeAdvisor` (`audit_tree` с `0` dead-ends), `UniqueAdvisor` (`only_obtainable=True`), `extract_patterns`. |
| **Фаза 5** — Фильтры NeverSink | ✅ Готово | `NeverSinkRepository`, `OverlayValidator`, `OverlayCompiler`, `BuildOverlayDrafter` — экономически безопасные аддитивные `.filter` поверх NeverSink с отчётом «Что добавлено / Что скрыто». |
| **Фаза 7** — Senior OOP + Build State Machine | ✅ Готово | Все файлы `src/` и `engine/lua/` переведены на классы и разбиты строго `<= 1000` строк (макс. **669 строк**), реализован `BuildStateMachine` (`synthesize_build` MCP + `workbench synthesize` CLI) с возвратом на стадии, анти-зацикливанием и калибровкой с `poe.ninja`. |

---

## Быстрый вход (за 1 минуту)

### 1. Запуск фоновых сервисов
1. **Windows PowerShell** — сервер эмбеддингов на GPU (не тратит RAM WSL2):
   ```powershell
   .\scripts\start_llama_embeddings.ps1
   ```
2. **WSL2** — поднять Qdrant и проверить готовность всех систем:
   ```bash
   make up
   uv run workbench doctor
   uv run workbench qdrant-stats
   ```
   Ожидаемый результат: `9/9 OK`, активны все 3 коллекции Qdrant (`poe2_entities`, `poe2_build_states`, `poe2_repair_patterns`).

### 2. Использование агента в новом чате (Antigravity / MCP)
Подключите MCP из [docs/antigravity_mcp_config.json](./docs/antigravity_mcp_config.json) в `~/.gemini/config/mcp_config.json`. В новом чате агент автоматически подхватит [AGENTS.md](./AGENTS.md) и скилы в `.agents/skills/`.

Можно начать **двумя способами**:
- **Стартовые вопросы (если идея ещё не оформлена):**
  > *«Хочу собрать сильный билд в PoE2 через State Machine. Прочитай `docs/AGENT_QUICKSTART.md` и задай мне стартовые вопросы по параметрам.»*
- **Сразу по готовому описанию:**
  > *«Собери билд Warbringer Sunder на endgame: пол DPS 1M, цель 5–6M+, EHP >= 25k, Phys Max Hit >= 8k, веса 35/35/30, макс 3 актуальных уника без легаси, экспортируй в PoB2 и сделай отчёт с логом откатов.»*

---

## Параметризация сборки (`BuildTargets`)

| Параметр | `budget` | `comfort` | `endgame` (по умолч.) | Описание |
|---|---:|---:|---:|---|
| `min_full_dps` | `150k` | `500k` | **`1 000 000`** | Жёсткий минимальный пол Full DPS (`HARD_FAIL`) |
| `target_full_dps` | `500k` | `2 000 000` | **`5 500 000`** | Целевой ориентир DPS (`5–6M+`, `SOFT_TARGET`) |
| `min_ehp` / `target_ehp` | `15k` / `25k` | `20k` / `38k` | **`25k` / `50k`** | Пол и цель `Total EHP` |
| `min_phys_max_hit` / `target` | `5.5k` / `8k` | `7k` / `11k` | **`8k` / `14k`** | Защита от физ-ваншотов |
| `min_ele_max_hit` / `target` | `16k` / `24k` | `20k` / `35k` | **`25k` / `45k`** | Защита от элем-ваншотов |
| `min_ele_res` / `min_chaos_res` | `75%` / `0%` | `75%` / `10%` | **`75%` / `20%`** | Кап стихийных и порог хаос-резиста |
| `max_unique_items` | `2` | `3` | **`3`** | Лимит уников (баланс с реалистичными рарками) |
| `require_obtainable_uniques` | `True` | `True` | **`True`** | Запрет `No longer obtainable` легаси-уников |
| `triad_weights` | `35/35/30` | `35/35/30` | **`35/35/30`** | Веса `DPS / Defense / Comfort` (полностью настраиваются) |
| `max_iterations` / `stagnation_limit` | `12` / `3` | `12` / `3` | **`12` / `3`** | Защита от зацикливания State Machine |

---

## Пайплайн и циклы State Machine (`BuildStateMachine`)

```mermaid
flowchart LR
    A[INIT / CONCEPT] --> B[SKILLS]
    B --> C[PASSIVE_TREE]
    C --> D[GEAR & SELECTIVE UNIQUES]
    D --> E[BUFFS & CONFIG]
    E --> F{EVALUATE<br/>Triad + Hard Gates}
    F -- "Все гейты и цели пройдены" --> Z[FINALIZE<br/>Best Snapshot + Qdrant + Export]
    F -- "Провал метрики / инварианта" --> G[BACKTRACK<br/>Диагностика + Qdrant Repair Hints]
    G -- "Лимит итераций / стагнация" --> Z
    G -- "skill_invalid / dps" --> B
    G -- "dead_ends / attr / ehp" --> C
    G -- "legacy / res / mana / dps / ehp" --> D
    G -- "spirit / regen / buttons" --> E
```

- **Приоритет починок:** сначала устраняются структурные поломки (`INVALID_SKILLS`, `LEGACY_UNIQUE_EQUIPPED`, `TOO_MANY_UNIQUES`, `TREE_DEAD_ENDS`, `ATTR_DEFICIT`, `ELE_RES_UNCAP`, `MANA_UNSUSTAINABLE`, `UNREALISTIC_GEAR`), затем пробиваются полы (`DPS >= 1M`, `EHP`, `Max Hit`), затем идёт доводка по весам к `5–6M+` DPS.
- **Greedy Rollback:** каждая правка тестируется в headless PoB2 и откатывается, если ухудшает `hard_fail_count` или роняет `Triad Score`.
- **Qdrant-память:** успешные ремонты автоматически дописываются в `poe2_repair_patterns`, а финальные состояния — в `poe2_build_states`.
- Подробная таблица маршрутизации стадий и все детали реализации: **[docs/BUILD_PIPELINE.md](./docs/BUILD_PIPELINE.md)**.

---

## Ожидаемый результат работы

После прогона через `synthesize_build` (MCP) или `workbench synthesize` (CLI) вы получаете:
1. **Итоговую карточку метрик** (на стандарте `pinnacle_boss`, lvl 82, `-60` res penalty): `Status`, `Triad Score`, `Full DPS / Combined DPS`, `Total EHP`, `Phys / Ele / Chaos Max Hit`, резисты, `Mana Net Sustain`, `Net Life Regen`, `Spirit Unreserved`, число уников (`<= 3`, `0` легаси).
2. **Разбор архитектуры защиты + честные оговорки по EHP** (Pool, Avoidance, Mitigation, Recovery + ограничения сырого EHP против ваншотов, больших физ-слэмов и DoT).
3. **Таблицу переходов State Machine** — на какие стадии был выполнен откат, какие правки приняты/отклонены и какие подсказки из Qdrant использовались.
4. **Артефакты экспорта:**
   - `builds/YYYY-MM-DD/<Имя>/<Имя>_share_code.txt` и `<Имя>_scorecard.json` (+ опциональный Markdown-отчёт).
   - Нативный `.xml` напрямую в `C:\Users\qq\Documents\Path of Building (PoE2)\Builds\<Имя>.xml` (при `to_windows_pob2=True`).
   - По запросу — экономически безопасный лут-фильтр NeverSink `.filter` с отчётом «Что добавлено / Что скрыто».

---

## Основные CLI-команды

```bash
# Проверка среды и коллекций Qdrant
uv run workbench doctor
uv run workbench qdrant-stats

# Обновление после патча PoE2 / PoB2 / NeverSink
uv run workbench sync --pull
uv run workbench index-qdrant --all-collections
uv run workbench patch-notes <URL_или_файл> --version 0.x.y

# Запуск State Machine синтеза билда (warbringer_sunder_slam | invoker_ice_strike | deadeye_lightning_arrow)
uv run workbench synthesize warbringer_sunder_slam --stage endgame --min-dps 1000000 --target-dps 5500000 --export --report-out builds/warbringer.md
uv run workbench synthesize deadeye_lightning_arrow --stage endgame --poeninja-url https://poe.ninja/poe2/pob/2835c --export

# Поиск, граф синергий, аудит красных модов, фильтры NeverSink
uv run workbench search "заморозка и смена оружия" -n 10
uv run workbench graph Evasion EnergyShield Deflection
uv run workbench audit
uv run workbench filter-sync
uv run workbench filter-compile --from-build builds/2026-12-17/Warbringer_Sunder_FSM/Warbringer_Sunder_FSM_share_code.txt --stage endgame --export-win

# Контроль качества (линтер, 37 тестов включая проверку <=1000 строк, eval поиска)
make check
make eval
```
