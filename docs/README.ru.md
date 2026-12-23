<div align="center">

# 🌐 Crafty Cloudflare DNS

**Лёгкий Docker-сервис на стандартной библиотеке Python 3, который автоматически синхронизирует Minecraft-серверы из Crafty Controller в Cloudflare DNS.**

[English](../README.md) · [Русский](README.ru.md)

</div>

## Как работает

- Раз в `SYNC_INTERVAL_SECONDS` (по умолчанию 60 с) читает таблицу `servers` в `crafty.sqlite` в строгом read-only режиме (`mode=ro`, `PRAGMA query_only = ON`).
- Для каждого **Minecraft Java** сервера создаёт/обновляет **SRV-запись**:
  - `_minecraft._tcp.<slug>.<MC_SUBZONE>.<CF_ZONE_NAME>` → `port=<server_port>, target=<MC_TARGET_HOST>`
  - Игроки подключаются по `<slug>.mc.example.com` **без указания порта**.
- Для **Minecraft Bedrock** серверов создаёт DNS-only **A-запись** `<slug>.<MC_SUBZONE>.<CF_ZONE_NAME>`.
- Следит, чтобы базовая A-запись `<MC_TARGET_HOST>` указывала на `<MC_TARGET_IP>` с `proxied=false` (прокси Cloudflare блокирует Minecraft TCP).
- Все созданные записи помечаются комментарием `managed-by:crafty-dns-sync server_id=<uuid>`. При удалении или переименовании сервера в Crafty устаревшие управляемые записи удаляются автоматически; **чужие DNS-записи никогда не затрагиваются**.
- Опционально (`SERVERS_JSON_OUT`) атомарно экспортирует актуальный `servers.json` со списком адресов и статусами (`online`/`starting`/`offline`/`unknown`), числом игроков и версией. Источник — статистика Crafty (`servers/<id>/crafty_server_stats.sqlite`). Имена игроков не публикуются.
- `EXTRA_STATUS_HOSTS` — внешние Java-адреса `host:port`, проверяемые настоящим Minecraft Server List Ping.

## Второй Crafty: домашний сервер через релей

Если задан `HOME_CRAFTY_URL`, серверы второго Crafty получают адреса `<slug>.<HOME_MC_SUBZONE>.<CF_ZONE_NAME>` → SRV на `HOME_MC_TARGET_HOST:HOME_MC_PORT`:

- Список берётся из публичного `GET /api/v2/servers/status` без логина и токена (видны серверы с включённой опцией «показывать на странице статуса»).
- Релей пробрасывает один игровой порт, а публичный API порт не сообщает, поэтому все домашние Java-серверы используют `HOME_MC_PORT` (Bedrock через релей не поддерживается).
- Если домашняя машина выключена, DNS-записи сохраняются, а серверы отображаются как `offline`; последний список восстанавливается из `SERVERS_JSON_OUT` после перезапуска контейнера.
- Удаление сервера подтверждается 4 успешными ответами подряд.
- Статус `online` выставляется только при ответе самого сервера через релей; иначе `starting`.
- Записи помечаются отдельной меткой `managed-by:crafty-dns-sync-home`, поэтому источники не могут удалять записи друг друга.

## Быстрый старт

```bash
git clone https://github.com/egore4606/crafty-cloudflare-dns.git
cd crafty-cloudflare-dns
cp .env.example .env
chmod 600 .env
```

Заполните в `.env` минимум `CF_API_TOKEN`, `CF_ZONE_NAME` и `MC_TARGET_IP`, укажите путь к базе Crafty в `docker-compose.yml` и запустите контейнер:

```bash
docker compose up -d --build
docker compose logs -f crafty-dns-sync
```

## Полезные команды

```bash
# Посмотреть таблицу всех серверов и их DNS-адресов
docker exec crafty-dns-sync python3 /app/sync.py --list

# Пробный прогон без изменений в Cloudflare
docker exec crafty-dns-sync python3 /app/sync.py --once --dry-run

# Локальные проверки и тесты
python3 -m py_compile sync.py test_sync.py
python3 -m unittest discover -v
```

Полная таблица переменных окружения и описание архитектуры находятся в основном [README.md](../README.md). Безопасность описана в [SECURITY.md](../SECURITY.md).

## Лицензия

[MIT](../LICENSE)
