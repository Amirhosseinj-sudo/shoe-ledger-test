# -*- coding: utf-8 -*-
"""خواندن مدارک: اول با هوش مصنوعی (اگر کلید تنظیم باشد)، در غیر این صورت یا در خطا با Tesseract محلی."""
import base64
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

import jalali

BASE = Path(__file__).parent

DEFAULT_API_URL = os.environ.get(
    "SHOE_LEDGER_API_URL", "https://api.avalai.ir/v1/chat/completions"
).strip()
DEFAULT_MODEL = os.environ.get("SHOE_LEDGER_MODEL", "gemini-2.5-flash").strip()

BASE_INVOICE_PROMPT = """این عکس یک فاکتور خرید کیف و کفش فارسی (احتمالاً با خط نستعلیق یا دست‌خط بازاری) است.
قواعد مهم:
1. مبالغ به تومان هستند. اگر بالای فاکتور چاپی «ریال» یا «۴ ماه مهلت» نوشته شده، صوری است؛ ملاک نوشته دست‌نویس و تومان است.
2. خریدار معمولاً «پیمان پاکیزه‌کار» است.
3. اگر عددی یا کلمه‌ای ناخوانا است هرگز حدس نزن؛ مقدار آن را null بگذار و نام فیلد را در unreadable بیاور.
4. اعداد را بدون کاما و به صورت عدد صحیح انگلیسی بنویس. شماره فاکتور را به‌صورت متن (با حفظ صفر ابتدا مثل "0312") بنویس.

فقط یک JSON معتبر برگردان با این ساختار و بدون هیچ متن اضافه:
{
  "supplier": "نام تولیدی یا null",
  "owner": "نام صاحب/مسئول تولیدی یا null",
  "invoice_no": "شماره فاکتور به‌صورت متن یا null",
  "jdate": "YYYY/MM/DD شمسی یا null",
  "buyer": "نام خریدار یا پیمان پاکیزه‌کار",
  "seller_rep": "مسئول فروش یا null",
  "items": [
    {
      "model": "نام یا کد مدل کیف یا کفش",
      "color": "رنگ یا null",
      "size_range": "سایز مثلاً 32-37 یا null",
      "qty": 0,
      "unit_price": 0,
      "discount_pct": 0
    }
  ],
  "subtotal": 0,
  "discount": 0,
  "total": 0,
  "unreadable": ["نام فیلدهایی که مطمئن نیستی"]
}"""

BASE_PAYMENT_PROMPT = """این عکس رسید واریز وجه (اسکرین‌شات بانکی / کارت‌به‌کارت / پایا / ساتنا) است.
قواعد مهم:
1. مبلغ را به تومان برگردان. اگر روی رسید به ریال نوشته شده، عدد را بر ۱۰ تقسیم کن و unit_seen را "rial" بگذار؛ اگر به تومان است unit_seen را "toman" بگذار.
2. اعداد را بدون کاما و به صورت عدد صحیح انگلیسی بنویس.
3. اگر چیزی ناخوانا است مقدار null بگذار و هرگز حدس نزن.

فقط یک JSON معتبر برگردان، بدون هیچ متن اضافه:
{
  "supplier": "نام گیرنده وجه یا null",
  "amount": 0,
  "jdate": "YYYY/MM/DD شمسی یا null",
  "tracking": "شماره پیگیری یا ارجاع یا null",
  "unit_seen": "toman یا rial"
}"""

