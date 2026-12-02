"""تقویم شمسی بدون وابستگی خارجی، سازگار با Python 3.8."""
import datetime
import re

DATE_RE = re.compile(r"^(\d{4})/(\d{2})/(\d{2})$")
DIGITS = {c: str(i) for i, c in enumerate("۰۱۲۳۴۵۶۷۸۹")}
DIGITS.update({c: str(i) for i, c in enumerate("٠١٢٣٤٥٦٧٨٩")})

MONTH_NAMES = [
    "", "فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور",
    "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند"
]


def norm_digits(s):
    return "".join(DIGITS.get(c, c) for c in str(s or "")).strip()


def is_jalali_leap(y):
    """سال کبیسه شمسی با قاعده (25*y + 11) % 33 < 8."""
    return ((25 * int(y) + 11) % 33) < 8


def month_days(y, m):
    if 1 <= m <= 6:
        return 31
    if 7 <= m <= 11:
        return 30
    if m == 12:
        return 30 if is_jalali_leap(y) else 29
    raise ValueError("ماه نامعتبر است.")


def gregorian_to_jalali(gy, gm, gd):
    g_d_m = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
    gy2 = gy + 1 if gm > 2 else gy
    days = (
        355666 + (365 * gy) + ((gy2 + 3) // 4)
        - ((gy2 + 99) // 100) + ((gy2 + 399) // 400)
        + gd + g_d_m[gm - 1]
    )
    jy = -1595 + (33 * (days // 12053))
    days %= 12053
    jy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        jy += (days - 1) // 365
        days = (days - 1) % 365
    if days < 186:
        jm = 1 + (days // 31)
        jd = 1 + (days % 31)
    else:
        jm = 7 + ((days - 186) // 30)
        jd = 1 + ((days - 186) % 30)
    return jy, jm, jd


def jalali_to_gregorian(jy, jm, jd):
    jy += 1595
    days = (
        -355668 + (365 * jy) + ((jy // 33) * 8)
        + (((jy % 33) + 3) // 4) + jd
        + ((jm - 1) * 31 if jm < 7 else ((jm - 7) * 30) + 186)
    )
    gy = 400 * (days // 146097)
    days %= 146097
    if days > 36524:
        days -= 1
        gy += 100 * (days // 36524)
        days %= 36524
        if days >= 365:
            days += 1
    gy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        gy += (days - 1) // 365
        days = (days - 1) % 365
    gd = days + 1
    sal_a = [
        0, 31,
        29 if ((gy % 4 == 0 and gy % 100 != 0) or (gy % 400 == 0)) else 28,
        31, 30, 31, 30, 31, 31, 30, 31, 30, 31
    ]
    gm = 0
    while gm < 13 and gd > sal_a[gm]:
        gd -= sal_a[gm]
        gm += 1
    return datetime.date(gy, gm, gd)


def today_jdate():
    t = datetime.date.today()
    jy, jm, jd = gregorian_to_jalali(t.year, t.month, t.day)
    return f"{jy:04d}/{jm:02d}/{jd:02d}"


def format_jdate(jy, jm, jd):
    return f"{jy:04d}/{jm:02d}/{jd:02d}"


def parse_jdate(s, allow_future=False):
    """اعتبارسنجی کامل تاریخ شمسی YYYY/MM/DD. در صورت خطا ValueError می‌دهد."""
    clean = norm_digits(s)
    m = DATE_RE.match(clean)
    if not m:
        raise ValueError("فرمت تاریخ باید YYYY/MM/DD باشد (مثلاً ۱۴۰۵/۰۸/۲۰).")
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if y < 1300 or y > 1500:
        raise ValueError("سال شمسی خارج از محدوده مجاز است.")
    if mo < 1 or mo > 12:
        raise ValueError("ماه باید بین ۰۱ تا ۱۲ باشد.")
    max_d = month_days(y, mo)
    if d < 1 or d > max_d:
        raise ValueError(f"روز باید بین ۰۱ تا {max_d} باشد.")
    gdate = jalali_to_gregorian(y, mo, d)
    if not allow_future and gdate > datetime.date.today():
        raise ValueError("تاریخ نمی‌تواند در آینده باشد.")
    return format_jdate(y, mo, d)


def add_days(jdate_str, delta_days):
    clean = norm_digits(jdate_str)
    m = DATE_RE.match(clean)
    if not m:
        raise ValueError("تاریخ نامعتبر است.")
    g = jalali_to_gregorian(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    g2 = g + datetime.timedelta(days=delta_days)
    jy, jm, jd = gregorian_to_jalali(g2.year, g2.month, g2.day)
    return format_jdate(jy, jm, jd)


def period_range(kind, ref_jdate):
    clean = norm_digits(ref_jdate)
    m = DATE_RE.match(clean)
    if not m:
        clean = today_jdate()
        m = DATE_RE.match(clean)
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))

    if kind == "day":
        return clean, clean, f"روز {clean}"

    if kind == "week":
        g = jalali_to_gregorian(y, mo, d)
        offset = (g.weekday() + 2) % 7
        sat = g - datetime.timedelta(days=offset)
        fri = sat + datetime.timedelta(days=6)
        s_jy, s_jm, s_jd = gregorian_to_jalali(sat.year, sat.month, sat.day)
        e_jy, e_jm, e_jd = gregorian_to_jalali(fri.year, fri.month, fri.day)
        s_str = format_jdate(s_jy, s_jm, s_jd)
        e_str = format_jdate(e_jy, e_jm, e_jd)
        return s_str, e_str, f"هفته {s_str} تا {e_str}"

    if kind == "month":
        max_d = month_days(y, mo)
        s_str = format_jdate(y, mo, 1)
        e_str = format_jdate(y, mo, max_d)
        return s_str, e_str, f"{MONTH_NAMES[mo]} {y}"

    if kind == "year":
        max_d = month_days(y, 12)
        s_str = format_jdate(y, 1, 1)
        e_str = format_jdate(y, 12, max_d)
        return s_str, e_str, f"سال {y}"

    raise ValueError("نوع دوره نامعتبر است.")


def neighbors(kind, ref_jdate):
    clean = norm_digits(ref_jdate)
    m = DATE_RE.match(clean)
    if not m:
        clean = today_jdate()
        m = DATE_RE.match(clean)
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))

    if kind == "day":
        return add_days(clean, -1), add_days(clean, 1)
    if kind == "week":
        return add_days(clean, -7), add_days(clean, 7)
    if kind == "month":
        py, pmo = (y - 1, 12) if mo == 1 else (y, mo - 1)
        ny, nmo = (y + 1, 1) if mo == 12 else (y, mo + 1)
        return format_jdate(py, pmo, 1), format_jdate(ny, nmo, 1)
    if kind == "year":
        return format_jdate(y - 1, 1, 1), format_jdate(y + 1, 1, 1)
    raise ValueError("نوع دوره نامعتبر است.")
