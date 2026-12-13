# PoE2 First-Principles Mechanics Research Workbench — Аудит, Архитектура и Roadmap (v2)

> **Статус:** 🔥 **Следующий приоритет №1 — Фаза 4 (пропущена, выполнять в первую очередь)!** Инфраструктура (Фазы 0–3) и фильтры NeverSink (Фаза 5) готовы.
> **Главная цель:** Локальная исследовательская платформа поверх `PathOfBuildingCommunity/PathOfBuilding-PoE2` для глубокого анализа механик Path of Exile 2 с нуля (*first-principles*), поиска неочевидных синергий, верификации гипотез через реальный headless-движок PoB2, последующего синтеза собственных билдов (Budget vs Endgame) и генерации билд-специфичных фильтров на базе NeverSink.
> **Сквозной приоритет:** Минимизация расхода токенов LLM при многократных итерациях анализа, перечитывания базы, патч-обновлений и тестирования гипотез.

---

## 1. Отчёт об аудите среды (верифицировано)

### 1.1. Железо, Docker и ОС
| Параметр | Фактическое значение (проверено) | Вывод для архитектуры |
|---|---|---|
| **ОС / Ядро** | Linux WSL2 (`6.18.58.1-microsoft-standard-WSL2`, `x86_64`) поверх Windows | Нативный Linux-стек для Docker/LuaJIT/Python; быстрый I/O на ext4 внутри WSL2. |
| **Docker / Compose** | **Работает в WSL2:** `Docker 29.8.1`, `Docker Compose v5.5.1` (`4 vCPU`, `11.7 GiB RAM`) | Полная готовность к запуску `qdrant`, `pob2-worker` и `indexer` через Docker Compose. |
| **CPU / RAM / Диск** | AMD Ryzen 5 7500F (**4 vCPU** в WSL2), **~11.7 GiB RAM** (~10 GiB свободно), **915 GiB** свободно на `/dev/sdd` | Отказываемся от тяжёлых JVM/NoSQL-монстров (Neo4j/MongoDB/Postgres), зато для **Qdrant можно не экономить RAM** (выделяем `2 GiB` с запасом, все векторы FP32 в памяти без сжатия). |
| **GPU (Windows) vs ROCm (WSL2)** | **AMD Radeon RX 7800 XT** (16 GB VRAM на Windows). В WSL2 **НЕТ `/dev/kfd`, `rocminfo`, `torch`, `onnxruntime`, `fastembed`** — только DirectX paravirt (`/dev/dri/renderD128`, `libd3d12.so`). | **Критичный вывод:** Python + ROCm в WSL2 сейчас не готов и потребует тяжёлой хрупкой установки ROCm SDK. Намного быстрее и стабильнее вынести эмбеддинг-инференс в **нативный Windows HTTP-сервер на RX 7800 XT (`llama-server` Vulkan / LM Studio / Ollama)** с OpenAI-совместимым `/v1/embeddings`. |
| **Локальные серверы на Windows** | На диске есть **LM Studio** (`lms.exe`) и **Ollama** (`D:\AI\Ollama\ollama.exe`). На момент проверки порты `11434` и `1234` не слушались (серверы выключены); WSL2 работает в NAT-режиме (шлюз `172.21.176.1`). | В Фазе 0 настроим удобный транспорт WSL2 ↔ Windows (`localhost` через `mirrored` networking или привязка `0.0.0.0` + правило брандмауэра для подсети WSL2) и унифицированный клиент `/v1/embeddings`. |
| **CLI и MCP** | В WSL2 есть: `git 2.34.1`, `python3 3.10.12` (stdlib `sqlite3 3.37.2` + **FTS5 OK**), `node v24.22.0`, `npm 12.2.0`, `jq`, `rg`. Нет: `uv`, `luajit`, `sqlite3` CLI. Активных MCP нет. | В Фазе 0 ставим `uv`; LuaJIT живёт внутри Docker-образа `pob2-worker`. Конфигурируем MCP под **Antigravity IDE** + добавляем проектные **Antigravity Rules & Skills**. |

### 1.2. Локальный PoB2 и реальный объём данных (измерено!)
Проверена ваша актуальная установка PoB2 (`C:\Users\qq\AppData\Roaming\Path of Building Community (PoE2)`, дерево до `1_0`):

| Источник данных PoB2 | Измеренный объём / количество | Векторов после дедупликации (в Qdrant) |
|---|---|---|
| `Data/Uniques/` | ~435 уников | ~435 |
| `Data/Skills/` (Active + Supports + Minion + Other) | ~1,444 скилла/саппорта | ~1,444 |
| `TreeData/1_0/tree.lua` (`2.8 МБ`) | 6,655 узлов (**38** Keystones, **1,326** Notables, **519** Ascendancy, ~4,772 мелких travel-нод) | **~1,900** (индексируем ключевые/нотаблы/асценданси; 4.7k однотипных `+5 Str` не засоряют векторный поиск) |
| `Data/Bases/` | ~1,832 базовых предмета | ~600–1,832 (группировка или полная индексация) |
| `Data/ModItem.lua` + Runes / SoulCores / Charms / Jewels | ~2,550 записей аффиксов (многие — тиры одного мода) | **~500–800** (группировка по `affix family`, чтобы Top-10 не забивался 10 тирами `+Life`) |
| `research_notes` + секции патчноутов | ~50–500 записей со временем | ~50–500 |
| **ИТОГО** | **Весь `Data/` = 52 МБ** (включая текстуры) | **~5,000–7,000 высокосигнальных векторов** (максимум ~13,000 без дедупликации) |

