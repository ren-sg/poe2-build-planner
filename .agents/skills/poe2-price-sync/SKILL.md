---
name: poe2-price-sync
description: >-
  Interactive PoE2 economy & price synchronization runbook triggered when the user asks
  to update/sync prices ("обнови цены", "синкни цены", "update prices"). Inspects .env
  credentials (Steam POESESSID / OAuth / cf_clearance without leaking secrets), checks
  API soft-lock cooldowns and connectivity (poe.ninja, poe2scout, official GGG Trade2 API),
  guides the user through missing/expired credentials or connection errors, runs the
  bulk price sync into SQLite (currency rates, continuous price_weight anchored at 100 Div = 100.0,
  unique prices & history), and outputs a concise market & weight report.
---

# PoE2 Economy & Price Sync Runbook («Обнови цены»)

Используй этот навык **всегда**, когда пользователь пишет «обнови цены», «синкни цены», «проверь прайсы», «обнови экономику» или спрашивает про актуальные цены уников/валюты и настройку Trade2 API.

> **Правило безопасности секретов:** НИКОГДА не выводи в чат и не логируй реальные значения `POE2_TRADE_POESESSID`, `POE2_TRADE_CF_CLEARANCE` или `POE2_TRADE_OAUTH_TOKEN` из `.env`. Проверяй их наличие только через безопасную диагностику `trade2_auth` (`has_poesessid: true/false`, `auth_mode`).

---

## Шаг 1. Preflight — проверка кредов, режима и soft-lock лимитов

Выполни один компактный диагностический вызов (через MCP или CLI):
- MCP: `hypothesis_lab(action="economy_prices", limit=5)`
- Либо Python/CLI (если MCP не подключён):
  ```bash
  .venv/bin/python -c "from poe2_workbench.config import get_settings; from poe2_workbench.economy import EconomyRepository, Trade2LiveProvider; cfg=get_settings(); r=EconomyRepository(cfg.sqlite_path, settings=cfg); t=Trade2LiveProvider(r.governor, r.weights, settings=cfg); print({'league_cfg': cfg.economy_league, 'trade2_mode': cfg.trade2_live_mode, 'auth': t.auth_configured(), 'rate_limits': r.governor.get_status()})"
  ```

Проанализируй 3 поля ответа:
1. **`trade2_auth`:**
   - `poesessid_steam` / `oauth` — креды для GGG Trade2 есть.
   - `anonymous_ip_only` — кредов в `.env` нет.
2. **`rate_limits` (`api_rate_limit_state` в SQLite):**
   - Есть ли активный `blocked_until` в будущем (429 soft-lock или превентивная пауза)?
   - Стоит ли `auth_status == "expired"` у `trade2` (получали `401`/`403`)?
3. **Наличие `.env`:** проверь, существует ли файл `.env` в корне репозитория (не читай секреты в ответ пользователю!).

---

## Шаг 2. Обработка кредов в `.env` (по ситуации)

> **Важно различать два контура:**
> - **Контур 1 — Bulk-обновление всех уников и курсов валют (`poe.ninja` / `poe2scout`):** работает **БЕЗ** `POESESSID` (~7 лёгких запросов). Если кредов Trade2 нет, но пользователь просто сказал «обнови цены» — **НЕ блокируй** обновление уников и валюты! Сначала проверь/обнови bulk-цены, а про `.env` для Trade2 предупреди отдельно (или остановись и попроси ввести креды, если пользователь явно просит живой чек редких жёлтых комбо / `guarded_live` или `auth_status == "expired"`).
> - **Контур 2 — Живой чек редких 2–3 аффикс-комбинаций (`TRADE2_LIVE_MODE=guarded_live` через официальный `pathofexile.com/api/trade2`):** требует актуальной сессии Steam-аккаунта (`POESESSID`).

### Когда просить пользователя обновить `.env`
Попроси пользователя внести/обновить данные в `.env` и остановись перед live Trade2 запросами, если:
- `TRADE2_LIVE_MODE=guarded_live`, а `has_poesessid == False` и `has_oauth_token == False`; **ИЛИ**
- `rate_limits["trade2"]["auth_status"] == "expired"` (последний запрос вернул `401`/`403`); **ИЛИ**
- пользователь явно попросил настроить авторизацию Trade2.

