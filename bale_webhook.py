"""هندلر Webhook ربات بله برای اتصال به app.py (بدون نیاز به Worker پولی در Render)."""
import base64
import json
import os
import re
import sqlite3
import time
import urllib.parse
import urllib.request
from pathlib import Path

import extract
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

USER_DB_DIR = Path(os.environ.get("USER_DB_DIR", "").strip() or str(ledger.DATA_DIR / "user_dbs"))
WEB_APP_URL = os.environ.get("SHOE_LEDGER_WEB_URL", "https://shoe-ledger-test.onrender.com").rstrip("/")

BALE_API = f"https://tapi.bale.ai/bot{BOT_TOKEN}"
BALE_FILE = f"https://tapi.bale.ai/file/bot{BOT_TOKEN}"

MAIN_MENU_KEYBOARD = {
    "keyboard": [
        [{"text": "🧾 فاکتور خرید"}, {"text": "💳 پرداخت و مانده"}],
        [{"text": "💸 هزینه"}, {"text": "🛍️ فروش"}],
        [{"text": "📦 موجودی انبار"}, {"text": "📊 گزارش و مغایرت"}],
        [{"text": "🗂️ بایگانی اسناد"}, {"text": "🌐 باز کردن وب‌اپ"}],
    ],
    "resize_keyboard": True,
}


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


def send_msg(chat_id, text, reply_markup=None):
    payload = {"chat_id": chat_id, "text": text}
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup
    return _bale_req("sendMessage", payload)


def answer_callback(callback_query_id, text=""):
    if not callback_query_id:
        return
    try:
        _bale_req("answerCallbackQuery", {"callback_query_id": callback_query_id, "text": text[:180]})
    except Exception:
        pass


def set_webhook(webhook_url):
    return _bale_req("setWebhook", {"url": webhook_url})


def connect_user_db(chat_id):
    user_dir = USER_DB_DIR / f"user_{chat_id}"
    user_dir.mkdir(parents=True, exist_ok=True)
    con = ledger.connect(user_dir / "ledger.db")
    con.execute(
        """CREATE TABLE IF NOT EXISTS bot_sessions (
            chat_id INTEGER PRIMARY KEY,
            state_json TEXT,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        )"""
    )
    con.commit()
    return con, user_dir


def _get_session(con, chat_id):
    row = con.execute("SELECT state_json FROM bot_sessions WHERE chat_id = ?", (chat_id,)).fetchone()
    if not row or not row["state_json"]:
        return {}
    try:
        return json.loads(row["state_json"])
    except Exception:
        return {}


def _set_session(con, chat_id, state):
    if not state:
        con.execute("DELETE FROM bot_sessions WHERE chat_id = ?", (chat_id,))
    else:
        con.execute(
            """INSERT INTO bot_sessions(chat_id, state_json, updated_at)
               VALUES(?, ?, CURRENT_TIMESTAMP)
               ON CONFLICT(chat_id) DO UPDATE SET state_json = excluded.state_json, updated_at = CURRENT_TIMESTAMP""",
            (chat_id, json.dumps(state, ensure_ascii=False)),
        )
    con.commit()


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


def _download_bale_file(file_id, default_mime="audio/ogg"):
    if not file_id:
        return None, default_mime
    info = _bale_req("getFile", {"file_id": file_id})
    file_path = ((info.get("result") or {}).get("file_path") or "").strip()
    if not file_path:
        return None, default_mime
    url = f"{BALE_FILE}/{urllib.parse.quote(file_path)}"
    with urllib.request.urlopen(url, timeout=30) as resp:
        data = resp.read()
    ext = file_path.rsplit(".", 1)[-1].lower() if "." in file_path else ""
    mime = {
        "ogg": "audio/ogg",
        "oga": "audio/ogg",
        "mp3": "audio/mpeg",
        "wav": "audio/wav",
        "m4a": "audio/mp4",
        "aac": "audio/aac",
        "flac": "audio/flac",
    }.get(ext, default_mime)
    return data, mime


