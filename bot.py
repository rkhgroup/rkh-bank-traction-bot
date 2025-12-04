import telebot
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton
from datetime import datetime
import os
import json

import gspread
from google.oauth2.service_account import Credentials

# ===== 1. НАСТРОЙКИ =====
# Все секреты берём из переменных окружения:
# BOT_TOKEN, SPREADSHEET_ID, GOOGLE_CREDS_JSON

BOT_TOKEN = os.environ.get("BOT_TOKEN")
SPREADSHEET_ID = os.environ.get("SPREADSHEET_ID")

if not BOT_TOKEN or not SPREADSHEET_ID:
    raise RuntimeError("Не заданы переменные окружения BOT_TOKEN или SPREADSHEET_ID")

SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]

if "GOOGLE_CREDS_JSON" in os.environ:
    # На Render: креды будут лежать в переменной окружения
    google_creds_info = json.loads(os.environ["GOOGLE_CREDS_JSON"])
    credentials = Credentials.from_service_account_info(
        google_creds_info,
        scopes=SCOPES
    )
else:
    # Локально можно по-прежнему использовать файл creds.json
    GOOGLE_CREDENTIALS_FILE = "creds.json"
    credentials = Credentials.from_service_account_file(
        GOOGLE_CREDENTIALS_FILE,
        scopes=SCOPES
    )

gc = gspread.authorize(credentials)
bot = telebot.TeleBot(BOT_TOKEN)


def get_spreadsheet():
    return gc.open_by_key(SPREADSHEET_ID)


def get_transactions_sheet():
    sh = get_spreadsheet()
    return sh.sheet1  # первый лист (операции)


def get_balances_sheet():
    sh = get_spreadsheet()
    try:
        ws = sh.worksheet("balances")
    except gspread.WorksheetNotFound:
        ws = sh.add_worksheet(title="balances", rows=1000, cols=4)
        ws.append_row(["user_id", "cash_initial", "card_initial", "created_at"])
    return ws


# ===== СОСТОЯНИЯ ПОЛЬЗОВАТЕЛЕЙ =====
user_states = {}


# ===== БАЛАНСЫ =====
def get_user_initial_balances(user_id):
    sheet = get_balances_sheet()
    records = sheet.get_all_records()
    for idx, row in enumerate(records, start=2):
        if str(row.get("user_id")) == str(user_id):
            cash_initial = row.get("cash_initial")
            card_initial = row.get("card_initial")
            try:
                cash_initial = float(str(cash_initial).replace(",", "."))
            except (ValueError, TypeError):
                cash_initial = 0.0
            try:
                card_initial = float(str(card_initial).replace(",", "."))
            except (ValueError, TypeError):
                card_initial = 0.0
            return cash_initial, card_initial
    return None, None


def set_user_initial_balances(user_id, cash_initial, card_initial):
    sheet = get_balances_sheet()
    records = sheet.get_all_records()
    row_index = None

    for idx, row in enumerate(records, start=2):
        if str(row.get("user_id")) == str(user_id):
            row_index = idx
            break

    now = datetime.now().isoformat()

    if row_index is None:
        sheet.append_row([str(user_id), float(cash_initial), float(card_initial), now])
    else:
        sheet.update(
            f"A{row_index}:D{row_index}",
            [[str(user_id), float(cash_initial), float(card_initial), now]]
        )


# ===== ТРАНЗАКЦИИ =====
def add_transaction(user_id, amount, tr_type, category, payment_method):
    sheet = get_transactions_sheet()
    now = datetime.now()
    date_only = now.strftime("%Y-%m-%d")

    sheet.append_row([
        str(user_id),
        float(amount),
        tr_type,
        category or "",
        payment_method or "",
        date_only,
        now.isoformat()
    ])


def get_all_transactions(user_id):
    sheet = get_transactions_sheet()
    records = sheet.get_all_records()
    result = []

    for row in records:
        if str(row.get("user_id")) != str(user_id):
            continue

        try:
            amount = float(str(row.get("amount")).replace(",", "."))
        except (ValueError, TypeError):
            continue

        tr_type = row.get("type")
        category = row.get("category") or ""
        payment_method = row.get("payment_method") or ""
        date_only = row.get("date_only") or ""
        created_at = row.get("created_at") or ""

        result.append((amount, tr_type, category, payment_method, date_only, created_at))

    return result


