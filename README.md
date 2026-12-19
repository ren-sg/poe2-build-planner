# PoE2 First-Principles Mechanics Research Workbench

Локальная исследовательская платформа поверх `PathOfBuilding-PoE2` для анализа механик Path of Exile 2 с нуля, быстрого тестирования связок в headless PoB2 (`SynergyLab`), живой оценки экономики (`poe.ninja` / `poe2scout` / `GGG Trade2`) и синтеза билдов через `BuildStateMachine` (`UNIQUE_GEAR → RARE_GEAR`) с экспортом в Windows PoB2 и фильтрами NeverSink.

---

## Быстрый старт (1 минута)

1. **Windows PowerShell** — сервер эмбеддингов на GPU:
   ```powershell
   .\scripts\start_llama_embeddings.ps1
   ```
2. **WSL2** — запустить Qdrant и проверить готовность:
   ```bash
   make up
   .venv/bin/workbench doctor
   .venv/bin/workbench qdrant-stats
   ```
3. **Подключить MCP** из [`docs/antigravity_mcp_config.json`](./docs/antigravity_mcp_config.json) в `~/.gemini/config/mcp_config.json`.

---

## Настройки и документация

- **Главный конфиг проекта:** [`settings.yaml`](./settings.yaml) — лига, бюджеты стадий (`10 / 25 / 150 Div`), веса триады, политика Chaos Res, циклы FSM, настройки Qdrant-связок (`recall_mode: hints_only`, живая перепроверка, лимиты прогрева по архетипам).
- **Подробно про все YAML-файлы и готовые промпты агенту:** [`docs/SETTINGS_AND_PROMPTS.md`](./docs/SETTINGS_AND_PROMPTS.md)
- **Правила агента и быстрый вход в новом чате:** [`AGENTS.md`](./AGENTS.md) · [`docs/AGENT_QUICKSTART.md`](./docs/AGENT_QUICKSTART.md)
- **Архитектура State Machine и Qdrant:** [`docs/BUILD_PIPELINE.md`](./docs/BUILD_PIPELINE.md)
- **Живой список доработок и гипотез:** [`TUNING_ROADMAP.md`](./TUNING_ROADMAP.md)

---

## Как общаться с агентом (короткие примеры)

- **Прогреть Qdrant связками до сборки билда:** *«Прогрей Qdrant связками под melee»* (или `range` / `caster` / `summon` — лимиты и ценовые тиры берутся из `settings.yaml`).
- **Собрать билд:** *«Собери билд на Монка с Quarterstaff под comfort (до 25 Div), экспортируй в PoB2»* или *«Хочу собрать сильный билд, задай стартовые вопросы»*.
- **Обновить цены:** *«Обнови цены»* (или *«Обнови цены и откалибруй якоря рарок»*).
- **Сравнить с `poe.ninja` / share-кодом:** *«Разбери этот share-код и сравни с моим билдом по честному Pinnacle Boss»*.
- **Сделать лут-фильтр:** *«Сделай NeverSink фильтр под последний билд и экспортируй в PoE2»*.

*(Больше примеров и разбор всех параметров YAML — в [`docs/SETTINGS_AND_PROMPTS.md`](./docs/SETTINGS_AND_PROMPTS.md).)*

---

## Основные CLI-команды

```bash
# Диагностика и статистика Qdrant (5 коллекций)
.venv/bin/workbench doctor
.venv/bin/workbench qdrant-stats
.venv/bin/workbench synergies-stats

# Обновление цен (poe.ninja + poe2scout) и калибровка якорей рарок (Trade2)
.venv/bin/workbench prices-sync
.venv/bin/workbench prices-sync --calibrate-rares
.venv/bin/workbench prices-list --limit 25

# Синхронизация после патча PoE2 / PoB2 / NeverSink
.venv/bin/workbench sync --pull
.venv/bin/workbench index-qdrant --all-collections

# Запуск синтеза билда и проверка качества кода
.venv/bin/workbench synthesize invoker_ice_strike --stage comfort --export
make check
```