BASE_EXPENSE_PROMPT = """این عکس یک فاکتور یا رسید هزینه فروشگاه است (مثل پیک، باربری، اجاره، تعمیرات، پست، حقوق و دستمزد، قبض برق/انشعابات، شارژ ماهیانه).
قواعد مهم:
1. مبلغ را به تومان برگردان. اگر قبض یا رسید به ریال است عدد را بر ۱۰ تقسیم کن و unit_seen را "rial" بگذار.
2. دسته‌بندی را از بین یکی از گزینه‌های زیر انتخاب کن:
   پیک | باربری | اجاره | تعمیرات | پست | حقوق و دستمزد | انشعابات (برق) | شارژ ماهیانه
3. اعداد را بدون کاما و به صورت عدد صحیح انگلیسی بنویس. اگر چیزی ناخوانا است null بگذار.

فقط یک JSON معتبر برگردان، بدون هیچ متن اضافه:
{
  "category": "نام دسته‌بندی هزینه یا null",
  "jdate": "YYYY/MM/DD شمسی یا null",
  "amount": 0,
  "vendor": "نام شرکت/پیک/باربری/توضیح کوتاه یا null",
  "tracking": "شماره پیگیری یا شماره قبض/فاکتور یا null",
  "note": "توضیحات تکمیلی یا null",
  "unit_seen": "toman یا rial"
}"""

BASE_SALES_PROMPT = """این عکس یک برگه یادداشت دست‌نویس فروش فروشگاه کیف و کفش است که فروشنده نوشته است.
قواعد مهم:
1. مبالغ به تومان هستند. اگر قیمت به صورت خلاصه نوشته شده (مثلاً 2500 یا 2/5 میلیون) عدد کامل به تومان (مثلاً 2500000) برگردان.
2. هر ردیف فروش شامل مدل کیف یا کفش، رنگ (در صورت وجود)، سایز (در صورت وجود)، تعداد (جفت / عدد) (اگر ننوشته 1)، قیمت فروش هر واحد و تخفیف (در صورت وجود) است.
3. اگر جمع کل پایین برگه با دست‌خط نوشته شده، آن را در reported_total بنویس تا با جمع محاسبه‌شده کنترل مغایرت شود.
4. اگر چیزی ناخوانا است null بگذار و نامش را در unreadable بیاور؛ هرگز حدس نزن.

فقط یک JSON معتبر برگردان، بدون هیچ متن اضافه:
{
  "jdate": "YYYY/MM/DD شمسی یا null",
  "staff_name": "نام فروشنده یا null",
  "items": [
    {
      "model": "نام یا کد مدل کیف یا کفش",
      "color": "رنگ یا null",
      "size_range": "سایز یا null",
      "qty": 1,
      "sale_price": 0,
      "discount": 0
    }
  ],
  "reported_total": null,
  "unreadable": []
}"""


def get_api_config():
    key = os.environ.get("SHOE_LEDGER_API_KEY", "").strip()
    url = DEFAULT_API_URL
    model = DEFAULT_MODEL
    cfg_file = BASE / "api_config.json"
    if cfg_file.exists():
        try:
            data = json.loads(cfg_file.read_text(encoding="utf-8"))
            if not key:
                key = str(data.get("api_key", "")).strip()
            if data.get("api_url"):
                url = str(data.get("api_url")).strip()
            if data.get("model"):
                model = str(data.get("model")).strip()
        except Exception:
            pass
    return key, url, model


def save_api_config(api_key, api_url=None, model=None):
    cfg_file = BASE / "api_config.json"
    old_key, _, _ = get_api_config()
    final_key = (api_key or "").strip() or old_key
    data = {
        "api_key": final_key,
        "api_url": (api_url or DEFAULT_API_URL).strip(),
        "model": (model or DEFAULT_MODEL).strip(),
    }
    cfg_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _format_hints(hints):
    if not hints:
        return ""
    lines = ["\n\nراهنمای دست‌خط و اصلاح‌های قبلی ثبت‌شده توسط کاربر (حتماً در خواندن رعایت کن):"]
    for h in hints:
        lines.append(
            f"- در «{h['entity_key']}»، فیلد {h['field_name']}: عبارت شبیه «{h['raw_value']}» در واقع «{h['fixed_value']}» است."
        )
    return "\n".join(lines)


