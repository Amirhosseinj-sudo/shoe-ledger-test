import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass

import jalali
import ledger

BOT_TOKEN = os.environ.get("BALE_BOT_TOKEN", "").strip()
API_URL = os.environ.get("SHOE_LEDGER_API_URL", "").strip()
API_KEY = os.environ.get("SHOE_LEDGER_API_KEY", "").strip() or os.environ.get("OPENAI_API_KEY", "").strip()
API_MODEL = os.environ.get("SHOE_LEDGER_MODEL", "").strip() or "gemini-2.5-flash"

USER_DB_DIR = Path(os.environ.get("USER_DB_DIR", "user_dbs"))
BALE_API = f"https://tapi.bale.ai/bot{BOT_TOKEN}"
BALE_FILE = f"https://tapi.bale.ai/file/bot{BOT_TOKEN}"


def bale_req(method, payload=None):
    url = f"{BALE_API}/{method}"
    if payload is None:
        with urllib.request.urlopen(url, timeout=35) as resp:
            return json.loads(resp.read().decode("utf-8"))
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=35) as resp:
        return json.loads(resp.read().decode("utf-8"))


def send_msg(chat_id, text):
    bale_req("sendMessage", {"chat_id": chat_id, "text": text})


def connect_user_db(chat_id):
    user_dir = USER_DB_DIR / f"user_{chat_id}"
    user_dir.mkdir(parents=True, exist_ok=True)
    db_path = user_dir / "ledger.db"
    con = ledger.connect(db_path)
    return con, user_dir


def download_bale_photo(photo_list):
    if not photo_list:
        return None, "image/jpeg"
    best = photo_list[-1]
    file_id = best.get("file_id")
    if not file_id:
        return None, "image/jpeg"
    info = bale_req("getFile", {"file_id": file_id})
    file_path = ((info.get("result") or {}).get("file_path") or "").strip()
    if not file_path:
        return None, "image/jpeg"
    url = f"{BALE_FILE}/{urllib.parse.quote(file_path)}"
    with urllib.request.urlopen(url, timeout=35) as resp:
        data = resp.read()
    ext = file_path.rsplit(".", 1)[-1].lower() if "." in file_path else "jpg"
    media_type = {"png": "image/png", "webp": "image/webp"}.get(ext, "image/jpeg")
    return data, media_type


def handle_photo(con, user_dir, chat_id, msg):
    caption = jalali.norm_digits(msg.get("caption") or "").lower()
    doc_type = "invoice"
    if "رسید" in caption or "پرداخت" in caption or "واریز" in caption:
        doc_type = "payment"
    elif "هزینه" in caption or "قبض" in caption:
        doc_type = "expense"
    elif "فروش" in caption:
        doc_type = "sale"

    img_bytes, media_type = download_bale_photo(msg.get("photo") or [])
    if not img_bytes:
        send_msg(chat_id, "دریافت فایل عکس از بله ناموفق بود.")
        return

    old_archive = ledger.ARCHIVE_ROOT
    try:
        ledger.ARCHIVE_ROOT = user_dir / "archive"
        dup_msg, doc_id = ledger.store_pending_document(con, img_bytes, media_type, doc_type)
    finally:
        ledger.ARCHIVE_ROOT = old_archive

    if dup_msg:
        send_msg(chat_id, f"⚠️ {dup_msg}")
        return

    label = ledger.DOC_TYPE_FA.get(doc_type, doc_type)
    send_msg(
        chat_id,
        f"📥 عکس در بایگانی اختصاصی شما ذخیره و در صف بازبینی ثبت شد (#{doc_id} - {label}). "
        "برای تغییر نوع سند، همراه عکس بنویسید: رسید، هزینه یا فروش.",
    )


