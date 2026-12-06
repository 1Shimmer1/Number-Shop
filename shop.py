import asyncio
from datetime import datetime
from io import BytesIO
import json
import logging
import os
import re
from urllib.parse import quote

from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    BufferedInputFile,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)
from PIL import Image, ImageDraw, ImageFont

# Settings
from config import ADMIN_ID, BOT_TOKEN, CARD_NUMBER, CRYPTO_ADDRESS

try:
    from config import TON_ADDRESS
except ImportError:
    TON_ADDRESS = "UQD6Fh8GAqma3xwJ1UUKS0rrQv5Rwtfgm0Hp2vYk-rNgB9q6"

ADMIN_USERNAME = "unabx"

USDT_RATE = 98.0         # Курс 1 USD в рублях
TON_USD_PRICE = 0.9      # Цена 1 TON в USD (1 TON = 0.9 USD)
WHOLESALE_MIN_QTY = 5    # Опт от 5 штук
WHOLESALE_DISCOUNT = 10  # Скидка 10% на каждый аккаунт при опте
AGED_MARKUP = 40         # Доплата за аккаунт с отлегой и без спамблока (в рублях)

REVIEWS_CHANNEL_URL = "https://t.me/Otzovi_Shpesi"
REFERRAL_PERCENT = 10  # ref

CRYPTO_QR_PATH = "crypto_qr.jpg"
TON_QR_PATH = "ton_qr.jpg"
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

COUNTRY_ALIASES = {
    "ng": ["нигери", "ng"],
    "bd": ["бангладеш", "bd"],
    "us": ["сша", "америк", "usa", "us"],
    "ca": ["канад", "ca"],
    "in": ["инди", "in"],
    "ph": ["филиппин", "ph"],
    "id": ["индонез", "id"],
    "et": ["эфиоп", "et"],
}

AGED_KEYWORDS = ["хорош", "отлег", "без сб", "без спам", "чист", "aged", "good"]

ACC_TYPES = {
    "rand": {"label": "🎲 Рандом (дешёвый)", "short": "Рандом", "markup": 0},
    "aged": {"label": "🛡 С отлегой и без спамблока", "short": "Отлега + без СБ", "markup": AGED_MARKUP},
}


logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())


active_chats = {}
buyer_to_admin = {}
pending_orders = {}
custom_invoices = {}
order_counter = 100
invoice_counter = 500


class OrderStates(StatesGroup):
    waiting_for_quantity = State()
    waiting_for_review = State()
    waiting_for_make_items = State()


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
            "history": [],
        }
        save_db(db)
    elif "history" not in db["users"][uid]:
        db["users"][uid]["history"] = []
        save_db(db)
    return db["users"][uid]


def get_base_unit_price(country_code: str, acc_type: str) -> int:
    return COUNTRIES[country_code]["price"] + ACC_TYPES[acc_type]["markup"]


def calculate_order_price(unit_price: int, qty: int, force_wholesale: bool | None = None) -> tuple[int, int, bool]:
    """Возвращает (итоговую_сумму_руб, цену_за_1_шт_со_скидкой, применен_ли_опт)."""
    is_wholesale = force_wholesale if force_wholesale is not None else (qty >= WHOLESALE_MIN_QTY)
    if is_wholesale:
        discounted_unit = round(unit_price * (1 - WHOLESALE_DISCOUNT / 100))
        total_price = discounted_unit * qty
        return total_price, discounted_unit, True
    return unit_price * qty, unit_price, False


def calculate_ton_amount(total_rub: int) -> float:
    """Переводит рубли в USD по USDT_RATE, затем в TON по курсу 1 TON = 0.9 USD."""
    total_usd = total_rub / USDT_RATE
    return round(total_usd / TON_USD_PRICE, 2)


def parse_custom_order(raw_text: str) -> tuple[list[dict], list[str]]:
    """
    Парсит стандартные страны ('2 сша и 3 бангладеш хорошие') и кастомные страны с ценой:
    '2 германия (250)', '3 бразилия - 180р хорошие', '1 польша = 220'.
    """
    chunks = re.split(r"[\n,;+]+|\s+и\s+", raw_text.strip(), flags=re.IGNORECASE)
    parsed_items = []
    errors = []

    for chunk in chunks:
        part = chunk.strip()
        if not part:
            continue

        part_lower = part.lower()

        # 1. Ищем количество в начале строки (например "2 аккаунта ..." или "5 ...")
        qty_match = re.match(r"^(\d+)\s*(?:акк\w*|шт\.?)?\s*(.+)$", part, flags=re.IGNORECASE)
        if not qty_match:
            errors.append(f"«{part}» (укажите количество в начале, например: 2 Германия (250))")
            continue

        qty = int(qty_match.group(1))
        rest_text = qty_match.group(2).strip()
        if qty <= 0:
            errors.append(f"«{part}» (количество должно быть больше 0)")
            continue

        # 2. Проверяем тип аккаунта (хороший/с отлегой или рандом)
        is_aged = any(kw in part_lower for kw in AGED_KEYWORDS)
        acc_type = "aged" if is_aged else "rand"

        # 3. Проверяем, указана ли ручная цена в скобках, через '-', '=' или с 'р'/'руб'
        manual_price = None
        price_match = re.search(
            r"(?:\(\s*(\d+)\s*(?:р|руб\.?|₽)?\s*\)|[-=:]\s*(\d+)\s*(?:р|руб\.?|₽)?|\b(\d+)\s*(?:р|руб\.?|₽))",
            rest_text,
            flags=re.IGNORECASE,
        )
        if price_match:
            manual_price = int(next(g for g in price_match.groups() if g is not None))

        # 4. Ищем страну среди стандартных
        found_code = None
        for code, aliases in COUNTRY_ALIASES.items():
            if any(alias in part_lower for alias in aliases):
                found_code = code
                break

        if found_code:
            base_unit = manual_price if manual_price is not None else get_base_unit_price(found_code, acc_type)
            parsed_items.append({
                "code": found_code,
                "country": COUNTRIES[found_code]["name"],
                "acc_type": acc_type,
                "acc_type_short": ACC_TYPES[acc_type]["short"],
                "qty": qty,
                "base_unit": base_unit,
            })
        else:
            # Кастомная страна, которой нет в COUNTRIES — требуем ручную цену
            if manual_price is None:
                errors.append(
                    f"«{part}» (страны нет в списке — укажите цену за 1 шт., например: {qty} {rest_text} (250))"
                )
                continue

            # Вычищаем цену и служебные слова из названия страны
            clean_name = re.sub(
                r"(?:\(\s*\d+\s*(?:р|руб\.?|₽)?\s*\)|[-=:]\s*\d+\s*(?:р|руб\.?|₽)?|\b\d+\s*(?:р|руб\.?|₽))",
                "",
                rest_text,
                flags=re.IGNORECASE,
            )
            for kw in AGED_KEYWORDS + ["рандом", "обычн"]:
                clean_name = re.sub(rf"\b{kw}\w*", "", clean_name, flags=re.IGNORECASE)
            clean_name = re.sub(r"\s+", " ", clean_name).strip(" -.,()")

            if not clean_name:
                errors.append(f"«{part}» (не удалось определить название страны)")
                continue

            country_title = f"🌍 {clean_name[:1].upper() + clean_name[1:]}"
            parsed_items.append({
                "code": "custom",
                "country": country_title,
                "acc_type": acc_type,
                "acc_type_short": ACC_TYPES[acc_type]["short"],
                "qty": qty,
                "base_unit": manual_price,
            })

    return parsed_items, errors