def compute_current_balances(user_id):
    cash_initial, card_initial = get_user_initial_balances(user_id)
    if cash_initial is None:
        cash_initial = 0.0
    if card_initial is None:
        card_initial = 0.0

    cash = cash_initial
    card = card_initial
    debt = 0.0

    rows = get_all_transactions(user_id)
    for amount, tr_type, category, payment_method, date_only, created_at in rows:
        sign = 1 if tr_type == "income" else -1

        if payment_method == "наличные":
            cash += sign * amount
        elif payment_method == "карта":
            card += sign * amount
        elif payment_method == "долг":
            debt += sign * amount

    return cash, card, debt, cash_initial, card_initial


# ===== КНОПКИ =====
def make_type_keyboard():
    markup = InlineKeyboardMarkup()
    markup.row(
        InlineKeyboardButton("Доход", callback_data="type_income"),
        InlineKeyboardButton("Расход", callback_data="type_expense")
    )
    return markup


def make_payment_keyboard():
    markup = InlineKeyboardMarkup()
    markup.row(
        InlineKeyboardButton("Наличные", callback_data="method_cash"),
        InlineKeyboardButton("Карта", callback_data="method_card")
    )
    markup.row(
        InlineKeyboardButton("Долг", callback_data="method_debt")
    )
    return markup


# ===== КОМАНДЫ =====
@bot.message_handler(commands=['start'])
def cmd_start(message):
    user_id = message.from_user.id
    cash_init, card_init = get_user_initial_balances(user_id)

    if cash_init is None:
        user_states[user_id] = {"step": "init_cash"}
        bot.reply_to(
            message,
            "Привет! 👋\n"
            "Сначала настроим стартовые балансы.\n\n"
            "Укажи стартовый баланс наличных (только число, например 15000):"
        )
        return

    text = (
        "Привет! Я RKH Bank Traction Bot 💰\n\n"
        "Твои стартовые балансы:\n"
        f"Наличные: {cash_init}\n"
        f"Карта: {card_init}\n\n"
        "Как пользоваться:\n"
        "— Просто напиши: 5000 продукты\n"
        "  Я спрошу: доход/расход и способ оплаты.\n\n"
        "Команды:\n"
        "/balance — текущий баланс\n"
        "/report — текстовый отчёт\n"
        "/report_file — отчёт в Excel"
    )
    bot.reply_to(message, text)


@bot.message_handler(commands=['balance'])
def cmd_balance(message):
    user_id = message.from_user.id
    cash, card, debt, cash_init, card_init = compute_current_balances(user_id)

    text = (
        "📊 Текущий баланс:\n\n"
        f"Наличные: {cash:.2f} (старт: {cash_init:.2f})\n"
        f"Карта: {card:.2f} (старт: {card_init:.2f})\n"
        f"Долг: {debt:.2f}\n\n"
        f"Итого (наличные + карта): {cash + card:.2f}"
    )
    bot.reply_to(message, text)


@bot.message_handler(commands=['report'])
def cmd_report(message):
    rows = get_all_transactions(message.from_user.id)
    if not rows:
        bot.reply_to(message, "Пока нет записей.")
        return

    total_income = 0
    total_expense = 0

    lines = ["📊 Ваши операции:"]
    for amount, tr_type, category, payment_method, date_only, created_at in rows:
        date_str = date_only or (created_at.split("T")[0] if "T" in created_at else created_at)
        if tr_type == "income":
            total_income += amount
            sign = "+"
            type_label = "Доход"
        else:
            total_expense += amount
            sign = "-"
            type_label = "Расход"

        pm_label = payment_method or "—"
        cat_label = category or "—"
        lines.append(f"{date_str} | {type_label} {sign}{amount} | {cat_label} | {pm_label}")

    balance = total_income - total_expense
    lines.append("\nИТОГИ:")
    lines.append(f"Доходы: {total_income}")
    lines.append(f"Расходы: {total_expense}")
    lines.append(f"Баланс (доходы - расходы): {balance}")

    bot.reply_to(message, "\n".join(lines))


@bot.message_handler(commands=['report_file'])
def cmd_report_file(message):
    try:
        import pandas as pd
    except ImportError:
        bot.reply_to(message, "Для этой функции нужно установить pandas и openpyxl.")
        return

    rows = get_all_transactions(message.from_user.id)
    if not rows:
        bot.reply_to(message, "Пока нет записей.")
        return

    data = []
    for amount, tr_type, category, payment_method, date_only, created_at in rows:
        date_str = date_only or (created_at.split("T")[0] if "T" in created_at else created_at)
        data.append({
            "Дата": date_str,
            "Тип": "Доход" if tr_type == "income" else "Расход",
            "Сумма": amount,
            "Категория": category or "",
            "Метод": payment_method or ""
        })

    import pandas as pd
    filename = f"report_{message.from_user.id}.xlsx"
    df = pd.DataFrame(data)
    df.to_excel(filename, index=False)

    with open(filename, "rb") as f:
        bot.send_document(message.chat.id, f)

    os.remove(filename)