def build_prompt(doc_type, hints=None):
    if doc_type == "invoice":
        base = BASE_INVOICE_PROMPT
    elif doc_type == "payment":
        base = BASE_PAYMENT_PROMPT
    elif doc_type == "expense":
        base = BASE_EXPENSE_PROMPT
    elif doc_type == "sale":
        base = BASE_SALES_PROMPT
    else:
        raise ValueError("نوع سند نامعتبر است.")
    return base + _format_hints(hints)


def parse_json_text(text):
    if not text:
        raise RuntimeError("پاسخ خالی دریافت شد.")
    cleaned = jalali.norm_digits(text)
    m = re.search(r"\{.*\}", cleaned, re.S)
    if not m:
        raise RuntimeError("ساختار JSON در پاسخ پیدا نشد.")
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError as e:
        raise RuntimeError(f"خطا در تفسیر JSON: {e}")


def _call_vision_api(image_bytes, media_type, prompt_text, max_tokens=2200):
    key, url, model = get_api_config()
    if not key:
        raise RuntimeError(
            "کلید API تنظیم نشده است. می‌توانید در بخش «لاگ و تنظیمات» کلید API را وارد کنید، "
            "یا از تب «روش بدون API (کپی پرامپت / پیست JSON)» استفاده کنید."
        )
    b64 = base64.b64encode(image_bytes).decode("ascii")
    data_uri = f"data:{media_type};base64,{b64}"
    payload = {
        "model": model,
        "max_tokens": max_tokens,
        "temperature": 0.1,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt_text},
                    {"type": "image_url", "image_url": {"url": data_uri}},
                ],
            }
        ],
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            resp_data = json.load(resp)
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"خطای سرویس API ({e.code}): {err_body[:250]}")
    except Exception as e:
        raise RuntimeError(f"خطا در ارتباط با سرویس: {e}")

    try:
        content = resp_data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise RuntimeError("ساختار پاسخ سرویس API غیرمنتظره بود.")
    return parse_json_text(content)


def normalize_invoice_dict(inv):
    if not isinstance(inv, dict):
        return {}
    out = dict(inv)
    for k in ("supplier", "owner", "invoice_no", "jdate", "buyer", "seller_rep"):
        if out.get(k) is not None:
            out[k] = jalali.norm_digits(out[k])
    items = []
    for it in out.get("items") or []:
        if not isinstance(it, dict):
            continue
        items.append({
            "model": jalali.norm_digits(it.get("model") or ""),
            "color": jalali.norm_digits(it.get("color")) if it.get("color") else None,
            "size_range": jalali.norm_digits(it.get("size_range")) if it.get("size_range") else None,
            "qty": int(float(jalali.norm_digits(it.get("qty") or 0).replace(",", "") or 0)),
            "unit_price": int(float(jalali.norm_digits(it.get("unit_price") or 0).replace(",", "") or 0)),
            "discount_pct": float(jalali.norm_digits(it.get("discount_pct") or 0).replace(",", "") or 0),
        })
    out["items"] = items
    for k in ("subtotal", "discount", "total"):
        if out.get(k) is not None:
            try:
                out[k] = int(float(jalali.norm_digits(out[k]).replace(",", "")))
            except ValueError:
                out[k] = None
    return out


def normalize_payment_dict(pay):
    if not isinstance(pay, dict):
        return {}
    out = dict(pay)
    for k in ("supplier", "jdate", "tracking", "unit_seen"):
        if out.get(k) is not None:
            out[k] = jalali.norm_digits(out[k])
    if out.get("amount") is not None:
        try:
            out["amount"] = int(float(jalali.norm_digits(out["amount"]).replace(",", "")))
        except ValueError:
            out["amount"] = 0
    return out


def normalize_expense_dict(exp):
    if not isinstance(exp, dict):
        return {}
    out = dict(exp)
    for k in ("category", "jdate", "vendor", "tracking", "note", "unit_seen"):
        if out.get(k) is not None:
            out[k] = jalali.norm_digits(out[k])
    if out.get("amount") is not None:
        try:
            out["amount"] = int(float(jalali.norm_digits(out["amount"]).replace(",", "")))
        except ValueError:
            out["amount"] = 0
    return out


