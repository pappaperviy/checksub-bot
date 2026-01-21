import asyncio
import logging
import os
import sys
import aiosqlite
from dotenv import load_dotenv
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command, CommandObject
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

# ================= КОНФИГУРАЦИЯ =================

load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN")

# Получаем ID админа (нужен для команд /stats и /cast)
ADMIN_ID_STR = os.getenv("ADMIN_ID")
# Если ID не заполнен, ставим 0 (админка отключена)
ADMIN_ID = int(ADMIN_ID_STR) if ADMIN_ID_STR and ADMIN_ID_STR.strip() else 0

if not BOT_TOKEN:
    sys.exit("Ошибка: Не заполнен BOT_TOKEN в файле .env")

# --- ДИНАМИЧЕСКАЯ ЗАГРУЗКА МАТЕРИАЛОВ ИЗ .ENV ---
MATERIALS = []
i = 1
while True:
    # Ищем ID канала для i-го материала
    c_id_str = os.getenv(f"CHANNEL_{i}_ID")
    
    # Если ID для текущего номера не найден, значит материалы закончились
    if not c_id_str:
        break
        
    MATERIALS.append({
        "index": i, # Номер материала (1, 2, 3...)
        "id": int(c_id_str),
        "link": os.getenv(f"CHANNEL_{i}_LINK"),
        "content": os.getenv(f"MATERIAL_{i}_CONTENT"),
        "btn_text": os.getenv(f"BUTTON_{i}_TEXT", f"Материал {i}")
    })
    i += 1

# ================================================

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

# --- БАЗА ДАННЫХ (SQLite) ---
DB_NAME = "users.db"

async def init_db():
    """Создает таблицу пользователей, если её нет"""
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                join_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await db.commit()

async def add_user(user_id: int, username: str) -> bool:
    """
    Добавляет нового пользователя в базу.
    Возвращает True, если это новый пользователь (добавлен впервые).
    """
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute(
            "INSERT OR IGNORE INTO users (user_id, username) VALUES (?, ?)",
            (user_id, username)
        )
        await db.commit()
        # Если rowcount > 0, значит строка была добавлена (новый юзер)
        return cursor.rowcount > 0

async def notify_new_user(user: types.User):
    """Отправляет уведомление админу о новом пользователе"""
    if not ADMIN_ID:
        return
    
    try:
        username_text = f"@{user.username}" if user.username else "нет"
        text = (
            f"🔔 <b>Новый пользователь!</b>\n"
            f"👤 {user.full_name} (<a href='tg://user?id={user.id}'>{user.id}</a>)\n"
            f"Username: {username_text}"
        )
        await bot.send_message(ADMIN_ID, text, parse_mode="HTML")
    except Exception as e:
        logging.error(f"Не удалось отправить уведомление админу: {e}")

async def get_users_count():
    """Считает количество пользователей"""
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute("SELECT COUNT(*) FROM users") as cursor:
            result = await cursor.fetchone()
            return result[0]

async def get_all_users():
    """Возвращает список всех ID для рассылки"""
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute("SELECT user_id FROM users") as cursor:
            return await cursor.fetchall()

# --- КЛАВИАТУРЫ ---

