import asyncio
import json
import logging
import os
from urllib.parse import quote
from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

#Settings
from config import ADMIN_ID, BOT_TOKEN, CARD_NUMBER, CRYPTO_ADDRESS
ADMIN_USERNAME = "unabx"

USDT_RATE = 98.0
REVIEWS_CHANNEL_URL = "https://t.me/Otzovi_Shpesi"

REFERRAL_PERCENT = 10  # ref

CRYPTO_QR_PATH = "crypto_qr.jpg"
TBANK_IMG_PATH = "tbank.png"
DB_FILE = "shop_data.json"

COUNTRIES = {
    "ng": {"name": "🔥 Нигерия [SALE]", "price": 120},
    "bd": {"name": "🔥 Бангладеш [SALE]", "price": 130},
    "us": {"name": "🔥 США [SALE]", "price": 160},
    "ca": {"name": "🔥 Канада [SALE]", "price": 150},
    "in": {"name": "🇮🇳 Индия", "price": 120},
    "ph": {"name": "🇵🇭 Филиппины", "price": 115},
    "id": {"name": "🇮🇩 Индонезия", "price": 125},
    "et": {"name": "🇪🇹 Эфиопия", "price": 105},
}


logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())


active_chats = {}
buyer_to_admin = {}
pending_orders = {}
order_counter = 100


class OrderStates(StatesGroup):
    waiting_for_review = State()


# base

def load_db() -> dict:
    if os.path.exists(DB_FILE):
        with open(DB_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"users": {}}


def save_db(data: dict):
    with open(DB_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


db = load_db()


def get_user(user_id: int) -> dict:
    uid = str(user_id)
    if uid not in db["users"]:
        db["users"][uid] = {
            "balance": 0.0,
            "orders": 0,
            "referrer_id": None,
            "referrals": [],
            "earned_from_refs": 0.0,
        }
        save_db(db)
    return db["users"][uid]


# clv

def get_main_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🛒 Выбор аккаунтов")],
            [KeyboardButton(text="👤 Профиль"), KeyboardButton(text="🤝 Рефералка")],
            [KeyboardButton(text="⭐ Отзывы"), KeyboardButton(text="📜 Правила")],
            [KeyboardButton(text="🆘 Поддержка")],
        ],
        resize_keyboard=True,
    )


def get_countries_kb() -> InlineKeyboardMarkup:
    buttons = []
    row = []
    for code, data in COUNTRIES.items():
        btn_text = f"{data['name']} — {data['price']}₽"
        row.append(InlineKeyboardButton(text=btn_text, callback_data=f"country_{code}"))
        if len(row) == 2:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)

    prefill_text = quote("Здравствуйте, в наличии {Ваша страна} ? Можете навести по ценам")
    other_url = f"https://t.me/{ADMIN_USERNAME}?text={prefill_text}"
    buttons.append([InlineKeyboardButton(text="🌍 Другие страны (написать админу)", url=other_url)])

    return InlineKeyboardMarkup(inline_keyboard=buttons)


def get_payment_method_kb(country_code: str, user_balance: float, price: int) -> InlineKeyboardMarkup:
    buttons = []

    if user_balance >= price:
        buttons.append(
            [InlineKeyboardButton(text=f"🎁 Оплатить бонусами (Баланс: {user_balance:.0f} ₽)", callback_data=f"pay_bonus_{country_code}")]
        )
    buttons.extend([
        [InlineKeyboardButton(text="💎 Crypto (USDT BEP-20)", callback_data=f"pay_crypto_{country_code}")],
        [InlineKeyboardButton(text="💳 Банковская карта (РФ)", callback_data=f"pay_card_{country_code}")],
        [InlineKeyboardButton(text="⬅️ Назад к странам", callback_data="back_to_countries")],
    ])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def get_confirm_pay_kb(country_code: str, method: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✅ Я оплатил", callback_data=f"paid_{method}_{country_code}")],
            [InlineKeyboardButton(text="❌ Отмена", callback_data="back_to_countries")],
        ]
    )


#head