> [!NOTE]
> **Оценка «больших данных»:** База PoE2 **компактна — это НЕ big data**.
> - Для `intfloat/multilingual-e5-large` (1024-dim, **FP32 без квантизации**): `7,000 × 1024 × 4 байта` ≈ **28 МБ** сырых векторов! Вместе с HNSW-графом, sparse-векторами и JSON-payload Qdrant займёт всего **~150–350 МБ RAM**.
> - Полная переиндексация всей базы с нуля на RX 7800 XT займёт **~5–15 секунд**, инкрементальное обновление после патча (по SHA-256 хешу текста) — **< 2 секунд**.
> - **Предупреждение о росте данных:** объём может вырасти заметно только если в будущем загружать *архивы тысяч патчноутов, многомесячные ряды `poe.ninja` или миллионы сгенерированных редких предметов*. Такие данные **никогда не кладём в Qdrant** — только в SQLite-таблицы с TTL/архивацией.

### 1.3. Структура `ModParser.lua` (подтверждено на локальном PoB2)
`Modules/ModParser.lua` (строки 6395–7448) содержит явную таблицу `unsupportedModList` и `parseMod(line, order)` → `(modList, extra)`:
- `SUPPORTED` — `modList ~= nil` и `extra` пуст (+ готовый распарсенный AST для графа механик!).
- `PARTIAL` — `modList ~= nil`, но в `extra` остался нераспарсенный фрагмент.
- `UNSUPPORTED_EXPLICIT` — совпадение с `unsupportedModList`.
- `UNSUPPORTED_UNPARSED` — `modList == nil` («красный» текст в PoB2).

---

## 2. Сквозной принцип: Минимизация расхода токенов

1. **Никакого сырого Lua / XML в контексте агента.** Только компактные проекции из SQLite/Qdrant через MCP (`fields="compact"` по умолчанию, жёсткий `limit`).
2. **Stateful-сессии и Delta-ответы.** `pob2-engine-mcp` держит билд по `session_id` и возвращает ~15 ключевых чисел + только изменившиеся метрики.
3. **Пакетные переборы (`sweep_candidates`).** Один вызов прогоняет 20–50 саппортов/уников/кейстоунов в параллельном LuaJIT-пуле и отдаёт Top-10 таблицу (экономия 10–30x токенов).
4. **Структурный Patch-Diff вместо перечитывания базы.** При патче агент видит только изменённые сущности, переход «красный → зелёный» и список `stale`-гипотез.
5. **Персистентный `research_ledger`** + **Antigravity Skills (progressive disclosure):** инструкции воркфлоу подгружаются только в момент вызова конкретного сценария, не занимая контекст постоянно.

---

## 3. Архитектура стека (Qdrant + SQLite + NetworkX + Headless LuaJIT)

```mermaid
flowchart TB
    subgraph Upstream["Upstream Sources (read-only mount)"]
        POB["PathOfBuilding-PoE2 (Lua Data + Modules)"]
        NS["NeverSink-Filter-for-PoE2 (.filter)"]
        PN["PoE2 Patch Notes (URL / MD)"]
    end

    subgraph WinGPU["Windows Host (AMD RX 7800 XT 16 GB)"]
        EMB_SRV["OpenAI-compatible Embedding Server (llama-server Vulkan / LM Studio / Ollama)"]
    end

    subgraph Docker["Docker Compose (WSL2)"]
        POB_W["pob2-worker (LuaJIT 2.1 Pool + ETL Exporter)"]
        QD["Qdrant (FP32 Dense e5-large + Sparse BM25, 2 GiB cap)"]
        IDX["indexer (Python 3.12 + uv, one-shot ETL & Eval)"]
    end

    subgraph LocalData["Persistent Local State"]
        SQLITE["SQLite + FTS5 + JSON1 (SSOT + Hash Cache + Ledger)"]
        NX["NetworkX In-Memory (Tree Graph + Mechanics Graph)"]
    end

    subgraph AGY["Antigravity IDE (WSL2)"]
        RULES["AGENTS.md (Rules) + .agents/skills/* (Runbooks)"]
        M1["poe2-mechanics-mcp"]
        M2["pob2-engine-mcp"]
    end

    POB --> POB_W
    POB_W --> IDX
    IDX --> SQLITE
    IDX <--> EMB_SRV
    IDX --> QD
    PN --> IDX
    SQLITE --> NX
    SQLITE --> M1
    QD --> M1
    NX --> M1
    NS --> M1
    M1 <--> EMB_SRV
    POB_W <--> M2
    SQLITE --> M2
    RULES -.-> M1
    RULES -.-> M2
```

### 3.1. Слой эмбеддингов: варианты бэкенда на RX 7800 XT и Eval-пайплайн

**Базовая модель:** `intfloat/multilingual-e5-large` (1024-dim, XLM-RoBERTa-large).
- **Обязательное правило E5:** все индексируемые документы получают префикс `"passage: "`, все поисковые запросы — префикс `"query: "`. Без префиксов качество падает на 10–20%.
- **Кеш по SHA-256:** в SQLite хранится `(entity_id, model_id, text_hash)`. При переиндексации на эмбеддинг-сервер улетают *только* изменённые сущности.

#### Сравнение вариантов инференса для вашей системы (RX 7800 XT + WSL2)