def build_custom_invoice(target_user_id: int, items: list[dict]) -> dict:
    total_qty = sum(item["qty"] for item in items)
    is_wholesale = total_qty >= WHOLESALE_MIN_QTY

    total_price = 0
    detailed_items = []
    summary_parts = []

    for item in items:
        item_total, final_unit, _ = calculate_order_price(item["base_unit"], item["qty"], force_wholesale=is_wholesale)
        total_price += item_total
        detailed_items.append({
            **item,
            "final_unit": final_unit,
            "item_total": item_total,
        })
        summary_parts.append(f"{item['country']} ({item['acc_type_short']}) x{item['qty']}")

    return {
        "target_user_id": target_user_id,
        "items": detailed_items,
        "total_qty": total_qty,
        "total_price": total_price,
        "is_wholesale": is_wholesale,
        "country_summary": " + ".join(summary_parts),
        "acc_type_summary": "Сборный заказ" if len(detailed_items) > 1 else detailed_items[0]["acc_type_short"],
    }


# receipt generator (Pillow)

def _load_font(size: int, bold: bool = False):
    candidates = (
        ["arialbd.ttf", "segoeuib.ttf", "DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]
        if bold
        else ["arial.ttf", "segoeui.ttf", "DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]
    )
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _strip_emojis(text: str) -> str:
    cleaned = re.sub(r"[^\w\s\[\]\(\)\-\+\.,:/₽$%@#]", "", text)
    return re.sub(r"\s+", " ", cleaned).strip()


def generate_receipt_image(order_id: int, order: dict, date_str: str) -> BytesIO:
    width, height = 760, 860
    bg_color = (16, 19, 26)
    card_color = (25, 30, 41)
    border_color = (48, 56, 75)
    accent_color = (56, 189, 248)
    green_color = (34, 197, 94)
    text_main = (243, 244, 246)
    text_muted = (156, 163, 175)

    img = Image.new("RGB", (width, height), bg_color)
    draw = ImageDraw.Draw(img)

    margin = 36
    draw.rounded_rectangle(
        [margin, margin, width - margin, height - margin],
        radius=26,
        fill=card_color,
        outline=border_color,
        width=2,
    )

    font_brand = _load_font(34, bold=True)
    font_sub = _load_font(20, bold=False)
    font_badge = _load_font(20, bold=True)
    font_label = _load_font(22, bold=False)
    font_val = _load_font(22, bold=True)
    font_total_lbl = _load_font(26, bold=True)
    font_total_val = _load_font(34, bold=True)

    draw.text((70, 68), "SHIMMER SHOP", fill=accent_color, font=font_brand)
    draw.text((70, 112), "Электронный чек покупки", fill=text_muted, font=font_sub)

    badge_x1, badge_y1, badge_x2, badge_y2 = 525, 72, 690, 118
    draw.rounded_rectangle([badge_x1, badge_y1, badge_x2, badge_y2], radius=12, fill=(20, 65, 42), outline=green_color, width=2)
    draw.text((548, 83), "ОПЛАЧЕНО", fill=green_color, font=font_badge)

    y = 158
    for x in range(70, width - 70, 16):
        draw.line([(x, y), (x + 8, y)], fill=border_color, width=2)

    country_clean = _strip_emojis(order.get("country", "Не указано"))
    if len(country_clean) > 28:
        country_clean = country_clean[:25] + "..."
    acc_type_clean = _strip_emojis(order.get("acc_type", "Стандарт"))
    pay_clean = _strip_emojis(order.get("pay_info", ""))
    buyer_clean = _strip_emojis(order.get("buyer_name", "Покупатель"))[:26]
    is_wholesale = order.get("is_wholesale", False)
    opt_text = f"Да (-{WHOLESALE_DISCOUNT}%)" if is_wholesale else "Нет (розница)"

    rows = [
        ("Номер чека:", f"#{order_id}"),
        ("Дата и время:", date_str),
        ("Покупатель:", buyer_clean),
        ("Товар / Страна:", country_clean),
        ("Категория:", acc_type_clean),
        ("Количество:", f"{order.get('qty', 1)} шт."),
        ("Оптовая скидка:", opt_text),
        ("Способ оплаты:", pay_clean[:30]),
    ]

    y = 192
    for label, val in rows:
        draw.text((70, y), label, fill=text_muted, font=font_label)
        bbox = draw.textbbox((0, 0), val, font=font_val)
        val_w = bbox[2] - bbox[0]
        val_color = green_color if (label == "Оптовая скидка:" and is_wholesale) else text_main
        draw.text((width - 70 - val_w, y), val, fill=val_color, font=font_val)
        y += 54

    y += 14
    for x in range(70, width - 70, 16):
        draw.line([(x, y), (x + 8, y)], fill=border_color, width=2)

    y += 32
    draw.text((70, y + 6), "ИТОГО ОПЛАЧЕНО:", fill=text_main, font=font_total_lbl)
    total_str = f"{order.get('price', 0)} RUB"
    bbox = draw.textbbox((0, 0), total_str, font=font_total_val)
    total_w = bbox[2] - bbox[0]
    draw.text((width - 70 - total_w, y), total_str, fill=accent_color, font=font_total_val)

    draw.text((70, height - 92), "Спасибо за покупку! Поддержка: @" + ADMIN_USERNAME, fill=text_muted, font=font_sub)

    buf = BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return buf


# clv

def get_main_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🛒 Выбор аккаунтов")],
            [KeyboardButton(text="👤 Профиль"), KeyboardButton(text="📜 История покупок")],
            [KeyboardButton(text="🤝 Рефералка"), KeyboardButton(text="⭐ Отзывы")],
            [KeyboardButton(text="📋 Правила"), KeyboardButton(text="🆘 Поддержка")],
        ],
        resize_keyboard=True,
    )