def _transcribe_audio(audio_bytes, mime_type="audio/ogg"):
    if not API_URL or not API_KEY:
        return None
    b64 = base64.b64encode(audio_bytes).decode("ascii")
    prompt = (
        "این یک پیام صوتی فارسی مربوط به حسابداری فروشگاه کیف و کفش است. "
        "دقیقاً متن گفته‌شده را به فارسی روان بنویس. اعداد و مبالغ را دقیق بنویس. "
        "فقط خود متن را برگردان و هیچ توضیح اضافه‌ای ننویس."
    )

    if "generativelanguage.googleapis.com" in API_URL or "/v1beta/openai/" in API_URL:
        model_name = API_MODEL.replace("models/", "")
        parsed_api = urllib.parse.urlparse(API_URL)
        base_origin = f"{parsed_api.scheme}://{parsed_api.netloc}"
        url = f"{base_origin}/v1beta/models/{model_name}:generateContent"
        payload = {
            "contents": [
                {
                    "parts": [
                        {"text": prompt},
                        {"inline_data": {"mime_type": mime_type, "data": b64}},
                    ]
                }
            ],
            "generationConfig": {"temperature": 0.1},
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": API_KEY,
            },
        )
        with urllib.request.urlopen(req, timeout=35) as resp:
            res = json.loads(resp.read().decode("utf-8"))
        cands = res.get("candidates") or []
        parts = ((cands[0].get("content") or {}).get("parts") or []) if cands else []
        text = " ".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
        return text or None

    endpoint = API_URL.rstrip("/")
    if not endpoint.endswith("/chat/completions"):
        endpoint += "/chat/completions"
    fmt = {
        "audio/mpeg": "mp3",
        "audio/wav": "wav",
        "audio/mp4": "m4a",
        "audio/ogg": "ogg",
    }.get(mime_type, "ogg")
    payload = {
        "model": API_MODEL,
        "temperature": 0.1,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "input_audio", "input_audio": {"data": b64, "format": fmt}},
                ],
            }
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
    with urllib.request.urlopen(req, timeout=35) as resp:
        res = json.loads(resp.read().decode("utf-8"))
    choices = res.get("choices") or []
    return ((choices[0].get("message") or {}).get("content") or "").strip() or None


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


def _fmt(n):
    return f"{int(n or 0):,}"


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


def _invoice_preview_text(draft, warnings=None):
    items = draft.get("items") or []
    total_qty = sum(int(it.get("qty") or 0) for it in items)
    calc_total = 0
    lines = []
    for i, it in enumerate(items, 1):
        qty = int(it.get("qty") or 0)
        unit = int(it.get("unit_price") or 0)
        pct = float(it.get("discount_pct") or 0)
        gross = qty * unit
        net = gross - round(gross * pct / 100.0)
        calc_total += net
        model = it.get("model") or "کالا"
        lines.append(f"  {i}. {model} | تعداد: {qty} | فی: {_fmt(unit)} | جمع: {_fmt(net)}")
    reported = draft.get("reported_total")
    final_total = int(reported) if reported else calc_total
    txt = (
        "🧾 پیش‌نمایش فاکتور استخراج‌شده:\n"
        f"• تولیدی: {draft.get('supplier') or 'نامشخص'}\n"
        f"• شماره فاکتور: {draft.get('invoice_no') or 'نامشخص'}\n"
        f"• تاریخ: {draft.get('jdate') or jalali.today_jdate()}\n"
        f"• تعداد کل: {_fmt(total_qty)} عدد/جفت\n"
        f"• مبلغ محاسبه‌شده: {_fmt(calc_total)} تومان\n"
        f"• مبلغ نهایی ثبت: {_fmt(final_total)} تومان"
    )
    if lines:
        txt += "\nردیف‌ها:\n" + "\n".join(lines[:10])
    if warnings:
        txt += "\n⚠️ هشدار: " + " | ".join(warnings)
    txt += (
        "\n\nبرای ثبت نهایی دکمه «✅ تأیید و ثبت در حساب» را بزنید، "
        "یا برای اصلاح روی «✏️ اصلاح اطلاعات» بزنید و با متن یا وویس راحت بگویید چه چیزهایی تغییر کند."
    )
    return txt