@dp.message(CommandStart())
async def cmd_start(message: types.Message, command: CommandObject, state: FSMContext):
    await state.clear()
    user_id = message.from_user.id
    is_new_user = str(user_id) not in db["users"]
    user_data = get_user(user_id)

    
    args = command.args
    if is_new_user and args and args.startswith("ref_"):
        try:
            ref_id = int(args.split("_")[1])
            if ref_id != user_id and str(ref_id) in db["users"]:
                user_data["referrer_id"] = ref_id
                referrer_data = get_user(ref_id)
                if user_id not in referrer_data["referrals"]:
                    referrer_data["referrals"].append(user_id)
                save_db(db)

                try:
                    await bot.send_message(
                        ref_id,
                        f"🎉 <b>По вашей ссылке зарегистрировался новый пользователь!</b>\n"
                        f"Вы будете получать <b>{REFERRAL_PERCENT}%</b> на бонусный баланс с каждой его покупки.",
                        parse_mode="HTML",
                    )
                except Exception:
                    pass
        except ValueError:
            pass

    await message.answer(
        f"👋 Привет, <b>{message.from_user.first_name}</b>!\n\n"
        "Добро пожаловать в магазин чистых Telegram-аккаунтов.\n"
        "Выбирай нужную страну в меню ниже 👇",
        reply_markup=get_main_menu(),
        parse_mode="HTML",
    )


@dp.message(F.text == "🛒 Выбор аккаунтов")
async def show_countries(message: types.Message):
    get_user(message.from_user.id)
    await message.answer(
        "🌍 <b>Выберите страну аккаунта:</b>\n"
        "🔥 — <i>самые ходовые позиции по сниженной цене</i>",
        reply_markup=get_countries_kb(),
        parse_mode="HTML",
    )


@dp.callback_query(F.data == "back_to_countries")
async def back_to_countries(callback: types.CallbackQuery):
    await callback.message.delete()
    await callback.message.answer(
        "🌍 <b>Выберите страну аккаунта:</b>",
        reply_markup=get_countries_kb(),
        parse_mode="HTML",
    )


@dp.message(F.text == "🤝 Рефералка")
async def referral_btn(message: types.Message):
    user_id = message.from_user.id
    user_data = get_user(user_id)
    bot_info = await bot.get_me()
    ref_link = f"https://t.me/{bot_info.username}?start=ref_{user_id}"

    refs_count = len(user_data["referrals"])
    balance = user_data["balance"]
    total_earned = user_data["earned_from_refs"]

    share_text = quote("Топовый шоп чистых Telegram-аккаунтов по низким ценам! Залетай:")
    share_url = f"https://t.me/share/url?url={quote(ref_link)}&text={share_text}"
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="📤 Поделиться ссылкой", url=share_url)]]
    )

    await message.answer(
        f"🤝 <b>Реферальная программа</b>\n\n"
        f"Приглашай друзей и получай <b>{REFERRAL_PERCENT}%</b> с каждой их покупки на свой бонусный баланс!\n"
        f"Накопленными бонусами можно оплатить <b>100% стоимости</b> любого аккаунта.\n\n"
        f"🔗 <b>Твоя личная ссылка:</b>\n<code>{ref_link}</code>\n\n"
        f"👥 Приглашено друзей: <b>{refs_count}</b>\n"
        f"💰 Текущий бонусный баланс: <b>{balance:.2f} ₽</b>\n"
        f"📈 Всего заработано с рефералов: <b>{total_earned:.2f} ₽</b>",
        reply_markup=kb,
        parse_mode="HTML",
    )


@dp.message(F.text == "👤 Профиль")
async def profile_btn(message: types.Message):
    user_data = get_user(message.from_user.id)
    await message.answer(
        f"👤 <b>Ваш профиль:</b>\n\n"
        f"🆔 ID: <code>{message.from_user.id}</code>\n"
        f"🎁 Бонусный баланс: <b>{user_data['balance']:.2f} ₽</b>\n"
        f"📦 Завершенных покупок: <b>{user_data['orders']}</b>\n"
        f"👥 Приглашено друзей: <b>{len(user_data['referrals'])}</b>",
        parse_mode="HTML",
    )


@dp.message(F.text == "🆘 Поддержка")
async def support_btn(message: types.Message):
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="👨‍💻 Написать оператору", url=f"https://t.me/{ADMIN_USERNAME}")]]
    )
    await message.answer(
        "По любым вопросам, опту или проблемам со входом пиши напрямую администратору:",
        reply_markup=kb,
    )


@dp.message(F.text == "📜 Правила")
async def rules_btn(message: types.Message):
    await message.answer(
        "📜 <b>Правила и гарантии:</b>\n\n"
        "1. Выдача аккаунта происходит через оператора (номер + код входа).\n"
        "2. Гарантия действует на момент получения кода и успешного входа в аккаунт.\n"
        "3. Используйте качественные прокси/VPN под страну аккаунта, чтобы избежать спамблока или вылета сессии.\n"
        "4. После передачи кода возврат средств не производится.",
        parse_mode="HTML",
    )


