# HoReCa Scout — Telegram-бот

Интерфейс бота для ИИ-агента поиска недавно открывшихся заведений HoReCa.
Сейчас готово меню, все кнопки — заглушки.

## Запуск
```
python -m pip install -r requirements.txt
copy .env.example .env   # вписать BOT_TOKEN от @BotFather
python -m app.main
```

## Структура
```
app/
├── main.py            # точка входа
├── config.py          # BOT_TOKEN из .env
└── bot/
    ├── factory.py     # Bot и Dispatcher
    ├── texts.py       # тексты
    ├── keyboards.py   # клавиатуры
    ├── callbacks.py   # CallbackData
    └── handlers/
        ├── start.py   # /start, /menu
        └── menu.py    # заглушки кнопок
```
Правила архитектуры: `.claude/skills/telegram-bot-architecture/SKILL.md`.

## PostgreSQL для агента

Установите зависимости из `requirements-agent.txt`. Для локального запуска через Docker Compose перенесите в `.env` переменные из `.env.example` и задайте `POSTGRES_PASSWORD` случайной строкой из букв и цифр. Запустите `docker compose up -d --wait`. Для существующего PostgreSQL достаточно указать `DATABASE_URL` с правами создания таблицы в выбранной базе.

Запустите `python -m app.agent --demo`. Агент создаст таблицу `horeca_leads` автоматически. Повторный запуск пропускает сохранённые заведения. Демо и реальные записи разделены полем `demo`.

Для интеграционного теста задайте `TEST_DATABASE_URL` в окружении процесса с доступом к тестовой базе и правом создания схемы. Команда `python -m unittest discover -s tests -v` проверяет запись JSONB и уникальность карточек с откатом тестовой транзакции.