def get_main_menu():
    """Главное меню с кнопками материалов"""
    buttons = []
    for mat in MATERIALS:
        buttons.append([InlineKeyboardButton(text=mat["btn_text"], callback_data=f"req_{mat['index']}")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def get_sub_keyboard(channel_link, material_index):
    """Кнопки подписки"""
    buttons = [
        [InlineKeyboardButton(text="📢 Подписаться на канал", url=channel_link)],
        [InlineKeyboardButton(text="✅ Я подписался", callback_data=f"check_{material_index}")]
    ]
    # Если материалов больше одного, добавляем кнопку возврата в меню
    if len(MATERIALS) > 1:
        buttons.append([InlineKeyboardButton(text="🔙 Главное меню", callback_data="back_to_menu")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def get_back_keyboard():
    """Кнопка возврата, прикрепляемая к выданному материалу"""
    if len(MATERIALS) > 1:
        return InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔙 Получить другие материалы", callback_data="back_to_menu")]
        ])
    return None

# --- АДМИН-ПАНЕЛЬ ---

@dp.message(Command("me"))
async def cmd_me(message: types.Message):
    """Показывает ID пользователя (нужно для настройки админа)"""
    await message.answer(f"Твой ID: <code>{message.from_user.id}</code>", parse_mode="HTML")

@dp.message(Command("stats"))
async def cmd_stats(message: types.Message):
    """Показывает статистику (только для админа)"""
    if message.from_user.id != ADMIN_ID:
        return
    
    count = await get_users_count()
    await message.answer(f"📊 <b>Статистика бота:</b>\n\n👥 Пользователей в базе: <b>{count}</b>", parse_mode="HTML")

@dp.message(Command("cast"))
async def cmd_broadcast(message: types.Message, command: CommandObject):
    """Рассылка сообщения. Пример: /cast Текст сообщения"""
    if message.from_user.id != ADMIN_ID:
        return

    text = command.args
    if not text:
        await message.answer("⚠️ Ошибка. Напиши текст рассылки.\nПример: <code>/cast Привет всем!</code>", parse_mode="HTML")
        return

    users = await get_all_users()
    count = 0
    blocked = 0
    
    status_msg = await message.answer(f"🚀 Начинаю рассылку на {len(users)} чел...")

    for user in users:
        user_id = user[0]
        try:
            await bot.send_message(user_id, text)
            count += 1
            await asyncio.sleep(0.05) # Анти-спам задержка
        except Exception:
            blocked += 1

    await status_msg.edit_text(
        f"✅ <b>Рассылка завершена!</b>\n\n"
        f"📩 Отправлено: {count}\n"
        f"🚫 Заблокировали бота (или удалились): {blocked}",
        parse_mode="HTML"
    )

# --- ОСНОВНАЯ ЛОГИКА ---

async def check_user_subscription(user_id: int, channel_id: int) -> bool:
    if channel_id == 0:
        return True
    try:
        member = await bot.get_chat_member(chat_id=channel_id, user_id=user_id)
        if member.status in ['member', 'administrator', 'creator']:
            return True
        return False
    except Exception as e:
        # logging.error(f"Ошибка проверки подписки: {e}")
        return False

def get_material_by_index(index):
    for mat in MATERIALS:
        if mat["index"] == int(index):
            return mat
    return None

@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    # 1. Сохраняем пользователя в БД и проверяем, новый ли он
    is_new = await add_user(message.from_user.id, message.from_user.username or "NoUsername")
    
    # Если новый - отправляем уведомление админу
    if is_new:
        await notify_new_user(message.from_user)

    if not MATERIALS:
        await message.answer("⚠️ Бот не настроен. Нет материалов в .env")
        return

    # Если материал один - сразу к проверке
    if len(MATERIALS) == 1:
        await start_check_process(message, 1)
    else:
        # Если много - показываем меню
        await message.answer(
            "👋 Привет! Выбери материал, который хочешь забрать:",
            reply_markup=get_main_menu()
        )

# Кнопка "Назад в меню"
@dp.callback_query(F.data == "back_to_menu")
async def back_to_menu(callback: types.CallbackQuery):
    await callback.message.edit_text(
        "📂 <b>Главное меню</b>\nВыбери материал:",
        reply_markup=get_main_menu(),
        parse_mode="HTML"
    )

# Обработка выбора материала (req_1, req_2...)
@dp.callback_query(F.data.startswith("req_"))
async def process_material_request(callback: types.CallbackQuery):
    mat_index = int(callback.data.split("_")[1])
    await start_check_process(callback, mat_index)

# Универсальная функция старта проверки
async def start_check_process(message_or_callback, mat_index):
    if isinstance(message_or_callback, types.CallbackQuery):
        user_id = message_or_callback.from_user.id
        message = message_or_callback.message
        await message_or_callback.answer()
    else:
        user_id = message_or_callback.from_user.id
        message = message_or_callback

    mat = get_material_by_index(mat_index)
    if not mat:
        await message.answer("Ошибка: Материал не найден.")
        return

    is_sub = await check_user_subscription(user_id, mat['id'])
    
    if is_sub:
        await send_material(message, mat)
    else:
        text = f"🔒 Для получения <b>{mat['btn_text']}</b> нужно подписаться:"
        kb = get_sub_keyboard(mat['link'], mat['index'])
        
        if isinstance(message_or_callback, types.CallbackQuery):
            await message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        else:
            await message.answer(text, reply_markup=kb, parse_mode="HTML")

async def send_material(message, mat):
    """Выдает материал"""
    text = f"✅ <b>Доступ открыт!</b>\n\n{mat['content']}"
    kb = get_back_keyboard()
    
    try:
        await message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    except:
        await message.answer(text, reply_markup=kb, parse_mode="HTML")

# Кнопка "Я подписался"
@dp.callback_query(F.data.startswith("check_"))
async def check_sub_btn(callback: types.CallbackQuery):
    mat_index = int(callback.data.split("_")[1])
    mat = get_material_by_index(mat_index)
    
    # Страховка: сохраняем юзера, даже если он не жал start
    is_new = await add_user(callback.from_user.id, callback.from_user.username or "NoUsername")
    if is_new:
        await notify_new_user(callback.from_user)

    if await check_user_subscription(callback.from_user.id, mat['id']):
        await send_material(callback.message, mat)
        await callback.answer("Успешно!")
    else:
        await callback.answer("❌ Вы еще не подписались!", show_alert=True)

# Хелпер для получения ID канала (при пересылке сообщения)
@dp.message(F.forward_from_chat.type == "channel")
async def get_channel_id(message: types.Message):
    await message.answer(f"🆔 ID канала: <code>{message.forward_from_chat.id}</code>", parse_mode="HTML")

async def main():
    print(f"Бот запущен!")
    print(f"Загружено материалов: {len(MATERIALS)}")
    
    # Инициализация БД при старте
    await init_db()
    print("База данных подключена (users.db)")

    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Бот остановлен.")