| Вариант сервера | Как работает с RX 7800 XT | Скорость (7k док.) | Плюсы / Минусы | Рекомендация |
|---|---|---|---|---|
| **1. `llama.cpp` (`llama-server.exe` с Vulkan на Windows)** | Нативный Vulkan через стандартный драйвер AMD Adrenalin (без ROCm SDK) | **~5–12 сек** (`Q8_0` / `F16` GGUF, батчи `--ubatch-size 4096`) | **Максимальная скорость**, чистый CLI, OpenAI `/v1/embeddings`, минимальный оверхед RAM/VRAM. Нужно скачать 1 zip-релиз `llama.cpp` Vulkan + GGUF `multilingual-e5-large` (`Q8_0` или `F16`). | **🏆 Лучший выбор для массовой индексации и Eval** |
| **2. LM Studio (`lms.exe` на Windows)** | Уже установлен! Использует `llama.cpp` (Vulkan/ROCm) под капотом | **~8–20 сек** | Ничего не надо дополнительно ставить (только загрузить GGUF E5 в LM Studio и поднять Local Server `:1234`), удобный GUI/CLI `lms server start`. Чуть скромнее батчинг, чем у голого `llama-server`. | **✅ Отличный zero-setup вариант**, если LM Studio и так открыт |
| **3. Ollama (`D:\AI\Ollama\ollama.exe`)** | Уже установлен! AMD AI Bundle / Vulkan / ROCm | **~12–25 сек** | Простой `ollama pull hf.co/...:Q8_0`, `/v1/embeddings`. Чуть больше HTTP/батч-оверхед на массовой индексации. | **✅ Запасной вариант**, совместим через тот же OpenAI API |
| **4. Python в WSL2 (`PyTorch ROCm` / `fastembed` CPU)** | ROCm в WSL2 сейчас **не установлен** (нет `/dev/kfd`); CPU ONNX работает без GPU | ROCm: ~10 сек (после сложной настройки); CPU ONNX: ~60–120 сек | **ROCm в WSL2 не рекомендуется** (4–6 ГБ зависимостей, хрупкость версий драйвера ради 7k текстов). CPU ONNX годится только как автономный фолбэк. | **⚠️ Только CPU ONNX как фолбэк** |

> [!TIP]
> Так как все 3 GPU-варианта (`llama-server`, LM Studio, Ollama) говорят на **едином протоколе `POST /v1/embeddings`**, наш индексатор и MCP-сервер будут абсолютно независимы от выбора сервера — переключение делается двумя переменными окружения: `EMBEDDING_BASE_URL` и `EMBEDDING_MODEL`.

#### Eval-фреймворк качества и эффективности эмбеддингов (`evals/retrieval_eval.py`)
Встраиваем прямо в Фазу 2, чтобы не гадать «на глаз»:
1. **Golden Eval Dataset (`evals/golden_queries.yaml`)** — 40–60 эталонных запросов с ожидаемыми `entity_id` (разбиты по категориям):
   - Русские концептуальные запросы (например: *«всё, что тратит заряды энергии и взаимодействует с заморозкой»*, *«бонусы при смене набора оружия»*).
   - Английские термины и синонимы PoE2 (`Weapon Set`, `Presence`, `Glory`, `Pin`, `Electrocute`, `Spirit reservation`).
   - Запросы по «красным» (неподдерживаемым PoB2) модам уников/кейстоунов.
   - Сложные кросс-слотовые запросы (уники + саппорты + нотаблы одновременно).
2. **Метрики качества и производительности:**
   - Качество: **Recall@5**, **Recall@15**, **MRR@10**, **NDCG@10** (отдельно по RU и EN).
   - Эффективность: **throughput (docs/sec)** на индексации, **p50/p95 latency (ms)** на одном поисковом запросе, **RAM в Qdrant**.
3. **Матрица A/B-сравнений (одной командой `workbench eval`):**
   - Режим поиска: `SQLite FTS5` vs `Qdrant Dense` vs `Qdrant Hybrid (Dense + Sparse BM25 RRF)` vs `Hybrid + Reranker` (опционально `bge-reranker-v2-m3`, если Recall@5 окажется ниже 0.85).
   - Квантизация и модели: `multilingual-e5-large F16` vs `Q8_0` vs `multilingual-e5-large-instruct` vs `bge-m3`. *(Для BERT/E5 квантизация ниже `Q8_0` часто роняет MTEB/Recall — eval сразу это покажет!)*
   - Шаблон текста для эмбеддинга (`passage:`): сырые строки модов vs структурированная карточка с тегами и типами (`[Unique | Quarterstaff] Name | Tags | Mods`).

---

### 3.2. Сводная таблица стека (Принятое решение: Qdrant Full Research Stack с Day 1)

| Слой | Выбранная технология | Почему именно она |
|---|---|---|
| **ETL из Lua** | Контейнер `pob2-worker` (LuaJIT 2.1 + родные `Data.lua` / `ModParser.lua` / `TreeData`) | 100% точность парсинга, точный аудит «красных» модов, ноль хрупких регулярок. |
| **Реляционное + JSON (SSOT)** | `SQLite + FTS5 + JSON1` | 0 МБ фоновой RAM, <1 мс точная фильтрация, тривиальные версионированные снепшоты по патчам (`poe2_1_0.db`) для `patch_diff`. |
| **Векторный и гибридный поиск** | **Qdrant (Docker, лимит 2 GiB RAM, FP32 in-memory)** + `intfloat/multilingual-e5-large` (Dense 1024-d) + Sparse BM25 (RRF) | Мгновенный гибридный поиск с фильтрацией по payload (`slot`, `entity_type`, `support_status`, `tags`), отличная работа с RU↔EN запросами, привычный вам инструмент. |
| **Графы (Дерево + Механики)** | SQLite adjacency + in-memory `NetworkX` | Загружается за ~50 мс в ~40 МБ RAM; Steiner-tree маршрутизация, Weapon Sets, радиусы джевелов, 2–3-hop цепочки синергий и поиск циклов без Neo4j. |
| **Headless-симулятор** | `pob2-worker` пул (2–4 LuaJIT процесса поверх `HeadlessWrapper.lua`, JSON-RPC) | Настоящая математика PoB2, параллельные `sweep_candidates`, изоляция от upstream-репозитория. |
| **MCP-слой (Antigravity)** | 2 Python `FastMCP` сервера (`poe2-mechanics-mcp` + `pob2-engine-mcp`, всего ~14–16 тулов) | Чёткое разделение анализа и симуляции, компактный токен-бюджет схем. |
| **Antigravity Customizations** | `AGENTS.md` (Rules) + 5 модульных `.agents/skills/*/SKILL.md` | Повторяемые исследовательские процедуры без дублирования в промптах и без лишних токенов (progressive disclosure). |
| **Фильтр предметов** | `NeverSink-Filter-for-PoE2` (`git pull`) + декларативный `filter_overlay.yaml` | Обязательные обновления апстрима без конфликтов + валидация `BaseType` по SQLite. |