def _draft_buttons(doc_id):
    return {
        "inline_keyboard": [
            [
                {"text": "✅ تأیید و ثبت در حساب", "callback_data": f"inv_save:{doc_id}"},
                {"text": "✏️ اصلاح اطلاعات", "callback_data": f"inv_edit:{doc_id}"},
            ],
            [{"text": "❌ لغو", "callback_data": f"inv_cancel:{doc_id}"}],
        ]
    }


def _apply_invoice_patch(draft, text):
    t = jalali.norm_digits(text).strip()
    changed = False

    m_sup = re.search(r"(?:تولیدی|فروشنده|نام)\s*[:：]\s*([^/\n]+)", t)
    if m_sup:
        draft["supplier"] = m_sup.group(1).strip()
        changed = True
    m_no = re.search(r"(?:شماره|فاکتور)\s*[:：]?\s*([0-9A-Za-z_-]+)", t)
    if m_no and ("تومان" not in t and "مبلغ" not in t):
        draft["invoice_no"] = m_no.group(1).strip()
        changed = True
    m_date = re.search(r"(14\d\d/\d{1,2}/\d{1,2})", t)
    if m_date:
        try:
            draft["jdate"] = jalali.parse_jdate(m_date.group(1))
            changed = True
        except Exception:
            pass

    if "مبلغ" in t or "جمع" in t or "تومان" in t or "میلیون" in t:
        amt = _parse_amount(t)
        if amt:
            draft["reported_total"] = amt
            items = draft.get("items") or []
            if len(items) == 1:
                q = max(1, int(items[0].get("qty") or 1))
                items[0]["qty"] = q
                items[0]["unit_price"] = amt // q
                items[0]["discount_pct"] = 0
                items[0]["line_total"] = amt
                draft["reported_total"] = None
            changed = True

    if not changed and "/" in t:
        parts = [p.strip() for p in t.split("/") if p.strip()]
        if parts:
            draft["supplier"] = parts[0]
            changed = True
        if len(parts) > 1:
            amt = _parse_amount(parts[1])
            if amt:
                draft["reported_total"] = amt
            else:
                draft["invoice_no"] = parts[1]
        if len(parts) > 2:
            draft["invoice_no"] = parts[2]

    return draft


def _apply_invoice_patch_ai(draft, text):
    if not API_URL or not API_KEY:
        return _apply_invoice_patch(draft, text)


