"""دیتابیس حسابرسی فروشگاه کیف و کفش."""
import datetime
import hashlib
import json
import os
import re
import shutil
import sqlite3
from pathlib import Path

import jalali

DATA_DIR = Path(os.environ.get("SHOE_LEDGER_DATA_DIR", "").strip() or (
    "/usr/src/app/data" if Path("/usr/src/app/data").is_dir() else str(Path(__file__).parent)
))
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "ledger.db"
DEFAULT_BUYER = "پیمان پاکیزه‌کار"

DEFAULT_EXPENSE_CATEGORIES = [
    "پیک",
    "باربری",
    "اجاره",
    "تعمیرات",
    "پست",
    "حقوق و دستمزد",
    "انشعابات (برق)",
    "شارژ ماهیانه",
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS suppliers (
    id      INTEGER PRIMARY KEY,
    name    TEXT NOT NULL UNIQUE,
    owner   TEXT,
    phone   TEXT
);

CREATE TABLE IF NOT EXISTS invoices (
    id            INTEGER PRIMARY KEY,
    supplier_id   INTEGER NOT NULL REFERENCES suppliers(id),
    invoice_no    TEXT NOT NULL,
    jdate         TEXT NOT NULL,
    buyer         TEXT NOT NULL,
    seller_rep    TEXT,
    subtotal      INTEGER NOT NULL,
    discount      INTEGER NOT NULL DEFAULT 0,
    total         INTEGER NOT NULL,
    reported_total INTEGER,
    UNIQUE (supplier_id, invoice_no)
);

CREATE TABLE IF NOT EXISTS invoice_items (
    id              INTEGER PRIMARY KEY,
    invoice_id      INTEGER NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
    model           TEXT NOT NULL,
    color           TEXT,
    size_range      TEXT,
    qty             INTEGER NOT NULL,
    unit_price      INTEGER NOT NULL,
    discount_pct    REAL NOT NULL DEFAULT 0,
    discount        INTEGER NOT NULL DEFAULT 0,
    line_total      INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS payments (
    id          INTEGER PRIMARY KEY,
    supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
    jdate       TEXT NOT NULL,
    amount      INTEGER NOT NULL,
    tracking    TEXT,
    note        TEXT
);

CREATE TABLE IF NOT EXISTS payment_allocations (
    id          INTEGER PRIMARY KEY,
    payment_id  INTEGER NOT NULL REFERENCES payments(id) ON DELETE CASCADE,
    invoice_id  INTEGER NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
    amount      INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS expense_categories (
    id      INTEGER PRIMARY KEY,
    name    TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS expenses (
    id           INTEGER PRIMARY KEY,
    category_id  INTEGER NOT NULL REFERENCES expense_categories(id),
    jdate        TEXT NOT NULL,
    amount       INTEGER NOT NULL,
    vendor       TEXT,
    tracking     TEXT,
    note         TEXT
);

CREATE TABLE IF NOT EXISTS daily_sales (
    id             INTEGER PRIMARY KEY,
    jdate          TEXT NOT NULL,
    staff_name     TEXT,
    reported_total INTEGER,
    total_qty      INTEGER NOT NULL DEFAULT 0,
    total_amount   INTEGER NOT NULL DEFAULT 0,
    note           TEXT
);

CREATE TABLE IF NOT EXISTS sale_items (
    id          INTEGER PRIMARY KEY,
    sale_id     INTEGER NOT NULL REFERENCES daily_sales(id) ON DELETE CASCADE,
    model       TEXT NOT NULL,
    color       TEXT,
    size_range  TEXT,
    qty         INTEGER NOT NULL,
    sale_price  INTEGER NOT NULL,
    discount    INTEGER NOT NULL DEFAULT 0,
    line_total  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS stock_adjustments (
    id          INTEGER PRIMARY KEY,
    jdate       TEXT NOT NULL,
    model       TEXT NOT NULL,
    color       TEXT,
    size_range  TEXT,
    qty_delta   INTEGER NOT NULL,
    reason      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id           INTEGER PRIMARY KEY,
    created_at   TEXT NOT NULL,
    entity_type  TEXT NOT NULL,
    entity_id    INTEGER,
    action       TEXT NOT NULL,
    summary      TEXT NOT NULL,
    before_json  TEXT,
    after_json   TEXT
);

CREATE TABLE IF NOT EXISTS ocr_corrections (
    id           INTEGER PRIMARY KEY,
    doc_type     TEXT NOT NULL,
    entity_key   TEXT NOT NULL,
    field_name   TEXT NOT NULL,
    raw_value    TEXT NOT NULL,
    fixed_value  TEXT NOT NULL,
    hit_count    INTEGER NOT NULL DEFAULT 1,
    updated_at   TEXT NOT NULL,
    UNIQUE(doc_type, entity_key, field_name, raw_value)
);

CREATE TABLE IF NOT EXISTS documents (
    id          INTEGER PRIMARY KEY,
    sha256      TEXT NOT NULL UNIQUE,
    doc_type    TEXT NOT NULL,
    entity      TEXT,
    ref_no      TEXT,
    jdate       TEXT,
    rel_path    TEXT NOT NULL,
    orig_name   TEXT,
    saved       INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_invoices_jdate ON invoices(jdate);
CREATE INDEX IF NOT EXISTS idx_invoices_supplier ON invoices(supplier_id);
CREATE INDEX IF NOT EXISTS idx_invoice_items_model ON invoice_items(model);
CREATE INDEX IF NOT EXISTS idx_payments_jdate ON payments(jdate);
CREATE INDEX IF NOT EXISTS idx_payments_supplier ON payments(supplier_id);
CREATE INDEX IF NOT EXISTS idx_expenses_jdate ON expenses(jdate);
CREATE INDEX IF NOT EXISTS idx_sales_jdate ON daily_sales(jdate);
CREATE INDEX IF NOT EXISTS idx_sale_items_model ON sale_items(model);
CREATE INDEX IF NOT EXISTS idx_stock_adj_jdate ON stock_adjustments(jdate);
"""


def connect(path=DB_PATH):
    con = sqlite3.connect(path, timeout=15.0)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA journal_mode = WAL")
    con.execute("PRAGMA synchronous = NORMAL")
    con.executescript(SCHEMA)
    inv_cols = [r["name"] for r in con.execute("PRAGMA table_info(invoices)").fetchall()]
    if "reported_total" not in inv_cols:
        con.execute("ALTER TABLE invoices ADD COLUMN reported_total INTEGER")
    doc_cols = [r["name"] for r in con.execute("PRAGMA table_info(documents)").fetchall()]
    for col in ("extracted_json", "read_error"):
        if col not in doc_cols:
            con.execute("ALTER TABLE documents ADD COLUMN " + col + " TEXT")
    for cat in DEFAULT_EXPENSE_CATEGORIES:
        con.execute("INSERT OR IGNORE INTO expense_categories (name) VALUES (?)", (cat,))
    con.commit()
    return con


def log_audit(con, entity_type, entity_id, action, summary, before=None, after=None):
    now = f"{jalali.today_jdate()} {datetime.datetime.now().strftime('%H:%M:%S')}"
    b_str = json.dumps(before, ensure_ascii=False) if before is not None else None
    a_str = json.dumps(after, ensure_ascii=False) if after is not None else None
    con.execute(
        """INSERT INTO audit_logs (created_at, entity_type, entity_id, action, summary, before_json, after_json)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (now, entity_type, entity_id, action, summary, b_str, a_str),
    )


def get_or_create_supplier(con, name, owner=None, phone=None):
    name = jalali.norm_digits(name)
    row = con.execute("SELECT id, owner, phone FROM suppliers WHERE name = ?", (name,)).fetchone()
    if row:
        if (owner and not row["owner"]) or (phone and not row["phone"]):
            con.execute(
                "UPDATE suppliers SET owner = COALESCE(?, owner), phone = COALESCE(?, phone) WHERE id = ?",
                (owner, phone, row["id"]),
            )
        return row["id"]
    cur = con.execute(
        "INSERT INTO suppliers (name, owner, phone) VALUES (?, ?, ?)",
        (name, owner, phone),
    )
    return cur.lastrowid


def get_or_create_expense_category(con, name):
    name = jalali.norm_digits(name)
    row = con.execute("SELECT id FROM expense_categories WHERE name = ?", (name,)).fetchone()
    if row:
        return row["id"]
    cur = con.execute("INSERT INTO expense_categories (name) VALUES (?)", (name,))
    return cur.lastrowid


def reallocate_supplier_payments(con, supplier_id):
    con.execute(
        """DELETE FROM payment_allocations
           WHERE invoice_id IN (SELECT id FROM invoices WHERE supplier_id = ?)
              OR payment_id IN (SELECT id FROM payments WHERE supplier_id = ?)""",
        (supplier_id, supplier_id),
    )
    invoices = con.execute(
        """SELECT id, total FROM invoices
           WHERE supplier_id = ?
           ORDER BY jdate ASC, id ASC""",
        (supplier_id,),
    ).fetchall()
    payments = con.execute(
        """SELECT id, amount FROM payments
           WHERE supplier_id = ?
           ORDER BY jdate ASC, id ASC""",
        (supplier_id,),
    ).fetchall()

    inv_rem = [[r["id"], int(r["total"])] for r in invoices]
    inv_idx = 0

    for pay in payments:
        p_id = pay["id"]
        p_rem = int(pay["amount"])
        while p_rem > 0 and inv_idx < len(inv_rem):
            i_id, need = inv_rem[inv_idx]
            if need <= 0:
                inv_idx += 1
                continue
            alloc = min(p_rem, need)
            con.execute(
                "INSERT INTO payment_allocations (payment_id, invoice_id, amount) VALUES (?, ?, ?)",
                (p_id, i_id, alloc),
            )
            p_rem -= alloc
            inv_rem[inv_idx][1] -= alloc
            if inv_rem[inv_idx][1] == 0:
                inv_idx += 1


def _calc_items(items):
    subtotal = discount = total = 0
    rows = []
    for it in items:
        qty = int(it["qty"])
        unit = int(it["unit_price"])
        pct = float(it.get("discount_pct", 0) or 0)
        gross = qty * unit
        disc = round(gross * pct / 100)
        net = gross - disc
        subtotal += gross
        discount += disc
        total += net
        rows.append((
            str(it["model"]).strip(),
            (str(it["color"]).strip() if it.get("color") else None),
            (str(it["size_range"]).strip() if it.get("size_range") else None),
            qty,
            unit,
            pct,
            disc,
            net,
        ))
    return subtotal, discount, total, rows


def get_invoice_full(con, inv_id):
    inv = con.execute(
        """SELECT i.*, s.name AS supplier_name, s.owner AS supplier_owner,
                  COALESCE((SELECT SUM(pa.amount) FROM payment_allocations pa WHERE pa.invoice_id = i.id), 0) AS paid_amount
           FROM invoices i
           JOIN suppliers s ON s.id = i.supplier_id
           WHERE i.id = ?""",
        (inv_id,),
    ).fetchone()
    if not inv:
        return None
    d = dict(inv)
    d["remaining"] = max(0, d["total"] - d["paid_amount"])
    items = con.execute(
        "SELECT * FROM invoice_items WHERE invoice_id = ? ORDER BY id ASC",
        (inv_id,),
    ).fetchall()
    d["items"] = [dict(x) for x in items]
    return d


def add_invoice(con, supplier, invoice_no, jdate, seller_rep, items,
                buyer=DEFAULT_BUYER, owner=None, phone=None, reported_total=None):
    sid = get_or_create_supplier(con, supplier, owner, phone)
    subtotal, discount, total, rows = _calc_items(items)
    cur = con.execute(
        """INSERT INTO invoices (supplier_id, invoice_no, jdate, buyer, seller_rep,
                                 subtotal, discount, total, reported_total)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (sid, invoice_no, jdate, buyer, seller_rep, subtotal, discount, total, reported_total),
    )
    inv_id = cur.lastrowid
    con.executemany(
        """INSERT INTO invoice_items (invoice_id, model, color, size_range, qty,
                                      unit_price, discount_pct, discount, line_total)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [(inv_id, *r) for r in rows],
    )
    reallocate_supplier_payments(con, sid)
    after = get_invoice_full(con, inv_id)
    log_audit(
        con, "invoice", inv_id, "create",
        f"ثبت فاکتور خرید {invoice_no} ({supplier}) به مبلغ {total:,} تومان",
        before=None, after=after,
    )
    return inv_id


def update_invoice(con, inv_id, supplier, invoice_no, jdate, seller_rep, items,
                   buyer=DEFAULT_BUYER, owner=None, reported_total=None):
    before = get_invoice_full(con, inv_id)
    if not before:
        raise ValueError("فاکتور پیدا نشد.")
    old_sid = before["supplier_id"]
    new_sid = get_or_create_supplier(con, supplier, owner)
    subtotal, discount, total, rows = _calc_items(items)
    rep = reported_total if reported_total is not None else before.get("reported_total")
    con.execute(
        """UPDATE invoices
           SET supplier_id = ?, invoice_no = ?, jdate = ?, buyer = ?,
               seller_rep = ?, subtotal = ?, discount = ?, total = ?, reported_total = ?
           WHERE id = ?""",
        (new_sid, invoice_no, jdate, buyer, seller_rep, subtotal, discount, total, rep, inv_id),
    )
    con.execute("DELETE FROM invoice_items WHERE invoice_id = ?", (inv_id,))
    con.executemany(
        """INSERT INTO invoice_items (invoice_id, model, color, size_range, qty,
                                      unit_price, discount_pct, discount, line_total)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [(inv_id, *r) for r in rows],
    )
    reallocate_supplier_payments(con, old_sid)
    if new_sid != old_sid:
        reallocate_supplier_payments(con, new_sid)
    after = get_invoice_full(con, inv_id)
    log_audit(
        con, "invoice", inv_id, "update",
        f"ویرایش فاکتور خرید {invoice_no} ({supplier}) - مبلغ جدید {total:,} تومان",
        before=before, after=after,
    )


def delete_invoice(con, inv_id):
    before = get_invoice_full(con, inv_id)
    if not before:
        raise ValueError("فاکتور پیدا نشد.")
    sid = before["supplier_id"]
    con.execute("DELETE FROM invoice_items WHERE invoice_id = ?", (inv_id,))
    con.execute("DELETE FROM invoices WHERE id = ?", (inv_id,))
    reallocate_supplier_payments(con, sid)
    log_audit(
        con, "invoice", inv_id, "delete",
        f"حذف فاکتور خرید {before['invoice_no']} ({before['supplier_name']}) به مبلغ {before['total']:,} تومان",
        before=before, after=None,
    )


def get_payment_full(con, pay_id):
    row = con.execute(
        """SELECT p.*, s.name AS supplier_name
           FROM payments p
           JOIN suppliers s ON s.id = p.supplier_id
           WHERE p.id = ?""",
        (pay_id,),
    ).fetchone()
    if not row:
        return None
    d = dict(row)
    allocs = con.execute(
        """SELECT pa.invoice_id, i.invoice_no, i.jdate AS invoice_jdate, pa.amount
           FROM payment_allocations pa
           JOIN invoices i ON i.id = pa.invoice_id
           WHERE pa.payment_id = ?
           ORDER BY i.jdate ASC, i.id ASC""",
        (pay_id,),
    ).fetchall()
    d["allocations"] = [dict(a) for a in allocs]
    return d


def add_payment(con, supplier, jdate, amount, tracking=None, note=None):
    sid = get_or_create_supplier(con, supplier)
    cur = con.execute(
        "INSERT INTO payments (supplier_id, jdate, amount, tracking, note) VALUES (?, ?, ?, ?, ?)",
        (sid, jdate, int(amount), tracking, note),
    )
    pay_id = cur.lastrowid
    reallocate_supplier_payments(con, sid)
    after = get_payment_full(con, pay_id)
    log_audit(
        con, "payment", pay_id, "create",
        f"ثبت پرداخت {int(amount):,} تومان به {supplier} در تاریخ {jdate}",
        before=None, after=after,
    )
    return pay_id


def update_payment(con, pay_id, supplier, jdate, amount, tracking=None, note=None):
    before = get_payment_full(con, pay_id)
    if not before:
        raise ValueError("پرداخت پیدا نشد.")
    old_sid = before["supplier_id"]
    new_sid = get_or_create_supplier(con, supplier)
    con.execute(
        """UPDATE payments
           SET supplier_id = ?, jdate = ?, amount = ?, tracking = ?, note = ?
           WHERE id = ?""",
        (new_sid, jdate, int(amount), tracking, note, pay_id),
    )
    reallocate_supplier_payments(con, old_sid)
    if new_sid != old_sid:
        reallocate_supplier_payments(con, new_sid)
    after = get_payment_full(con, pay_id)
    log_audit(
        con, "payment", pay_id, "update",
        f"ویرایش پرداخت #{pay_id} ({supplier}) به مبلغ {int(amount):,} تومان",
        before=before, after=after,
    )


def delete_payment(con, pay_id):
    before = get_payment_full(con, pay_id)
    if not before:
        raise ValueError("پرداخت پیدا نشد.")
    sid = before["supplier_id"]
    con.execute("DELETE FROM payments WHERE id = ?", (pay_id,))
    reallocate_supplier_payments(con, sid)
    log_audit(
        con, "payment", pay_id, "delete",
        f"حذف پرداخت #{pay_id} ({before['supplier_name']}) به مبلغ {before['amount']:,} تومان",
        before=before, after=None,
    )


def supplier_stats(con):
    model_to_sup = {}
    for r in con.execute("""
        SELECT it.model, i.supplier_id, SUM(it.qty) AS q
        FROM invoice_items it JOIN invoices i ON i.id = it.invoice_id
        GROUP BY it.model, i.supplier_id
        ORDER BY q DESC
    """):
        m_key = jalali.norm_digits(r["model"])
        if m_key not in model_to_sup:
            model_to_sup[m_key] = r["supplier_id"]

    sold_by_sup = {}
    for r in con.execute("SELECT model, COALESCE(SUM(qty),0) AS q, COALESCE(SUM(line_total),0) AS t FROM sale_items GROUP BY model"):
        sid = model_to_sup.get(jalali.norm_digits(r["model"]))
        if sid is not None:
            if sid not in sold_by_sup:
                sold_by_sup[sid] = {"sold_qty": 0, "sold_amount": 0}
            sold_by_sup[sid]["sold_qty"] += int(r["q"])
            sold_by_sup[sid]["sold_amount"] += int(r["t"])

    rows = con.execute("""
        SELECT s.id, s.name, s.owner,
               COALESCE(inv.inv_amt, 0) AS invoiced,
               COALESCE(itm.inv_qty, 0) AS bought_qty,
               COALESCE(pay.paid_amt, 0) AS paid
        FROM suppliers s
        LEFT JOIN (SELECT supplier_id, SUM(total) AS inv_amt FROM invoices GROUP BY supplier_id) inv ON inv.supplier_id = s.id
        LEFT JOIN (SELECT i.supplier_id, SUM(it.qty) AS inv_qty FROM invoice_items it JOIN invoices i ON i.id = it.invoice_id GROUP BY i.supplier_id) itm ON itm.supplier_id = s.id
        LEFT JOIN (SELECT supplier_id, SUM(amount) AS paid_amt FROM payments GROUP BY supplier_id) pay ON pay.supplier_id = s.id
        ORDER BY s.name
    """).fetchall()

    out = []
    for r in rows:
        sid = r["id"]
        invoiced = int(r["invoiced"])
        paid = int(r["paid"])
        s_info = sold_by_sup.get(sid, {"sold_qty": 0, "sold_amount": 0})
        out.append({
            "id": sid,
            "name": r["name"],
            "owner": r["owner"],
            "bought_qty": int(r["bought_qty"]),
            "invoiced": invoiced,
            "sold_qty": s_info["sold_qty"],
            "sold_amount": s_info["sold_amount"],
            "paid": paid,
            "balance": invoiced - paid,
        })
    return out


def balances(con):
    return supplier_stats(con)


def get_expense_full(con, exp_id):
    row = con.execute(
        """SELECT e.*, c.name AS category_name
           FROM expenses e
           JOIN expense_categories c ON c.id = e.category_id
           WHERE e.id = ?""",
        (exp_id,),
    ).fetchone()
    return dict(row) if row else None


def add_expense(con, category, jdate, amount, vendor=None, tracking=None, note=None):
    cid = get_or_create_expense_category(con, category)
    cur = con.execute(
        """INSERT INTO expenses (category_id, jdate, amount, vendor, tracking, note)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (cid, jdate, int(amount), vendor, tracking, note),
    )
    exp_id = cur.lastrowid
    after = get_expense_full(con, exp_id)
    log_audit(
        con, "expense", exp_id, "create",
        f"ثبت هزینه «{category}» به مبلغ {int(amount):,} تومان در تاریخ {jdate}",
        before=None, after=after,
    )
    return exp_id


def update_expense(con, exp_id, category, jdate, amount, vendor=None, tracking=None, note=None):
    before = get_expense_full(con, exp_id)
    if not before:
        raise ValueError("هزینه پیدا نشد.")
    cid = get_or_create_expense_category(con, category)
    con.execute(
        """UPDATE expenses
           SET category_id = ?, jdate = ?, amount = ?, vendor = ?, tracking = ?, note = ?
           WHERE id = ?""",
        (cid, jdate, int(amount), vendor, tracking, note, exp_id),
    )
    after = get_expense_full(con, exp_id)
    log_audit(
        con, "expense", exp_id, "update",
        f"ویرایش هزینه #{exp_id} ({category}) به مبلغ {int(amount):,} تومان",
        before=before, after=after,
    )


def delete_expense(con, exp_id):
    before = get_expense_full(con, exp_id)
    if not before:
        raise ValueError("هزینه پیدا نشد.")
    con.execute("DELETE FROM expenses WHERE id = ?", (exp_id,))
    log_audit(
        con, "expense", exp_id, "delete",
        f"حذف هزینه #{exp_id} ({before['category_name']}) به مبلغ {before['amount']:,} تومان",
        before=before, after=None,
    )


def _calc_sale_items(items):
    tot_qty = tot_amt = 0
    rows = []
    for it in items:
        qty = int(it["qty"])
        price = int(it["sale_price"])
        disc = int(it.get("discount") or 0)
        net = (qty * price) - disc
        tot_qty += qty
        tot_amt += net
        rows.append((
            str(it["model"]).strip(),
            (str(it["color"]).strip() if it.get("color") else None),
            (str(it["size_range"]).strip() if it.get("size_range") else None),
            qty,
            price,
            disc,
            net,
        ))
    return tot_qty, tot_amt, rows


def get_sale_full(con, sale_id):
    row = con.execute("SELECT * FROM daily_sales WHERE id = ?", (sale_id,)).fetchone()
    if not row:
        return None
    d = dict(row)
    items = con.execute("SELECT * FROM sale_items WHERE sale_id = ? ORDER BY id ASC", (sale_id,)).fetchall()
    d["items"] = [dict(x) for x in items]
    return d


def add_daily_sale(con, jdate, items, staff_name=None, reported_total=None, note=None):
    tot_qty, tot_amt, rows = _calc_sale_items(items)
    cur = con.execute(
        """INSERT INTO daily_sales (jdate, staff_name, reported_total, total_qty, total_amount, note)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (jdate, staff_name, reported_total, tot_qty, tot_amt, note),
    )
    sale_id = cur.lastrowid
    con.executemany(
        """INSERT INTO sale_items (sale_id, model, color, size_range, qty, sale_price, discount, line_total)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        [(sale_id, *r) for r in rows],
    )
    after = get_sale_full(con, sale_id)
    log_audit(
        con, "sale", sale_id, "create",
        f"ثبت فروش {jdate} ({tot_qty} عدد به مبلغ {tot_amt:,} تومان)",
        before=None, after=after,
    )
    return sale_id


def update_daily_sale(con, sale_id, jdate, items, staff_name=None, reported_total=None, note=None):
    before = get_sale_full(con, sale_id)
    if not before:
        raise ValueError("سند فروش پیدا نشد.")
    tot_qty, tot_amt, rows = _calc_sale_items(items)
    rep = reported_total if reported_total is not None else before.get("reported_total")
    con.execute(
        """UPDATE daily_sales
           SET jdate = ?, staff_name = ?, reported_total = ?, total_qty = ?, total_amount = ?, note = ?
           WHERE id = ?""",
        (jdate, staff_name, rep, tot_qty, tot_amt, note, sale_id),
    )
    con.execute("DELETE FROM sale_items WHERE sale_id = ?", (sale_id,))
    con.executemany(
        """INSERT INTO sale_items (sale_id, model, color, size_range, qty, sale_price, discount, line_total)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        [(sale_id, *r) for r in rows],
    )
    after = get_sale_full(con, sale_id)
    log_audit(
        con, "sale", sale_id, "update",
        f"ویرایش فروش #{sale_id} ({jdate}) - {tot_qty} عدد به مبلغ {tot_amt:,} تومان",
        before=before, after=after,
    )


def delete_daily_sale(con, sale_id):
    before = get_sale_full(con, sale_id)
    if not before:
        raise ValueError("سند فروش پیدا نشد.")
    con.execute("DELETE FROM sale_items WHERE sale_id = ?", (sale_id,))
    con.execute("DELETE FROM daily_sales WHERE id = ?", (sale_id,))
    log_audit(
        con, "sale", sale_id, "delete",
        f"حذف فروش #{sale_id} ({before['jdate']}) به مبلغ {before['total_amount']:,} تومان",
        before=before, after=None,
    )


def add_stock_adjustment(con, jdate, model, qty_delta, reason, color=None, size_range=None):
    cur = con.execute(
        """INSERT INTO stock_adjustments (jdate, model, color, size_range, qty_delta, reason)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (jdate, model.strip(), color, size_range, int(qty_delta), reason.strip()),
    )
    adj_id = cur.lastrowid
    log_audit(
        con, "stock_adj", adj_id, "create",
        f"تعدیل موجودی انبار برای مدل «{model}» ({int(qty_delta):+d}): {reason}",
        before=None, after={"id": adj_id, "jdate": jdate, "model": model, "qty_delta": int(qty_delta), "reason": reason},
    )
    return adj_id


def delete_stock_adjustment(con, adj_id):
    row = con.execute("SELECT * FROM stock_adjustments WHERE id = ?", (adj_id,)).fetchone()
    if not row:
        raise ValueError("ردیف تعدیل پیدا نشد.")
    con.execute("DELETE FROM stock_adjustments WHERE id = ?", (adj_id,))
    log_audit(
        con, "stock_adj", adj_id, "delete",
        f"حذف تعدیل انبار #{adj_id} ({row['model']})",
        before=dict(row), after=None,
    )


def inventory_summary(con, start_date=None, end_date=None):
    models = {}

    def _get(m):
        key = jalali.norm_digits(m)
        if key not in models:
            models[key] = {
                "model": key,
                "bought_qty": 0,
                "bought_amount": 0,
                "adj_qty": 0,
                "sold_qty": 0,
                "sold_amount": 0,
            }
        return models[key]

    if start_date and end_date:
        q_buy = """SELECT it.model, COALESCE(SUM(it.qty),0) AS q, COALESCE(SUM(it.line_total),0) AS t
                   FROM invoice_items it JOIN invoices i ON i.id = it.invoice_id
                   WHERE i.jdate >= ? AND i.jdate <= ? GROUP BY it.model"""
        buy_rows = con.execute(q_buy, (start_date, end_date))

        q_adj = """SELECT model, COALESCE(SUM(qty_delta),0) AS q
                   FROM stock_adjustments WHERE jdate >= ? AND jdate <= ? GROUP BY model"""
        adj_rows = con.execute(q_adj, (start_date, end_date))

        q_sale = """SELECT si.model, COALESCE(SUM(si.qty),0) AS q, COALESCE(SUM(si.line_total),0) AS t
                    FROM sale_items si JOIN daily_sales ds ON ds.id = si.sale_id
                    WHERE ds.jdate >= ? AND ds.jdate <= ? GROUP BY si.model"""
        sale_rows = con.execute(q_sale, (start_date, end_date))
    else:
        buy_rows = con.execute("SELECT model, COALESCE(SUM(qty),0) AS q, COALESCE(SUM(line_total),0) AS t FROM invoice_items GROUP BY model")
        adj_rows = con.execute("SELECT model, COALESCE(SUM(qty_delta),0) AS q FROM stock_adjustments GROUP BY model")
        sale_rows = con.execute("SELECT model, COALESCE(SUM(qty),0) AS q, COALESCE(SUM(line_total),0) AS t FROM sale_items GROUP BY model")

    all_avg_buy = {}
    for r in con.execute("SELECT model, COALESCE(SUM(qty),0) AS q, COALESCE(SUM(line_total),0) AS t FROM invoice_items GROUP BY model"):
        k = jalali.norm_digits(r["model"])
        all_avg_buy[k] = (int(r["t"]) // int(r["q"])) if int(r["q"]) else 0

    for r in buy_rows:
        d = _get(r["model"])
        d["bought_qty"] += int(r["q"])
        d["bought_amount"] += int(r["t"])

    for r in adj_rows:
        d = _get(r["model"])
        d["adj_qty"] += int(r["q"])

    for r in sale_rows:
        d = _get(r["model"])
        d["sold_qty"] += int(r["q"])
        d["sold_amount"] += int(r["t"])

    out = []
    for m, d in sorted(models.items(), key=lambda x: x[0]):
        stock = d["bought_qty"] + d["adj_qty"] - d["sold_qty"]
        avg_buy = (d["bought_amount"] // d["bought_qty"]) if d["bought_qty"] else all_avg_buy.get(m, 0)
        avg_sell = (d["sold_amount"] // d["sold_qty"]) if d["sold_qty"] else 0
        est_cogs = d["sold_qty"] * avg_buy
        gross_profit = d["sold_amount"] - est_cogs
        d["stock_qty"] = stock
        d["avg_buy"] = avg_buy
        d["avg_sell"] = avg_sell
        d["gross_profit"] = gross_profit
        out.append(d)
    return out


def detect_all_discrepancies(con):
    issues = []

    for inv in con.execute("""
        SELECT i.id, s.name AS supplier_name, i.invoice_no, i.jdate, i.subtotal, i.discount, i.total, i.reported_total
        FROM invoices i JOIN suppliers s ON s.id = i.supplier_id
        ORDER BY i.jdate DESC
    """):
        sums = con.execute(
            """SELECT COALESCE(SUM(qty * unit_price), 0) AS sub,
                      COALESCE(SUM(discount), 0) AS disc,
                      COALESCE(SUM(line_total), 0) AS tot
               FROM invoice_items WHERE invoice_id = ?""",
            (inv["id"],),
        ).fetchone()
        if sums["tot"] != inv["total"] or sums["sub"] != inv["subtotal"]:
            issues.append({
                "section": "خرید و تولیدی‌ها",
                "severity": "error",
                "title": f"مغایرت جمع فاکتور خرید {inv['invoice_no']} ({inv['supplier_name']})",
                "detail": f"جمع ردیف‌ها ({sums['tot']:,} تومان) با مبلغ ثبت‌شده فاکتور ({inv['total']:,} تومان) هم‌خوانی ندارد.",
                "link": f"/invoice/edit?id={inv['id']}",
            })
        if inv["reported_total"] is not None and inv["reported_total"] != inv["total"]:
            diff = inv["reported_total"] - inv["total"]
            issues.append({
                "section": "خرید و تولیدی‌ها",
                "severity": "warn",
                "title": f"اختلاف جمع دست‌نویس فاکتور {inv['invoice_no']} ({inv['supplier_name']})",
                "detail": f"مبلغ نوشته‌شده روی کاغذ ({inv['reported_total']:,}) با محاسبه دقیق ردیف‌ها ({inv['total']:,}) {abs(diff):,} تومان تفاوت دارد.",
                "link": f"/invoice/edit?id={inv['id']}",
            })

    for b in supplier_stats(con):
        if b["balance"] < 0:
            issues.append({
                "section": "خرید و تولیدی‌ها",
                "severity": "warn",
                "title": f"پرداخت مازاد (بستانکاری) نزد «{b['name']}»",
                "detail": f"جمع پرداختی‌ها ({b['paid']:,} تومان) از جمع فاکتورها ({b['invoiced']:,} تومان) به میزان {abs(b['balance']):,} تومان بیشتر است. احتمال جا افتادن ثبت یک فاکتور خرید وجود دارد.",
                "link": "/invoice/new",
            })

    dup_pays = con.execute("""
        SELECT s.name, p.jdate, p.amount, COUNT(*) AS cnt
        FROM payments p JOIN suppliers s ON s.id = p.supplier_id
        GROUP BY p.supplier_id, p.jdate, p.amount
        HAVING COUNT(*) > 1
    """).fetchall()
    for dp in dup_pays:
        issues.append({
            "section": "خرید و تولیدی‌ها",
            "severity": "warn",
            "title": f"احتمال پرداخت تکراری به «{dp['name']}»",
            "detail": f"در تاریخ {dp['jdate']} مبلغ {dp['amount']:,} تومان به تعداد {dp['cnt']} بار ثبت شده است.",
            "link": "/payment/new",
        })

    for item in inventory_summary(con):
        if item["stock_qty"] < 0:
            issues.append({
                "section": "انبار و فروش",
                "severity": "error",
                "title": f"موجودی منفی انبار برای مدل «{item['model']}» ({item['stock_qty']} عدد/جفت)",
                "detail": f"تعداد فروش ثبت‌شده ({item['sold_qty']}) از مجموع خرید و تعدیل ({item['bought_qty'] + item['adj_qty']}) بیشتر است.",
                "link": "/inventory",
            })
        if item["sold_qty"] > 0 and item["bought_qty"] > 0 and item["avg_sell"] < item["avg_buy"]:
            issues.append({
                "section": "انبار و فروش",
                "severity": "warn",
                "title": f"فروش زیر قیمت خرید در مدل «{item['model']}»",
                "detail": f"میانگین قیمت فروش ({item['avg_sell']:,} تومان) کمتر از میانگین قیمت خرید ({item['avg_buy']:,} تومان) است.",
                "link": "/inventory",
            })

    for s in con.execute("SELECT * FROM daily_sales ORDER BY jdate DESC, id DESC"):
        if s["reported_total"] is not None and s["reported_total"] != s["total_amount"]:
            diff = s["reported_total"] - s["total_amount"]
            who = f" ({s['staff_name']})" if s["staff_name"] else ""
            issues.append({
                "section": "انبار و فروش",
                "severity": "error",
                "title": f"مغایرت برگه فروش روز {s['jdate']}{who}",
                "detail": f"جمع نوشته‌شده توسط فروشنده ({s['reported_total']:,} تومان) با جمع ردیف‌های کالا ({s['total_amount']:,} تومان) {abs(diff):,} تومان اختلاف دارد.",
                "link": f"/sales?edit={s['id']}",
            })

    dup_exps = con.execute("""
        SELECT c.name, e.jdate, e.amount, COUNT(*) AS cnt
        FROM expenses e JOIN expense_categories c ON c.id = e.category_id
        GROUP BY e.category_id, e.jdate, e.amount
        HAVING COUNT(*) > 1
    """).fetchall()
    for de in dup_exps:
        issues.append({
            "section": "هزینه‌های مغازه",
            "severity": "warn",
            "title": f"احتمال ثبت تکراری هزینه «{de['name']}»",
            "detail": f"در تاریخ {de['jdate']} هزینه {de['amount']:,} تومان به تعداد {de['cnt']} بار ثبت شده است.",
            "link": "/expenses",
        })

    return issues


def record_ocr_learning(con, doc_type, entity_key, raw_obj, fixed_obj):
    if not raw_obj or not fixed_obj:
        return
    entity_key = jalali.norm_digits(entity_key or "عمومی")
    now = f"{jalali.today_jdate()} {datetime.datetime.now().strftime('%H:%M:%S')}"

    def _save_pair(field, raw_v, fix_v):
        r_s = jalali.norm_digits(raw_v) if raw_v is not None else ""
        f_s = jalali.norm_digits(fix_v) if fix_v is not None else ""
        if not f_s or r_s == f_s:
            return
        # بدون ON CONFLICT، تا با هر نسخه‌ی جدول ocr_corrections کار کند
        row = con.execute(
            "SELECT id FROM ocr_corrections WHERE doc_type = ? AND entity_key = ? AND field_name = ? AND raw_value = ?",
            (doc_type, entity_key, field, r_s),
        ).fetchone()
        if row:
            con.execute(
                "UPDATE ocr_corrections SET fixed_value = ?, hit_count = hit_count + 1, updated_at = ? WHERE id = ?",
                (f_s, now, row[0]),
            )
        else:
            con.execute(
                """INSERT INTO ocr_corrections (doc_type, entity_key, field_name, raw_value, fixed_value, hit_count, updated_at)
                   VALUES (?, ?, ?, ?, ?, 1, ?)""",
                (doc_type, entity_key, field, r_s, f_s, now),
            )

    for key in ("supplier", "owner", "seller_rep", "category", "vendor", "staff_name"):
        if key in fixed_obj:
            _save_pair(key, raw_obj.get(key), fixed_obj.get(key))

    raw_items = raw_obj.get("items") or []
    fix_items = fixed_obj.get("items") or []
    for idx, f_it in enumerate(fix_items):
        r_it = raw_items[idx] if idx < len(raw_items) else {}
        for f_key in ("model", "color", "size_range"):
            _save_pair(f_key, r_it.get(f_key), f_it.get(f_key))


def get_ocr_hints(con, doc_type, entity_key=None, limit=30):
    if entity_key:
        rows = con.execute(
            """SELECT entity_key, field_name, raw_value, fixed_value, hit_count
               FROM ocr_corrections
               WHERE doc_type = ? AND (entity_key = ? OR entity_key = 'عمومی')
               ORDER BY (entity_key = ?) DESC, hit_count DESC, id DESC
               LIMIT ?""",
            (doc_type, entity_key, entity_key, limit),
        ).fetchall()
    else:
        rows = con.execute(
            """SELECT entity_key, field_name, raw_value, fixed_value, hit_count
               FROM ocr_corrections
               WHERE doc_type = ?
               ORDER BY hit_count DESC, id DESC
               LIMIT ?""",
            (doc_type, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def sync_from_xlsx(con, xlsx_bytes):
    import io
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(xlsx_bytes), data_only=True)
    summary_counts = {
        "invoices_updated": 0,
        "items_updated": 0,
        "payments_updated": 0,
        "expenses_updated": 0,
        "sales_updated": 0,
    }
    errors = []
    affected_suppliers = set()

    def _to_int(val, default=0):
        if val is None or str(val).strip() == "":
            return default
        s = jalali.norm_digits(val).replace(",", "")
        return int(float(s))

    def _to_float(val, default=0.0):
        if val is None or str(val).strip() == "":
            return default
        s = jalali.norm_digits(val).replace(",", "")
        return float(s)

    if "فاکتورها" in wb.sheetnames:
        ws = wb["فاکتورها"]
        rows = list(ws.iter_rows(values_only=True))
        if len(rows) > 1:
            headers = [str(h).strip() if h is not None else "" for h in rows[0]]
            has_id = (len(headers) > 0 and headers[0].upper() == "ID")
            for r_idx, row in enumerate(rows[1:], 2):
                if not any(row):
                    continue
                try:
                    if has_id and row[0] is not None and str(row[0]).strip() != "":
                        inv_id = _to_int(row[0])
                        sup_name = jalali.norm_digits(row[1])
                        inv_no = jalali.norm_digits(row[2])
                        jdate = jalali.parse_jdate(row[3])
                        buyer = jalali.norm_digits(row[4]) or DEFAULT_BUYER
                        seller_rep = jalali.norm_digits(row[5]) or None
                        old = con.execute("SELECT * FROM invoices WHERE id = ?", (inv_id,)).fetchone()
                        if old:
                            sid = get_or_create_supplier(con, sup_name)
                            affected_suppliers.add(old["supplier_id"])
                            affected_suppliers.add(sid)
                            con.execute(
                                """UPDATE invoices
                                   SET supplier_id = ?, invoice_no = ?, jdate = ?, buyer = ?, seller_rep = ?
                                   WHERE id = ?""",
                                (sid, inv_no, jdate, buyer, seller_rep, inv_id),
                            )
                            summary_counts["invoices_updated"] += 1
                except Exception as e:
                    errors.append(f"شیت فاکتورها ردیف {r_idx}: {e}")

    if "ردیف‌ها" in wb.sheetnames:
        ws = wb["ردیف‌ها"]
        rows = list(ws.iter_rows(values_only=True))
        if len(rows) > 1:
            headers = [str(h).strip() if h is not None else "" for h in rows[0]]
            has_id = (len(headers) > 0 and headers[0].upper() == "ID")
            touched_invoices = set()
            for r_idx, row in enumerate(rows[1:], 2):
                if not any(row):
                    continue
                try:
                    if has_id and row[0] is not None and str(row[0]).strip() != "":
                        item_id = _to_int(row[0])
                        old_it = con.execute("SELECT * FROM invoice_items WHERE id = ?", (item_id,)).fetchone()
                        if old_it:
                            model = jalali.norm_digits(row[4])
                            color = jalali.norm_digits(row[5]) or None
                            size_range = jalali.norm_digits(row[6]) or None
                            qty = _to_int(row[7])
                            unit_price = _to_int(row[8])
                            disc_pct = _to_float(row[9], 0.0)
                            if qty <= 0 or unit_price <= 0 or not model:
                                raise ValueError("مدل، تعداد یا قیمت نامعتبر است.")
                            gross = qty * unit_price
                            disc = round(gross * disc_pct / 100)
                            net = gross - disc
                            con.execute(
                                """UPDATE invoice_items
                                   SET model = ?, color = ?, size_range = ?, qty = ?,
                                       unit_price = ?, discount_pct = ?, discount = ?, line_total = ?
                                   WHERE id = ?""",
                                (model, color, size_range, qty, unit_price, disc_pct, disc, net, item_id),
                            )
                            touched_invoices.add(old_it["invoice_id"])
                            summary_counts["items_updated"] += 1
                except Exception as e:
                    errors.append(f"شیت ردیف‌ها ردیف {r_idx}: {e}")

            for inv_id in touched_invoices:
                sums = con.execute(
                    """SELECT COALESCE(SUM(qty * unit_price), 0) AS sub,
                              COALESCE(SUM(discount), 0) AS disc,
                              COALESCE(SUM(line_total), 0) AS tot
                       FROM invoice_items WHERE invoice_id = ?""",
                    (inv_id,),
                ).fetchone()
                con.execute(
                    "UPDATE invoices SET subtotal = ?, discount = ?, total = ? WHERE id = ?",
                    (sums["sub"], sums["disc"], sums["tot"], inv_id),
                )
                inv_row = con.execute("SELECT supplier_id FROM invoices WHERE id = ?", (inv_id,)).fetchone()
                if inv_row:
                    affected_suppliers.add(inv_row["supplier_id"])

    if "پرداخت‌ها" in wb.sheetnames:
        ws = wb["پرداخت‌ها"]
        rows = list(ws.iter_rows(values_only=True))
        if len(rows) > 1:
            headers = [str(h).strip() if h is not None else "" for h in rows[0]]
            has_id = (len(headers) > 0 and headers[0].upper() == "ID")
            for r_idx, row in enumerate(rows[1:], 2):
                if not any(row):
                    continue
                try:
                    if has_id:
                        pay_id_raw = row[0]
                        sup_name = jalali.norm_digits(row[1])
                        jdate = jalali.parse_jdate(row[2])
                        amount = _to_int(row[3])
                        tracking = jalali.norm_digits(row[4]) or None
                        note = jalali.norm_digits(row[5]) or None
                        if amount <= 0:
                            raise ValueError("مبلغ باید مثبت باشد.")
                        sid = get_or_create_supplier(con, sup_name)
                        affected_suppliers.add(sid)
                        if pay_id_raw is not None and str(pay_id_raw).strip() != "":
                            pay_id = _to_int(pay_id_raw)
                            old_p = con.execute("SELECT supplier_id FROM payments WHERE id = ?", (pay_id,)).fetchone()
                            if old_p:
                                affected_suppliers.add(old_p["supplier_id"])
                                con.execute(
                                    """UPDATE payments
                                       SET supplier_id = ?, jdate = ?, amount = ?, tracking = ?, note = ?
                                       WHERE id = ?""",
                                    (sid, jdate, amount, tracking, note, pay_id),
                                )
                                summary_counts["payments_updated"] += 1
                        else:
                            con.execute(
                                "INSERT INTO payments (supplier_id, jdate, amount, tracking, note) VALUES (?, ?, ?, ?, ?)",
                                (sid, jdate, amount, tracking, note),
                            )
                            summary_counts["payments_updated"] += 1
                except Exception as e:
                    errors.append(f"شیت پرداخت‌ها ردیف {r_idx}: {e}")

    if "هزینه‌ها" in wb.sheetnames:
        ws = wb["هزینه‌ها"]
        rows = list(ws.iter_rows(values_only=True))
        if len(rows) > 1:
            headers = [str(h).strip() if h is not None else "" for h in rows[0]]
            has_id = (len(headers) > 0 and headers[0].upper() == "ID")
            for r_idx, row in enumerate(rows[1:], 2):
                if not any(row):
                    continue
                try:
                    if has_id:
                        exp_id_raw = row[0]
                        cat_name = jalali.norm_digits(row[1])
                        jdate = jalali.parse_jdate(row[2])
                        amount = _to_int(row[3])
                        vendor = jalali.norm_digits(row[4]) or None
                        tracking = jalali.norm_digits(row[5]) or None
                        note = jalali.norm_digits(row[6]) or None
                        if amount <= 0 or not cat_name:
                            raise ValueError("دسته‌بندی یا مبلغ نامعتبر است.")
                        cid = get_or_create_expense_category(con, cat_name)
                        if exp_id_raw is not None and str(exp_id_raw).strip() != "":
                            exp_id = _to_int(exp_id_raw)
                            old_e = con.execute("SELECT id FROM expenses WHERE id = ?", (exp_id,)).fetchone()
                            if old_e:
                                con.execute(
                                    """UPDATE expenses
                                       SET category_id = ?, jdate = ?, amount = ?, vendor = ?, tracking = ?, note = ?
                                       WHERE id = ?""",
                                    (cid, jdate, amount, vendor, tracking, note, exp_id),
                                )
                                summary_counts["expenses_updated"] += 1
                        else:
                            con.execute(
                                """INSERT INTO expenses (category_id, jdate, amount, vendor, tracking, note)
                                   VALUES (?, ?, ?, ?, ?, ?)""",
                                (cid, jdate, amount, vendor, tracking, note),
                            )
                            summary_counts["expenses_updated"] += 1
                except Exception as e:
                    errors.append(f"شیت هزینه‌ها ردیف {r_idx}: {e}")

    if "فروش‌ها" in wb.sheetnames:
        ws = wb["فروش‌ها"]
        rows = list(ws.iter_rows(values_only=True))
        if len(rows) > 1:
            headers = [str(h).strip() if h is not None else "" for h in rows[0]]
            has_id = (len(headers) > 0 and headers[0].upper() == "ID")
            touched_sales = set()
            for r_idx, row in enumerate(rows[1:], 2):
                if not any(row):
                    continue
                try:
                    if has_id and row[0] is not None and str(row[0]).strip() != "":
                        s_item_id = _to_int(row[0])
                        old_si = con.execute("SELECT * FROM sale_items WHERE id = ?", (s_item_id,)).fetchone()
                        if old_si:
                            model = jalali.norm_digits(row[3])
                            color = jalali.norm_digits(row[4]) or None
                            size_range = jalali.norm_digits(row[5]) or None
                            qty = _to_int(row[6])
                            sale_price = _to_int(row[7])
                            disc = _to_int(row[8], 0)
                            if qty <= 0 or sale_price <= 0 or not model:
                                raise ValueError("مدل، تعداد یا قیمت فروش نامعتبر است.")
                            net = (qty * sale_price) - disc
                            con.execute(
                                """UPDATE sale_items
                                   SET model = ?, color = ?, size_range = ?, qty = ?,
                                       sale_price = ?, discount = ?, line_total = ?
                                   WHERE id = ?""",
                                (model, color, size_range, qty, sale_price, disc, net, s_item_id),
                            )
                            touched_sales.add(old_si["sale_id"])
                            summary_counts["sales_updated"] += 1
                except Exception as e:
                    errors.append(f"شیت فروش‌ها ردیف {r_idx}: {e}")

            for s_id in touched_sales:
                sums = con.execute(
                    """SELECT COALESCE(SUM(qty), 0) AS q, COALESCE(SUM(line_total), 0) AS tot
                       FROM sale_items WHERE sale_id = ?""",
                    (s_id,),
                ).fetchone()
                con.execute(
                    "UPDATE daily_sales SET total_qty = ?, total_amount = ? WHERE id = ?",
                    (sums["q"], sums["tot"], s_id),
                )

    for sid in affected_suppliers:
        reallocate_supplier_payments(con, sid)

    if any(summary_counts.values()):
        log_audit(
            con, "excel_sync", None, "update",
            f"همگام‌سازی اکسل: {summary_counts}",
            before=None, after=summary_counts,
        )

    return {"ok": len(errors) == 0, "counts": summary_counts, "errors": errors}


# ---------- بایگانی اسناد ----------
ARCHIVE_ROOT = DATA_DIR / "archive"
DOC_TYPE_FA = {"invoice": "فاکتور خرید", "payment": "رسید پرداخت", "expense": "هزینه", "sale": "برگه فروش"}
DOC_EXT = {"image/png": "png", "image/webp": "webp", "image/jpeg": "jpg", "image/jpg": "jpg"}


def _safe_name(value, default="نامشخص"):
    cleaned = re.sub(r'[\\/:*?"<>|\s]+', "_", str(value or "").strip())
    return cleaned[:60] or default


def document_label(row):
    return f"{DOC_TYPE_FA.get(row['doc_type'], row['doc_type'])} {row['ref_no'] or ''} {row['jdate'] or ''}".strip()


def store_pending_document(con, data, media_type, doc_type):
    """عکس سند را موقتاً بایگانی می‌کند. (پیام_تکراری یا None, شناسه‌ی سند یا None) برمی‌گرداند."""
    sha = hashlib.sha256(data).hexdigest()
    dup = con.execute("SELECT * FROM documents WHERE sha256 = ?", (sha,)).fetchone()
    if dup:
        return ("این عکس قبلاً ثبت شده است: " + document_label(dup) +
                ". ثبت تکراری مجاز نیست."), None
    ext = DOC_EXT.get((media_type or "").lower(), "jpg")
    (ARCHIVE_ROOT / "ثبت_نشده").mkdir(parents=True, exist_ok=True)
    rel = "ثبت_نشده/" + sha[:16] + "." + ext
    (ARCHIVE_ROOT / rel).write_bytes(data)
    now = f"{jalali.today_jdate()} {datetime.datetime.now().strftime('%H:%M:%S')}"
    cur = con.execute(
        "INSERT INTO documents (sha256, doc_type, rel_path, created_at) VALUES (?, ?, ?, ?)",
        (sha, doc_type, rel, now),
    )
    con.commit()
    return None, cur.lastrowid


def finalize_document(con, doc_id, doc_type, entity, ref, jdate):
    """بعد از ثبت موفق رکورد، عکس را به پوشه‌ی تولیدی/دسته و با نام تاریخ و شماره منتقل می‌کند."""
    row = con.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
    if not row or row["doc_type"] != doc_type:
        return
    src = ARCHIVE_ROOT / row["rel_path"]
    folder = ARCHIVE_ROOT / DOC_TYPE_FA.get(doc_type, doc_type) / _safe_name(entity, "عمومی")
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{_safe_name(jdate, 'بدون_تاریخ')}_{_safe_name(ref, 'بدون_شماره')}_{row['sha256'][:8]}{src.suffix}"
    dst = folder / name
    if src.exists() and src.resolve() != dst.resolve():
        shutil.move(str(src), str(dst))
    rel = dst.relative_to(ARCHIVE_ROOT).as_posix()
    con.execute(
        "UPDATE documents SET rel_path = ?, entity = ?, ref_no = ?, jdate = ?, saved = 1 WHERE id = ?",
        (rel, entity or None, ref or None, jdate or None, doc_id),
    )


def update_document_meta(con, doc_id, entity, ref, jdate):
    """فیلدهای تولیدی/مبنا، شماره و تاریخ یک سند را ذخیره می‌کند (بدون جابه‌جایی فایل)."""
    con.execute(
        "UPDATE documents SET entity = ?, ref_no = ?, jdate = ? WHERE id = ?",
        (entity or None, ref or None, jdate or None, doc_id),
    )


def find_ref_duplicate(con, doc_type, data):
    """اگر همین شماره فاکتور یا پیگیری قبلاً ثبت شده باشد، پیام خطا برمی‌گرداند."""
    try:
        exclude = int(data.get("id") or -1)
    except (TypeError, ValueError):
        exclude = -1
    if doc_type == "invoice":
        sup = jalali.norm_digits(data.get("supplier") or "").strip()
        no = jalali.norm_digits(data.get("invoice_no") or "").strip()
        if not sup or not no:
            return None
        row = con.execute(
            """SELECT i.jdate FROM invoices i JOIN suppliers s ON s.id = i.supplier_id
               WHERE s.name = ? AND i.invoice_no = ? AND i.id <> ?""",
            (sup, no, exclude),
        ).fetchone()
        return f"فاکتور شماره {no} برای «{sup}» قبلاً ثبت شده است ({row['jdate']})." if row else None
    if doc_type in ("payment", "expense"):
        table = "payments" if doc_type == "payment" else "expenses"
        trk = jalali.norm_digits(data.get("tracking") or "").strip()
        if not trk:
            return None
        row = con.execute(
            f"SELECT jdate, amount FROM {table} WHERE tracking = ? AND id <> ?", (trk, exclude)
        ).fetchone()
        if not row:
            return None
        what = "پرداختی" if doc_type == "payment" else "هزینه"
        return f"{what} با شماره پیگیری {trk} قبلاً ثبت شده است ({row['jdate']}، {int(row['amount']):,} تومان)."
    return None


# ---------- صف بازبینی ----------
def get_document(con, doc_id):
    return con.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()


def save_extracted(con, doc_id, data, error, entity, ref, jdate):
    """نتیجه‌ی خواندن یک سند را نگه می‌دارد تا در صف بازبینی بماند."""
    import json as _json
    payload = _json.dumps(data, ensure_ascii=False) if data is not None else None
    con.execute(
        """UPDATE documents
           SET extracted_json = ?, read_error = ?,
               entity = COALESCE(?, entity), ref_no = COALESCE(?, ref_no), jdate = COALESCE(?, jdate)
           WHERE id = ?""",
        (payload, error, entity or None, ref or None, jdate or None, doc_id),
    )


def review_items(con):
    return con.execute(
        """SELECT * FROM documents
           WHERE saved = 0 AND (extracted_json IS NOT NULL OR read_error IS NOT NULL)
           ORDER BY id DESC LIMIT 500"""
    ).fetchall()


def dashboard_kpis(con, low_stock_threshold=3):
    today = jalali.today_jdate()
    total_due = sum(max(0, int(r["balance"])) for r in supplier_stats(con))
    sales_today = int(con.execute(
        "SELECT COALESCE(SUM(total_amount), 0) AS t FROM daily_sales WHERE jdate = ?",
        (today,),
    ).fetchone()["t"])
    paid_today = int(con.execute(
        "SELECT COALESCE(SUM(amount), 0) AS t FROM payments WHERE jdate = ?",
        (today,),
    ).fetchone()["t"])
    low_stock_count = sum(
        1 for x in inventory_summary(con) if int(x["stock_qty"]) <= int(low_stock_threshold)
    )
    return {
        "total_due": total_due,
        "sales_today": sales_today,
        "paid_today": paid_today,
        "low_stock_count": low_stock_count,
    }