---

### 3.3. Набор MCP-инструментов

**Сервер 1 — `poe2-mechanics-mcp` (Знания, Qdrant-поиск, графы, патчи, фильтры):**
1. `search_entities` — гибридный поиск (Qdrant Dense + Sparse BM25 + SQLite фильтры), режимы `hybrid`/`semantic`/`exact`, проекция `compact`/`full`.
2. `get_entity_detail` — полная карточка + таблица модов со статусом (`SUPPORTED`/`PARTIAL`/`UNSUPPORTED_*`).
3. `query_mechanics_graph` — поиск `GENERATES`/`CONSUMES`/`CONVERTS_TO`/`TRIGGERS`/`OVERRIDES` цепочек (2–3 хопа), включая «красные» моды.
4. `audit_unsupported_mods` — аудит слепых зон PoB2 для механики или списка предметов/нод.
5. `tree_plan` — кратчайшие маршруты, Steiner-tree, радиусы джевелов, планирование **Weapon Set passive points**, поиск аноинтов.
6. `patch_diff` — структурный diff между версиями БД + кросс-ссылки на официальные патчноуты + детектор «Патчноут vs PoB2» + список `stale`-заметок.
7. `research_ledger` — чтение/запись верифицированных гипотез и формул (долговременная память между сессиями).
8. `filter_manager` — `sync` (NeverSink `git pull` + changelog diff), `build_overlay`, `validate` (против SQLite `BaseType`), `export`.
9. *(Опционально, Phase 5)* `economy_price_check` — read-only цены из `poe.ninja` только для Budget vs Endgame оценки.

**Сервер 2 — `pob2-engine-mcp` (Headless LuaJIT симулятор):**
1. `probe_mechanic` — изолированный стенд на стерильном персонаже (1–3 сущности + матрица кейсов + `CalcBreakdown`).
2. `build_session` — `create`/`load`/`clone`/`export`/`close` (в т.ч. экспорт XML прямо в `C:\Users\qq\Documents\Path of Building (PoE2)\Builds`).
3. `build_patch` — атомарные правки (класс, дерево, weapon sets, гемы, предметы, custom mods, конфиги) → **только дельта + компактная сводка**.
4. `sweep_candidates` — параллельный перебор 10–100 саппортов/уников/кейстоунов/аноинтов в одном вызове → Top-K таблица (с учётом весов удобства и лимита кнопок).
5. `compare_builds` — сравнение этапов прогрессии (**Budget → Comfort Breakpoint → Endgame**) с проверкой инвариантов (резисты, EHP, MaxHits, Spirit, атрибуты) и **шкалой удобства управления (Comfort Score 0–100)**.
6. `inspect_breakdown` — разбор формулы одного стата из `CalcBreakdown`.
7. *(Отложенно, Phase 6)* `generate_nickname` — тематический генератор никнеймов под билд.

*(В `research_ledger` сервера `poe2-mechanics-mcp` также входит режим `comfort_feedback` для фиксации реальных игровых ощущений пользователя и авто-коррекции предпочтений при следующих подборах.)*

---

### 3.4. Antigravity Rules & Skills (автоматизация повторяющихся сценариев)

Вместо длинных повторяющихся инструкций в чате оформляем нативные кастомизации Antigravity (в VCS репозитория):

- **Workspace Rule — `AGENTS.md` (всегда активен, компактный < 2 КБ):**
  1. *First-Principles Only:* запрет на копирование мета-билдов с `poe.ninja`.
  2. *Token Economy:* не читать сырой Lua (`vendor/PathOfBuilding-PoE2/src/Data/`) и полные XML напрямую — использовать MCP-инструменты с `compact`/дельтами и `sweep_candidates`.
  3. *Red-Mod Protocol:* перед выводами по цифрам PoB2 обязательно проверять `audit_unsupported_mods`; любые аппроксимации через Custom Mod помечать `ESTIMATED`.
  4. *Upstream Immutability:* никогда не править файлы внутри `vendor/PathOfBuilding-PoE2/` и `vendor/NeverSink-Filter-for-PoE2/`.
  5. *PoE2 Math Guardrails:* учитывать правила PoE2 (конверсия скейлится только конечным типом урона, бюджет Spirit, раздельные поинты Weapon Sets, magnitude состояний).
  6. *Balanced Triad & Playstyle Comfort Standard:* приоритет синтеза билдов — **баланс Защиты × ДПС × Удобства** (никаких «стеклянных пушек» и «пианино»); каждый билд оценивается по 6-осевой шкале удобства (1–4 активных скилла, AoE-клир, скорость, стабильные Mana/ES/Life/Spirit, **полноценные защитные слои** — резисты, броня, уклонение, блок, ЭЩ, deflection/ward/ailment-защита, низкая костыльность) с учётом пользовательской обратной связи.

