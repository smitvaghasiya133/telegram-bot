import sqlite3
import logging
from datetime import datetime, timedelta
from telegram import Update, LabeledPrice, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, MessageHandler,
    PreCheckoutQueryHandler, CallbackQueryHandler,
    ContextTypes, filters
)
from apscheduler.schedulers.asyncio import AsyncIOScheduler
import os
from dotenv import load_dotenv

# ============ CONFIG ============

load_dotenv()
TOKEN = os.getenv("TOKEN")
GROUP_ID = int(os.getenv("GROUP_ID"))
ADMIN_ID = int(os.getenv("ADMIN_ID"))           # Leave empty for Telegram Stars

# Plans: label, days, stars_price
PLANS = {
    "7days":  {"label": "7 Days",  "days": 7,  "stars": 50},
    "30days": {"label": "30 Days", "days": 30, "stars": 150},
    "90days": {"label": "90 Days", "days": 90, "stars": 350},
}
# ================================

logging.basicConfig(level=logging.INFO)

# ---------- DATABASE ----------
def init_db():
    conn = sqlite3.connect("subs.db")
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS users (
        user_id     INTEGER PRIMARY KEY,
        username    TEXT,
        expiry      TEXT,
        active      INTEGER DEFAULT 0
    )''')
    conn.commit()
    conn.close()

def db(query, params=(), fetch=False):
    conn = sqlite3.connect("subs.db")
    c = conn.cursor()
    c.execute(query, params)
    result = c.fetchall() if fetch else None
    conn.commit()
    conn.close()
    return result

# ---------- /start ----------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user

    # Check if already subscribed
    rows = db("SELECT expiry, active FROM users WHERE user_id=?", (user.id,), fetch=True)
    if rows and rows[0][1] == 1:
        expiry = rows[0][0]
        await update.message.reply_text(
            f"✅ You already have an active subscription!\n"
            f"⏰ Expires: *{expiry[:10]}*\n\nUse /status to check.",
            parse_mode="Markdown"
        )
        return

    keyboard = [
        [InlineKeyboardButton(f"⭐ {v['label']} — {v['stars']} Stars", callback_data=k)]
        for k, v in PLANS.items()
    ]
    await update.message.reply_text(
        "👋 *Welcome!*\n\nChoose a subscription plan to get access:",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode="Markdown"
    )

# ---------- Plan selected ----------
async def plan_selected(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    plan_key = query.data

    if plan_key not in PLANS:
        return

    plan = PLANS[plan_key]
    context.user_data["plan"] = plan_key

    await context.bot.send_invoice(
        chat_id=query.from_user.id,
        title=f"Group Access — {plan['label']}",
        description=f"Get {plan['days']}-day access to the exclusive group.",
        payload=plan_key,
        provider_token=PROVIDER_TOKEN,  # empty = Telegram Stars
        currency="XTR",                 # XTR = Telegram Stars
        prices=[LabeledPrice(plan["label"], plan["stars"])],
    )

# ---------- Pre-checkout ----------
async def precheckout(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.pre_checkout_query.answer(ok=True)

# ---------- Payment successful ----------
async def payment_done(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    payload = update.message.successful_payment.invoice_payload

    if payload not in PLANS:
        return

    plan = PLANS[payload]
    expiry = datetime.now() + timedelta(days=plan["days"])

    # Save/update in DB
    db(
        "INSERT INTO users (user_id, username, expiry, active) VALUES (?,?,?,1) "
        "ON CONFLICT(user_id) DO UPDATE SET expiry=?, active=1",
        (user.id, user.username or "", expiry.isoformat(), expiry.isoformat())
    )

    # Create single-use invite link valid for 24 hours
    invite = await context.bot.create_chat_invite_link(
        chat_id=GROUP_ID,
        expire_date=datetime.now() + timedelta(hours=24),
        member_limit=1,
        name=f"User {user.id}"
    )

    await update.message.reply_text(
        f"🎉 *Payment Successful!*\n\n"
        f"🔗 Your group join link (valid 24h, single-use):\n{invite.invite_link}\n\n"
        f"📅 Subscription expires: *{expiry.strftime('%d %b %Y')}*\n\n"
        f"⚠️ Do not share this link!",
        parse_mode="Markdown"
    )

# ---------- /status ----------
async def status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    rows = db("SELECT expiry, active FROM users WHERE user_id=?", (user.id,), fetch=True)
    if not rows or rows[0][1] == 0:
        await update.message.reply_text("❌ No active subscription.\nUse /start to subscribe.")
        return
    expiry = rows[0][0][:10]
    await update.message.reply_text(f"✅ Active subscription\n⏰ Expires: *{expiry}*", parse_mode="Markdown")

# ---------- /adduser (admin manual add) ----------
async def adduser(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        return
    try:
        uid = int(context.args[0])
        days = int(context.args[1]) if len(context.args) > 1 else 30
        expiry = datetime.now() + timedelta(days=days)
        db(
            "INSERT INTO users (user_id, username, expiry, active) VALUES (?,?,?,1) "
            "ON CONFLICT(user_id) DO UPDATE SET expiry=?, active=1",
            (uid, "", expiry.isoformat(), expiry.isoformat())
        )
        invite = await context.bot.create_chat_invite_link(
            chat_id=GROUP_ID,
            expire_date=datetime.now() + timedelta(hours=24),
            member_limit=1
        )
        await context.bot.send_message(uid,
            f"✅ Admin granted you {days}-day access!\n\n"
            f"🔗 Join link: {invite.invite_link}\n"
            f"⏰ Expires: {expiry.strftime('%d %b %Y')}"
        )
        await update.message.reply_text(f"✅ Done! Link sent to user {uid}.")
    except Exception as e:
        await update.message.reply_text(f"Usage: /adduser <user_id> <days>\nError: {e}")

# ---------- /listusers (admin) ----------
async def listusers(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        return
    rows = db("SELECT user_id, username, expiry, active FROM users ORDER BY expiry DESC", fetch=True)
    if not rows:
        await update.message.reply_text("No users found.")
        return
    msg = "👥 *All Users:*\n\n"
    for r in rows:
        status_icon = "✅" if r[3] else "❌"
        msg += f"{status_icon} ID: `{r[0]}` | @{r[1]} | {r[2][:10]}\n"
    await update.message.reply_text(msg, parse_mode="Markdown")

# ---------- Auto-remove expired users ----------
async def remove_expired(bot):
    rows = db(
        "SELECT user_id FROM users WHERE expiry < ? AND active = 1",
        (datetime.now().isoformat(),), fetch=True
    )
    for (uid,) in rows:
        try:
            await bot.ban_chat_member(GROUP_ID, uid)
            await bot.unban_chat_member(GROUP_ID, uid)  # Allow future rejoining
            db("UPDATE users SET active=0 WHERE user_id=?", (uid,))
            await bot.send_message(uid,
                "⏰ *Subscription Expired!*\n\n"
                "You've been removed from the group.\n"
                "Use /start to renew your access! 🔄",
                parse_mode="Markdown"
            )
        except Exception as e:
            logging.error(f"Failed to remove {uid}: {e}")

# ---------- MAIN ----------
def main():
    init_db()
    app = Application.builder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("status", status))
    app.add_handler(CommandHandler("adduser", adduser))
    app.add_handler(CommandHandler("listusers", listusers))
    app.add_handler(CallbackQueryHandler(plan_selected))
    app.add_handler(PreCheckoutQueryHandler(precheckout))
    app.add_handler(MessageHandler(filters.SUCCESSFUL_PAYMENT, payment_done))

    scheduler = AsyncIOScheduler()
    scheduler.add_job(remove_expired, "interval", hours=1, args=[app.bot])
    scheduler.start()

    print("✅ Bot is running...")
    app.run_polling()

if __name__ == "__main__":
    main()