def _extract_invoice_from_text_ai(text):
    today = jalali.today_jdate()
    fallback = {
        "supplier": "",
        "invoice_no": "",
        "jdate": today,
        "items": [],
        "reported_total": None,
    }
    if not API_URL or not API_KEY:
        return _apply_invoice_patch(fallback, text)

    endpoint = API_URL.rstrip("/")
    if not endpoint.endswith("/chat/completions"):
        endpoint += "/chat/completions"

    system_prompt = (
        "تو دستیار ثبت فاکتور خرید فروشگاه کیف و کفش هستی. "
        "کاربر اطلاعات یک فاکتور خرید را به زبان محاوره‌ای فارسی (از طریق متن یا وویس) گفته است. "
        "اطلاعات را دقیق استخراج کن و فقط یک JSON معتبر بدون هیچ متن اضافه با این ساختار برگردان:\n"
        '{"supplier":"نام تولیدی یا خالی","owner":null,"invoice_no":"شماره فاکتور یا خالی",'
        f'"jdate":"YYYY/MM/DD شمسی (اگر گفته نشد {today})","buyer":null,"seller_rep":null,'
        '"items":[{"model":"نام مدل کیف یا کفش","color":null,"size_range":null,"qty":1,"unit_price":0,"discount_pct":0}],'
        '"reported_total":null}\n'
        "قواعد: همه مبالغ عدد صحیح به تومان باشند (مثلاً ۸۰۰ هزار تومان = 800000، یک میلیون و نیم = 1500000). "
        "اگر فقط جمع کل گفته شد و قیمت واحد گفته نشد، قیمت واحد را از تقسیم جمع بر تعداد حساب کن یا در reported_total بگذار."
    )
    payload = {
        "model": API_MODEL,
        "temperature": 0.1,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": text},
        ],
    }
    try:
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
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.MULTILINE).strip()
        match = re.search(r"\{[\s\S]*\}", cleaned)
        if match:
            parsed = json.loads(match.group(0))
            if isinstance(parsed, dict):
                normed = extract.normalize_invoice_dict(parsed)
                if not normed.get("jdate"):
                    normed["jdate"] = today
                if "reported_total" in parsed and parsed.get("reported_total") is not None:
                    try:
                        normed["reported_total"] = int(float(jalali.norm_digits(parsed["reported_total"]).replace(",", "")))
                    except Exception:
                        normed["reported_total"] = None
                return normed
    except Exception:
        pass
    return _apply_invoice_patch(fallback, text)
    endpoint = API_URL.rstrip("/")
    if not endpoint.endswith("/chat/completions"):
        endpoint += "/chat/completions"

    system_prompt = (
        "تو دستیار ویرایش فاکتور خرید کیف و کفش هستی. "
        "پیش‌نویس فعلی فاکتور (JSON) و درخواست اصلاح کاربر به زبان محاوره‌ای فارسی به تو داده می‌شود. "
        "تمام اصلاحات خواسته‌شده توسط کاربر (تغییر نام تولیدی، شماره فاکتور، تاریخ، مبلغ کل، "
        "یا تغییر/افزودن/حذف ردیف‌های کالا در items شامل model, color, size_range, qty, unit_price, discount_pct) "
        "را دقیقاً روی JSON اعمال کن و بقیه فیلدهای دست‌نخورده را حفظ کن. "
        "مبالغ باید عدد صحیح به تومان باشند. فقط JSON نهاییِ اصلاح‌شده را بدون هیچ متن اضافه برگردان."
    )
    payload = {
        "model": API_MODEL,
        "temperature": 0.1,
        "messages": [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": (
                    f"پیش‌نویس فعلی:\n{json.dumps(draft, ensure_ascii=False)}\n\n"
                    f"درخواست اصلاح کاربر:\n{text}"
                ),
            },
        ],
    }
    try:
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
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.MULTILINE).strip()
        match = re.search(r"\{[\s\S]*\}", cleaned)
        if match:
            updated = json.loads(match.group(0))
            if isinstance(updated, dict):
                normed = extract.normalize_invoice_dict(updated)
                if "reported_total" in updated:
                    rep = updated.get("reported_total")
                    try:
                        normed["reported_total"] = int(float(jalali.norm_digits(rep).replace(",", ""))) if rep is not None else None
                    except Exception:
                        normed["reported_total"] = draft.get("reported_total")
                return normed
    except Exception:
        pass
    return _apply_invoice_patch(draft, text)