@dp.message(F.text == "⭐ Отзывы")
async def reviews_btn(message: types.Message):
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="📢 Перейти к отзывам", url=REVIEWS_CHANNEL_URL)]]
    )
    await message.answer("Проверить отзывы наших клиентов можно по кнопке ниже:", reply_markup=kb)


# pay

@dp.callback_query(F.data.startswith("country_"))
async def select_payment_method(callback: types.CallbackQuery):
    code = callback.data.split("_")[1]
    country = COUNTRIES[code]
    user_data = get_user(callback.from_user.id)

    balance_note = (
        f"\n🎁 Ваш бонусный баланс: <b>{user_data['balance']:.2f} ₽</b>"
        if user_data["balance"] > 0
        else ""
    )

    await callback.message.edit_text(
        f"🏳️ Страна: <b>{country['name']}</b>\n"
        f"💰 К оплате: <b>{country['price']} ₽</b>{balance_note}\n\n"
        "Выберите удобный способ оплаты:",
        reply_markup=get_payment_method_kb(code, user_data["balance"], country["price"]),
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("pay_bonus_"))
async def pay_with_bonus(callback: types.CallbackQuery):
    global order_counter
    code = callback.data.split("_")[2]
    country = COUNTRIES[code]
    user = callback.from_user
    user_data = get_user(user.id)

    if user_data["balance"] < country["price"]:
        await callback.answer("❌ Недостаточно бонусов на балансе!", show_alert=True)
        return

    # bonuses
    user_data["balance"] = round(user_data["balance"] - country["price"], 2)
    save_db(db)

    order_counter += 1
    order_id = order_counter
    pay_info = f"🎁 Бонусный баланс ({country['price']} ₽)"

    pending_orders[order_id] = {
        "buyer_id": user.id,
        "buyer_name": user.full_name,
        "buyer_username": f"@{user.username}" if user.username else "без юзернейма",
        "country": country["name"],
        "price": country["price"],
        "is_bonus": True,
        "pay_info": pay_info,
    }

    await callback.message.delete()
    await callback.message.answer(
        f"✅ <b>Оплата бонусами прошла успешно!</b> (Списано {country['price']} ₽)\n\n"
        "⏳ <b>Ваш заказ в обработке, ожидайте когда к вам подключится оператор!</b> 🔄\n"
        "<i>Оператор напишет вам прямо в этот чат и выдаст номер + код для входа.</i>",
        parse_mode="HTML",
    )

    admin_kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="💬 Подключиться к покупателю", callback_data=f"connect_{order_id}")],
            [InlineKeyboardButton(text="❌ Отменить и вернуть бонусы", callback_data=f"reject_{order_id}")],
        ]
    )
    await bot.send_message(
        ADMIN_ID,
        f"🚨 <b>НОВЫЙ ЗАКАЗ #{order_id} (БОНУСЫ)</b>\n\n"
        f"👤 Покупатель: {user.full_name} ({pending_orders[order_id]['buyer_username']})\n"
        f"🆔 ID: <code>{user.id}</code>\n"
        f"🏳️ Страна: <b>{country['name']}</b>\n"
        f"💳 Оплата: <b>{pay_info}</b>",
        reply_markup=admin_kb,
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("pay_crypto_"))
async def pay_crypto(callback: types.CallbackQuery):
    code = callback.data.split("_")[2]
    country = COUNTRIES[code]
    usdt_amount = round(country["price"] / USDT_RATE, 2)

    caption = (
        f"💎 <b>Оплата Crypto (USDT BEP-20)</b>\n\n"
        f"🏳️ Товар: <b>{country['name']}</b>\n"
        f"💵 Сумма к переводу: <code>{usdt_amount}</code> <b>USDT</b> (≈ {country['price']} ₽)\n"
        f"🌐 Сеть: <b>BNB Smart Chain (BEP-20)</b>\n\n"
        f"📋 Адрес кошелька (нажмите, чтобы скопировать):\n"
        f"<code>{CRYPTO_ADDRESS}</code>\n\n"
        "⚠️ <i>После перевода нажмите кнопку «Я оплатил» ниже.</i>"
    )

    await callback.message.delete()
    photo = FSInputFile(CRYPTO_QR_PATH)
    await callback.message.answer_photo(
        photo=photo,
        caption=caption,
        reply_markup=get_confirm_pay_kb(code, "crypto"),
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("pay_card_"))
async def pay_card(callback: types.CallbackQuery):
    code = callback.data.split("_")[2]
    country = COUNTRIES[code]

    caption = (
        f"💳 <b>Оплата по банковской карте</b>\n\n"
        f"🏳️ Товар: <b>{country['name']}</b>\n"
        f"💰 Сумма к переводу: <code>{country['price']}</code> <b>₽</b>\n\n"
        f"🏦 Банк получателя: <b>Т-Банк (Тинькофф) — переводить строго на него, чтобы не перепутать!</b>\n"
        f"🔢 Номер карты (нажмите, чтобы скопировать):\n"
        f"<code>{CARD_NUMBER}</code>\n\n"
        "⚠️ <i>После перевода нажмите кнопку «Я оплатил» ниже.</i>"
    )

    await callback.message.delete()
    photo = FSInputFile(TBANK_IMG_PATH)
    await callback.message.answer_photo(
        photo=photo,
        caption=caption,
        reply_markup=get_confirm_pay_kb(code, "card"),
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("paid_"))
async def confirm_payment(callback: types.CallbackQuery):
    global order_counter
    _, method, code = callback.data.split("_")
    country = COUNTRIES[code]
    user = callback.from_user

    order_counter += 1
    order_id = order_counter

    if method == "crypto":
        usdt_amount = round(country["price"] / USDT_RATE, 2)
        pay_info = f"Crypto ({usdt_amount} USDT / {country['price']} ₽)"
    else:
        pay_info = f"Карта Т-Банк ({country['price']} ₽)"

    pending_orders[order_id] = {
        "buyer_id": user.id,
        "buyer_name": user.full_name,
        "buyer_username": f"@{user.username}" if user.username else "без юзернейма",
        "country": country["name"],
        "price": country["price"],
        "is_bonus": False,
        "pay_info": pay_info,
    }

    await callback.message.delete()
    await callback.message.answer(
        "⏳ <b>Ваш платеж в обработке, ожидайте когда к вам подключится оператор!</b> 🔄\n\n"
        "<i>Как только оплата подтвердится, оператор напишет вам прямо в этот чат и выдаст номер + код для входа.</i>",
        parse_mode="HTML",
    )

    admin_kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="💬 Подключиться к покупателю", callback_data=f"connect_{order_id}")],
            [InlineKeyboardButton(text="❌ Отклонить оплату", callback_data=f"reject_{order_id}")],
        ]
    )
    await bot.send_message(
        ADMIN_ID,
        f"🚨 <b>НОВЫЙ ЗАКАЗ #{order_id}</b>\n\n"
        f"👤 Покупатель: {user.full_name} ({pending_orders[order_id]['buyer_username']})\n"
        f"🆔 ID: <code>{user.id}</code>\n"
        f"🏳️ Страна: <b>{country['name']}</b>\n"
        f"💳 Оплата: <b>{pay_info}</b>",
        reply_markup=admin_kb,
        parse_mode="HTML",
    )