- **Workspace Skills — `.agents/skills/<name>/SKILL.md` (загружаются по требованию, 0 токенов в простое):**
  1. `poe2-mechanic-research` — стандартный цикл исследования новой механики (Hybrid Search → Graph Chains → Red-Mod Audit → `probe_mechanic` → запись в `research_ledger`).
  2. `poe2-build-synthesis` — синтез билда из подтверждённой механики (инварианты защиты/Spirit → `sweep_candidates` → `tree_plan` → Budget vs Endgame → экспорт XML в Windows PoB2).
  3. `poe2-patch-sync` — обновление после патча (`workbench sync` → инжест ссылки на патчноут → `patch_diff` → ревизия `stale`-гипотез и красных→зелёных модов).
  4. `poe2-filter-overlay` — обновление NeverSink + генерация и валидация билд-специфичного `.filter`.
  5. `poe2-embedding-eval` — запуск бенчмарка `evals/retrieval_eval.py` при смене модели, квантизации (`F16`/`Q8_0`), шаблона чанков или весов гибридного поиска.

---

## 4. Дизайн процесса анализа механик и Пилотный стенд калибровки

### 4.1. Исследовательский цикл (Discovery → Probe → Synthesis → Filter)
1. **Discovery:** гибридный поиск в Qdrant + 2–3-хоп обход графа механик (`GENERATES` → `CONSUMES` / `CONVERTS_TO` / `TRIGGERS`).
2. **Red-Mod Audit:** явная карта того, что PoB2 считает честно, а что игнорирует.
3. **Isolated Probe (`probe_mechanic`):** проверка гипотезы на стерильном персонаже + инспекция `CalcBreakdown` до начала сборки билда; фиксация вывода в `research_ledger`.
4. **Build Synthesis:** только подтверждённые механики → Budget vs Endgame с жёсткими порогами выживаемости/Spirit/атрибутов → персональный NeverSink `.filter`.

### 4.2. Шкала удобства управления (Comfort Score), баланс Защиты × ДПС × Удобства и кривая прогрессии

**Приоритет постройки билдов:** жёсткий **баланс трёх опор — Защита × ДПС × Удобство**. Мы сознательно отсекаем «бумажных PoB-воинов» (огромный DPS ценой ваншотов) и «пианино-билды» (хорошие цифры, но 6+ кнопок и мучительный геймплей). Поэтому наряду с математикой урона в платформу встроен слой **Playstyle & Defensive Ergonomics**:

#### А. Шкала удобства управления и выживаемости (`Comfort Score`: 0–100 по 6 осям)
| Ось оценки | Вес (настраивается) | Что измеряется объективно (PoB2 + теги) + экспертно | Идеал / Антипаттерн |
|---|---:|---|---|
| **1. Экономика кнопок (`Button Economy`)** | 20% | Число активных скиллов в основной ротации (клир + босс), зависимость от обязательных комбо и ручных баффов | **Идеал:** 1–4 кнопки (клир + мувмент + опц. босс-кнопка/триггер). **Штраф:** 5+ кнопок, «пианино» на каждый пак. |
| **2. Клиринг и AoE (`Clear & AoE`)** | 20% | Радиус/покрытие AoE, наличие чейна/пролиферации/взрывов/авто-триггеров, задержка нанесения урона | **Идеал:** широкий мгновенный AoE / цепная зачистка паков. **Штраф:** узкий точечный удар, сильная задержка до урона. |
| **3. Скорость зачистки и передвижения (`Mobility & Clear Speed`)** | 15% | Итоговый `% Movement Speed`, штрафы брони/щита, качество мувмент-скилла, потеря скорости при касте/атаке в PoE2 | **Идеал:** высокий MS, плавное движение без «прилипания» к полу. |
| **4. Ресурсы и резервация (`Resource & Sustain`)** | 15% | Баланс `Mana/s` (стоимость vs реген/leech/on-kill), запас **Spirit** под ауры и мета-триггеры, стабильность **ES / Life** (recharge delay, leech, recoup) | **Идеал:** самодостаточный сустейн без спама фласок и жёсткого «впритык» по Spirit. |
| **5. Защитные механики и слои (`Defensive Ergonomics`)** | 20% | Все слои защиты PoE2 и их надёжность: **резисты** (капы Ele 75%+, оверкап/max res, **Chaos res**), **броня (Armour / PDR)**, **уклонение (Evasion)** и **Deflection**, **энергощит (ES)**, **блок (Block / Spell Block)**, **Ward / Guard / MoM**, **конверсия получаемого урона (Damage Taken As)**, защита от **Stun и состояний (Freeze/Shock/Ignite/Bleed/Poison)**, **Max Hits (Phys/Ele/Chaos)** и EHP. Оценивается *пассивная/постоянная* защита vs хрупкая условная. | **Идеал:** многослойная стабильная защита (закрытые Ele + Chaos резисты, 2–3 синергичных слоя вроде Evasion/ES или Armour/Block + защита от стана/эйлментов), не требующая ручного тайминга. **Штраф:** стеклянная пушка, отрицательный Chaos res, защита «только под флаской/раз в 10 сек». |
| **6. Штраф за «костыльность» (`Clunk Penalty`)** | 10% | Зависимость от идеальных условий (обязательный Weapon Swap на каждый пак, ручное поддержание 3 коротких баффов, прицельный тайминг) | **Идеал:** пассивная/автоматическая защита и триггеры; Weapon Swap опционально под боссов. |

#### Б. Петля обратной связи от пользователя (`User Comfort Feedback Loop`)
- После живого теста скилла, связки или билда в игре пользователь фиксирует короткий фидбэк через `research_ledger(action="comfort_feedback", ...)` (например: *«узкий AoE на картах без Magnified Effect»*, *«маны не хватает на затяжных боссах»*, *«связка из 3 кнопок ощущается отлично»*).
- Фидбэк хранится в SQLite (`comfort_profiles` + `user_feedback`) и **автоматически уточняет персональные веса и ограничения** (например, жёсткий лимит `max_active_buttons=4`, приоритет авто-клира, минимальный порог `Movement Speed` и `Spirit margin`) для будущих `sweep_candidates` и синтеза билдов.

