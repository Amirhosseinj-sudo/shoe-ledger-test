"""هندلر Webhook ربات بله برای اتصال به app.py (بدون نیاز به Worker پولی در Render)."""
import json
import os
import re
import urllib.parse
import urllib.request
from pathlib import Path

import jalali
import ledger

BOT_TOKEN = os.environ.get("BALE_BOT_TOKEN", "").strip()
WEBHOOK_SECRET = os.environ.get("BALE_WEBHOOK_SECRET", "").strip()

API_URL = os.environ.get("SHOE_LEDGER_API_URL", "").strip()
API_KEY = (
    os.environ.get("SHOE_LEDGER_API_KEY", "").strip()
    or os.environ.get("OPENAI_API_KEY", "").strip()
)
API_MODEL = os.environ.get("SHOE_LEDGER_MODEL", "").strip() or "gemini-2.5-flash"

USER_DB_DIR = Path(os.environ.get("USER_DB_DIR", "user_dbs"))

BALE_API = f"https://tapi.bale.ai/bot{BOT_TOKEN}"
BALE_FILE = f"https://tapi.bale.ai/file/bot{BOT_TOKEN}"


def _bale_req(method, payload=None):
    if not BOT_TOKEN:
        raise RuntimeError("BALE_BOT_TOKEN تنظیم نشده است.")
    url = f"{BALE_API}/{method}"
    if payload is None:
        with urllib.request.urlopen(url, timeout=25) as resp:
            return json.loads(resp.read().decode("utf-8"))
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8"))


def send_msg(chat_id, text):
    return _bale_req("sendMessage", {"chat_id": chat_id, "text": text})


def set_webhook(webhook_url):
    payload = {"url": webhook_url}
    return _bale_req("setWebhook", payload)


def connect_user_db(chat_id):
    user_dir = USER_DB_DIR / f"user_{chat_id}"
    user_dir.mkdir(parents=True, exist_ok=True)
    con = ledger.connect(user_dir / "ledger.db")
    return con, user_dir


def _download_bale_photo(photo_list):
    if not photo_list:
        return None, "image/jpeg"
    best = photo_list[-1]
    file_id = best.get("file_id")
    if not file_id:
        return None, "image/jpeg"
    info = _bale_req("getFile", {"file_id": file_id})
    file_path = ((info.get("result") or {}).get("file_path") or "").strip()
    if not file_path:
        return None, "image/jpeg"
    url = f"{BALE_FILE}/{urllib.parse.quote(file_path)}"
    with urllib.request.urlopen(url, timeout=25) as resp:
        data = resp.read()
    ext = file_path.rsplit(".", 1)[-1].lower() if "." in file_path else "jpg"
    media_type = {"png": "image/png", "webp": "image/webp"}.get(ext, "image/jpeg")
    return data, media_type


def _parse_amount(text):
    norm_t = jalali.norm_digits(text or "").replace("،", ",")
    m = re.search(r"([0-9][0-9,]*(?:\.[0-9]+)?)\s*(میلیون|ملیون|هزار|تومان)?", norm_t)
    if not m:
        return None
    val = float(m.group(1).replace(",", ""))
    unit = m.group(2) or ""
    if unit in ("میلیون", "ملیون"):
        val *= 1_000_000
    elif unit == "هزار":
        val *= 1_000
    amt = int(round(val))
    return amt if amt > 0 else None


def _build_context(con):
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
    expenses_today = con.execute(
        "SELECT COALESCE(SUM(amount),0) AS amt FROM expenses WHERE jdate = ?",
        (today,),
    ).fetchone()
    stats = ledger.supplier_stats(con)
    inv_rows = ledger.inventory_summary(con)[:25]
    return {
        "today": today,
        "yesterday": yesterday,
        "sales_today": {"qty": int(sales_today["q"]), "amount": int(sales_today["amt"])},
        "sales_yesterday": {"qty": int(sales_yesterday["q"]), "amount": int(sales_yesterday["amt"])},
        "expenses_today": int(expenses_today["amt"]),
        "total_due": sum(max(0, int(r["balance"])) for r in stats),
        "suppliers": [
            {"name": s["name"], "balance": int(s["balance"]), "paid": int(s["paid"])}
            for s in stats[:25]
        ],
        "inventory": [
            {"model": x["model"], "stock_qty": int(x["stock_qty"]), "avg_buy": int(x["avg_buy"])}
            for x in inv_rows
        ],
    }


def _ask_ai_smart(con, text):
    if not API_URL or not API_KEY:
        return None
    endpoint = API_URL.rstrip("/")
    if not endpoint.endswith("/chat/completions"):
        endpoint += "/chat/completions"

    ctx = _build_context(con)
    system_prompt = (
        "تو دستیار هوشمند حسابداری فروشگاه کیف و کفش هستی. همیشه فارسی، روان، مختصر و دقیق جواب بده. "
        "هیچ‌وقت از واژه JSON یا کد با کاربر حرف نزن. "
        "اگر کاربر قصد ثبت تراکنش داشت، خروجی را دقیقاً به صورت یک شیء JSON معتبر بدون متن اضافه برگردان:\n"
        '{"action":"sale","amount":1500000,"model":"فروش سریع","note":"..."}\n'
        '{"action":"expense","category":"پیک","amount":200000,"note":"..."}\n'
        '{"action":"reply","text":"پاسخ فارسی بر اساس داده‌ها"}\n'
        "اگر سوال یا گفتگو بود، action را reply بگذار و فقط از داده‌های ارائه‌شده استفاده کن (عدد نساز)."
    )
    payload = {
        "model": API_MODEL,
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": f"داده‌های حسابداری: {json.dumps(ctx, ensure_ascii=False)}\nپیام کاربر: {text}",
            },
        ],
    }
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {API_KEY}",
        },
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        res = json.loads(resp.read().decode("utf-8"))
    choices = res.get("choices") or []
    raw = ((choices[0].get("message") or {}).get("content") or "").strip()
    if not raw:
        return None

    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.MULTILINE).strip()
    match = re.search(r"\{[\s\S]*\}", cleaned)
    if match:
        try:
            obj = json.loads(match.group(0))
            if isinstance(obj, dict) and obj.get("action"):
                return obj
        except json.JSONDecodeError:
            pass
    return {"action": "reply", "text": raw}


