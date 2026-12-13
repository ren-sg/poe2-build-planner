# PoE2 First-Principles Mechanics Research Workbench

Локальная исследовательская платформа на базе `PathOfBuildingCommunity/PathOfBuilding-PoE2` для **анализа механик Path of Exile 2 с нуля (*first-principles*)**, поиска неочевидных синергий, изолированной проверки гипотез через реальный headless-движок PoB2 и синтеза собственных билдов с балансом **Защита × ДПС × Удобство**.

> **Принцип проекта:** мы не копируем мета-билды с `poe.ninja`. Каждый билд строится из проверенных игровых данных, графа взаимодействий, аудита «красных» (неподдерживаемых PoB2) модов и точных расчётов в `HeadlessWrapper.lua`.

---

## Статус проекта (подробнее в [ROADMAP.md](./ROADMAP.md))

| Фаза | Статус | Что уже работает |
|---|---|---|
| **Фаза 0** — Инфраструктура | ✅ Готово | `Docker Compose` (`Qdrant`, `pob2-worker`), `uv`, `AGENTS.md`, `vendor/` апстримы, `workbench doctor`. |
| **Фаза 1** — LuaJIT ETL + SQLite | ✅ Готово | Выгрузка `20,476` сущностей и `43,872` модов за ~12 с, FTS5 поиск `<2 мс`, аудит красных модов `ModParser`, `patch_diff`. |
| **Фаза 2** — Qdrant + Графы + MCP | ✅ Готово | Гибридный RU/EN поиск (`intfloat/multilingual-e5-large`, `Recall@15 = 0.938`, `16.7 мс`), графы `NetworkX` (дерево + синергии), патчноуты, `poe2-mechanics-mcp`, 3 Antigravity Skills. |
| **Фаза 3** — Headless PoB2 + MCP | ✅ Готово | Пул LuaJIT-воркеров (`rpc_worker.lua`), `pob2-engine-mcp` (`probe_mechanic`, stateful-сессии с дельтами, параллельный `sweep_candidates`, 6-осевой `Comfort Score`), прямой экспорт `.xml` в десктопный PoB2. |
| **Фаза 4** — Синтез билдов (финал ядра) | ✅ Готово | Импорт URL (`poe.ninja/poe2/pob/...`, `pobb.in/...`), полноценная работа со страницей **Configuration** (`get_config`, `set_config` пресеты боссов и честные боевые условия), все 17 **Quest Rewards**, контроль полного бюджета пассивок, `Full DPS` калибровка, **настраиваемые веса триады `DPS / Defense / Comfort`**, сортировка билдов в `builds/YYYY-MM-DD_HH-MM_<slug>/` (вне git), скил `poe2-build-synthesis`. |
| **Фаза 5** — Фильтры NeverSink | ✅ Готово | Синхронизация апстрима `NeverSink-Filter-for-PoE2` + `CHANGELOG` diff, декларативные `filter_overlay.yaml` (`budget`/`comfort`/`endgame`), валидация `BaseType`/уников/`Class` по SQLite + NeverSink, неразрушающий компилятор `.filter` + экспорт в PoE2, MCP `filter_manager`, скил `poe2-filter-overlay`. |
| **Фаза 6** — Отложенные QoL | 🗓️ По запросу | Тематический генератор никнеймов PoE2 и шпаргалки прогрессии. |

---

## Быстрый старт и ежедневный запуск

### 1. Запуск фоновых сервисов
1. **В Windows PowerShell** запустить сервер эмбеддингов на AMD RX 7800 XT (Vulkan, не тратит RAM WSL2):
   ```powershell
   .\scripts\start_llama_embeddings.ps1
   ```
2. **В WSL2** убедиться, что контейнер Qdrant поднят, и проверить здоровье среды:
   ```bash
   make up
   uv run workbench doctor
   ```
   Ожидаемый результат: все 9 проверок `OK` (`Qdrant readyz 200`, `Embedding Server dim=1024`, свободная память WSL2).

### 2. Подключение MCP в Antigravity IDE
Скопируйте конфигурацию из [docs/antigravity_mcp_config.json](./docs/antigravity_mcp_config.json) в `~/.gemini/config/mcp_config.json`:
- `poe2-mechanics` — поиск (Qdrant + FTS5), граф синергий, аудит «красных» модов, Steiner-планировщик дерева + Weapon Sets, патчноуты и `research_ledger`.
- `pob2-engine` — изолированные пробы `probe_mechanic`, stateful-сессии `build_session` / `build_patch` (дельта-ответы), параллельный `sweep_candidates`, `compare_builds` и `inspect_breakdown`.

Проектные правила [AGENTS.md](./AGENTS.md) и скилы в `.agents/skills/` подхватываются Antigravity автоматически.

---

## Как пользоваться в повседневной работе

### Сценарий 1: Исследование новой механики (в чате Antigravity)
Просто задайте вопрос на русском или английском — агент автоматически активирует скил `poe2-mechanic-research` и MCP-инструменты:
- *«Найди неочевидные связки с Quarterstaff, заморозкой и защитой через Evasion + Energy Shield + Deflection»*
- *«Проверь в `probe_mechanic`, как на `Ice Strike` скейлится `+50% Phys` против `+50% Cold` и `Gain as Extra`»*
- *«Покажи все красные (неподдерживаемые PoB2) моды на униках с `Power Charge`»*