#### В. Кривая прогрессии до оптимального качества (`Progression Curve`)
Каждый билд проектируется не статичной картинкой, а как **траектория выхода в оптимальное качество** с конкретными примерами на каждом шаге:
1. **Этап 1 — Budget / Entry (старт механики):** минимальный порог входа (бюджетные базы + 1–2 ключевых дешёвых уника/саппорта), список временных компромиссов по удобству и приоритет первых апгрейдов.
2. **Этап 2 — Comfort Breakpoint (выход на «гладкий» геймплей):** конкретные пороги, где билд становится максимально приятным (нужный пул Spirit для авто-аур/триггеров, решение вопроса маны/ES/Life, ключевой AoE/Chain саппорт или аноинт, комфортный `% Movement Speed`).
3. **Этап 3 — Optimal / Endgame (потолок качества):** бисовые уники, крафтовые базы, коррапты, руны/soul cores, максимальный DPS/MaxHit **без деградации Comfort Score**.

**Обязательный состав спецификации на КАЖДЫЙ этап прогрессии:**
- **Примеры снаряжения:** целевые базы, ключевые аффиксы/крафт-приоритеты, обязательные и опциональные уники, руны/soul cores, фласки/чармы.
- **Скиллы и связки (1–4 активных кнопки):** точные связки *Клир / Сингл-таргет / Мувмент / Утилити* с саппортами и объяснением роли каждой кнопки.
- **Ауры, Spirit-резервация и триггеры:** точная смета Spirit (например, `60 → 120 → 180+ Spirit`) и порядок включения аур/мета-скиллов по мере роста бюджета.
- **Синхронизация с NeverSink Filter:** на Budget-этапе оверлей подсвечивает стартовые базы и переходные апгрейды к Comfort Breakpoint; на Endgame — сужается до высокоуровневых крафтовых баз и топовых дропов.

---

### 4.3. Пилотная калибровочная матрица (5 тестовых механик для Фаз 2–3)
Поскольку конкретных ограничений нет, закладываем разнообразный набор из 5 проб, покрывающий все ключевые подсистемы PoE2:
1. **Quarterstaff + Freeze / Ailments + Power Charges** — тест producer/consumer цепочек и скейлинга состояний.
2. **Weapon Set Swap** — тест планировщика дерева с раздельными поинтами Weapon Set I/II и уников/нод на смену оружия.
3. **PoE2 Damage Conversion vs Gain-as-Extra** — тест точности `CalcBreakdown` (проверка правила скейлинга только конечным типом урона).
4. **Spirit Reservation + Trigger / Meta-Skill Loop** — тест расчёта бюджета Spirit и взаимодействия триггеров (`Cast on Freeze` / `Cast on Crit`).
5. **Red-Mod Boundary Probe** — намеренный выбор 1–2 уников/кейстоунов с `UNSUPPORTED_UNPARSED` / `PARTIAL` модами для обкатки протокола Custom Mod (`ESTIMATED`) и отчёта покрытия.

---

## 5. Пошаговый Roadmap по фазам (со статусами и точкой окончания разработки)

| Фаза | Содержание | Статус | Что готово для использования после итерации |
|---|---|---|---|
| **Фаза 0** | Инфраструктура, Docker Qdrant, `llama-server` (RX 7800 XT), `uv`, `AGENTS.md`, `vendor/` | ✅ **Готово** (`6585919`) | Работающий `Qdrant`, `workbench doctor`, клон PoB2 + NeverSink, правила проекта. |
| **Фаза 1** | LuaJIT ETL, `SQLite + FTS5 + JSON1`, аудит «красных» модов `ModParser`, `patch_diff` | ✅ **Готово** (`ee6ddbf`) | Полная локальная БД (`20,476` сущностей за `12.1 с`), поиск FTS5 `<2 мс`, отчёт `modparser_audit.md`, дифф патчей. |
| **Фаза 2** | Qdrant Hybrid Search (`e5-large`), `retrieval_eval`, графы `NetworkX`, патчноуты, `poe2-mechanics-mcp`, 3 Skills | ✅ **Готово** (`bcb99ba`) | Гибридный RU/EN поиск (`Recall@15 = 0.938`, `16.7 мс`), граф дерева (Steiner + Weapon Sets), граф синергий (боевые + защитные слои), инжест патчноутов, MCP-сервер `poe2-mechanics`. |
| **Фаза 3** | Headless PoB2 Worker Pool (`rpc_worker.lua`), `pob2-engine-mcp`, 6-осевой `Comfort Score`, 5 пилотных проб | ✅ **Готово** (`e92b704`) | Реальные расчёты PoB2 (`probe_mechanic`), stateful-сессии с дельтами, параллельный `sweep_candidates` (30 саппортов за `2.73 с`), экспорт `.xml` + Share Code прямо в десктопный PoB2. |
| **Фаза 4** | Глубокий синтез билдов (**Защита × ДПС × Удобство**), реализм рарных вещей (`gear_realism.py`), теги скиллов/оружия (`validate_skills`), руны/аноинты/джевелы/фласки/чармы/атрибуты дерева, изолированный `hypothesis_lab` (альтернативные ноды дерева + эксперименты с униками), `extract_patterns`, `TUNING_ROADMAP.md` | ✅ **Готово** | Полноценный синтез 3-этапных билдов (`Budget → Comfort Breakpoint → Optimal Endgame`) без «миррор 6×T1» рарок и без мёртвых саппортов, с переключаемыми модулями гипотез (`hypothesis_lab`) и дочерним роадмапом постоянного тюнинга [TUNING_ROADMAP.md](./TUNING_ROADMAP.md). |
| **Фаза 5** | Фильтр предметов (`NeverSink-Filter-for-PoE2` sync, экономически безопасные аддитивные `filter_overlay.yaml`, валидация `BaseType`/`Class`, отчёт добавлено/убрано) | ✅ **Готово** | `filter_manager` MCP + `workbench filter-sync/validate/compile`, авто-драфт из `_share_code.txt`/URL, опрос этапа игры, защита экономики и других классов NeverSink, экспорт в PoE2, скил `poe2-filter-overlay`. |
| **Фаза 6** | Отложенные QoL-функции (генератор никнеймов PoE2 `generate_nickname`, шпаргалки прогрессии) | 🗓️ **Позднее QoL** | Тематический генератор имён персонажей и экспорт компактных чек-листов прогрессии. |