def _save_invoice_draft(con, user_dir, chat_id, doc_id, draft):
    supplier = jalali.norm_digits(draft.get("supplier") or "").strip() or "تولیدی نامشخص"
    fallback_tag = doc_id if (doc_id and int(doc_id) > 0) else (int(time.time()) % 100000)
    invoice_no = jalali.norm_digits(draft.get("invoice_no") or "").strip() or f"BALE-{fallback_tag}"
    try:
        jdate = jalali.parse_jdate(draft.get("jdate") or jalali.today_jdate())
    except Exception:
        jdate = jalali.today_jdate()

    items = draft.get("items") or []
    clean_items = []
    for it in items:
        model = jalali.norm_digits(it.get("model") or "").strip() or "کالا"
        qty = max(1, int(it.get("qty") or 1))
        unit = int(it.get("unit_price") or 0)
        pct = float(it.get("discount_pct") or 0)
        if unit <= 0:
            unit = int(draft.get("reported_total") or 0) // max(1, qty)
        if unit <= 0:
            unit = 1
        clean_items.append(
            {
                "model": model,
                "color": it.get("color"),
                "size_range": it.get("size_range"),
                "qty": qty,
                "unit_price": unit,
                "discount_pct": pct,
            }
        )

    reported = draft.get("reported_total")
    if reported is not None:
        reported = int(reported or 0) or None

    if con.execute(
        "SELECT 1 FROM invoices i JOIN suppliers s ON s.id = i.supplier_id WHERE s.name = ? AND i.invoice_no = ?",
        (supplier, invoice_no),
    ).fetchone():
        invoice_no = f"{invoice_no}-{fallback_tag}"

    ledger.add_invoice(
        con,
        supplier,
        invoice_no,
        jdate,
        draft.get("seller_rep"),
        clean_items,
        buyer=draft.get("buyer") or ledger.DEFAULT_BUYER,
        owner=draft.get("owner"),
        reported_total=reported,
    )
    if doc_id and int(doc_id) > 0:
        ledger.finalize_document(con, int(doc_id), "invoice", supplier, invoice_no, jdate)
    con.commit()

    stats = {s["name"]: s for s in ledger.supplier_stats(con)}
    sup_stat = stats.get(supplier, {})
    return (
        f"✅ فاکتور #{invoice_no} مربوط به «{supplier}» ثبت شد.\n"
        f"• خرید کل این تولیدی: {_fmt(sup_stat.get('invoiced'))} تومان ({_fmt(sup_stat.get('bought_qty'))} عدد)\n"
        f"• مانده بدهی فعلی: {_fmt(sup_stat.get('balance'))} تومان"
    )


def _send_suppliers_summary(con, chat_id):
    rows = ledger.supplier_stats(con)
    if not rows:
        send_msg(chat_id, "هنوز تولیدی یا فاکتوری ثبت نشده است.", MAIN_MENU_KEYBOARD)
        return
    total_due = sum(max(0, int(r["balance"])) for r in rows)
    lines = [f"💳 مانده حساب تولیدی‌ها (جمع بدهی: {_fmt(total_due)} تومان):"]
    for r in rows[:15]:
        lines.append(
            f"• {r['name']}: خرید {_fmt(r['invoiced'])} | پرداختی {_fmt(r['paid'])} | مانده {_fmt(r['balance'])}"
        )
    send_msg(chat_id, "\n".join(lines), MAIN_MENU_KEYBOARD)


def _send_inventory_summary(con, chat_id):
    rows = ledger.inventory_summary(con)
    if not rows:
        send_msg(chat_id, "موجودی انبار خالی است.", MAIN_MENU_KEYBOARD)
        return
    lines = ["📦 خلاصه موجودی انبار:"]
    for x in rows[:20]:
        lines.append(
            f"• {x['model']}: موجودی {int(x['stock_qty'])} | ورود {int(x['bought_qty'])} | فروش {int(x['sold_qty'])}"
        )
    send_msg(chat_id, "\n".join(lines), MAIN_MENU_KEYBOARD)


def _send_reports_summary(con, chat_id):
    ctx = _build_context(con)
    issues = ledger.detect_all_discrepancies(con)
    txt = (
        f"📊 گزارش سریع ({ctx['today']}):\n"
        f"• فروش امروز: {_fmt(ctx['sales_today']['amount'])} تومان ({ctx['sales_today']['qty']} عدد)\n"
        f"• فروش دیروز: {_fmt(ctx['sales_yesterday']['amount'])} تومان\n"
        f"• هزینه امروز: {_fmt(ctx['expenses_today'])} تومان\n"
        f"• جمع بدهی تولیدی‌ها: {_fmt(ctx['total_due'])} تومان\n"
        f"• مغایرت‌های ثبت‌شده: {len(issues)} مورد"
    )
    send_msg(chat_id, txt, MAIN_MENU_KEYBOARD)