def get_countries_kb() -> InlineKeyboardMarkup:
    buttons = []
    row = []
    for code, data in COUNTRIES.items():
        btn_text = f"{data['name']} — от {data['price']}₽"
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


def get_acc_type_kb(country_code: str) -> InlineKeyboardMarkup:
    base_price = COUNTRIES[country_code]["price"]
    aged_price = base_price + ACC_TYPES["aged"]["markup"]
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"🛡 С отлегой и без СБ — {aged_price} ₽/шт.",
                    callback_data=f"type_{country_code}_aged",
                )
            ],
            [
                InlineKeyboardButton(
                    text=f"🎲 Рандом (дешёвый) — {base_price} ₽/шт.",
                    callback_data=f"type_{country_code}_rand",
                )
            ],
            [InlineKeyboardButton(text="⬅️ Назад к странам", callback_data="back_to_countries")],
        ]
    )


def get_payment_method_kb(
    country_code: str, acc_type: str, qty: int, user_balance: float, total_price: int
) -> InlineKeyboardMarkup:
    buttons = []

    if user_balance >= total_price:
        buttons.append(
            [
                InlineKeyboardButton(
                    text=f"🎁 Оплатить бонусами (Баланс: {user_balance:.0f} ₽)",
                    callback_data=f"pay_bonus_{country_code}_{acc_type}_{qty}",
                )
            ]
        )
    buttons.extend([
        [
            InlineKeyboardButton(
                text="💎 Crypto (USDT / TON (Gram))",
                callback_data=f"crypto_menu_{country_code}_{acc_type}_{qty}",
            )
        ],
        [
            InlineKeyboardButton(
                text="💳 Банковская карта (РФ)",
                callback_data=f"pay_card_{country_code}_{acc_type}_{qty}",
            )
        ],
        [
            InlineKeyboardButton(
                text="⬅️ Изменить количество",
                callback_data=f"type_{country_code}_{acc_type}",
            )
        ],
    ])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def get_custom_payment_method_kb(inv_id: int, user_balance: float, total_price: int) -> InlineKeyboardMarkup:
    buttons = []
    if user_balance >= total_price:
        buttons.append(
            [
                InlineKeyboardButton(
                    text=f"🎁 Оплатить бонусами (Баланс: {user_balance:.0f} ₽)",
                    callback_data=f"cpay_bonus_{inv_id}",
                )
            ]
        )
    buttons.extend([
        [InlineKeyboardButton(text="💎 Crypto (USDT / TON (Gram))", callback_data=f"ccrypto_{inv_id}")],
        [InlineKeyboardButton(text="💳 Банковская карта (РФ)", callback_data=f"cpay_card_{inv_id}")],
    ])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def get_crypto_network_kb(country_code: str, acc_type: str, qty: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="💵 USDT (BEP-20)", callback_data=f"pay_usdt_{country_code}_{acc_type}_{qty}")],
            [InlineKeyboardButton(text="💎 TON (Gram)", callback_data=f"pay_ton_{country_code}_{acc_type}_{qty}")],
            [InlineKeyboardButton(text="⬅️ Назад к способам оплаты", callback_data=f"qty_{country_code}_{acc_type}_{qty}")],
        ]
    )


def get_custom_crypto_network_kb(inv_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="💵 USDT (BEP-20)", callback_data=f"cpay_usdt_{inv_id}")],
            [InlineKeyboardButton(text="💎 TON (Gram)", callback_data=f"cpay_ton_{inv_id}")],
            [InlineKeyboardButton(text="⬅️ Назад к способам оплаты", callback_data=f"cback_{inv_id}")],
        ]
    )


def get_confirm_pay_kb(country_code: str, acc_type: str, qty: int, method: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✅ Я оплатил", callback_data=f"paid_{method}_{country_code}_{acc_type}_{qty}")],
            [InlineKeyboardButton(text="❌ Отмена", callback_data="back_to_countries")],
        ]
    )


def get_custom_confirm_pay_kb(inv_id: int, method: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✅ Я оплатил", callback_data=f"cpaid_{method}_{inv_id}")],
            [InlineKeyboardButton(text="⬅️ Назад к способам оплаты", callback_data=f"cback_{inv_id}")],
        ]
    )


# admin /make command

@dp.message(Command("make"))
async def cmd_make_order(message: types.Message, command: CommandObject, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        return

    args = command.args.strip() if command.args else ""
    if not args.isdigit():
        await message.answer(
            "⚠️ Укажите цифровой ID покупателя после команды.\n"
            "Пример: <code>/make 123456789</code>",
            parse_mode="HTML",
        )
        return

    target_user_id = int(args)
    await state.set_state(OrderStates.waiting_for_make_items)
    await state.update_data(target_user_id=target_user_id)

    cancel_kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="❌ Отменить создание счёта", callback_data="cancel_make")]]
    )

    await message.answer(
        f"🛠 <b>Создание индивидуального заказа для пользователя</b> <code>{target_user_id}</code>\n\n"
        "✍️ Напишите список аккаунтов, которые хотите выставить пользователю:\n"
        "• Для стран из списка цена подтянется сама (по умолчанию «Рандом», добавьте «хороший» или «с отлегой» для категории с отлегой).\n"
        "• <b>Если страны нет в списке</b> — просто напишите её цену за 1 шт. в скобках или через тире.\n\n"
        "📌 <b>Примеры:</b>\n"
        "• <code>2 аккаунта сша и 3 аккаунта бангладеш</code>\n"
        "• <code>2 Германия (250) и 3 Бангладеш хорошие</code>\n"
        "• <code>5 Бразилия - 180р с отлегой</code>\n\n"
        f"🔥 <i>Если общее количество от {WHOLESALE_MIN_QTY} шт. — оптовая скидка {WHOLESALE_DISCOUNT}% применится на весь заказ!</i>",
        reply_markup=cancel_kb,
        parse_mode="HTML",
    )


@dp.callback_query(F.data == "cancel_make")
async def cancel_make_order(callback: types.CallbackQuery, state: FSMContext):
    if callback.from_user.id != ADMIN_ID:
        return
    await state.clear()
    await callback.message.edit_text("❌ Создание индивидуального счёта отменено.")