Выдай пользователю короткую пошаговую инструкцию (для аккаунта PoE2 через **Steam**):
1. Открой `https://www.pathofexile.com` в браузере и войди через **Steam**.
2. Открой DevTools (`F12`) → вкладка **Application** (Chrome/Edge) или **Storage** (Firefox) → **Cookies** → `https://www.pathofexile.com`.
3. Скопируй значение cookie `POESESSID` (и `cf_clearance`, если Cloudflare запрашивал проверку).
4. Добавь/обнови строки в локальном файле `.env` (не скидывай токен в чат, если не хочешь светить его в истории):
   ```env
   TRADE2_LIVE_MODE=guarded_live
   POE2_TRADE_POESESSID=<вставь_значение_POESESSID>
   # Опционально, если сервер возвращает 403 Cloudflare:
   # POE2_TRADE_CF_CLEARANCE=<вставь_значение_cf_clearance>
   ```
5. Напиши «готово» — агент перепроверит `trade2_auth`, сбросит истёкший статус при успешном тесте и продолжит обновление.

*(Если файла `.env` нет вообще — предложи скопировать `.env.example` в `.env` и заполнить нужные строки.)*

---

## Шаг 3. Проверка soft-lock и запуск обновления цен

1. **Если у провайдера активен `blocked_until` (soft-lock / 429):**
   - **НИКОГДА** не обходи `RateLimitGovernor` и не долби API в цикле!
   - Сообщи пользователю точное время окончания паузы (`blocked_until`), причину (`429` или `proactive_safety_margin`) и предложи либо подождать, либо использовать альтернативный источник (`--source poe2scout`, если в блоке только `poeninja`), либо текущую историю из SQLite.

2. **Автоматический выбор глубины синка по фразе «обнови цены»:**
   Проверь `rare_slot_market_multipliers.is_stale` (и `age_hours`) из Шага 1:
   - **Если якоря рарок ещё свежие (`< 12 ч`) и пользователь не просил перекалибровать рарки:**
     запусти быстрый синк уников + валюты (~10 сек, `0` запросов в Trade2):
     ```bash
     .venv/bin/workbench prices-sync
     ```
   - **Если якоря рарок отсутствуют ИЛИ старше `12 ч`** И настроены креды `guarded_live`, ИЛИ пользователь сказал «обнови цены и рарки»:
     запусти синк с калибровкой батча из `8` устаревших якорей из [config/economy_anchors.yaml](../../../config/economy_anchors.yaml) (меле 2H/1H/Quarterstaff/Spear + перчатки/кольца/амулеты/броня идут первыми; свежие `< 12ч` якоря пропускаются автоматически; 7-дневный кэш словаря `data/trade2_stats_cache.json` перекачается сам, если ему `>= 7 дней`!):
     ```bash
     .venv/bin/workbench prices-sync --calibrate-rares
     ```
   - **Если нужно откалибровать ВСЕ 24 якоря целиком** (например, в начале недели или после добавления новых якорей):
     ```bash
     .venv/bin/workbench prices-sync --calibrate-rares --all-anchors
     ```
     *(автоматически ждёт короткие окна `15/60s` и `30/300s` по заголовкам `X-Rate-Limit-Account` — 0 риска бана `429`!)*
   - **Если пользователь просит добавить/изменить якорь** (напр. «добавь якорь на 2H топор pDPS 700+» или «поправь порог pDPS на 1H булава»):
     агент **сам** редактирует [config/economy_anchors.yaml](../../../config/economy_anchors.yaml) (используя `equipment_filters: {pdps, edps, dps, crit, ar, es, ev, block, spirit}` и/или `stat_queries`), а затем прогоняет `--calibrate-rares`! Пользователь вручную YAML не правит.
   - **Если вышел патч PoE2 с новыми аффиксами** («обнови цены и сбрось кэш статов»):
     ```bash
     .venv/bin/workbench prices-sync --calibrate-rares --refresh-stats
     ```
   - Либо через MCP: `hypothesis_lab(action="economy_prices", query="sync")` (или `query="sync_all"` / `query="calibrate_rares"`).
   - *(Если `data/poe2_workbench.db` давно не синкался с PoB2 и у аффиксов `weight_vals == 0` — напомни пользователю прогнать `.venv/bin/workbench sync`, чтобы загрузить актуальные веса из `ModItem.lua`.)*