def normalize_sale_dict(sale):
    if not isinstance(sale, dict):
        return {}
    out = dict(sale)
    for k in ("jdate", "staff_name"):
        if out.get(k) is not None:
            out[k] = jalali.norm_digits(out[k])
    items = []
    for it in out.get("items") or []:
        if not isinstance(it, dict):
            continue
        items.append({
            "model": jalali.norm_digits(it.get("model") or ""),
            "color": jalali.norm_digits(it.get("color")) if it.get("color") else None,
            "size_range": jalali.norm_digits(it.get("size_range")) if it.get("size_range") else None,
            "qty": int(float(jalali.norm_digits(it.get("qty") or 1).replace(",", "") or 1)),
            "sale_price": int(float(jalali.norm_digits(it.get("sale_price") or 0).replace(",", "") or 0)),
            "discount": int(float(jalali.norm_digits(it.get("discount") or 0).replace(",", "") or 0)),
        })
    out["items"] = items
    if out.get("reported_total") is not None:
        try:
            out["reported_total"] = int(float(jalali.norm_digits(out["reported_total"]).replace(",", "")))
        except ValueError:
            out["reported_total"] = None
    return out


def _find_tesseract():
    env_cmd = os.environ.get("TESSERACT_CMD", "").strip()
    if env_cmd and Path(env_cmd).exists():
        return env_cmd
    found = shutil.which("tesseract")
    if found:
        return found
    for candidate in (
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
    ):
        if Path(candidate).exists():
            return candidate
    return None


def _run_tesseract_text(image_bytes, orig_ext=".jpg"):
    cmd = _find_tesseract()
    if not cmd:
        return ""
    suffix = orig_ext if orig_ext in (".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff") else ".jpg"
    with tempfile.TemporaryDirectory() as td:
        in_path = Path(td) / f"scan{suffix}"
        out_base = Path(td) / "out"
        in_path.write_bytes(image_bytes)

        # بررسی اینکه زبان فارسی (fas) نصب است یا فقط انگلیسی
        langs = ""
        try:
            chk = subprocess.run([cmd, "--list-langs"], capture_output=True, text=True, timeout=10)
            available = set((chk.stdout or "").split())
            wanted = [x for x in ("fas", "eng") if x in available]
            langs = "+".join(wanted)
        except Exception:
            langs = ""

        args = [cmd, str(in_path), str(out_base), "--psm", "6"]
        if langs:
            args.extend(["-l", langs])

        try:
            subprocess.run(args, capture_output=True, timeout=45)
        except Exception:
            return ""

        txt_file = Path(str(out_base) + ".txt")
        if txt_file.exists():
            return jalali.norm_digits(txt_file.read_text(encoding="utf-8", errors="replace"))
        return ""


def _apply_hints_to_text(text, hints):
    if not text or not hints:
        return text
    out = text
    for h in hints:
        raw_v = jalali.norm_digits(h.get("raw_value") or "")
        fix_v = jalali.norm_digits(h.get("fixed_value") or "")
        if raw_v and fix_v and raw_v != fix_v:
            out = out.replace(raw_v, fix_v)
    return out


def _extract_numbers_toman(text):
    nums = []
    for m in re.findall(r"[0-9][0-9,،\s]{2,}", text):
        cleaned = re.sub(r"[,،\s]", "", m)
        if cleaned.isdigit():
            val = int(cleaned)
            if val >= 1000:
                nums.append(val)
    return nums


def _extract_jdate(text):
    m = re.search(r"(13\d\d|14\d\d)[/\-.](0?[1-9]|1[0-2])[/\-.](0?[1-9]|[12]\d|3[01])", text)
    if not m:
        return None
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    return f"{y:04d}/{mo:02d}/{d:02d}"