### Сценарий 2: Сборка, сравнение с PoB-ссылками и настройка весов (Защита × ДПС × Удобство)
- **Импорт любой ссылки PoB2 как бенчмарка:** `build_session(action="load", xml_or_code="https://poe.ninja/poe2/pob/2835c")` (также поддерживаются `pobb.in`, `maxroll.gg/poe2/pob`, `pob.codes`, `poe2db.tw`, `pastebin`, `rentry`, Share Code и XML).
- **Настройка весов приоритета:** можно задать любые веса под свой стиль, например:
  *«Установи веса триады: 50% ДПС, 30% защита, 20% удобство и целевой Full DPS 2 млн»* → сохраняется через `research_ledger(action="set_weights")` или передаётся напрямую в `compare_builds(triad_weights=...)`.
- **Страница Configuration PoB2 + Quest Rewards + полное дерево:** агент интроспектирует все видимые настройки вкладки Configuration (`General`, `When in Combat`, `For Effective DPS`, `Skill Options`, `Enemy Stats`, `Quest Rewards`) через `build_session(action="get_config")`, применяет стандартизованные пресеты боссов (`pinnacle_boss` / `mapping`) и честные боевые флаги (только то, что билд реально генерирует), контролирует полный бюджет пассивок и включает все 17 Quest Rewards.
- **Сравнение на равных:** `compare_builds` выводит `config_summary` каждого билда и предупреждает (`config_parity_warning`), если сравниваемые билды используют разные пресеты босса.
- **Обратная связь после игры:** *«Сохрани в `comfort_feedback`: на боссах не хватает мана-сустейна, хочется меньше кнопок»* — сохраняется в SQLite и учитывается в следующих сборках.

### Сценарий 3: Билд-специфичный фильтр предметов (NeverSink Overlay)
- **Синхронизация апстрима:** `filter_manager(action="sync")` или `uv run workbench filter-sync` — делает `git pull --ff-only` на `vendor/NeverSink-Filter-for-PoE2` и показывает diff `CHANGELOG.md`.
- **Авто-генерация из билда:** `filter_manager(action="draft_from_build", build_xml_path="builds/<дата>_<имя>/<имя>.xml", stage="endgame", compile_after_draft=True, export_to_poe2=True)` — извлекает базы и целевые уники билда, валидирует `BaseType` и `Class` по SQLite + NeverSink и собирает `.filter` неразрушающим образом (не трогая `vendor/`).

### Сценарий 4: CLI-команды (если нужно вручную из терминала)
```bash
uv run workbench doctor                                  # Проверка сервисов и RAM WSL2
uv run workbench search "заморозка и смена оружия" -n 10 # Гибридный RU/EN поиск
uv run workbench graph Evasion EnergyShield Deflection   # Граф синергий (боевые и защитные слои)
uv run workbench audit                                   # Отчёт покрытия ModParser (красные моды)
uv run workbench filter-sync                             # Обновить NeverSink + показать CHANGELOG
uv run workbench filter-compile --from-build builds/.../MyBuild.xml --stage endgame --export-win
make eval                                                # Бенчмарк Recall@5/15, MRR, NDCG, latency
```

---

## Как проверить экспортированный билд в десктопном Path of Building 2

При вызове `build_session(action="export", to_windows_pob2=True)` билд сохраняется **сразу в два места**:
1. Локально (вне git) в каталог с привязкой ко времени: `builds/YYYY-MM-DD_HH-MM_<имя>/<имя>.xml` (+ `<имя>_scorecard.json` и опционально `<имя>_<stage>.filter`)
2. Прямо в папку вашего Windows Path of Building 2: `C:\Users\qq\Documents\Path of Building (PoE2)\Builds\<имя>.xml`

### Способ 1 — открыть напрямую (1 клик)
1. Запустите десктопный **Path of Building Community (PoE2)**.
2. Нажмите **Manage Builds / Load** → выберите файл (например, `Test_Invoker_Frost_Balanced`).

### Способ 2 — импорт через Share Code
1. В PoB2 откройте **New → Import/Export Build**.
2. В разделе **Import from code** вставьте выданный агентом `share_code` и нажмите **Import**.

### Чек-лист проверки в PoB2 UI
1. **Skills:** убедитесь, что выбран нужный `Main Skill` (например, `Ice Strike`), а Spirit-баффы (`Herald of Ice`, `Ghost Dance`, `Wind Dancer`, `Blink`) включены.
2. **Calcs / Левая панель:** сверьте `Combined DPS`, `Full DPS`, `Total EHP`, `Phys / Ele / Chaos Max Hit`, `Fire / Cold / Lightning / Chaos Res`, `Spirit Unreserved` и `Str / Dex / Int` (нет ли красных нехваток атрибутов).
3. **Tree:** проверьте, что все ноды дерева и асценданси корректно соединены со стартовой точкой класса (без «висящих» нод).
4. **Configuration:** проверьте условия (`Enemy Frozen`, `Pinnacle Boss` и т.п.) и секцию `Custom Modifiers` — если там есть строки с пометкой `ESTIMATED`, они моделируют «красные» неподдерживаемые моды.
5. **Items:** наведите на предметы и убедитесь, что известные красные строки совпадают с отчётом `unparsed_mods_sample`.

---

## Обновление после патча Path of Exile 2 или PoB2

```bash
uv run workbench sync --pull                                    # 1. git pull PoB2 + NeverSink -> LuaJIT ETL -> SQLite + patch diff
uv run workbench index-qdrant                                   # 2. Инкрементальное обновление векторов (только изменившиеся хеши)
uv run workbench patch-notes <URL_или_файл> --version 0.x.y     # 3. Инжест патчноутов -> алерты PENDING_IN_POB2 + пометка stale заметок
make eval                                                       # 4. Контроль качества поиска и RAM WSL2
```

---

## Разработка и тесты

```bash
make check                                      # ruff check + pytest
uv run python scripts/run_pilot_probes.py       # Живые 5 пилотных проб + параллельный sweep в headless PoB2
```
