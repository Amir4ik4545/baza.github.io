import logging
import os
from pathlib import Path

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Message, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

from storage import KnowledgeBase

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

ADD_SUBJECT, ADD_TITLE, ADD_CONTENT = range(3)
BASE_DIR = Path(__file__).resolve().parent
DATABASE = KnowledgeBase(
    os.environ.get("DATABASE_PATH", str(BASE_DIR / "data" / "knowledge.sqlite3"))
)


def _split_text(text: str, limit: int = 4000) -> list[str]:
    chunks: list[str] = []
    current: list[str] = []
    current_units = 0
    for character in text:
        units = 2 if ord(character) > 0xFFFF else 1
        if current_units + units > limit:
            chunks.append("".join(current))
            current = []
            current_units = 0
        current.append(character)
        current_units += units
    if current:
        chunks.append("".join(current))
    return chunks


async def _reply_text(message: Message, text: str) -> None:
    for chunk in _split_text(text):
        await message.reply_text(chunk)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(
        "Привет! Это твоя личная база знаний: создавай предметы, сохраняй заметки "
        "и ищи по ним.\n\n"
        "Добавить предмет: /subject кодинг\n"
        "Добавить материал: /add\n"
        "Все предметы: /subjects\n"
        "Последние заметки: /notes\n"
        "Полный список команд: /help"
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(
        "Команды базы знаний:\n"
        "/subject <название> — создать предмет, например /subject трейдинг\n"
        "/subjects — предметы и число заметок\n"
        "/add — пошагово добавить материал\n"
        "/notes — последние заметки\n"
        "/note <номер> — открыть заметку\n"
        "/search <слово или фраза> — поиск по заголовкам и тексту\n"
        "/done — завершить добавление материала\n"
        "/id — показать Telegram user ID\n"
        "/cancel — отменить добавление"
    )


async def user_id(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(
        f"Твой Telegram user ID: {update.effective_user.id}"
    )


async def add_subject(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    name = " ".join(context.args).strip()
    if not name:
        await update.effective_message.reply_text(
            "Укажи название: /subject кодинг"
        )
        return
    if len(name) > 64:
        await update.effective_message.reply_text(
            "Название предмета должно быть не длиннее 64 символов."
        )
        return
    _, created = DATABASE.add_subject(update.effective_user.id, name)
    if created:
        await update.effective_message.reply_text(f"Предмет «{name}» добавлен.")
    else:
        await update.effective_message.reply_text(f"Предмет «{name}» уже есть.")


async def subjects(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    rows = DATABASE.list_subjects(update.effective_user.id)
    if not rows:
        await update.effective_message.reply_text(
            "Пока нет предметов. Создай первый командой /subject кодинг"
        )
        return
    lines = ["Твои предметы:"]
    lines.extend(f"• {row['name']} — {row['note_count']} заметок" for row in rows)
    await _reply_text(update.effective_message, "\n".join(lines))


async def add_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    rows = DATABASE.list_subjects(update.effective_user.id)
    if not rows:
        await update.effective_message.reply_text(
            "Сначала создай предмет командой /subject кодинг, затем снова введи /add."
        )
        return ConversationHandler.END

    keyboard = [
        [InlineKeyboardButton(row["name"], callback_data=f"subject:{row['id']}")]
        for row in rows
    ]
    await update.effective_message.reply_text(
        "Выбери предмет для нового материала:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )
    return ADD_SUBJECT


async def choose_subject(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    try:
        subject_id = int(query.data.split(":", 1)[1])
    except (ValueError, IndexError):
        await query.edit_message_text("Не удалось выбрать предмет. Начни заново: /add")
        return ConversationHandler.END

    owned_subjects = DATABASE.list_subjects(update.effective_user.id)
    if not any(row["id"] == subject_id for row in owned_subjects):
        await query.edit_message_text("Предмет не найден. Начни заново: /add")
        return ConversationHandler.END

    context.user_data["note_subject_id"] = subject_id
    await query.edit_message_text("Введи заголовок материала:")
    return ADD_TITLE


async def receive_title(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    title = update.effective_message.text.strip()
    if not title:
        await update.effective_message.reply_text("Заголовок не должен быть пустым.")
        return ADD_TITLE
    if len(title) > 200:
        await update.effective_message.reply_text(
            "Заголовок должен быть не длиннее 200 символов."
        )
        return ADD_TITLE
    context.user_data["note_title"] = title
    context.user_data["note_content_parts"] = []
    await update.effective_message.reply_text(
        "Отправляй текст материала. Можно прислать несколько сообщений, "
        "затем нажать «Сохранить» или отправить /done."
    )
    return ADD_CONTENT


async def receive_content(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    content = update.effective_message.text.strip()
    if not content:
        await update.effective_message.reply_text("Текст не должен быть пустым.")
        return ADD_CONTENT
    context.user_data.setdefault("note_content_parts", []).append(content)
    await update.effective_message.reply_text(
        "Фрагмент добавлен. Отправь ещё или закончи сохранение:",
        reply_markup=InlineKeyboardMarkup(
            [[InlineKeyboardButton("Сохранить", callback_data="note:save")]]
        ),
    )
    return ADD_CONTENT


async def save_note(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    if query:
        await query.answer()

    subject_id = context.user_data.get("note_subject_id")
    title = context.user_data.get("note_title")
    parts = context.user_data.get("note_content_parts", [])
    if subject_id is None or title is None:
        message = "Добавление прервано. Начни заново командой /add."
        if query:
            await query.edit_message_text(message)
        else:
            await update.effective_message.reply_text(message)
        return ConversationHandler.END
    if not parts:
        message = "Сначала отправь текст материала."
        if query:
            await query.edit_message_text(message)
        else:
            await update.effective_message.reply_text(message)
        return ADD_CONTENT

    context.user_data.pop("note_subject_id", None)
    context.user_data.pop("note_title", None)
    context.user_data.pop("note_content_parts", None)
    content = "\n\n".join(parts)
    note_id = DATABASE.add_note(update.effective_user.id, subject_id, title, content)
    message = f"Материал сохранён. Номер заметки: {note_id}.\nОткрыть: /note {note_id}"
    if query:
        await query.edit_message_text(message)
    else:
        await update.effective_message.reply_text(message)
    return ConversationHandler.END


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.pop("note_subject_id", None)
    context.user_data.pop("note_title", None)
    context.user_data.pop("note_content_parts", None)
    await update.effective_message.reply_text("Добавление отменено.")
    return ConversationHandler.END


async def notes(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    rows = DATABASE.list_notes(update.effective_user.id)
    if not rows:
        await update.effective_message.reply_text(
            "Заметок пока нет. Добавь первую командой /add."
        )
        return
    lines = ["Последние заметки (открыть: /note <номер>):"]
    lines.extend(
        f"#{row['id']} · {row['subject']} · {row['title']}" for row in rows
    )
    await _reply_text(update.effective_message, "\n".join(lines))


async def show_note(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if len(context.args) != 1 or not context.args[0].isdigit():
        await update.effective_message.reply_text("Формат: /note <номер>")
        return
    row = DATABASE.get_note(update.effective_user.id, int(context.args[0]))
    if row is None:
        await update.effective_message.reply_text("Заметка не найдена.")
        return
    text = f"#{row['id']} · {row['subject']}\n{row['title']}\n\n{row['content']}"
    await _reply_text(update.effective_message, text)


async def search(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = " ".join(context.args).strip()
    if not query:
        await update.effective_message.reply_text("Формат: /search <слово или фраза>")
        return
    rows = DATABASE.search_notes(update.effective_user.id, query)
    if not rows:
        await update.effective_message.reply_text("Ничего не найдено.")
        return
    lines = [f"Результаты поиска «{query}»:"] + [
        f"#{row['id']} · {row['subject']} · {row['title']}" for row in rows
    ]
    await _reply_text(update.effective_message, "\n".join(lines))


async def handle_error(
    update: object, context: ContextTypes.DEFAULT_TYPE
) -> None:
    logger.error("Update handling failed", exc_info=context.error)
    if isinstance(update, Update) and update.effective_message:
        await update.effective_message.reply_text(
            "Не удалось выполнить запрос. Попробуй ещё раз; если ошибка повторится, "
            "проверь журнал запуска бота."
        )


def build_application(token: str) -> Application:
    application = Application.builder().token(token).build()

    add_conversation = ConversationHandler(
        entry_points=[CommandHandler("add", add_start)],
        states={
            ADD_SUBJECT: [
                CallbackQueryHandler(choose_subject, pattern=r"^subject:\d+$")
            ],
            ADD_TITLE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, receive_title),
            ],
            ADD_CONTENT: [
                CommandHandler("done", save_note),
                CallbackQueryHandler(save_note, pattern=r"^note:save$"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, receive_content)
            ],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
    )

    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("id", user_id))
    application.add_handler(CommandHandler("subject", add_subject))
    application.add_handler(CommandHandler("subjects", subjects))
    application.add_handler(add_conversation)
    application.add_handler(CommandHandler("cancel", cancel))
    application.add_handler(CommandHandler("notes", notes))
    application.add_handler(CommandHandler("note", show_note))
    application.add_handler(CommandHandler("search", search))
    application.add_error_handler(handle_error)
    return application


def main() -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError(
            "Не задан TELEGRAM_BOT_TOKEN. Установи переменную окружения "
            "по инструкции в README.md."
        )
    DATABASE.initialize()
    application = build_application(token)
    logger.info("Knowledge-base bot is starting")
    application.run_polling()


if __name__ == "__main__":
    main()