> **Как работает оценка миллионов редких комбинаций и устаревание кэша:**
> - Мы НЕ кэшируем миллионы точных рарок — вместо этого 6 эталонных якорей (`caster_weapon`, `attack_weapon`, `amulet`, `boots`, `armour`) калибруют рыночные множители `slot_market_mult`, которые мгновенно масштабируют **все** комбинации поверх игровых весов `weightVal` + правил из `config/economy_weights.yaml`.
> - Кэш в `rare_combo_prices` и `rare_slot_market_multipliers` **не обрывается резко по TTL**: при устаревании (`> 24–48 ч`) вес кэша плавно затухает по экспоненте (Time-Decay Blending), смешиваясь с аналитической моделью и переиндексируясь на свежий курс `Divine`.
> - Похожие рарки других стихий/тиров подтягиваются семантически из 4-й коллекции Qdrant `poe2_gear_combos`.

3. **Диагностика ошибок подключения (если `live_items == 0` или `source == "baseline"`):**
   Не замалчивай фоллбэк на baseline — сразу проверь и объясни точную причину!
   - Проверь `category_status` и `rate_limit_state` (`last_status` у `poeninja` и `poe2scout`):
     - **Частичный таймаут категорий `poe2scout` (`weapon/armour/accessory/flask` = `timeout_or_error`, а `jewel` = `ok`):** классический **WSL2/VPN MTU blackhole** (`eth1` имеет `mtu 1500`, а VPN-туннель режет пакеты > `1360` байт). Проверь `ip link show` и подскажи пользователю понизить MTU (`sudo ip link set dev eth1 mtu 1280` или прописать `[boot] command="ip link set dev eth1 mtu 1280"` в `/etc/wsl.conf`), после чего повтори синк.
     - **`403 Forbidden`:** Cloudflare / блокировка IP или нужен свежий `User-Agent` / VPN.
     - **`429 Too Many Requests`:** временный soft-lock — покажи `blocked_until` и не повторяй запросы.
     - **`404` / пустые `lines`:** возможно, изменился slug лиги — проверь доступные лиги с `GET https://poe.ninja/poe2/api/economy/leagues` или передай явный `--league "<LeagueName>"`.
     - **Ошибка сети / DNS / таймаут (нет статуса или исключение `ConnectError` / `TimeoutException`):** проверь доступность сети из WSL2 (DNS `/etc/resolv.conf`, прокси, VPN на Windows-хосте) и явно сообщи пользователю, какой хост недоступен (`poe.ninja` / `api.poe2scout.com` / `pathofexile.com`).
   - В `auto`-режиме курсы валют берутся с `poe.ninja`, а уники + 7d тренды — с `poe2scout` (без перезатирания сохранённых живых цен baseline-ом и без записи baseline в историю).
   - Если оба онлайн-источника временно недоступны, зафиксируй, что локальная база осталась рабочей на **исторических медианах (`unique_price_history`) + редактируемых весах (`config/economy_weights.yaml`)**.

---

## Шаг 4. Проверка результата и компактный отчёт пользователю

После успешного синка проверь обновлённый список и веса:
- Топ дорогих метовых уников: `.venv/bin/workbench prices-list --limit 12`
- Топ дешёвых бюджетных уников: `.venv/bin/workbench prices-list --tier budget --asc --limit 10`
- Текущая фаза лиги и веса: `.venv/bin/workbench prices-weights --stage comfort`

Выдай пользователю **короткий структурированный отчёт**:
1. **Статус синхронизации:** лига, источник (`poe.ninja` / `poe2scout` / `baseline`), сколько уников обновлено живыми ценами vs заполнено baseline.
2. **Курсы валют и база веса цены:** `1 Divine = X Exalted = Y Chaos` (якорь `100 Div = 100.0` float `price_weight`).
3. **Статус кредов Trade2, якорей рарок и лимитов:** `auth_mode` (без показа секретов!), откалиброванные `slot_market_multipliers` (`caster_weapon`, `attack_weapon`, `amulet`, `boots`, `armour`) + свежесть кэша, отсутствие soft-lock пауз.
4. **Срез рынка:** 5–8 самых дорогих метовых уников (с `Div`, `Price Wt` и `7d %`) + заметные скачки цен за 7 дней.
5. **Что можно подкрутить (по желанию):** напомни про [config/economy_weights.yaml](../../../config/economy_weights.yaml) (фаза лиги `day1_3 / week1_2 / mid_league / late_league`, бюджеты `10 / 25 / 150 Div`, ручные оверрайды и 2–3 аффикс-комбо).