def _ocr_extract_invoice(image_bytes, orig_ext=".jpg", hints=None, default_buyer=""):
    raw_txt = _apply_hints_to_text(_run_tesseract_text(image_bytes, orig_ext), hints)
    lines = [ln.strip() for ln in raw_txt.splitlines() if ln.strip()]
    nums = _extract_numbers_toman(raw_txt)
    jdate = _extract_jdate(raw_txt) or jalali.today_jdate()

    inv_no = None
    m_no = re.search(r"(?:شماره|فاکتور|no|num)[:\s\-]*([0-9A-Za-z\-]+)", raw_txt, re.I)
    if m_no:
        inv_no = m_no.group(1)[:20]

    party = None
    for ln in lines[:4]:
        if not re.fullmatch(r"[0-9/.,\-:\s]+", ln) and len(ln) >= 2:
            party = ln[:50]
            break

    total_guess = max(nums) if nums else 0
    items = []
    if total_guess > 0:
        items.append({
            "model": (lines[1][:40] if len(lines) > 1 and not re.fullmatch(r"[0-9/.,\-:\s]+", lines[1]) else "قلم پیشنهادی OCR"),
            "color": None,
            "size_range": None,
            "qty": 1,
            "unit_price": total_guess,
            "discount_pct": 0,
        })

    return {
        "supplier": party or "",
        "invoice_no": inv_no or "",
        "jdate": jdate,
        "due_date": "",
        "buyer": default_buyer or "",
        "tag": "",
        "reported_total": total_guess if total_guess > 0 else None,
        "items": items,
        "ocr_found": bool(raw_txt.strip()),
        "raw_text": raw_txt[:600],
    }


def _ocr_extract_payment(image_bytes, orig_ext=".jpg", hints=None):
    raw_txt = _apply_hints_to_text(_run_tesseract_text(image_bytes, orig_ext), hints)
    nums = _extract_numbers_toman(raw_txt)
    jdate = _extract_jdate(raw_txt) or jalali.today_jdate()
    m_tr = re.search(r"(?:پیگیری|ارجاع|ref|trace)[:\s\-]*([0-9A-Za-z]+)", raw_txt, re.I)
    return {
        "supplier": "",
        "amount": max(nums) if nums else 0,
        "jdate": jdate,
        "tracking": m_tr.group(1)[:25] if m_tr else "",
        "ocr_found": bool(raw_txt.strip()),
    }


def _ocr_extract_expense(image_bytes, orig_ext=".jpg", hints=None, default_category=""):
    raw_txt = _apply_hints_to_text(_run_tesseract_text(image_bytes, orig_ext), hints)
    lines = [ln.strip() for ln in raw_txt.splitlines() if ln.strip()]
    nums = _extract_numbers_toman(raw_txt)
    jdate = _extract_jdate(raw_txt) or jalali.today_jdate()
    vendor = ""
    for ln in lines[:3]:
        if not re.fullmatch(r"[0-9/.,\-:\s]+", ln) and len(ln) >= 2:
            vendor = ln[:50]
            break
    return {
        "category": default_category or "",
        "jdate": jdate,
        "amount": max(nums) if nums else 0,
        "vendor": vendor,
        "tracking": "",
        "note": "",
        "ocr_found": bool(raw_txt.strip()),
    }


def _ocr_extract_sale(image_bytes, orig_ext=".jpg", hints=None):
    raw_txt = _apply_hints_to_text(_run_tesseract_text(image_bytes, orig_ext), hints)
    nums = _extract_numbers_toman(raw_txt)
    jdate = _extract_jdate(raw_txt) or jalali.today_jdate()
    items = []
    if nums:
        items.append({
            "model": "مورد پیشنهادی OCR",
            "color": None,
            "size_range": None,
            "qty": 1,
            "sale_price": nums[0],
            "discount": 0,
        })
    return {
        "jdate": jdate,
        "staff_name": "",
        "items": items,
        "reported_total": max(nums) if len(nums) > 1 else None,
        "ocr_found": bool(raw_txt.strip()),
    }



def _mime_for(orig_ext):
    return {".png": "image/png", ".webp": "image/webp", ".tif": "image/tiff", ".tiff": "image/tiff"}.get(
        (orig_ext or ".jpg").lower(), "image/jpeg")