# duAL

@dp.callback_query(F.data.startswith("reject_"))
async def admin_reject_order(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    order_id = int(callback.data.split("_")[1])
    order = pending_orders.pop(order_id, None)
    if order:
        if order.get("is_bonus"):
            buyer_data = get_user(order["buyer_id"])
            buyer_data["balance"] = round(buyer_data["balance"] + order["price"], 2)
            save_db(db)
            msg_text = "❌ <b>Заказ отменён администратором.</b> Бонусы возвращены на ваш баланс."
        else:
            msg_text = "❌ <b>Оплата не найдена.</b>\nЕсли вы уверены, что перевели средства — напишите в поддержку."

        await bot.send_message(order["buyer_id"], msg_text, parse_mode="HTML")
        await callback.message.edit_text(callback.message.text + "\n\n❌ <b>ЗАКАЗ ОТКЛОНЕН</b>", parse_mode="HTML")


@dp.callback_query(F.data.startswith("connect_"))
async def admin_connect_order(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    order_id = int(callback.data.split("_")[1])
    order = pending_orders.get(order_id)
    if not order:
        await callback.answer("Заказ уже закрыт или не найден.", show_alert=True)
        return

    buyer_id = order["buyer_id"]
    active_chats[ADMIN_ID] = buyer_id
    buyer_to_admin[buyer_id] = ADMIN_ID

    finish_kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="✅ Закончить сделку", callback_data=f"finish_{order_id}")]]
    )

    await callback.message.edit_text(
        callback.message.text + "\n\n🟢 <b>ВЫ ПОДКЛЮЧЕНЫ К ДИАЛОГУ.</b>\n"
        "Пишите сообщения прямо сюда — бот перешлет их покупателю (отправьте номер, затем код).",
        reply_markup=finish_kb,
        parse_mode="HTML",
    )

    await bot.send_message(
        buyer_id,
        "👨‍💻 <b>Оператор подключился к чату!</b>\n"
        "Сейчас вам отправят номер телефона для входа. Подготовьте Telegram и отвечайте прямо здесь 👇",
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("finish_"))
async def admin_finish_order(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    order_id = int(callback.data.split("_")[1])
    order = pending_orders.pop(order_id, None)

    buyer_id = active_chats.pop(ADMIN_ID, None)
    if buyer_id:
        buyer_to_admin.pop(buyer_id, None)
        buyer_data = get_user(buyer_id)
        buyer_data["orders"] += 1


        ref_id = buyer_data.get("referrer_id")
        if ref_id and order and not order.get("is_bonus"):
            reward = round(order["price"] * (REFERRAL_PERCENT / 100), 2)
            ref_data = get_user(ref_id)
            ref_data["balance"] = round(ref_data["balance"] + reward, 2)
            ref_data["earned_from_refs"] = round(ref_data["earned_from_refs"] + reward, 2)

            try:
                await bot.send_message(
                    ref_id,
                    f"💸 <b>Реферальное начисление!</b>\n\n"
                    f"Ваш реферал совершил покупку. Вам начислено: <b>+{reward:.2f} ₽</b> ({REFERRAL_PERCENT}%)\n"
                    f"🎁 Текущий бонусный баланс: <b>{ref_data['balance']:.2f} ₽</b>",
                    parse_mode="HTML",
                )
            except Exception:
                pass

        save_db(db)


        buyer_state = dp.fsm.get_context(bot=bot, chat_id=buyer_id, user_id=buyer_id)
        await buyer_state.set_state(OrderStates.waiting_for_review)

        skip_kb = InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="Пропустить", callback_data="skip_review")]]
        )
        await bot.send_message(
            buyer_id,
            "🎉 <b>Спасибо за покупку! Сделка успешно завершена.</b>\n\n"
            "✍️ Напишите, пожалуйста, пару слов — ваш отзыв о работе магазина (он будет отправлен администратору):",
            reply_markup=skip_kb,
            parse_mode="HTML",
        )

    await callback.message.edit_text(
        callback.message.text.replace("🟢 <b>ВЫ ПОДКЛЮЧЕНЫ К ДИАЛОГУ.</b>", "🏁 <b>СДЕЛКА ЗАВЕРШЕНА!</b>"),
        parse_mode="HTML",
    )