def _record_sale(con, today, amount, model="فروش سریع", note=""):
    items = [
        {
            "model": model or "فروش سریع",
            "color": None,
            "size_range": None,
            "qty": 1,
            "sale_price": amount,
            "discount": 0,
        }
    ]
    ledger.add_daily_sale(con, today, items, staff_name="بله", reported_total=amount, note=note)
    con.commit()


def _record_expense(con, today, category, amount, note=""):
    cat = (category or "عمومی").strip()
    ledger.add_expense(con, cat, today, amount, vendor=None, tracking=None, note=note)
    con.commit()


def _handle_text(con, chat_id, text):
    t = jalali.norm_digits(text).strip()
    today = jalali.today_jdate()

    if t in ("/start", "شروع", "سلام", "راهنما"):
        send_msg(
            chat_id,
            "سلام! چطور می‌توانم کمکتان کنم؟\n"
            "می‌توانید به زبان ساده بنویسید یا عکس فاکتور و رسید بفرستید:\n"
            "• امروز چقدر فروختم؟ یا فروش دیروز چقدر بود؟\n"
            "• بدهی کل چقدره؟\n"
            "• ثبت فروش / ثبت هزینه با توضیح طبیعی",
        )
        return

    try:
        ai_res = _ask_ai_smart(con, t)
    except Exception:
        ai_res = None

    if isinstance(ai_res, dict):
        action = ai_res.get("action")
        if action == "sale":
            amt = int(ai_res.get("amount") or 0)
            if amt > 0:
                model = (ai_res.get("model") or "فروش سریع").strip()
                _record_sale(con, today, amt, model=model, note=t)
                send_msg(chat_id, f"✅ فروش {amt:,} تومان ثبت شد.")
                return
        elif action == "expense":
            amt = int(ai_res.get("amount") or 0)
            if amt > 0:
                cat = (ai_res.get("category") or "عمومی").strip()
                _record_expense(con, today, cat, amt, note=t)
                send_msg(chat_id, f"✅ هزینه «{cat}» به مبلغ {amt:,} تومان ثبت شد.")
                return
        elif action == "reply" and ai_res.get("text"):
            send_msg(chat_id, str(ai_res["text"]).strip())
            return

    if t.startswith("هزینه"):
        amt = _parse_amount(t)
        if amt:
            rest = re.sub(r"^هزینه\s*", "", t).strip()
            cat = rest.split()[0] if rest.split() else "عمومی"
            _record_expense(con, today, cat, amt, note=t)
            send_msg(chat_id, f"✅ هزینه «{cat}» به مبلغ {amt:,} تومان ثبت شد.")
            return

    if t.startswith("فروش"):
        amt = _parse_amount(t)
        if amt:
            _record_sale(con, today, amt, note=t)
            send_msg(chat_id, f"✅ فروش {amt:,} تومان ثبت شد.")
            return

    if "دیروز" in t and "فروش" in t:
        y = jalali.add_days(today, -1)
        row = con.execute(
            "SELECT COALESCE(SUM(total_amount),0) AS amt FROM daily_sales WHERE jdate = ?",
            (y,),
        ).fetchone()
        send_msg(chat_id, f"فروش دیروز ({y}): {int(row['amt']):,} تومان")
        return

    if "بدهی" in t:
        due = sum(max(0, int(r["balance"])) for r in ledger.supplier_stats(con))
        send_msg(chat_id, f"جمع بدهی: {due:,} تومان")
        return

    send_msg(
        chat_id,
        "پیامتان را متوجه نشدم؛ می‌توانید عکس فاکتور/رسید بفرستید یا سؤال/گزارش خود را به زبان ساده بپرسید.",
    )


def _handle_photo(con, user_dir, chat_id, msg):
    caption = jalali.norm_digits(msg.get("caption") or "").lower()
    doc_type = "invoice"
    if "رسید" in caption or "پرداخت" in caption or "واریز" in caption:
        doc_type = "payment"
    elif "هزینه" in caption or "قبض" in caption:
        doc_type = "expense"
    elif "فروش" in caption:
        doc_type = "sale"

    img_bytes, media_type = _download_bale_photo(msg.get("photo") or [])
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
        f"📥 عکس در بایگانی ذخیره و در صف بازبینی ثبت شد (#{doc_id} - {label}).",
    )


def verify_secret(headers):
    if not WEBHOOK_SECRET:
        return True
    token = (headers.get("X-Bale-Bot-Api-Secret-Token") or "").strip()
    return token == WEBHOOK_SECRET


def process_update(update):
    msg = (update or {}).get("message") or {}
    chat_id = (msg.get("chat") or {}).get("id")
    if not chat_id:
        return
    con, user_dir = connect_user_db(chat_id)
    try:
        text = (msg.get("text") or "").strip()
        if text:
            _handle_text(con, chat_id, text)
        elif msg.get("photo"):
            _handle_photo(con, user_dir, chat_id, msg)
    finally:
        con.close()