# HoReCa Scout · Калининград

## Запуск готового проекта

Запустите Docker Desktop и откройте терминал в папке `tg-bot-hakaton`, где лежат `compose.yaml` и заполненный `.env`. Если образ уже собран, нужна одна команда.

```sh
docker compose up -d --no-build
```

Запустятся бот, PostgreSQL и планировщик. Откройте Telegram и отправьте боту `/start`. Остановить все три сервиса можно командой `docker compose stop`.

**Если у вас старый .env**, перенесите из [.env.example](.env.example) строки `RUN_AGENT=1`, `AGENT_CITY_ID=5630122304471834` и весь список `TG_CHANNELS`. Сохраните свои ключи. Без этих настроек автоматический поиск может не запуститься.

## Первый запуск на VPS Selectel

### 1. Создайте сервер

В [панели Selectel](https://my.selectel.ru/) создайте облачный сервер с Ubuntu 24.04, публичным IP и доступом по SSH. [Где найти IP и логин](https://docs.selectel.ru/cloud-servers/manage/connect-to-server/). Домен не нужен.

На компьютере остановите локальную копию бота с тем же токеном. Затем подключитесь к VPS, заменив `USER` и `SERVER_IP` на логин и IP из панели.

```sh
docker compose stop
ssh USER@SERVER_IP
```

### 2. Установите Docker и скачайте проект

Дальше выполняйте команды **на сервере**. Для чистой Ubuntu выполните блок целиком. Если Docker с Compose и Git уже установлены, начните с `git clone`.

```bash
sudo apt update
sudo apt install -y docker.io docker-compose-v2 git nano
sudo systemctl enable --now docker
git clone https://github.com/Ysroslav1223/tg-bot-by-HoReCa.git tg-bot-hakaton
cd tg-bot-hakaton
cp -n .env.example .env
chmod 600 .env
nano .env
```

### 3. Заполните три значения

Если вам передали готового бота, получите файл `HoReCa-Scout.env` отдельно по защищённому каналу. Скопируйте из него строку `BOT_TOKEN=...` в `.env` вместо пустой строки `BOT_TOKEN=`. Остальные настройки сохраните. Создавать нового бота в этом случае не нужно. Храните файл с токеном вне репозитория.

| В файле `.env` | Что вставить |
| --- | --- |
| `BOT_TOKEN` | Токен бота от [BotFather](https://t.me/BotFather) |
| `DGIS_API_KEY` | Ключ API [2ГИС](https://platform.2gis.ru/) для поиска организаций |
| `POSTGRES_PASSWORD` | Новый длинный случайный пароль для базы на сервере |

Для Калининграда остальные настройки шаблона можно оставить. Платные вызовы модели по умолчанию выключены. Чтобы сохранить файл в nano, нажмите **Ctrl+O**, **Enter**, затем **Ctrl+X**.

### 4. Запустите бота

На новом VPS образ с вашего компьютера отсутствует. Один раз соберите его из скачанного проекта.

```bash
sudo docker compose build bot
sudo docker compose up -d --no-build
sudo docker compose ps
```

Проверьте `/start` в Telegram. Если бот не отвечает, выполните `sudo docker compose logs --tail 50 bot scheduler`. После выхода из SSH бот продолжит работать.

Для повторного запуска на VPS достаточно выполнить `sudo docker compose up -d --no-build` из папки проекта. Чтобы перенести уже собранный образ без сборки, используйте [инструкцию для TAR](docs/deployment.md#готовый-образ-без-сборки).

**На новом VPS база изначально пустая.** Если нужны прежние карточки, подписки и история, [перенесите базу](docs/deployment.md#резервное-копирование-и-перенос) до запуска бота и планировщика. Иначе планировщик начнёт новый сбор и может сразу выполнить задание за сегодня.

[Подробная установка, обновление и диагностика](docs/deployment.md) · [Настройка поиска, рассылки и n8n](docs/operations.md)
