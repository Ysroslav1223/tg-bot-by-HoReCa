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