def ai_enabled():
    key, _, _ = get_api_config()
    return bool(key)


_NORMALIZERS = {
    "invoice": normalize_invoice_dict,
    "payment": normalize_payment_dict,
    "expense": normalize_expense_dict,
    "sale": normalize_sale_dict,
}


def _ai_extract(doc_type, image_bytes, orig_ext, hints):
    text = _call_vision_api(image_bytes, _mime_for(orig_ext), build_prompt(doc_type, hints))
    data = _NORMALIZERS[doc_type](text)
    data["ocr_found"] = True
    return data


def _with_fallback(doc_type, ocr_fn, image_bytes, orig_ext, hints, **kw):
    if ai_enabled():
        try:
            return _ai_extract(doc_type, image_bytes, orig_ext, hints)
        except Exception as e:
            data = ocr_fn(image_bytes, orig_ext, hints, **kw)
            data["ai_error"] = str(e)[:300]
            return data
    return ocr_fn(image_bytes, orig_ext, hints, **kw)


def extract_invoice(image_bytes, orig_ext=".jpg", hints=None, default_buyer=""):
    return _with_fallback("invoice", _ocr_extract_invoice, image_bytes, orig_ext, hints, default_buyer=default_buyer)


def extract_payment(image_bytes, orig_ext=".jpg", hints=None):
    return _with_fallback("payment", _ocr_extract_payment, image_bytes, orig_ext, hints)


def extract_expense(image_bytes, orig_ext=".jpg", hints=None, default_category=""):
    return _with_fallback("expense", _ocr_extract_expense, image_bytes, orig_ext, hints, default_category=default_category)


def extract_sale(image_bytes, orig_ext=".jpg", hints=None):
    return _with_fallback("sale", _ocr_extract_sale, image_bytes, orig_ext, hints)


def check_invoice(inv):
    warnings = []
    if inv.get('ai_error'):
        warnings.append('خواندن با هوش مصنوعی ناموفق بود و OCR محلی استفاده شد: ' + inv['ai_error'])
    items = inv.get("items") or []
    gross_sum = net_sum = 0
    for it in items:
        qty = it.get("qty") or 0
        unit = it.get("unit_price") or 0
        pct = it.get("discount_pct") or 0
        gross = qty * unit
        net = gross - round(gross * pct / 100)
        gross_sum += gross
        net_sum += net
    rep = inv.get("reported_total")
    if rep is not None and rep > 0 and net_sum > 0 and rep != net_sum:
        warnings.append(f"اختلاف مبلغ نوشته‌شده ({rep:,}) با جمع ردیف‌ها ({net_sum:,}) به میزان {abs(rep - net_sum):,} تومان.")
    return warnings


def check_sale(sale):
    warnings = []
    if sale.get('ai_error'):
        warnings.append('خواندن با هوش مصنوعی ناموفق بود و OCR محلی استفاده شد: ' + sale['ai_error'])
    items = sale.get("items") or []
    calc_total = sum(((it.get("qty") or 0) * (it.get("sale_price") or 0)) - (it.get("discount") or 0) for it in items)
    rep = sale.get("reported_total")
    if rep is not None and rep > 0 and calc_total > 0 and rep != calc_total:
        warnings.append(f"اختلاف جمع برگه ({rep:,}) با جمع ردیف‌ها ({calc_total:,}) به میزان {abs(rep - calc_total):,} تومان.")
    return warnings


def ocr_status():
    """وضعیت OCR محلی برای نمایش در صفحه‌ی تنظیمات."""
    cmd = _find_tesseract()
    if not cmd:
        return {"found": False, "fas": False, "path": ""}
    try:
        chk = subprocess.run([cmd, "--list-langs"], capture_output=True, text=True, timeout=10)
        langs = set((chk.stdout or "").split())
    except Exception:
        langs = set()
    return {"found": True, "fas": "fas" in langs, "path": cmd}