@dp.message(OrderStates.waiting_for_make_items)
async def process_make_items(message: types.Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        return

    raw_text = message.text or ""
    parsed_items, errors = parse_custom_order(raw_text)

    if errors or not parsed_items:
        err_list = "\n".join(f"• {e}" for e in errors) if errors else "• Пустой список"
        await message.answer(
            f"⚠️ <b>Не удалось распознать часть списка:</b>\n{err_list}\n\n"
            "Примеры правильного ввода:\n"
            "• <code>2 аккаунта сша и 3 аккаунта бангладеш</code>\n"
            "• <code>2 Германия (250) и 3 Польша - 210р хорошие</code>",
            parse_mode="HTML",
        )
        return

    data = await state.get_data()
    target_user_id = data["target_user_id"]
    await state.clear()

    global invoice_counter
    invoice_counter += 1
    inv_id = invoice_counter

    invoice = build_custom_invoice(target_user_id, parsed_items)
    custom_invoices[inv_id] = invoice

    buyer_data = get_user(target_user_id)

    items_lines = []
    for idx, it in enumerate(invoice["items"], 1):
        items_lines.append(
            f"{idx}. <b>{it['country']}</b> — <i>{it['acc_type_short']}</i> • <b>{it['qty']} шт.</b> "
            f"({it['final_unit']} ₽/шт. = {it['item_total']} ₽)"
        )
    items_block = "\n".join(items_lines)

    opt_note = (
        f"\n🔥 <b>Применена оптовая скидка {WHOLESALE_DISCOUNT}%</b> (общее кол-во: {invoice['total_qty']} шт.)"
        if invoice["is_wholesale"]
        else f"\n📦 Всего аккаунтов: <b>{invoice['total_qty']} шт.</b>"
    )
    balance_note = (
        f"\n🎁 Ваш бонусный баланс: <b>{buyer_data['balance']:.2f} ₽</b>"
        if buyer_data["balance"] > 0
        else ""
    )

    buyer_text = (
        f"📩 <b>Вам прислали индивидуальный список товаров (Счёт #{inv_id}):</b>\n\n"
        f"{items_block}\n"
        f"{opt_note}\n"
        f"💰 <b>Итого к оплате: {invoice['total_price']} ₽</b>{balance_note}\n\n"
        "Выберите удобный способ оплаты ниже 👇"
    )

    try:
        await bot.send_message(
            target_user_id,
            buyer_text,
            reply_markup=get_custom_payment_method_kb(inv_id, buyer_data["balance"], invoice["total_price"]),
            parse_mode="HTML",
        )
        await message.answer(
            f"✅ <b>Счёт #{inv_id} успешно отправлен пользователю</b> <code>{target_user_id}</code>!\n\n"
            f"{items_block}\n"
            f"{opt_note}\n"
            f"💰 Сумма: <b>{invoice['total_price']} ₽</b>",
            parse_mode="HTML",
        )
    except Exception as e:
        custom_invoices.pop(inv_id, None)
        await message.answer(
            f"❌ <b>Не удалось отправить сообщение пользователю</b> <code>{target_user_id}</code>.\n"
            f"Причина: пользователь не запускал бота или заблокировал его.\n<code>{e}</code>",
            parse_mode="HTML",
        )


# custom invoice payment callbacks

@dp.callback_query(F.data.startswith("cback_"))
async def custom_back_to_methods(callback: types.CallbackQuery):
    inv_id = int(callback.data.split("_")[1])
    invoice = custom_invoices.get(inv_id)
    if not invoice:
        await callback.answer("❌ Срок действия этого счёта истёк.", show_alert=True)
        return

    buyer_data = get_user(callback.from_user.id)
    items_lines = [
        f"{idx}. <b>{it['country']}</b> — <i>{it['acc_type_short']}</i> • <b>{it['qty']} шт.</b> ({it['item_total']} ₽)"
        for idx, it in enumerate(invoice["items"], 1)
    ]
    opt_note = f"\n🔥 <b>Оптовая скидка {WHOLESALE_DISCOUNT}%</b>" if invoice["is_wholesale"] else ""

    await callback.message.edit_text(
        f"📩 <b>Индивидуальный заказ (Счёт #{inv_id}):</b>\n\n"
        + "\n".join(items_lines)
        + f"\n{opt_note}\n💰 <b>Итого к оплате: {invoice['total_price']} ₽</b>\n\n"
        "Выберите удобный способ оплаты:",
        reply_markup=get_custom_payment_method_kb(inv_id, buyer_data["balance"], invoice["total_price"]),
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("ccrypto_"))
async def custom_crypto_menu(callback: types.CallbackQuery):
    inv_id = int(callback.data.split("_")[1])
    invoice = custom_invoices.get(inv_id)
    if not invoice:
        await callback.answer("❌ Срок действия этого счёта истёк.", show_alert=True)
        return

    await callback.message.edit_text(
        f"💎 <b>Оплата криптовалютой (Счёт #{inv_id})</b>\n\n"
        f"📦 Позиций: <b>{invoice['total_qty']} шт.</b>\n"
        f"💰 Сумма: <b>{invoice['total_price']} ₽</b>\n\n"
        "Выберите монету / сеть для перевода:",
        reply_markup=get_custom_crypto_network_kb(inv_id),
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("cpay_"))
async def custom_pay_method(callback: types.CallbackQuery):
    global order_counter
    _, method, inv_id_str = callback.data.split("_")
    inv_id = int(inv_id_str)
    invoice = custom_invoices.get(inv_id)
    if not invoice:
        await callback.answer("❌ Срок действия этого счёта истёк.", show_alert=True)
        return

    user = callback.from_user
    total_price = invoice["total_price"]

    if method == "bonus":
        user_data = get_user(user.id)
        if user_data["balance"] < total_price:
            await callback.answer("❌ Недостаточно бонусов на балансе!", show_alert=True)
            return

        custom_invoices.pop(inv_id, None)
        user_data["balance"] = round(user_data["balance"] - total_price, 2)
        save_db(db)

        order_counter += 1
        order_id = order_counter
        opt_tag = " [ОПТ -10%]" if invoice["is_wholesale"] else ""
        pay_info = f"Бонусы ({total_price} ₽){opt_tag}"

        pending_orders[order_id] = {
            "buyer_id": user.id,
            "buyer_name": user.full_name,
            "buyer_username": f"@{user.username}" if user.username else "без юзернейма",
            "country": invoice["country_summary"],
            "acc_type": invoice["acc_type_summary"],
            "qty": invoice["total_qty"],
            "price": total_price,
            "is_wholesale": invoice["is_wholesale"],
            "is_bonus": True,
            "pay_info": pay_info,
        }

        await callback.message.delete()
        await callback.message.answer(
            f"✅ <b>Оплата бонусами прошла успешно!</b> (Списано {total_price} ₽ за {invoice['total_qty']} шт.)\n\n"
            "⏳ <b>Ваш заказ в обработке, ожидайте когда к вам подключится оператор!</b> 🔄",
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
            f"🚨 <b>НОВЫЙ ЗАКАЗ #{order_id} (ПО СЧЁТУ #{inv_id} • БОНУСЫ)</b>\n\n"
            f"👤 Покупатель: {user.full_name} ({pending_orders[order_id]['buyer_username']})\n"
            f"🆔 ID: <code>{user.id}</code>\n"
            f"📦 Состав: <b>{invoice['country_summary']}</b> (всего {invoice['total_qty']} шт.)\n"
            f"💳 Оплата: <b>{pay_info}</b>",
            reply_markup=admin_kb,
            parse_mode="HTML",
        )
        return

    await callback.message.delete()

    if method == "usdt":
        usdt_amount = round(total_price / USDT_RATE, 2)
        caption = (
            f"💵 <b>Оплата Crypto (USDT BEP-20) — Счёт #{inv_id}</b>\n\n"
            f"📦 Состав: <b>{invoice['country_summary']}</b>\n"
            f"💰 Сумма к переводу: <code>{usdt_amount}</code> <b>USDT</b> (≈ {total_price} ₽)\n"
            f"🌐 Сеть: <b>BNB Smart Chain (BEP-20)</b>\n\n"
            f"📋 Адрес кошелька (нажмите, чтобы скопировать):\n"
            f"<code>{CRYPTO_ADDRESS}</code>\n\n"
            "⚠️ <i>После перевода нажмите кнопку «Я оплатил» ниже.</i>"
        )
        await callback.message.answer_photo(
            photo=FSInputFile(CRYPTO_QR_PATH),
            caption=caption,
            reply_markup=get_custom_confirm_pay_kb(inv_id, "usdt"),
            parse_mode="HTML",
        )

    elif method == "ton":
        ton_amount = calculate_ton_amount(total_price)
        caption = (
            f"💎 <b>Оплата Crypto (TON (Gram)) — Счёт #{inv_id}</b>\n\n"
            f"📦 Состав: <b>{invoice['country_summary']}</b>\n"
            f"💰 Сумма к переводу: <code>{ton_amount}</code> <b>TON</b> (≈ {total_price} ₽ | курс 1 TON = {TON_USD_PRICE}$)\n"
            f"🌐 Сеть: <b>The Open Network (TON)</b>\n\n"
            f"📋 Адрес кошелька (нажмите, чтобы скопировать):\n"
            f"<code>{TON_ADDRESS}</code>\n\n"
            "⚠️ <i>После перевода нажмите кнопку «Я оплатил» ниже.</i>"
        )
        await callback.message.answer_photo(
            photo=FSInputFile(TON_QR_PATH),
            caption=caption,
            reply_markup=get_custom_confirm_pay_kb(inv_id, "ton"),
            parse_mode="HTML",
        )

    elif method == "card":
        caption = (
            f"💳 <b>Оплата по банковской карте — Счёт #{inv_id}</b>\n\n"
            f"📦 Состав: <b>{invoice['country_summary']}</b>\n"
            f"💰 Сумма к переводу: <code>{total_price}</code> <b>₽</b>\n\n"
            f"🏦 Банк получателя: <b>Т-Банк (Тинькофф) — переводить строго на него, чтобы не перепутать!</b>\n"
            f"🔢 Номер карты (нажмите, чтобы скопировать):\n"
            f"<code>{CARD_NUMBER}</code>\n\n"
            "⚠️ <i>После перевода нажмите кнопку «Я оплатил» ниже.</i>"
        )
        await callback.message.answer_photo(
            photo=FSInputFile(TBANK_IMG_PATH),
            caption=caption,
            reply_markup=get_custom_confirm_pay_kb(inv_id, "card"),
            parse_mode="HTML",
        )


@dp.callback_query(F.data.startswith("cpaid_"))
async def custom_confirm_payment(callback: types.CallbackQuery):
    global order_counter
    _, method, inv_id_str = callback.data.split("_")
    inv_id = int(inv_id_str)
    invoice = custom_invoices.pop(inv_id, None)
    if not invoice:
        await callback.answer("❌ Этот счёт уже оплачен или недействителен.", show_alert=True)
        return

    user = callback.from_user
    total_price = invoice["total_price"]

    order_counter += 1
    order_id = order_counter

    if method == "usdt":
        usdt_amount = round(total_price / USDT_RATE, 2)
        pay_info = f"USDT BEP-20 ({usdt_amount} USDT)"
    elif method == "ton":
        ton_amount = calculate_ton_amount(total_price)
        pay_info = f"TON (Gram) ({ton_amount} TON)"
    else:
        pay_info = f"Карта Т-Банк ({total_price} ₽)"

    pending_orders[order_id] = {
        "buyer_id": user.id,
        "buyer_name": user.full_name,
        "buyer_username": f"@{user.username}" if user.username else "без юзернейма",
        "country": invoice["country_summary"],
        "acc_type": invoice["acc_type_summary"],
        "qty": invoice["total_qty"],
        "price": total_price,
        "is_wholesale": invoice["is_wholesale"],
        "is_bonus": False,
        "pay_info": pay_info,
    }

    await callback.message.delete()
    await callback.message.answer(
        "⏳ <b>Ваш платеж в обработке, ожидайте когда к вам подключится оператор!</b> 🔄\n\n"
        "<i>Как только оплата подтвердится, оператор напишет вам прямо в этот чат и выдаст аккаунты.</i>",
        parse_mode="HTML",
    )

    opt_tag = " [ОПТ -10%]" if invoice["is_wholesale"] else ""
    admin_kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="💬 Подключиться к покупателю", callback_data=f"connect_{order_id}")],
            [InlineKeyboardButton(text="❌ Отклонить оплату", callback_data=f"reject_{order_id}")],
        ]
    )
    await bot.send_message(
        ADMIN_ID,
        f"🚨 <b>НОВЫЙ ЗАКАЗ #{order_id} (ПО СЧЁТУ #{inv_id})</b>\n\n"
        f"👤 Покупатель: {user.full_name} ({pending_orders[order_id]['buyer_username']})\n"
        f"🆔 ID: <code>{user.id}</code>\n"
        f"📦 Состав: <b>{invoice['country_summary']}</b> (всего {invoice['total_qty']} шт.){opt_tag}\n"
        f"💳 Оплата: <b>{pay_info}</b>",
        reply_markup=admin_kb,
        parse_mode="HTML",
    )


