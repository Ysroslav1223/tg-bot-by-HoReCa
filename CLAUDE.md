# HoReCa Scout — Telegram-бот

Сейчас реализован только интерфейс: приветствие и меню. Все кнопки — заглушки («Раздел в разработке»).

## Обязательно
- Для любой работы с кодом бота используй скилл `telegram-bot-architecture` (`.claude/skills/`). Не складывай код в один файл.
- Новый раздел меню = отдельный файл-роутер в `app/bot/handlers/`; слои `services/`, `infrastructure/` и т.д. добавляются по мере появления логики.
- **Делай git-коммиты после каждого завершённого шага.**

## Запуск
```
python -m pip install -r requirements.txt
copy .env.example .env   # вписать BOT_TOKEN
python -m app.main
```