def _send_archive_summary(con, chat_id):
    rows = con.execute("SELECT id, doc_type, entity, ref_no, jdate, saved FROM documents ORDER BY id DESC LIMIT 10").fetchall()
    if not rows:
        send_msg(chat_id, "سندی در بایگانی ثبت نشده است.", MAIN_MENU_KEYBOARD)
        return
    lines = ["🗂️ آخرین اسناد بایگانی:"]
    for r in rows:
        st = "ثبت‌شده" if r["saved"] else "در انتظار تایید"
        lbl = ledger.DOC_TYPE_FA.get(r["doc_type"], r["doc_type"])
        lines.append(f"• #{r['id']} [{lbl}] {r['entity'] or '-'} | {r['jdate'] or '-'} ({st})")
    send_msg(chat_id, "\n".join(lines), MAIN_MENU_KEYBOARD)


def _handle_text(con, chat_id, text):
    t = jalali.norm_digits(text).strip()
    today = jalali.today_jdate()
    session = _get_session(con, chat_id)

    if t in ("/start", "شروع", "سلام", "راهنما"):
        _set_session(con, chat_id, {})
        send_msg(
            chat_id,
            "سلام! از منوی پایین می‌توانید بخش موردنظر را انتخاب کنید یا مستقیم عکس فاکتور بفرستید و سؤال بپرسید.",
            MAIN_MENU_KEYBOARD,
        )
        return

    if t == "🌐 باز کردن وب‌اپ":
        send_msg(chat_id, f"لینک وب‌اپ حسابرسی:\n{WEB_APP_URL}", MAIN_MENU_KEYBOARD)
        return
    if t == "🧾 فاکتور خرید":
        _set_session(con, chat_id, {"mode": "await_invoice_photo"})
        send_msg(chat_id, "عکس فاکتور خرید را بفرستید، یا بدون عکس اطلاعات فاکتور را با متن یا وویس بگویید (مثلاً: فاکتور خرید از تولیدی نگار شماره ۴۰۲، ۱۰ جفت کفش چرم دونه‌ای ۸۰۰ هزار تومان).", MAIN_MENU_KEYBOARD)
        return
    if t == "💳 پرداخت و مانده":
        _send_suppliers_summary(con, chat_id)
        return
    if t == "💸 هزینه":
        _set_session(con, chat_id, {"mode": "await_expense"})
        send_msg(chat_id, "هزینه را به زبان ساده بنویسید (مثلاً: پیک ۳۰۰ هزار تومان) یا عکس رسید بفرستید.", MAIN_MENU_KEYBOARD)
        return
    if t == "🛍️ فروش":
        _set_session(con, chat_id, {"mode": "await_sale"})
        send_msg(chat_id, "فروش را به زبان ساده بنویسید (مثلاً: فروش کفش چرم ۱ میلیون و ۵۰۰) یا عکس برگه بفرستید.", MAIN_MENU_KEYBOARD)
        return
    if t == "📦 موجودی انبار":
        _send_inventory_summary(con, chat_id)
        return
    if t == "📊 گزارش و مغایرت":
        _send_reports_summary(con, chat_id)
        return
    if t == "🗂️ بایگانی اسناد":
        _send_archive_summary(con, chat_id)
        return

    if session.get("mode") == "edit_invoice" and session.get("doc_id") is not None:
        doc_id = int(session["doc_id"])
        draft = session.get("draft") or {}
        draft = _apply_invoice_patch_ai(draft, t)
        session["draft"] = draft
        _set_session(con, chat_id, session)
        warnings = extract.check_invoice(draft)
        send_msg(chat_id, _invoice_preview_text(draft, warnings), _draft_buttons(doc_id))
        return

    if session.get("mode") == "await_invoice_photo" or t.startswith("فاکتور") or "فاکتور خرید" in t:
        draft = _extract_invoice_from_text_ai(t)
        warnings = extract.check_invoice(draft) if draft else []
        _set_session(con, chat_id, {"mode": "review_invoice", "doc_id": 0, "draft": draft})
        send_msg(chat_id, _invoice_preview_text(draft, warnings), _draft_buttons(0))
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
                _set_session(con, chat_id, {})
                send_msg(chat_id, f"✅ فروش {_fmt(amt)} تومان ثبت شد.", MAIN_MENU_KEYBOARD)
                return
        elif action == "expense":
            amt = int(ai_res.get("amount") or 0)
            if amt > 0:
                cat = (ai_res.get("category") or "عمومی").strip()
                _record_expense(con, today, cat, amt, note=t)
                _set_session(con, chat_id, {})
                send_msg(chat_id, f"✅ هزینه «{cat}» به مبلغ {_fmt(amt)} تومان ثبت شد.", MAIN_MENU_KEYBOARD)
                return
        elif action == "reply" and ai_res.get("text"):
            send_msg(chat_id, str(ai_res["text"]).strip(), MAIN_MENU_KEYBOARD)
            return

    if t.startswith("هزینه"):
        amt = _parse_amount(t)
        if amt:
            rest = re.sub(r"^هزینه\s*", "", t).strip()
            cat = rest.split()[0] if rest.split() else "عمومی"
            _record_expense(con, today, cat, amt, note=t)
            send_msg(chat_id, f"✅ هزینه «{cat}» به مبلغ {_fmt(amt)} تومان ثبت شد.", MAIN_MENU_KEYBOARD)
            return

    if t.startswith("فروش"):
        amt = _parse_amount(t)
        if amt:
            _record_sale(con, today, amt, note=t)
            send_msg(chat_id, f"✅ فروش {_fmt(amt)} تومان ثبت شد.", MAIN_MENU_KEYBOARD)
            return

    if "دیروز" in t and "فروش" in t:
        y = jalali.add_days(today, -1)
        row = con.execute("SELECT COALESCE(SUM(total_amount),0) AS amt FROM daily_sales WHERE jdate = ?", (y,)).fetchone()
        send_msg(chat_id, f"فروش دیروز ({y}): {_fmt(row['amt'])} تومان", MAIN_MENU_KEYBOARD)
        return

    if "بدهی" in t:
        _send_suppliers_summary(con, chat_id)
        return

    send_msg(chat_id, "پیامتان را متوجه نشدم؛ از منوی پایین استفاده کنید یا عکس فاکتور بفرستید.", MAIN_MENU_KEYBOARD)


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
        send_msg(chat_id, "دریافت فایل عکس از بله ناموفق بود.", MAIN_MENU_KEYBOARD)
        return

    old_archive = ledger.ARCHIVE_ROOT
    try:
        ledger.ARCHIVE_ROOT = user_dir / "archive"
        dup_msg, doc_id = ledger.store_pending_document(con, img_bytes, media_type, doc_type)
    finally:
        ledger.ARCHIVE_ROOT = old_archive

    if dup_msg:
        send_msg(chat_id, f"⚠️ {dup_msg}", MAIN_MENU_KEYBOARD)
        return

    ext = {"image/png": ".png", "image/webp": ".webp"}.get(media_type, ".jpg")
    try:
        draft = extract.extract_invoice(img_bytes, ext)
    except Exception as e:
        draft = {"supplier": "", "invoice_no": "", "jdate": jalali.today_jdate(), "items": [], "ai_error": str(e)}

    warnings = extract.check_invoice(draft) if draft else []
    entity = jalali.norm_digits(draft.get("supplier") or "").strip() or None
    ref = jalali.norm_digits(draft.get("invoice_no") or "").strip() or None
    jdate = jalali.norm_digits(draft.get("jdate") or "").strip() or None
    ledger.save_extracted(con, doc_id, draft, draft.get("ai_error"), entity, ref, jdate)
    _set_session(con, chat_id, {"mode": "review_invoice", "doc_id": doc_id, "draft": draft})
    con.commit()

    send_msg(chat_id, _invoice_preview_text(draft, warnings), _draft_buttons(doc_id))