# head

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
async def show_countries(message: types.Message, state: FSMContext):
    await state.clear()
    get_user(message.from_user.id)
    await message.answer(
        "🌍 <b>Выберите страну аккаунта:</b>\n"
        "🔥 — <i>самые ходовые позиции по сниженной цене</i>\n"
        f"📦 <i>Опт от {WHOLESALE_MIN_QTY} шт. — скидка {WHOLESALE_DISCOUNT}% на каждый аккаунт!</i>",
        reply_markup=get_countries_kb(),
        parse_mode="HTML",
    )


@dp.callback_query(F.data == "back_to_countries")
async def back_to_countries(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.message.delete()
    await callback.message.answer(
        "🌍 <b>Выберите страну аккаунта:</b>\n"
        f"📦 <i>Опт от {WHOLESALE_MIN_QTY} шт. — скидка {WHOLESALE_DISCOUNT}% на каждый аккаунт!</i>",
        reply_markup=get_countries_kb(),
        parse_mode="HTML",
    )


@dp.message(F.text == "📜 История покупок")
async def purchase_history_btn(message: types.Message, state: FSMContext):
    await state.clear()
    user_data = get_user(message.from_user.id)
    history = user_data.get("history", [])

    if not history:
        await message.answer(
            "📭 <b>У вас пока нет завершённых покупок.</b>\n"
            "Нажмите «🛒 Выбор аккаунтов», чтобы оформить первый заказ!",
            parse_mode="HTML",
        )
        return

    lines = ["📜 <b>Ваша история покупок (последние 10):</b>\n"]
    for item in reversed(history[-10:]):
        opt_str = f" (опт -{WHOLESALE_DISCOUNT}%)" if item.get("is_wholesale") else ""
        lines.append(
            f"🧾 <b>Чек #{item['order_id']}</b> | <i>{item['date']}</i>\n"
            f"├ Товар: <b>{item['country']}</b> ({item['acc_type']}) — <b>{item['qty']} шт.</b>{opt_str}\n"
            f"└ Сумма: <b>{item['price']} ₽</b> • {item['pay_info']}\n"
        )

    await message.answer("\n".join(lines), parse_mode="HTML")


@dp.message(F.text == "🤝 Рефералка")
async def referral_btn(message: types.Message, state: FSMContext):
    await state.clear()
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
async def profile_btn(message: types.Message, state: FSMContext):
    await state.clear()
    user_data = get_user(message.from_user.id)
    await message.answer(
        f"👤 <b>Ваш профиль:</b>\n\n"
        f"🆔 ID: <code>{message.from_user.id}</code>\n"
        f"🎁 Бонусный баланс: <b>{user_data['balance']:.2f} ₽</b>\n"
        f"📦 Куплено аккаунтов: <b>{user_data['orders']}</b>\n"
        f"🧾 Завершенных заказов: <b>{len(user_data.get('history', []))}</b>\n"
        f"👥 Приглашено друзей: <b>{len(user_data['referrals'])}</b>",
        parse_mode="HTML",
    )


@dp.message(F.text == "🆘 Поддержка")
async def support_btn(message: types.Message, state: FSMContext):
    await state.clear()
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="👨‍💻 Написать оператору", url=f"https://t.me/{ADMIN_USERNAME}")]]
    )
    await message.answer(
        "По любым вопросам, опту или проблемам со входом пиши напрямую администратору:",
        reply_markup=kb,
    )