# otzovik
@dp.callback_query(F.data == "skip_review")
async def skip_review(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.message.edit_text("Спасибо за покупку! Будем рады видеть вас снова 🤝")


@dp.message(OrderStates.waiting_for_review)
async def receive_review(message: types.Message, state: FSMContext):
    await state.clear()
    user = message.from_user
    username = f"@{user.username}" if user.username else "без юзернейма"

    await bot.send_message(
        ADMIN_ID,
        f"⭐ <b>НОВЫЙ ОТЗЫВ ОТ ПОКУПАТЕЛЯ!</b>\n\n"
        f"👤 От: {user.full_name} ({username} | <code>{user.id}</code>)\n"
        f"💬 Текст отзыва:\n<i>{message.text}</i>",
        parse_mode="HTML",
    )
    await message.answer("🙏 <b>Спасибо за ваш отзыв!</b> Он передан администратору.", parse_mode="HTML")


@dp.message()
async def relay_chat_messages(message: types.Message):
    user_id = message.from_user.id

    if user_id == ADMIN_ID and ADMIN_ID in active_chats:
        buyer_id = active_chats[ADMIN_ID]
        try:
            await bot.send_message(buyer_id, f"👨‍💻 <b>Оператор:</b>\n{message.text}", parse_mode="HTML")
        except Exception as e:
            await message.answer(f"⚠️ Не удалось доставить сообщение: {e}")
        return

    if user_id in buyer_to_admin:
        admin_id = buyer_to_admin[user_id]
        await bot.send_message(
            admin_id,
            f"👤 <b>Покупатель ({message.from_user.first_name}):</b>\n{message.text}",
            parse_mode="HTML",
        )


async def main():
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())