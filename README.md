# HoReCa Scout · Калининград

Telegram-бот находит недавно открывшиеся кафе, рестораны, отели и глэмпинги. В личном чате отправьте `/start`. В «По категориям» можно листать карточки за последние полгода. В «Моих категориях» выберите интересующие заведения, в «Рассылке» включите уведомления. Ручной просмотр не меняет историю рассылки.

## Что запускается

| Сервис Docker Compose | Назначение |
| --- | --- |
| `postgres` | PostgreSQL 18. Том `horeca_data` хранит карточки, источники, контакты, настройки и историю отправок. |
| `bot` | Принимает сообщения через Telegram polling. Для одного токена запускайте одну копию. |
| `scheduler` | Запускает поиск в 2ГИС и публичных каналах, сверку, сбор контактов и рассылку. Использует тот же образ, что и бот. |

Понадобятся Docker с Compose v2, интернет и токен от [BotFather](https://t.me/BotFather). Для сбора заведений нужен ключ [2ГИС](https://platform.2gis.ru/) с доступом к поиску организаций. Учитывайте тариф и лимиты ключа. Python и PostgreSQL устанавливаются внутри контейнеров. Для базового запуска достаточно встроенного планировщика и публичных страниц Telegram. Telethon, n8n и платная модель подключаются по желанию.

## Первый запуск на компьютере

1. Установите [Docker Desktop для Windows](https://docs.docker.com/desktop/setup/install/windows-install/) с Linux-контейнерами и запустите его. Для Linux используйте Docker Engine и плагин Compose.
2. Распакуйте проект или клонируйте репозиторий. Все команды ниже выполняйте из папки с `compose.yaml`. Для уже скачанного проекта пропустите клонирование.

```sh
git clone https://github.com/Ysroslav1223/tg-bot-by-HoReCa.git tg-bot-hakaton
cd tg-bot-hakaton
docker info
docker compose version
```

3. Создайте `.env` рядом с `compose.yaml`. Если файл уже есть, сохраните его и перенесите недостающие настройки из [.env.example](.env.example). При копировании старого файла проверьте прежде всего `RUN_AGENT`, `AGENT_CITY_ID` и `TG_CHANNELS`.

**Windows · PowerShell**

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
notepad .env
```

**Linux · Bash**

```bash
cp -n .env.example .env
chmod 600 .env
nano .env
```

### Что заполнить в .env

| Переменная | Значение |
| --- | --- |
| `BOT_TOKEN` | Полный токен Telegram-бота от BotFather. |
| `POSTGRES_PASSWORD` | Для новой базы сгенерируйте длинный уникальный пароль, например командой `openssl rand -hex 32`. Для существующего тома нужен прежний пароль. |
| `DGIS_API_KEY` | Ключ 2ГИС при включённом поиске. |
| `RUN_AGENT` | `1` включает сбор, `0` оставляет работу по готовой базе. На пустой базе в режиме `0` карточек не будет. |
| `AGENT_CITY`, `AGENT_CITY_ID` | Для Калининграда оставьте `Калининград` и `5630122304471834`. |
| `TG_CHANNELS` | В шаблоне есть список 30 каналов. Сохраните его или укажите свои через запятую. |
| `POSTGRES_PORT` | По умолчанию `5433` на 127.0.0.1. Если порт занят другой БД, выберите свободный, например `15433`. |
| `DATABASE_URL` | В Docker оставьте пустым. Compose сам задаёт адрес `postgres:5432` и передаёт пароль через `PGPASSWORD`. |

**Существующая база на компьютере не копируется в Docker автоматически.** У нового проекта свой том. Для переноса используйте резервную копию. Не добавляйте `.env`, файлы сессий или дампы в Git. Проверяйте конфигурацию с `--quiet`, чтобы не выводить ключи.

### Сборка и запуск

```sh
docker compose config --quiet
docker compose build bot
docker compose up -d --wait postgres
docker compose up -d bot scheduler
docker compose ps
docker compose logs --tail 60 bot scheduler
```

Сборка `bot` создаёт общий образ обоих Python-сервисов. PostgreSQL должен перейти в состояние `healthy`. Ищите в логах бота `Run polling`, в логах планировщика — время поиска и рассылки. Если нужен только интерфейс, запускайте `docker compose up -d bot` без планировщика. Уже работающий планировщик можно остановить командой `docker compose stop scheduler`.

**Первый запуск планировщика может сразу начать сбор и отправить уведомления действующим подписчикам**, если время задания за сегодня прошло. Для проверки меню используйте отдельный тестовый токен и чистый том. Команда `/test_notification` в чате показывает предварительную сводку без подписки и записи в историю.

### Готовый образ без сборки

Если вместе с проектом получен `horeca-scout.tar` для Linux AMD64, распакуйте ZIP проекта и откройте каталог `tg-bot-hakaton`. Скопируйте TAR в этот каталог. После заполнения `.env` вместо `docker compose build bot` выполните следующие команды.

```sh
docker image load -i horeca-scout.tar
docker compose config --images
```

В списке должен быть `tg-bot-hakaton-scout:local`. Если имя отличается, используйте обычную сборку из исходников. Затем запустите PostgreSQL и сервисы по инструкции выше. PostgreSQL 18 загружается отдельно. Архив образа не содержит базы, пользовательских ключей и настроек. При обновлении кода пересоберите образ. Для ARM используйте сборку на целевой машине.

### Проверка поиска вручную

После сборки и запуска PostgreSQL можно проверить API до запуска планировщика. Команда ниже читает одну страницу по категории кафе и не сохраняет результаты. Запрос к 2ГИС может тарифицироваться.

```sh
docker compose run --rm --no-deps scheduler python -m app.agent --city-id 5630122304471834 --city Калининград --query кафе --pages 1 --skip-telegram --collect-only
```

Для разового сбора по всем категориям с записью в БД выполните следующую команду. Она не рассылает сообщения и не отмечает ночное задание выполненным. Не запускайте её параллельно с плановым сбором.

```sh
docker compose run --rm --no-deps scheduler python -m app.agent --city-id 5630122304471834 --city Калининград --pages 5 --limit 12
docker compose exec postgres psql -U horeca -d horeca -c "SELECT status, count(*) FROM organizations WHERE NOT demo GROUP BY status;"
```

Проверьте `/start` → «По категориям» → «Кафе». 🟢 означает совпадение 2ГИС и сообщения об открытии, 🟡 означает один источник. Фильтр 2ГИС сам по себе не устанавливает точную дату. Контакты собираются отдельным этапом планировщика.

## Расписание и расходы

Время задаётся в `BOT_TIMEZONE=Europe/Kaliningrad`. По умолчанию поиск начинается в `SEARCH_TIME=00:00`, рассылка — в `DAILY_TIME=09:00`. Поиск должен начинаться раньше. Подписчик может выбрать своё время. Если новых карточек нет, сообщение не отправляется.

- `AGENT_LIMIT=12` ограничивает число проверок за запуск. `CONTACT_BATCH=12` задаёт размер партии для поиска публичных контактов. Значение `0` для CONTACT_BATCH отключает этот этап.
- `AI_POST_LIMIT=0` и `CONTACT_LIMIT=0` отключают платный разбор сложных постов и поиск руководителей. Для пробного запуска через RouterAI задайте `AI_PROVIDER=routerai`, `ROUTERAI_API_KEY`, проверьте `ROUTERAI_MODEL` и поставьте `1` у нужного лимита. Это лимит задач, а не денежных расходов.
- После изменения настроек примените их командой `docker compose up -d bot scheduler`. Обычный `restart` не перечитывает окружение. Уже выполненное задание за день не сбрасывается.

## Развёртывание на сервере Ubuntu

1. Подготовьте Linux-сервер с SSH, доступом в интернет и постоянным диском. Установите [Docker Engine с плагином Compose](https://docs.docker.com/engine/install/ubuntu/) и Git. Ниже команды для пользователя с доступом к Docker. Для polling домен, входящий веб-порт и обратный прокси не нужны. Не открывайте PostgreSQL и внутренние порты автоматизации в интернет.
2. Если бот с тем же токеном работает на компьютере, остановите там `docker compose stop bot scheduler` или завершите процессы локального Python. Так вы избежите двух получателей обновлений и двойной рассылки.
3. Подключитесь по SSH. Для установки из архива скопируйте его на сервер и распакуйте в `~/tg-bot-hakaton` вместо команды клонирования.

```bash
ssh deploy@SERVER_IP
sudo systemctl enable --now docker
docker compose version
git clone https://github.com/Ysroslav1223/tg-bot-by-HoReCa.git ~/tg-bot-hakaton
cd ~/tg-bot-hakaton
cp -n .env.example .env
chmod 600 .env
nano .env
```

4. Заполните настройки по таблице выше. Сначала соберите образ и поднимите базу.

```bash
docker compose config --quiet
docker compose build bot
docker compose up -d --wait postgres
```

5. Для переноса существующих данных восстановите дамп на этом этапе. При чистой установке переходите сразу к запуску.

```bash
docker compose up -d bot scheduler
docker compose ps
docker compose logs -f --tail 50 bot scheduler
```

Для выхода из просмотра журналов нажмите Ctrl+C. Контейнеры продолжат работу после выхода из SSH. Политика `unless-stopped` перезапускает сервисы после сбоя или перезагрузки с включённым Docker, если вы не остановили их вручную.

### Резервное копирование и перенос

Для работающего PostgreSQL в Compose выполните на исходном компьютере эти команды. Используйте новое имя для каждой копии. Храните копию отдельно от сервера с ограниченным доступом.

```sh
docker compose exec -T postgres pg_dump -U horeca -d horeca -Fc -f /tmp/horeca.dump
docker compose exec -T postgres pg_restore --list /tmp/horeca.dump
docker compose cp postgres:/tmp/horeca.dump ./horeca.dump
docker compose exec -T postgres rm /tmp/horeca.dump
```

Если исходная БД работает вне Docker, используйте установленный на хосте `pg_dump -h 127.0.0.1 -p 5433 -U horeca -d horeca -Fc -f horeca.dump`, подставив свои параметры подключения. Для окончательного переноса остановите исходные бот и планировщик до создания копии.

Передайте дамп на сервер, например командой `scp horeca.dump deploy@SERVER_IP:~/tg-bot-hakaton/`. Восстанавливайте только в **пустую базу** при остановленных приложениях. Ошибка прервёт транзакцию.

```bash
docker compose cp ./horeca.dump postgres:/tmp/horeca.dump
docker compose exec -T postgres pg_restore --single-transaction --no-owner --no-acl -U horeca -d horeca /tmp/horeca.dump
docker compose exec -T postgres rm /tmp/horeca.dump
```

### Обновление и остановка

Сделайте резервную копию. Сохраняйте имя каталога проекта и имя проекта Compose, чтобы подключался прежний том. Для установки из архива обновите исходники в той же папке с сохранением `.env` вместо `git pull`.

```bash
cd ~/tg-bot-hakaton
git pull --ff-only origin main
docker compose config --quiet
docker compose build --pull bot
docker compose up -d --wait postgres
docker compose up -d bot scheduler
docker compose ps
docker compose logs --tail 60 bot scheduler
```

| Задача | Команда |
| --- | --- |
| Остановить бот и планировщик | `docker compose stop bot scheduler` |
| Снова запустить | `docker compose up -d bot scheduler` |
| Остановить весь проект, сохранив том | `docker compose down` |
| Посмотреть журнал ночного поиска | `docker compose logs --since 24h scheduler` |

**Не используйте `docker compose down -v` для обновления.** Этот вариант удаляет и том с базой.

## Если что-то пошло не так

| Симптом | Что проверить |
| --- | --- |
| Docker недоступен | Запустите Docker Desktop или службу Docker, проверьте `docker info`. |
| Порт 5433 занят | Измените `POSTGRES_PORT` и пересоздайте сервисы через `docker compose up -d`. |
| Ошибка пароля PostgreSQL | Проверьте прежний пароль тома. Изменение `.env` не меняет пароль уже созданного пользователя. |
| TelegramConflictError | Остановите вторую копию бота с тем же токеном. |
| Нет карточек | Проверьте `RUN_AGENT`, ключ 2ГИС, город, каналы, журнал scheduler и наличие данных в текущем томе. |
| Нет уведомления | Проверьте подписку, категории и время. Уже отправленные карточки повторно не приходят. |

[Расширенная инструкция по поиску, n8n и тестам](docs/operations.md) · [Настройка провайдера ИИ](docs/agent-research.md) · [Демонстрация](docs/telegram-demo.md)