@dp.message(F.text.in_({"📋 Правила", "📜 Правила"}))
async def rules_btn(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "📋 <b>Правила и гарантии:</b>\n\n"
        "1. Выдача аккаунта происходит через оператора (номер + код входа).\n"
        "2. Гарантия действует на момент получения кода и успешного входа в аккаунт.\n"
        "3. Используйте качественные прокси/VPN под страну аккаунта, чтобы избежать спамблока или вылета сессии.\n"
        "4. После передачи кода возврат средств не производится.",
        parse_mode="HTML",
    )


@dp.message(F.text == "⭐ Отзывы")
async def reviews_btn(message: types.Message, state: FSMContext):
    await state.clear()
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="📢 Перейти к отзывам", url=REVIEWS_CHANNEL_URL)]]
    )
    await message.answer("Проверить отзывы наших клиентов можно по кнопке ниже:", reply_markup=kb)


# type, quantity & pay

@dp.callback_query(F.data.startswith("country_"))
async def select_acc_type(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    code = callback.data.split("_")[1]
    country = COUNTRIES[code]

    await callback.message.edit_text(
        f"🏳️ Страна: <b>{country['name']}</b>\n\n"
        "Выберите категорию аккаунта:\n"
        "• <b>🛡 С отлегой и без спамблока</b> — прогретые аккаунты, готовые к работе\n"
        "• <b>🎲 Рандом (дешёвый)</b> — бюджетный вариант без гарантии отлеги",
        reply_markup=get_acc_type_kb(code),
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("type_"))
async def ask_quantity(callback: types.CallbackQuery, state: FSMContext):
    _, code, acc_type = callback.data.split("_")
    country = COUNTRIES[code]
    unit_price = get_base_unit_price(code, acc_type)
    wholesale_unit = round(unit_price * (1 - WHOLESALE_DISCOUNT / 100))

    await state.set_state(OrderStates.waiting_for_quantity)
    await state.update_data(country_code=code, acc_type=acc_type)

    back_kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="⬅️ Назад к выбору типа", callback_data=f"country_{code}")]]
    )

    await callback.message.edit_text(
        f"🏳️ Страна: <b>{country['name']}</b>\n"
        f"📌 Тип: <b>{ACC_TYPES[acc_type]['label']}</b>\n"
        f"💵 Обычная цена: <b>{unit_price} ₽</b> / шт.\n"
        f"🔥 <b>Опт от {WHOLESALE_MIN_QTY} шт.: {wholesale_unit} ₽ / шт. (скидка {WHOLESALE_DISCOUNT}%)</b>\n\n"
        "✍️ <b>Введите нужное количество аккаунтов числом</b> (например: <code>1</code> или <code>5</code>):",
        reply_markup=back_kb,
        parse_mode="HTML",
    )