# ===== НАСТРОЙКА СТАРТОВЫХ БАЛАНСОВ =====
@bot.message_handler(func=lambda m: user_states.get(m.from_user.id, {}).get("step") in ("init_cash", "init_card"))
def handle_initial_balances(message):
    user_id = message.from_user.id
    state = user_states.get(user_id, {})
    step = state.get("step")

    text = message.text.strip().replace(",", ".")
    try:
        value = float(text)
    except ValueError:
        if step == "init_cash":
            bot.reply_to(message, "Нужно ввести число. Укажи стартовый баланс наличных, например 15000:")
        else:
            bot.reply_to(message, "Нужно ввести число. Укажи стартовый баланс по карте, например 20000:")
        return

    if step == "init_cash":
        state["cash_initial"] = value
        state["step"] = "init_card"
        bot.reply_to(message, "Принял ✅\nТеперь укажи стартовый баланс по карте (например 20000):")
    elif step == "init_card":
        cash_initial = state.get("cash_initial", 0.0)
        card_initial = value
        set_user_initial_balances(user_id, cash_initial, card_initial)
        user_states.pop(user_id, None)
        bot.reply_to(
            message,
            f"Готово ✅\n"
            f"Стартовые балансы сохранены:\n"
            f"Наличные: {cash_initial:.2f}\n"
            f"Карта: {card_initial:.2f}\n\n"
            "Теперь можешь просто писать, например:\n"
            "5000 продукты"
        )


# ===== ОБРАБОТКА СООБЩЕНИЙ "СУММА КАТЕГОРИЯ" =====
@bot.message_handler(func=lambda m: m.text and not m.text.startswith("/") and user_states.get(m.from_user.id, {}).get("step") is None)
def handle_amount_and_category(message):
    parts = message.text.split()
    if not parts:
        return

    try:
        amount = float(parts[0].replace(",", "."))
    except ValueError:
        bot.reply_to(
            message,
            "Я ожидаю сначала сумму, потом комментарий.\nНапример:  5000 продукты"
        )
        return

    category = " ".join(parts[1:]) if len(parts) > 1 else ""
    user_id = message.from_user.id

    user_states[user_id] = {
        "amount": amount,
        "category": category,
        "type": None,
        "payment_method": None,
        "step": "waiting_type"
    }

    text = (
        f"Сумма: {amount}\n"
        f"Категория: {category or '—'}\n\n"
        "Это доход или расход?"
    )
    bot.reply_to(message, text, reply_markup=make_type_keyboard())


# ===== CALLBACK-КНОПКИ =====
@bot.callback_query_handler(func=lambda call: True)
def callback_handler(call):
    user_id = call.from_user.id
    state = user_states.get(user_id)

    if not state:
        bot.answer_callback_query(call.id, "Нет активной операции.")
        return

    data = call.data

    if data.startswith("type_") and state["step"] == "waiting_type":
        if data == "type_income":
            state["type"] = "income"
            type_label = "Доход"
        else:
            state["type"] = "expense"
            type_label = "Расход"

        state["step"] = "waiting_payment"

        bot.answer_callback_query(call.id)
        bot.send_message(
            call.message.chat.id,
            f"Ок, это: {type_label}.\nТеперь выбери способ оплаты:",
            reply_markup=make_payment_keyboard()
        )

    elif data.startswith("method_") and state["step"] == "waiting_payment":
        if data == "method_cash":
            pm = "наличные"
            pm_label = "Наличные"
        elif data == "method_card":
            pm = "карта"
            pm_label = "Карта"
        else:
            pm = "долг"
            pm_label = "Долг"

        state["payment_method"] = pm

        amount = state["amount"]
        category = state["category"]
        tr_type = state["type"]
        payment_method = state["payment_method"]

        add_transaction(user_id, amount, tr_type, category, payment_method)

        type_label = "Доход" if tr_type == "income" else "Расход"

        bot.answer_callback_query(call.id)
        bot.send_message(
            call.message.chat.id,
            f"✅ Записал:\n"
            f"{type_label} {amount}\n"
            f"Категория: {category or '—'}\n"
            f"Метод: {pm_label}"
        )

        user_states.pop(user_id, None)

    else:
        bot.answer_callback_query(call.id, "Не могу обработать это действие.")


# ===== ЗАПУСК =====
if __name__ == "__main__":
    print("Bot started...")
    bot.infinity_polling()