def _handle_voice(con, chat_id, msg):
    media = msg.get("voice") or msg.get("audio") or {}
    file_id = media.get("file_id")
    default_mime = media.get("mime_type") or "audio/ogg"
    audio_bytes, mime_type = _download_bale_file(file_id, default_mime=default_mime)
    if not audio_bytes:
        send_msg(chat_id, "دریافت فایل صوتی از بله ناموفق بود.", MAIN_MENU_KEYBOARD)
        return
    try:
        transcript = _transcribe_audio(audio_bytes, mime_type=mime_type)
    except Exception as e:
        send_msg(chat_id, f"خطا در پردازش صوت: {e}", MAIN_MENU_KEYBOARD)
        return
    if not transcript:
        send_msg(chat_id, "متن صوتی تشخیص داده نشد؛ لطفاً واضح‌تر یا با پیام متنی بفرستید.", MAIN_MENU_KEYBOARD)
        return
    send_msg(chat_id, f"🎙️ متن شنیده‌شده:\n«{transcript}»")
    _handle_text(con, chat_id, transcript)


def _handle_callback(con, user_dir, chat_id, cq):
    cq_id = cq.get("id")
    data = (cq.get("data") or "").strip()
    session = _get_session(con, chat_id)

    if data.startswith("inv_save:"):
        doc_id = int(data.split(":", 1)[1])
        draft = session.get("draft") if session.get("doc_id") == doc_id else None
        if not draft and doc_id > 0:
            row = con.execute("SELECT extracted_json FROM documents WHERE id = ?", (doc_id,)).fetchone()
            draft = json.loads(row["extracted_json"]) if row and row["extracted_json"] else {}
        if not draft:
            answer_callback(cq_id, "پیش‌نویس پیدا نشد")
            send_msg(chat_id, "پیش‌نویس این فاکتور منقضی شده است؛ لطفاً دوباره بفرستید.", MAIN_MENU_KEYBOARD)
            return
        msg_out = _save_invoice_draft(con, user_dir, chat_id, doc_id, draft)
        _set_session(con, chat_id, {})
        answer_callback(cq_id, "ثبت شد")
        send_msg(chat_id, msg_out, MAIN_MENU_KEYBOARD)
        return

    if data.startswith("inv_edit:"):
        doc_id = int(data.split(":", 1)[1])
        draft = session.get("draft") if session.get("doc_id") == doc_id else None
        if not draft and doc_id > 0:
            row = con.execute("SELECT extracted_json FROM documents WHERE id = ?", (doc_id,)).fetchone()
            draft = json.loads(row["extracted_json"]) if row and row["extracted_json"] else {}
        if not draft:
            answer_callback(cq_id, "پیش‌نویس پیدا نشد")
            send_msg(chat_id, "پیش‌نویس این فاکتور منقضی شده است؛ لطفاً دوباره بفرستید.", MAIN_MENU_KEYBOARD)
            return
        _set_session(con, chat_id, {"mode": "edit_invoice", "doc_id": doc_id, "draft": draft})
        answer_callback(cq_id, "حالت اصلاح")
        send_msg(
            chat_id,
            "اصلاحات را یک‌جا با متن یا وویس بگویید (مثلاً: تولیدی نگاره، ردیف دوم تعدادش ۱۲ تاست، ردیف سوم رو پاک کن).",
            MAIN_MENU_KEYBOARD,
        )
        return

    if data.startswith("inv_cancel:"):
        _set_session(con, chat_id, {})
        answer_callback(cq_id, "لغو شد")
        send_msg(chat_id, "ثبت فاکتور لغو شد.", MAIN_MENU_KEYBOARD)


def verify_secret(headers):
    if not WEBHOOK_SECRET:
        return True
    token = (headers.get("X-Bale-Bot-Api-Secret-Token") or "").strip()
    return token == WEBHOOK_SECRET


def process_update(update):
    upd = update or {}
    cq = upd.get("callback_query")
    if cq:
        chat_id = ((cq.get("message") or {}).get("chat") or {}).get("id")
        if not chat_id:
            return
        con, user_dir = connect_user_db(chat_id)
        try:
            _handle_callback(con, user_dir, chat_id, cq)
        finally:
            con.close()
        return

    msg = upd.get("message") or {}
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
        elif msg.get("voice") or msg.get("audio"):
            _handle_voice(con, chat_id, msg)
    finally:
        con.close()