---

### Фаза 0: Инфраструктура, Docker Compose, Эмбеддинг-сервер и Antigravity Rules — ✅ ГОТОВО (`6585919`)
- Настроена структура репозитория (`src/`, `engine/lua/`, `evals/`, `data/`, `vendor/`, `builds/`, `filters/`, `.agents/skills/`, `AGENTS.md`).
- Установлен `uv`, склонированы `PathOfBuilding-PoE2` и `NeverSink-Filter-for-PoE2` в `vendor/`.
- Поднят `docker-compose.yml` с `Qdrant` (`mem_limit: 2g`) и `pob2-worker`, подключён `llama-server.exe` (Vulkan RX 7800 XT).
- **Что готово после итерации:** воспроизводимая локальная среда, `workbench doctor` (9/9 зелёных проверок, `dim=1024` за `30.4 мс`, RAM WSL2 ~15%).

### Фаза 1: LuaJIT ETL, SQLite + FTS5 и Аудит «красных» модов — ✅ ГОТОВО (`ee6ddbf`)
- Реализован `engine/lua/export_data.lua` поверх немодифицированного `HeadlessWrapper.lua` + `ModParser.lua` (`SUPPORTED` / `PARTIAL` / `UNSUPPORTED_*`).
- Реализованы SQLite + FTS5 (Porter) + JSON1 загрузчик (`etl/loader.py`), движок `patch_diff` (`etl/diff.py`) и CLI (`workbench sync / search / audit / diff`).
- **Что готово после итерации:** база `data/poe2_workbench.db` (`37 МБ`, `20,476` сущностей, `43,872` мода, обновление за `12.12 с`), поиск `<2 мс` и отчёт покрытия `data/modparser_audit.md`.

### Фаза 2: Qdrant Hybrid Search, Embedding Eval, Графы, Патчноуты и `poe2-mechanics-mcp` — ✅ ГОТОВО (`bcb99ba`)
- Проиндексированы `9,236` высокосигнальных сущностей в **Qdrant** (`intfloat/multilingual-e5-large`, FP32 в RAM, `160 docs/s`, SHA-256 инкрементальный кеш, WSL2 RAM `17.5%`).
- Реализован `evals/retrieval_eval.py` (24 RU/EN запроса): подтверждён `hybrid` **Recall@15 = `0.938`** (`RU: 0.906`, `EN: 1.000`, `p50 = 16.7 мс`).
- Построены графы `NetworkX` (`PassiveTreeGraph` с Steiner-роутингом и Weapon Sets + `MechanicsGraph` по боевым и защитным слоям, включая красные моды), инжест патчноутов (`etl/patch_notes.py`), сервер **`poe2-mechanics-mcp`** (8 тулов) и 3 скила Antigravity.
- **Что готово после итерации:** полноценный first-principles поиск механик и синергий из Antigravity IDE с минимальным расходом токенов.

### Фаза 3: Headless PoB2 Pool и `pob2-engine-mcp` — ✅ ГОТОВО
- Реализован NDJSON JSON-RPC воркер `engine/lua/rpc_worker.lua`, параллельный пул `PoB2WorkerPool`, stateful-сессии с дельта-ответами (`sessions.py`), базовый 6-осевой оценщик `Comfort Score` (`comfort.py`) и MCP-сервер **`pob2-engine-mcp`** (6 тулов).
- Пройдены 5 пилотных проб (конверсия PoE2, `Resonance`+`Beacon`, защита `Evasion+ES` vs `Armour`, резервация Spirit, красные моды `Matsya`), параллельный `sweep_candidates` (30 саппортов за `2.73 с`) и `XML <-> share_code` roundtrip (`0.00%` расхождения).
- **Что готово после итерации:** рабочий headless-симулятор PoB2 в Antigravity, изолированные тесты гипотез, массовые свипы и экспорт валидных `.xml`-билдов прямо в десктопный PoB2.

