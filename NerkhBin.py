import asyncio
import logging
from datetime import datetime
import requests
from aiogram import Bot, Dispatcher, types
from aiogram.filters import Command
from aiogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery
from apscheduler.schedulers.asyncio import AsyncIOScheduler
import sqlite3
import os
from threading import Thread
from flask import Flask

# ==================== تنظیمات اولیه ====================
TOKEN = "توکن_ربات_خود_را_اینجا_قرار_دهید"  # ← این را عوض کن

bot = Bot(token=TOKEN)
dp = Dispatcher()
scheduler = AsyncIOScheduler()

# ==================== دیتابیس ====================
DB_NAME = "nerkhbin.db"

def get_connection():
    return sqlite3.connect(DB_NAME)

def create_tables():
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            first_seen TEXT,
            last_active TEXT
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS user_settings (
            user_id INTEGER PRIMARY KEY,
            interval_minutes INTEGER DEFAULT 15,
            last_notification TEXT,
            FOREIGN KEY (user_id) REFERENCES users (user_id)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS user_currencies (
            user_id INTEGER,
            currency_code TEXT,
            PRIMARY KEY (user_id, currency_code),
            FOREIGN KEY (user_id) REFERENCES users (user_id)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS alerts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            currency TEXT,
            target_price INTEGER,
            is_active BOOLEAN DEFAULT 1,
            created_at TEXT,
            FOREIGN KEY (user_id) REFERENCES users (user_id)
        )
    """)
    conn.commit()
    conn.close()
    print("✅ دیتابیس ساخته شد.")

def register_user(user_id, username):
    conn = get_connection()
    cursor = conn.cursor()
    now = datetime.now().isoformat()
    cursor.execute("INSERT OR REPLACE INTO users (user_id, username, last_active) VALUES (?, ?, ?)", (user_id, username, now))
    cursor.execute("INSERT OR IGNORE INTO user_settings (user_id, interval_minutes, last_notification) VALUES (?, 15, ?)", (user_id, now))
    conn.commit()
    conn.close()

def get_user_interval(user_id):
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT interval_minutes FROM user_settings WHERE user_id = ?", (user_id,))
    result = cursor.fetchone()
    conn.close()
    return result[0] if result else 15

def set_user_interval(user_id, minutes):
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("INSERT OR REPLACE INTO user_settings (user_id, interval_minutes, last_notification) VALUES (?, ?, ?)", (user_id, minutes, datetime.now().isoformat()))
    conn.commit()
    conn.close()

def update_last_notification(user_id):
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("UPDATE user_settings SET last_notification = ? WHERE user_id = ?", (datetime.now().isoformat(), user_id))
    conn.commit()
    conn.close()

def get_all_users_with_settings():
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT u.user_id, u.username, s.interval_minutes, s.last_notification FROM users u JOIN user_settings s ON u.user_id = s.user_id")
    results = cursor.fetchall()
    conn.close()
    return results

def save_user_currencies(user_id, currency_list):
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM user_currencies WHERE user_id = ?", (user_id,))
    for currency in currency_list:
        cursor.execute("INSERT INTO user_currencies (user_id, currency_code) VALUES (?, ?)", (user_id, currency))
    conn.commit()
    conn.close()

def get_user_currencies(user_id):
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT currency_code FROM user_currencies WHERE user_id = ?", (user_id,))
    results = cursor.fetchall()
    conn.close()
    return [row[0] for row in results]

def save_alert(user_id, currency, target_price):
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("INSERT INTO alerts (user_id, currency, target_price, created_at) VALUES (?, ?, ?, ?)", (user_id, currency, target_price, datetime.now().isoformat()))
    conn.commit()
    conn.close()

def get_user_alerts(user_id):
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT id, currency, target_price FROM alerts WHERE user_id = ? AND is_active = 1", (user_id,))
    results = cursor.fetchall()
    conn.close()
    return results

def delete_user_alerts(user_id):
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM alerts WHERE user_id = ? AND is_active = 1", (user_id,))
    conn.commit()
    conn.close()

# ==================== لیست ارزها ====================
CURRENCY_LIST = {
    "USD": "دلار آمریکا",
    "EUR": "یورو",
    "GBP": "پوند انگلیس",
    "JPY": "ین ژاپن",
    "CHF": "فرانک سوئیس",
    "CAD": "دلار کانادا",
    "AUD": "دلار استرالیا",
    "NZD": "دلار نیوزیلند",
    "CNY": "یوان چین",
    "INR": "روپیه هند",
    "RUB": "روبل روسیه",
    "TRY": "لیر ترکیه",
    "AED": "درهم امارات",
    "SAR": "ریال سعودی",
    "QAR": "ریال قطر",
    "KWD": "دینار کویت",
    "BHD": "دینار بحرین",
    "OMR": "ریال عمان",
    "XAU": "طلای جهانی (اونس)",
    "XAG": "نقره جهانی (اونس)",
    "COIN_EMAMI": "سکه امامی",
    "COIN_BAHAR": "سکه بهار آزادی",
    "COIN_HALF": "نیم سکه",
    "COIN_QUARTER": "ربع سکه",
}

DEFAULT_CURRENCIES = ["USD", "EUR", "GBP", "AED", "XAU"]

# ==================== دریافت قیمت ====================
price_cache = {"data": {}, "last_update": None}
CACHE_DURATION = 300

async def get_usd_rial():
    try:
        response = requests.get("https://api.navasan.tech/latest/?api_key=free&item=USD", timeout=10)
        if response.status_code == 200:
            data = response.json()
            return int(float(data.get("USD", {}).get("value", 0)))
    except:
        pass
    return 0

async def get_gold_prices():
    try:
        items = "GOLD_18,COIN_EMAMI,COIN_BAHAR,COIN_HALF,COIN_QUARTER"
        response = requests.get(f"https://api.navasan.tech/latest/?api_key=free&item={items}", timeout=10)
        if response.status_code == 200:
            data = response.json()
            return {
                "GOLD_18": int(float(data.get("GOLD_18", {}).get("value", 0))),
                "COIN_EMAMI": int(float(data.get("COIN_EMAMI", {}).get("value", 0))),
                "COIN_BAHAR": int(float(data.get("COIN_BAHAR", {}).get("value", 0))),
                "COIN_HALF": int(float(data.get("COIN_HALF", {}).get("value", 0))),
                "COIN_QUARTER": int(float(data.get("COIN_QUARTER", {}).get("value", 0))),
            }
    except:
        pass
    return {}

async def get_forex_rates():
    try:
        response = requests.get("https://api.exchangerate-api.com/v4/latest/USD", timeout=10)
        if response.status_code == 200:
            return response.json().get("rates", {})
    except:
        pass
    return {}

async def get_all_prices():
    global price_cache
    if price_cache["data"] and price_cache["last_update"]:
        elapsed = (datetime.now() - price_cache["last_update"]).total_seconds()
        if elapsed < CACHE_DURATION:
            return price_cache["data"]
    
    usd_rial = await get_usd_rial()
    if usd_rial == 0:
        return price_cache["data"] or {}
    
    rates = await get_forex_rates()
    golds = await get_gold_prices()
    
    result = {"USD": usd_rial, "_time": datetime.now().strftime("%H:%M:%S"), "_date": datetime.now().strftime("%Y/%m/%d")}
    
    for code in CURRENCY_LIST:
        if code in ["USD", "XAU", "XAG"]:
            continue
        if code in rates:
            result[code] = int(rates[code] * usd_rial)
    
    result.update(golds)
    
    if "XAU" in rates:
        result["XAU"] = int(rates["XAU"] * usd_rial)
    if "XAG" in rates:
        result["XAG"] = int(rates["XAG"] * usd_rial)
    
    price_cache["data"] = result
    price_cache["last_update"] = datetime.now()
    return result

async def get_single_price(currency_code):
    usd_rial = await get_usd_rial()
    if usd_rial == 0:
        return 0
    if currency_code in ["XAU", "XAG"]:
        rates = await get_forex_rates()
        if currency_code in rates:
            return int(rates[currency_code] * usd_rial)
        return 0
    golds = await get_gold_prices()
    if currency_code in golds:
        return golds[currency_code]
    rates = await get_forex_rates()
    if currency_code in rates:
        return int(rates[currency_code] * usd_rial)
    return 0

# ==================== صفحه‌کلید انتخاب ارز ====================
def get_currency_keyboard(user_id):
    selected = get_user_currencies(user_id)
    keyboard = []
    row = []
    for code in CURRENCY_LIST:
        check = "✅ " if code in selected else "⬜ "
        row.append(InlineKeyboardButton(text=f"{check}{code}", callback_data=f"curr_{code}"))
        if len(row) >= 3:
            keyboard.append(row)
            row = []
    if row:
        keyboard.append(row)
    keyboard.append([
        InlineKeyboardButton(text="💾 ذخیره و اعمال", callback_data="apply_currencies"),
        InlineKeyboardButton(text="❌ لغو همه", callback_data="clear_currencies")
    ])
    return InlineKeyboardMarkup(inline_keyboard=keyboard)

# ==================== ارسال نوتیف به کاربر ====================
async def send_notification_to_user(user_id, username, interval_minutes):
    prices = await get_all_prices()
    if not prices:
        return
    selected = get_user_currencies(user_id)
    if not selected:
        selected = DEFAULT_CURRENCIES
        save_user_currencies(user_id, selected)
    alerts = get_user_alerts(user_id)
    lines = [f"📊 **نرخ‌های لحظه‌ای شما**", "━━━━━━━━━━━━━"]
    for code in selected:
        if code in CURRENCY_LIST:
            name = CURRENCY_LIST.get(code, code)
            value = prices.get(code, 0)
            lines.append(f"{name}: {value:,} ریال")
    lines.append("━━━━━━━━━━━━━")
    lines.append(f"🕒 {prices.get('_time')} - {prices.get('_date')}")
    lines.append(f"⏱ تناوب: هر {interval_minutes} دقیقه")
    if alerts:
        lines.append("━━━━━━━━━━━━━")
        lines.append("🔔 **هشدارهای فعال:**")
        for alert_id, currency, target in alerts:
            name = CURRENCY_LIST.get(currency, currency)
            lines.append(f"• {name}: هدف {target:,} ریال")
    lines.append("━━━━━━━━━━━━━")
    lines.append("📌 /select - انتخاب ارز")
    lines.append("📌 /interval - تنظیم تناوب")
    lines.append("📌 /alert - تنظیم هشدار")
    try:
        await bot.send_message(user_id, "\n".join(lines))
        update_last_notification(user_id)
    except Exception as e:
        logging.error(f"ارسال به {user_id} ناموفق: {e}")

# ==================== بررسی و ارسال نوتیف ====================
async def check_and_send_notifications():
    users = get_all_users_with_settings()
    now = datetime.now()
    for user_id, username, interval_minutes, last_notification_str in users:
        if not last_notification_str:
            await send_notification_to_user(user_id, username, interval_minutes)
            continue
        try:
            last_time = datetime.fromisoformat(last_notification_str)
            elapsed = (now - last_time).total_seconds() / 60
            if elapsed >= interval_minutes:
                await send_notification_to_user(user_id, username, interval_minutes)
        except Exception as e:
            logging.error(f"خطا در پردازش کاربر {user_id}: {e}")

# ==================== دستورات ربات ====================
@dp.message(Command("start"))
async def start_command(message: Message):
    user_id = message.from_user.id
    username = message.from_user.username or "Unknown"
    register_user(user_id, username)
    selected = get_user_currencies(user_id)
    if not selected:
        save_user_currencies(user_id, DEFAULT_CURRENCIES)
        selected = DEFAULT_CURRENCIES
    interval = get_user_interval(user_id)
    selected_names = [CURRENCY_LIST.get(c, c) for c in selected[:5]]
    selected_text = "، ".join(selected_names)
    if len(selected) > 5:
        selected_text += f" و {len(selected)-5} ارز دیگر"
    await message.answer(
        f"🌟 به ربات **نرخ‌بین** خوش اومدی!\n\n"
        f"📌 من هر {interval} دقیقه یک بار قیمت ارزهای انتخابی شما رو می‌فرستم.\n"
        f"📌 ارزهای فعلی: {selected_text}\n\n"
        f"📌 **دستورات:**\n"
        f"/select - انتخاب ارزهای دلخواه\n"
        f"/interval - تنظیم تناوب (عدد دقیقه)\n"
        f"/price <کد> - قیمت یک ارز خاص\n"
        f"/all - نمایش همه ارزها\n"
        f"/alert - تنظیم هشدار قیمتی\n"
        f"/myalerts - مشاهده هشدارها\n"
        f"/help - راهنمای کامل"
    )

@dp.message(Command("help"))
async def help_command(message: Message):
    await message.answer(
        "📖 **راهنمای کامل ربات نرخ‌بین**\n\n"
        "🔹 **انتخاب ارز:** `/select`\n"
        "🔹 **تنظیم تناوب:** `/interval 23`\n"
        "🔹 **قیمت یک ارز:** `/price USD`\n"
        "🔹 **نمایش همه ارزها:** `/all`\n"
        "🔹 **هشدار قیمتی:** `/alert USD 50000`\n"
        "🔹 **مدیریت هشدارها:** `/myalerts`"
    )

@dp.message(Command("select"))
async def select_currencies_command(message: Message):
    user_id = message.from_user.id
    username = message.from_user.username or "Unknown"
    register_user(user_id, username)
    keyboard = get_currency_keyboard(user_id)
    await message.answer(
        "🔄 **انتخاب ارزهای دلخواه**\n\n"
        "✅ = انتخاب شده | ⬜ = انتخاب نشده\n"
        "بعد از انتخاب، دکمه **ذخیره و اعمال** را بزنید.",
        reply_markup=keyboard
    )

@dp.callback_query()
async def handle_currency_callback(callback: CallbackQuery):
    user_id = callback.from_user.id
    data = callback.data
    if data.startswith("curr_"):
        currency_code = data.replace("curr_", "")
        selected = get_user_currencies(user_id)
        if currency_code in selected:
            selected.remove(currency_code)
        else:
            selected.append(currency_code)
        save_user_currencies(user_id, selected)
        keyboard = get_currency_keyboard(user_id)
        await callback.message.edit_text(
            "🔄 **انتخاب ارزهای دلخواه**\n\n"
            "✅ = انتخاب شده | ⬜ = انتخاب نشده\n"
            "بعد از انتخاب، دکمه **ذخیره و اعمال** را بزنید.",
            reply_markup=keyboard
        )
        await callback.answer()
    elif data == "apply_currencies":
        selected = get_user_currencies(user_id)
        if not selected:
            save_user_currencies(user_id, DEFAULT_CURRENCIES)
            selected = DEFAULT_CURRENCIES
        await callback.message.delete()
        await callback.message.answer(
            f"✅ **ارزهای انتخابی شما ذخیره شد!**\n\n"
            + "\n".join([f"• {CURRENCY_LIST.get(c, c)}" for c in selected])
        )
        await callback.answer("✅ ذخیره شد!")
    elif data == "clear_currencies":
        save_user_currencies(user_id, [])
        keyboard = get_currency_keyboard(user_id)
        await callback.message.edit_text(
            "🔄 **انتخاب ارزهای دلخواه**\n\n"
            "✅ = انتخاب شده | ⬜ = انتخاب نشده\n"
            "بعد از انتخاب، دکمه **ذخیره و اعمال** را بزنید.",
            reply_markup=keyboard
        )
        await callback.answer("✅ همه لغو شدند.")

@dp.message(Command("interval"))
async def set_interval_command(message: Message):
    parts = message.text.split()
    if len(parts) < 2:
        await message.answer("❌ لطفاً عدد دقیقه را وارد کنید.\nمثال: `/interval 23`")
        return
    try:
        minutes = int(parts[1])
    except ValueError:
        await message.answer("❌ لطفاً یک عدد وارد کنید.")
        return
    if minutes < 1 or minutes > 1440:
        await message.answer("❌ عدد باید بین ۱ تا ۱۴۴۰ دقیقه باشد.")
        return
    set_user_interval(message.from_user.id, minutes)
    await message.answer(f"✅ تناوب نوتیف به **هر {minutes} دقیقه** تنظیم شد.")

@dp.message(Command("all"))
async def all_prices_command(message: Message):
    await message.answer("⏳ در حال دریافت قیمت‌ها...")
    prices = await get_all_prices()
    if not prices:
        await message.answer("❌ خطا در دریافت قیمت.")
        return
    lines = ["📊 **قیمت همه ارزها**", "━━━━━━━━━━━━━"]
    for code, name in list(CURRENCY_LIST.items())[:15]:
        value = prices.get(code, 0)
        lines.append(f"{name}: {value:,} ریال")
    lines.append("━━━━━━━━━━━━━")
    lines.append(f"🕒 {prices.get('_time')} - {prices.get('_date')}")
    await message.answer("\n".join(lines))

@dp.message(Command("price"))
async def price_command(message: Message):
    parts = message.text.split()
    if len(parts) < 2:
        await message.answer("❌ لطفاً کد ارز را وارد کنید.\nمثال: `/price USD`")
        return
    currency = parts[1].upper()
    name = CURRENCY_LIST.get(currency, currency)
    await message.answer(f"⏳ در حال دریافت قیمت {name}...")
    price = await get_single_price(currency)
    if price == 0:
        await message.answer(f"❌ قیمت ارز **{currency}** پیدا نشد.")
        return
    await message.answer(
        f"💰 **قیمت {name}**\n"
        f"━━━━━━━━━━━━━\n"
        f"💵 {price:,} ریال\n"
        f"🕒 {datetime.now().strftime('%H:%M:%S')}"
    )

@dp.message(Command("alert"))
async def set_alert_command(message: Message):
    parts = message.text.split()
    if len(parts) < 3:
        await message.answer("❌ فرمت صحیح:\n`/alert USD 50000`")
        return
    currency = parts[1].upper()
    try:
        target_price = int(parts[2])
    except:
        await message.answer("❌ قیمت هدف باید عدد باشد.")
        return
    if currency not in CURRENCY_LIST:
        await message.answer(f"❌ کد ارز **{currency}** معتبر نیست.")
        return
    save_alert(message.from_user.id, currency, target_price)
    name = CURRENCY_LIST.get(currency, currency)
    await message.answer(f"✅ هشدار برای **{name}** با هدف {target_price:,} ریال تنظیم شد.")

@dp.message(Command("myalerts"))
async def my_alerts_command(message: Message):
    alerts = get_user_alerts(message.from_user.id)
    if not alerts:
        await message.answer("📭 شما هیچ هشدار فعالی ندارید.")
        return
    lines = ["📋 **هشدارهای فعال شما:**", "━━━━━━━━━━━"]
    for alert_id, currency, target_price in alerts:
        name = CURRENCY_LIST.get(currency, currency)
        lines.append(f"• {name}: هدف {target_price:,} ریال")
    lines.append("━━━━━━━━━━━")
    lines.append("برای حذف همه: /delete_alerts")
    await message.answer("\n".join(lines))

@dp.message(Command("delete_alerts"))
async def delete_alerts_command(message: Message):
    delete_user_alerts(message.from_user.id)
    await message.answer("✅ همه هشدارهای شما حذف شدند.")

# ==================== تابع اصلی ====================
async def main():
    create_tables()
    scheduler.add_job(check_and_send_notifications, "interval", minutes=1)
    scheduler.start()
    logging.basicConfig(level=logging.INFO)
    print("🤖 ربات نرخ‌بین روشن شد!")
    await dp.start_polling(bot)

# ==================== اجرا روی Render ====================
if __name__ == "__main__":
    app = Flask(__name__)
    
    @app.route('/')
    def health():
        return "ربات نرخ‌بین روشن است!"
    
    def run_bot():
        asyncio.run(main())
    
    bot_thread = Thread(target=run_bot)
    bot_thread.start()
    
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port)