def ask_ai(con, text):
    if not API_URL or not API_KEY:
        return None
    endpoint = API_URL.rstrip("/")
    if not endpoint.endswith("/chat/completions"):
        endpoint += "/chat/completions"

    today = jalali.today_jdate()
    yesterday = jalali.add_days(today, -1)
    sales_today = con.execute(
        "SELECT COALESCE(SUM(total_qty),0) AS q, COALESCE(SUM(total_amount),0) AS amt FROM daily_sales WHERE jdate = ?",
        (today,),
    ).fetchone()
    sales_yesterday = con.execute(
        "SELECT COALESCE(SUM(total_qty),0) AS q, COALESCE(SUM(total_amount),0) AS amt FROM daily_sales WHERE jdate = ?",
        (yesterday,),
    ).fetchone()
    stats = ledger.supplier_stats(con)
    ctx = {
        "today": today,
        "yesterday": yesterday,
        "sales_today": {"qty": int(sales_today["q"]), "amount": int(sales_today["amt"])},
        "sales_yesterday": {"qty": int(sales_yesterday["q"]), "amount": int(sales_yesterday["amt"])},
        "total_due": sum(max(0, int(r["balance"])) for r in stats),
        "suppliers": [{"name": s["name"], "balance": s["balance"]} for s in stats[:20]],
    }
    payload = {
        "model": API_MODEL,
        "temperature": 0.2,
        "messages": [
            {
                "role": "system",
                "content": "دستیار حسابداری فروشگاه کیف و کفش هستی. فقط از داده‌های JSON جواب بده و عدد نساز.",
            },
            {
                "role": "user",
                "content": f"داده: {json.dumps(ctx, ensure_ascii=False)}\nسوال: {text}",
            },
        ],
    }
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {API_KEY}"},
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        res = json.loads(resp.read().decode("utf-8"))
    choices = res.get("choices") or []
    return ((choices[0].get("message") or {}).get("content") or "").strip() or None


def handle_text(con, chat_id, text):
    t = jalali.norm_digits(text).strip()
    today = jalali.today_jdate()

    if t in ("/start", "شروع", "سلام", "راهنما"):
        send_msg(
            chat_id,
            "سلام! ربات آماده است (بدون ثبت‌نام و با حساب اختصاصی خودکار).\n"
            "• عکس فاکتور یا رسید بفرستید (با کپشن رسید/هزینه/فروش در صورت نیاز)\n"
            "• فروش 1500000\n"
            "• هزینه پیک 200000\n"
            "• دیروز چقدر فروختم؟\n"
            "• بدهی کل چقدره؟",
        )
        return

    if t.startswith("هزینه") and re.search(r"[0-9۰-۹]{3,}", t):
        amt = int(re.findall(r"[0-9][0-9,]{2,}", t)[-1].replace(",", ""))
        rest = t.replace("هزینه", "", 1).strip()
        cat = rest.split()[0] if rest.split() else "عمومی"
        ledger.add_expense(con, cat, today, amt, vendor=None, tracking=None, note=t)
        con.commit()
        send_msg(chat_id, f"✅ هزینه «{cat}» به مبلغ {amt:,} تومان ثبت شد.")
        return

    if t.startswith("فروش") and re.search(r"[0-9۰-۹]{3,}", t):
        amt = int(re.findall(r"[0-9][0-9,]{2,}", t)[-1].replace(",", ""))
        items = [{"model": "فروش سریع", "color": None, "size_range": None, "qty": 1, "sale_price": amt, "discount": 0}]
        ledger.add_daily_sale(con, today, items, staff_name="بله", reported_total=amt, note=t)
        con.commit()
        send_msg(chat_id, f"✅ فروش {amt:,} تومان ثبت شد.")
        return

    try:
        reply = ask_ai(con, t)
        if reply:
            send_msg(chat_id, reply)
            return
    except Exception:
        pass

    if "دیروز" in t and "فروش" in t:
        y = jalali.add_days(today, -1)
        row = con.execute("SELECT COALESCE(SUM(total_amount),0) AS amt FROM daily_sales WHERE jdate = ?", (y,)).fetchone()
        send_msg(chat_id, f"فروش دیروز ({y}): {int(row['amt']):,} تومان")
        return

    if "بدهی" in t:
        due = sum(max(0, int(r["balance"])) for r in ledger.supplier_stats(con))
        send_msg(chat_id, f"جمع بدهی: {due:,} تومان")
        return

    send_msg(chat_id, "عکس فاکتور/رسید بفرستید یا بنویسید: «فروش 1500000»، «هزینه پیک 200000»، «دیروز چقدر فروختم؟» یا «بدهی کل». ")


def run_bot():
    if not BOT_TOKEN:
        print("BALE_BOT_TOKEN تنظیم نشده است.")
        return
    offset = None
    print("ربات ساده بله با پشتیبانی از عکس اجرا شد...")
    while True:
        try:
            res = bale_req("getUpdates", {"offset": offset, "timeout": 25})
            for upd in res.get("result", []):
                offset = upd["update_id"] + 1
                msg = upd.get("message") or {}
                chat_id = (msg.get("chat") or {}).get("id")
                if not chat_id:
                    continue
                con, user_dir = connect_user_db(chat_id)
                try:
                    text = (msg.get("text") or "").strip()
                    if text:
                        handle_text(con, chat_id, text)
                    elif msg.get("photo"):
                        handle_photo(con, user_dir, chat_id, msg)
                finally:
                    con.close()
        except Exception as e:
            print("خطا:", e)
            time.sleep(3)


if __name__ == "__main__":
    run_bot()