### Фаза 4: Глубокий синтез билдов, реализм крафта, проверка тегов и изолированный Hypothesis Lab — ✅ ГОТОВО
- **Точность headless-движка (`engine/lua/rpc_worker.lua`):** полная поддержка PoE2-зачарований и сокетов (`quality`, `sockets`, `runes` через нативный `Item:UpdateRunes()`, Amulet `anoint` (`Allocates <Notable>`), `corrupted`, `variant`, `Weapon 1/2 Swap`, `Flask 1..2`, `Charm 1..3`), установка джевелов в дерево (`equip_jewel` с персистенцией в `spec.jewels`), распределение атрибутов на нодах-переходах (`attribute_cycle`/`attribute_overrides` через `PassiveSpec:SwitchAttributeNode`), привязка скиллов к `set1`/`set2` и `skill_part`.
- **Нативная проверка тегов и оружия (`validate_skills`):** проверяет все активные группы через PoB2 `calcLib.canGrantedEffectSupportActiveSkill` и `weaponTypes` (включая Weapon Set I/II) — 0 несовместимых саппортов и ошибочных связок.
- **Контроль реалистичности рарных вещей (`src/poe2_workbench/engine/gear_realism.py`):** валидация по тирам `ModItem`/`ModJewel` из SQLite для этапов `budget` / `comfort` / `endgame` (`<=3P/<=3S` на вещах, `<=2P/<=2S` на джевелах, жёсткий потолок `<=2×T1` на Endgame, запрет невозможных оверроллов, генератор реалистичных ролов `suggest_affix`).
- **Изолированный переключаемый контекст гипотез (`src/poe2_workbench/hypotheses/` + MCP `hypothesis_lab`):** таблица `hypothesis_flags` в SQLite позволяет независимо включать и выключать модули (`tree_alternatives`, `unique_experiments`, `gear_realism_guard`, `poeninja_calibration`, `weapon_swap_combos`), подбирать альтернативные защитные/комфортные ноды в 1–5 поинтах от дерева + аноинты и тестировать бюджетные, оптимальные и защитно-утилитарные уники (`Polcirkeln`, `Ghostwrithe`, `Atziri's Disdain`, `Beacon of Azis` и др.).
- **Компактная калибровка и память знаний:** `extract_patterns` сжимает любой внешний билд (например `poe.ninja/poe2/pob/2835c`) в `~374` токена; `research_ledger` расширен категориями (`mechanic`, `gear_pattern`, `buff_debuff_kit`, `defense_pattern`, `poeninja_insight`, `comfort_feedback`) и лимитом `<= 900` символов; создан живой дочерний роадмап постоянного тюнинга **[TUNING_ROADMAP.md](./TUNING_ROADMAP.md)**.
- **Что готово после итерации:** `25/25` юнит-тестов (`ruff check` чистый) + живая 3-этапная кривая прогрессии Monk Invoker (`Budget → Comfort → Endgame`: `skills_valid = True`, `gear = realistic (100.0)` на всех 3 этапах, 17/17 Quest Rewards, EHP `12,603`, Comfort `76.2`, экспорт в `builds/2026-12-13/` и десктопный PoB2). **Разработка ядра (Фазы 0–5) завершена — платформа готова к полноценной работе и непрерывному тюнингу по `TUNING_ROADMAP.md`!**

### Фаза 5: Фильтр предметов (NeverSink / FilterBlade) + Тюнинг Configuration Tab — ✅ ГОТОВО
- В `engine/lua/rpc_worker.lua`, `sessions.py` и `pob2-engine-mcp` добавлена полноценная работа со страницей **Configuration** (`get_config` по всем видимым секциям `General`/`When In Combat`/`For Effective DPS`/`Skill Options`/`Enemy Stats`/`Quest Rewards`, пресеты боссов `pinnacle_boss`/`uber_pinnacle`/`standard_boss`/`mapping`, `config_summary` и `config_parity_warning` в `compare_builds`).
- Папка `builds/` выведена из git (`.gitignore`: `builds/*`, `!builds/.gitkeep`), а новые сборки автоматически раскладываются по каталогам с датой `builds/YYYY-MM-DD/<BuildName>/` (`_share_code.txt`, `_scorecard.json`, файлы фильтра — без лишних локальных `.xml`; `.xml` пишется напрямую в папку десктопного PoB2).
- Реализован экономически безопасный модуль `src/poe2_workbench/filters/` (`neversink.py`, `overlay.py`): синхронизация апстрима `NeverSink-Filter-for-PoE2` (`git pull --ff-only` + парсер `CHANGELOG.md`), строго аддитивные `Show`-оверлеи поверх пресетов NeverSink (ценные предметы для других классов и экономика NeverSink полностью сохраняются; явные `Hide`-правила заблокированы по умолчанию и при опт-ине вставляются строго ниже экономики в `[[1200]]`), валидатор `BaseType`/`Class` против SQLite + NeverSink, авто-драфт из `_share_code.txt`/URL, подробный отчёт **«Что добавлено / Что убрано»**, MCP `filter_manager`, CLI `workbench filter-sync/validate/compile` и интерактивный скил `.agents/skills/poe2-filter-overlay/SKILL.md` (сначала спрашивает этап игры и пресет NeverSink).

### Фаза 6: Отложенные QoL-функции — 🗓️ ПОЗДНЕЕ QoL
- Генератор тематических никнеймов персонажей PoE2 (`generate_nickname`) под класс, асценданси и механику билда.
- Компактные экспорты прогрессии/шпаргалок.
- **Что готово после итерации:** быстрая генерация валидных по правилам PoE2 никнеймов и шпаргалок для старта лиги.

---

## 6. Зафиксированные решения

Все ключевые архитектурные решения закреплены и реализованы в коде:
- **Docker WSL2:** `Docker 29.8.1`, `Compose v5.5.1`.
- **Векторная БД и модель:** **Qdrant** (`2 GiB` cap, FP32 in-memory, ~17% WSL2 RAM) + `intfloat/multilingual-e5-large` + `evals/retrieval_eval.py`.
- **Сервер эмбеддингов:** **`llama-server.exe` (Vulkan на Windows RX 7800 XT)** (`160 docs/s`, `p50 = 16.7 мс`).
- **Клиент и кастомизации:** **Antigravity IDE** — 2 MCP-сервера (`poe2-mechanics`, `pob2-engine`) + `AGENTS.md` + модульные `.agents/skills/`.
- **Приоритет синтеза:** баланс **Защита × ДПС × Удобство**, 6-осевой **Comfort Score (0–100)**, петля обратной связи и **Кривая прогрессии (`Budget → Comfort Breakpoint → Endgame`)**.