@dp.message(OrderStates.waiting_for_quantity)
async def process_quantity_input(message: types.Message, state: FSMContext):
    text = message.text.strip() if message.text else ""
    if not text.isdigit() or int(text) <= 0:
        await message.answer(
            "⚠️ Введите целое положительное число (например: <code>1</code>, <code>3</code> или <code>5</code>):",
            parse_mode="HTML",
        )
        return

    qty = int(text)
    if qty > 1000:
        await message.answer("⚠️ Для заказа больше 1000 шт. напишите напрямую в поддержку.")
        return

    data = await state.get_data()
    code = data["country_code"]
    acc_type = data["acc_type"]
    await state.clear()

    country = COUNTRIES[code]
    base_unit = get_base_unit_price(code, acc_type)
    total_price, final_unit, is_wholesale = calculate_order_price(base_unit, qty)
    user_data = get_user(message.from_user.id)

    discount_note = (
        f"\n🔥 <b>Применена оптовая скидка {WHOLESALE_DISCOUNT}%!</b> ({final_unit} ₽ / шт.)"
        if is_wholesale
        else f"\n💡 <i>При заказе от {WHOLESALE_MIN_QTY} шт. действует скидка {WHOLESALE_DISCOUNT}% на каждый аккаунт</i>"
    )
    balance_note = (
        f"\n🎁 Ваш бонусный баланс: <b>{user_data['balance']:.2f} ₽</b>"
        if user_data["balance"] > 0
        else ""
    )

    await message.answer(
        f"🏳️ Страна: <b>{country['name']}</b>\n"
        f"📌 Тип: <b>{ACC_TYPES[acc_type]['label']}</b>\n"
        f"📦 Количество: <b>{qty} шт.</b>{discount_note}\n"
        f"💰 К оплате: <b>{total_price} ₽</b>{balance_note}\n\n"
        "Выберите удобный способ оплаты:",
        reply_markup=get_payment_method_kb(code, acc_type, qty, user_data["balance"], total_price),
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("qty_"))
async def select_payment_method_back(callback: types.CallbackQuery):
    _, code, acc_type, qty_str = callback.data.split("_")
    qty = int(qty_str)
    country = COUNTRIES[code]
    base_unit = get_base_unit_price(code, acc_type)
    total_price, final_unit, is_wholesale = calculate_order_price(base_unit, qty)
    user_data = get_user(callback.from_user.id)

    discount_note = (
        f"\n🔥 <b>Применена оптовая скидка {WHOLESALE_DISCOUNT}%!</b> ({final_unit} ₽ / шт.)"
        if is_wholesale
        else ""
    )
    balance_note = (
        f"\n🎁 Ваш бонусный баланс: <b>{user_data['balance']:.2f} ₽</b>"
        if user_data["balance"] > 0
        else ""
    )

    await callback.message.edit_text(
        f"🏳️ Страна: <b>{country['name']}</b>\n"
        f"📌 Тип: <b>{ACC_TYPES[acc_type]['label']}</b>\n"
        f"📦 Количество: <b>{qty} шт.</b>{discount_note}\n"
        f"💰 К оплате: <b>{total_price} ₽</b>{balance_note}\n\n"
        "Выберите удобный способ оплаты:",
        reply_markup=get_payment_method_kb(code, acc_type, qty, user_data["balance"], total_price),
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("crypto_menu_"))
async def select_crypto_network(callback: types.CallbackQuery):
    _, _, code, acc_type, qty_str = callback.data.split("_")
    qty = int(qty_str)
    country = COUNTRIES[code]
    base_unit = get_base_unit_price(code, acc_type)
    total_price, _, _ = calculate_order_price(base_unit, qty)

    await callback.message.edit_text(
        f"💎 <b>Оплата криптовалютой</b>\n\n"
        f"🏳️ Товар: <b>{country['name']}</b> | {ACC_TYPES[acc_type]['short']} ({qty} шт.)\n"
        f"💰 Сумма: <b>{total_price} ₽</b>\n\n"
        "Выберите монету / сеть для перевода:",
        reply_markup=get_crypto_network_kb(code, acc_type, qty),
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("pay_bonus_"))
async def pay_with_bonus(callback: types.CallbackQuery):
    global order_counter
    _, _, code, acc_type, qty_str = callback.data.split("_")
    qty = int(qty_str)
    country = COUNTRIES[code]
    base_unit = get_base_unit_price(code, acc_type)
    total_price, _, is_wholesale = calculate_order_price(base_unit, qty)
    user = callback.from_user
    user_data = get_user(user.id)

    if user_data["balance"] < total_price:
        await callback.answer("❌ Недостаточно бонусов на балансе!", show_alert=True)
        return

    user_data["balance"] = round(user_data["balance"] - total_price, 2)
    save_db(db)

    order_counter += 1
    order_id = order_counter
    opt_tag = " [ОПТ -10%]" if is_wholesale else ""
    pay_info = f"Бонусы ({total_price} ₽){opt_tag}"

    pending_orders[order_id] = {
        "buyer_id": user.id,
        "buyer_name": user.full_name,
        "buyer_username": f"@{user.username}" if user.username else "без юзернейма",
        "country": country["name"],
        "acc_type": ACC_TYPES[acc_type]["short"],
        "qty": qty,
        "price": total_price,
        "is_wholesale": is_wholesale,
        "is_bonus": True,
        "pay_info": pay_info,
    }

    await callback.message.delete()
    await callback.message.answer(
        f"✅ <b>Оплата бонусами прошла успешно!</b> (Списано {total_price} ₽ за {qty} шт.)\n\n"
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
        f"🏳️ Товар: <b>{country['name']} ({ACC_TYPES[acc_type]['short']}) — {qty} шт.</b>\n"
        f"💳 Оплата: <b>{pay_info}</b>",
        reply_markup=admin_kb,
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("pay_usdt_"))
async def pay_usdt(callback: types.CallbackQuery):
    _, _, code, acc_type, qty_str = callback.data.split("_")
    qty = int(qty_str)
    country = COUNTRIES[code]
    base_unit = get_base_unit_price(code, acc_type)
    total_price, _, _ = calculate_order_price(base_unit, qty)
    usdt_amount = round(total_price / USDT_RATE, 2)

    caption = (
        f"💵 <b>Оплата Crypto (USDT BEP-20)</b>\n\n"
        f"🏳️ Товар: <b>{country['name']}</b> | {ACC_TYPES[acc_type]['short']} ({qty} шт.)\n"
        f"💰 Сумма к переводу: <code>{usdt_amount}</code> <b>USDT</b> (≈ {total_price} ₽)\n"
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
        reply_markup=get_confirm_pay_kb(code, acc_type, qty, "usdt"),
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("pay_ton_"))
async def pay_ton(callback: types.CallbackQuery):
    _, _, code, acc_type, qty_str = callback.data.split("_")
    qty = int(qty_str)
    country = COUNTRIES[code]
    base_unit = get_base_unit_price(code, acc_type)
    total_price, _, _ = calculate_order_price(base_unit, qty)
    ton_amount = calculate_ton_amount(total_price)

    caption = (
        f"💎 <b>Оплата Crypto (TON (Gram))</b>\n\n"
        f"🏳️ Товар: <b>{country['name']}</b> | {ACC_TYPES[acc_type]['short']} ({qty} шт.)\n"
        f"💰 Сумма к переводу: <code>{ton_amount}</code> <b>TON</b> (≈ {total_price} ₽ | курс 1 TON = {TON_USD_PRICE}$)\n"
        f"🌐 Сеть: <b>The Open Network (TON)</b>\n\n"
        f"📋 Адрес кошелька (нажмите, чтобы скопировать):\n"
        f"<code>{TON_ADDRESS}</code>\n\n"
        "⚠️ <i>После перевода нажмите кнопку «Я оплатил» ниже.</i>"
    )

    await callback.message.delete()
    photo = FSInputFile(TON_QR_PATH)
    await callback.message.answer_photo(
        photo=photo,
        caption=caption,
        reply_markup=get_confirm_pay_kb(code, acc_type, qty, "ton"),
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("pay_card_"))
async def pay_card(callback: types.CallbackQuery):
    _, _, code, acc_type, qty_str = callback.data.split("_")
    qty = int(qty_str)
    country = COUNTRIES[code]
    base_unit = get_base_unit_price(code, acc_type)
    total_price, _, _ = calculate_order_price(base_unit, qty)

    caption = (
        f"💳 <b>Оплата по банковской карте</b>\n\n"
        f"🏳️ Товар: <b>{country['name']}</b> | {ACC_TYPES[acc_type]['short']} ({qty} шт.)\n"
        f"💰 Сумма к переводу: <code>{total_price}</code> <b>₽</b>\n\n"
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
        reply_markup=get_confirm_pay_kb(code, acc_type, qty, "card"),
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("paid_"))
async def confirm_payment(callback: types.CallbackQuery):
    global order_counter
    _, method, code, acc_type, qty_str = callback.data.split("_")
    qty = int(qty_str)
    country = COUNTRIES[code]
    base_unit = get_base_unit_price(code, acc_type)
    total_price, _, is_wholesale = calculate_order_price(base_unit, qty)
    user = callback.from_user

    order_counter += 1
    order_id = order_counter

    if method == "usdt":
        usdt_amount = round(total_price / USDT_RATE, 2)
        pay_info = f"USDT BEP-20 ({usdt_amount} USDT)"
    elif method == "ton":
        ton_amount = calculate_ton_amount(total_price)
        pay_info = f"TON (Gram) ({ton_amount} TON)"
    else:
        pay_info = f"Карта Т-Банк ({total_price} ₽)"

    pending_orders[order_id] = {
        "buyer_id": user.id,
        "buyer_name": user.full_name,
        "buyer_username": f"@{user.username}" if user.username else "без юзернейма",
        "country": country["name"],
        "acc_type": ACC_TYPES[acc_type]["short"],
        "qty": qty,
        "price": total_price,
        "is_wholesale": is_wholesale,
        "is_bonus": False,
        "pay_info": pay_info,
    }

    await callback.message.delete()
    await callback.message.answer(
        "⏳ <b>Ваш платеж в обработке, ожидайте когда к вам подключится оператор!</b> 🔄\n\n"
        "<i>Как только оплата подтвердится, оператор напишет вам прямо в этот чат и выдаст номер + код для входа.</i>",
        parse_mode="HTML",
    )

    opt_tag = " [ОПТ -10%]" if is_wholesale else ""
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
        f"🏳️ Товар: <b>{country['name']} ({ACC_TYPES[acc_type]['short']}) — {qty} шт.</b>{opt_tag}\n"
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
        now_str = datetime.now().strftime("%d.%m.%Y %H:%M")

        if order:
            buyer_data["orders"] += order.get("qty", 1)
            buyer_data.setdefault("history", []).append({
                "order_id": order_id,
                "date": now_str,
                "country": order["country"],
                "acc_type": order.get("acc_type", "Стандарт"),
                "qty": order.get("qty", 1),
                "price": order["price"],
                "is_wholesale": order.get("is_wholesale", False),
                "pay_info": order["pay_info"],
            })
        else:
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

        if order:
            receipt_buf = generate_receipt_image(order_id, order, now_str)
            receipt_file = BufferedInputFile(receipt_buf.read(), filename=f"receipt_{order_id}.png")
            opt_caption = f" (Опт -{WHOLESALE_DISCOUNT}%)" if order.get("is_wholesale") else " (Без опта)"

            await bot.send_photo(
                buyer_id,
                photo=receipt_file,
                caption=(
                    f"🧾 <b>Ваш чек по заказу #{order_id}</b>\n\n"
                    f"Вы купили: <b>{order['country']}</b> ({order.get('acc_type', '')}) — <b>{order['qty']} шт.</b>\n"
                    f"Сумма: <b>{order['price']} ₽</b>{opt_caption}\n\n"
                    "✍️ Напишите, пожалуйста, пару слов — ваш отзыв о работе магазина (он будет отправлен администратору):"
                ),
                reply_markup=skip_kb,
                parse_mode="HTML",
            )
        else:
            await bot.send_message(
                buyer_id,
                "🎉 <b>Спасибо за покупку! Сделка успешно завершена.</b>\n\n"
                "✍️ Напишите, пожалуйста, пару слов — ваш отзыв о работе магазина:",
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
    if callback.message.caption:
        await callback.message.edit_caption(
            caption=callback.message.caption.split("\n\n✍️")[0] + "\n\nСпасибо за покупку! Будем рады видеть вас снова 🤝",
            parse_mode="HTML",
        )
    else:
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