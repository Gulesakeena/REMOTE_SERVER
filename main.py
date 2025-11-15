from fastmcp import FastMCP
import os
import sqlite3
import csv
import json
import shutil
import math
import statistics
from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any

# Paths
BASE_DIR = os.path.dirname(__file__)
DB_PATH = os.path.join(BASE_DIR, "expenses.db")
CATEGORIES_PATH = os.path.join(BASE_DIR, "categories.json")
BACKUP_DIR = os.path.join(BASE_DIR, "backups")
os.makedirs(BACKUP_DIR, exist_ok=True)

mcp = FastMCP("ExpenseTrackerPro")

# -------------------------
# Database Initialization
# -------------------------
# -------------------------
# Database Initialization
# -------------------------
def db_connect():
    # Enable read/write, create if missing
    return sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)


def init_db():
    with db_connect() as conn:
        c = conn.cursor()
        # Expenses table
        c.execute("""
            CREATE TABLE IF NOT EXISTS expenses(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER DEFAULT 1,
                date TEXT NOT NULL,
                amount REAL NOT NULL,
                category TEXT NOT NULL,
                subcategory TEXT DEFAULT '',
                note TEXT DEFAULT '',
                recurring_id INTEGER DEFAULT NULL
            )
        """)
        # Credits (income)
        c.execute("""
            CREATE TABLE IF NOT EXISTS credits(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER DEFAULT 1,
                date TEXT NOT NULL,
                amount REAL NOT NULL,
                source TEXT NOT NULL,
                note TEXT DEFAULT ''
            )
        """)
        # Users
        c.execute("""
            CREATE TABLE IF NOT EXISTS users(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                display_name TEXT,
                default_currency TEXT DEFAULT 'PKR'
            )
        """)
        # Recurring rules
        c.execute("""
            CREATE TABLE IF NOT EXISTS recurring(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER DEFAULT 1,
                start_date TEXT NOT NULL,
                amount REAL NOT NULL,
                category TEXT NOT NULL,
                subcategory TEXT DEFAULT '',
                note TEXT DEFAULT '',
                interval TEXT NOT NULL, -- daily/weekly/monthly/yearly
                occurrences INTEGER DEFAULT NULL -- null = infinite
            )
        """)
        # Limits/alerts
        c.execute("""
            CREATE TABLE IF NOT EXISTS limits(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER DEFAULT 1,
                category TEXT NOT NULL,
                period TEXT NOT NULL, -- monthly/weekly/daily
                limit_amount REAL NOT NULL
            )
        """)
        # Metadata / settings
        c.execute("""
            CREATE TABLE IF NOT EXISTS settings(
                key TEXT PRIMARY KEY,
                value TEXT
            )
        """)
        # Indexes for speed
        c.execute("CREATE INDEX IF NOT EXISTS idx_expenses_date ON expenses(date)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_credits_date ON credits(date)")
        conn.commit()
init_db()

# -------------------------
# Helpers
# -------------------------
def row_factory_dict(cursor, row):
    return {col[0]: row[idx] for idx, col in enumerate(cursor.description)}

def parse_date(s: str) -> str:
    # Accept YYYY-MM-DD or similar; store as YYYY-MM-DD
    try:
        dt = datetime.fromisoformat(s)
    except Exception:
        dt = datetime.strptime(s, "%Y-%m-%d")
    return dt.date().isoformat()

def to_float(x) -> float:
    try:
        return float(x)
    except Exception:
        return 0.0

def user_exists(username: str) -> bool:
    with db_connect() as conn:
        cur = conn.execute("SELECT id FROM users WHERE username=?", (username,))
        return cur.fetchone() is not None

def get_user_id(username: Optional[str]) -> int:
    if not username:
        # default user id 1; ensure exists
        with db_connect() as conn:
            cur = conn.execute("SELECT id FROM users ORDER BY id LIMIT 1")
            r = cur.fetchone()
            if r:
                return r[0]
            else:
                # create default user
                conn.execute("INSERT INTO users(username, display_name) VALUES (?,?)", ("default", "Default User"))
                return conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    with db_connect() as conn:
        cur = conn.execute("SELECT id FROM users WHERE username=?", (username,))
        r = cur.fetchone()
        if r:
            return r[0]
    # if not found, create
    with db_connect() as conn:
        conn.execute("INSERT INTO users(username, display_name) VALUES (?,?)", (username, username))
        return conn.execute("SELECT last_insert_rowid()").fetchone()[0]

# -------------------------
# Basic CRUD Tools
# -------------------------
@mcp.tool()
def add_expense(date: str, amount: float, category: str, subcategory: str = "", note: str = "", username: Optional[str] = None):
    """Add a new expense entry"""
    date = parse_date(date)
    amount = to_float(amount)
    user_id = get_user_id(username)
    with db_connect() as conn:
        cur = conn.execute(
            "INSERT INTO expenses(user_id, date, amount, category, subcategory, note) VALUES (?,?,?,?,?,?)",
            (user_id, date, amount, category, subcategory, note)
        )
        return {"status": "ok", "id": cur.lastrowid}

@mcp.tool()
def list_expenses(start_date: str, end_date: str, username: Optional[str] = None, limit: Optional[int] = 1000, offset: int = 0):
    """List expenses within date range"""
    start_date = parse_date(start_date)
    end_date = parse_date(end_date)
    user_id = get_user_id(username)
    with db_connect() as conn:
        cur = conn.execute(
            """
            SELECT id, date, amount, category, subcategory, note
            FROM expenses
            WHERE user_id = ? AND date BETWEEN ? AND ?
            ORDER BY date ASC
            LIMIT ? OFFSET ?
            """,
            (user_id, start_date, end_date, limit, offset)
        )
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]

@mcp.tool()
def edit_expense(expense_id: int, date: Optional[str] = None, amount: Optional[float] = None, category: Optional[str] = None, subcategory: Optional[str] = None, note: Optional[str] = None):
    """Edit existing expense"""
    fields, params = [], []
    if date:
        fields.append("date=?"); params.append(parse_date(date))
    if amount is not None:
        fields.append("amount=?"); params.append(to_float(amount))
    if category is not None:
        fields.append("category=?"); params.append(category)
    if subcategory is not None:
        fields.append("subcategory=?"); params.append(subcategory)
    if note is not None:
        fields.append("note=?"); params.append(note)
    if not fields:
        return {"status": "error", "message": "No fields provided"}
    params.append(expense_id)
    with db_connect() as conn:
        conn.execute(f"UPDATE expenses SET {', '.join(fields)} WHERE id=?", params)
    return {"status": "ok", "updated": True}

@mcp.tool()
def delete_expense(expense_id: int):
    """Delete one expense"""
    with db_connect() as conn:
        conn.execute("DELETE FROM expenses WHERE id=?", (expense_id,))
    return {"status": "ok", "deleted": True}

# -------------------------
# Credits (Income)
# -------------------------
@mcp.tool()
def add_credit(date: str, amount: float, source: str, note: str = "", username: Optional[str] = None):
    date = parse_date(date)
    amount = to_float(amount)
    user_id = get_user_id(username)
    with db_connect() as conn:
        cur = conn.execute("INSERT INTO credits(user_id, date, amount, source, note) VALUES (?,?,?,?,?)",
                           (user_id, date, amount, source, note))
        return {"status": "ok", "id": cur.lastrowid}

@mcp.tool()
def list_credits(start_date: str, end_date: str, username: Optional[str] = None):
    start_date = parse_date(start_date); end_date = parse_date(end_date)
    user_id = get_user_id(username)
    with db_connect() as conn:
        cur = conn.execute("SELECT id, date, amount, source, note FROM credits WHERE user_id=? AND date BETWEEN ? AND ? ORDER BY date ASC",
                           (user_id, start_date, end_date))
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]

# -------------------------
# Summaries & Analytics
# -------------------------
@mcp.tool()
def summarize(start_date: str, end_date: str, category: Optional[str] = None, username: Optional[str] = None):
    """Summarize expenses by category"""
    start_date = parse_date(start_date); end_date = parse_date(end_date)
    user_id = get_user_id(username)
    with db_connect() as conn:
        query = "SELECT category, SUM(amount) AS total_amount FROM expenses WHERE user_id=? AND date BETWEEN ? AND ?"
        params = [user_id, start_date, end_date]
        if category:
            query += " AND category = ?"
            params.append(category)
        query += " GROUP BY category ORDER BY category ASC"
        cur = conn.execute(query, params)
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]

@mcp.tool()
def summarize_all(start_date: str, end_date: str, username: Optional[str] = None):
    """Full summary: expenses, credits, balance"""
    start_date = parse_date(start_date); end_date = parse_date(end_date)
    user_id = get_user_id(username)
    with db_connect() as conn:
        e_total = conn.execute("SELECT SUM(amount) FROM expenses WHERE user_id=? AND date BETWEEN ? AND ?", (user_id, start_date, end_date)).fetchone()[0] or 0
        c_total = conn.execute("SELECT SUM(amount) FROM credits WHERE user_id=? AND date BETWEEN ? AND ?", (user_id, start_date, end_date)).fetchone()[0] or 0
        return {"total_expenses": e_total, "total_credits": c_total, "balance": c_total - e_total}

@mcp.tool()
def top_expenses(n: int = 10, username: Optional[str] = None):
    user_id = get_user_id(username)
    with db_connect() as conn:
        cur = conn.execute("SELECT id, date, amount, category, note FROM expenses WHERE user_id=? ORDER BY amount DESC LIMIT ?", (user_id, n))
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]

@mcp.tool()
def daily_average(start_date: str, end_date: str, username: Optional[str] = None):
    start_date = parse_date(start_date); end_date = parse_date(end_date)
    user_id = get_user_id(username)
    with db_connect() as conn:
        total = conn.execute("SELECT SUM(amount) FROM expenses WHERE user_id=? AND date BETWEEN ? AND ?", (user_id, start_date, end_date)).fetchone()[0] or 0
        d0 = datetime.fromisoformat(start_date); d1 = datetime.fromisoformat(end_date)
        days = max(1, (d1 - d0).days + 1)
        return {"daily_average": total / days}

# -------------------------
# Search & Filters
# -------------------------
@mcp.tool()
def search_expenses(keyword: str, username: Optional[str] = None):
    kw = f"%{keyword}%"
    user_id = get_user_id(username)
    with db_connect() as conn:
        cur = conn.execute("SELECT id, date, amount, category, subcategory, note FROM expenses WHERE user_id=? AND (note LIKE ? OR category LIKE ? OR subcategory LIKE ?) ORDER BY date ASC",
                           (user_id, kw, kw, kw))
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]

@mcp.tool()
def filter_expenses(start_date: Optional[str] = None, end_date: Optional[str] = None, category: Optional[str] = None,
                    min_amount: Optional[float] = None, max_amount: Optional[float] = None, username: Optional[str] = None):
    user_id = get_user_id(username)
    q = "SELECT id, date, amount, category, subcategory, note FROM expenses WHERE user_id=?"
    params = [user_id]
    if start_date and end_date:
        q += " AND date BETWEEN ? AND ?"; params.extend([parse_date(start_date), parse_date(end_date)])
    if category:
        q += " AND category=?"; params.append(category)
    if min_amount is not None:
        q += " AND amount>=?"; params.append(to_float(min_amount))
    if max_amount is not None:
        q += " AND amount<=?"; params.append(to_float(max_amount))
    q += " ORDER BY date ASC"
    with db_connect() as conn:
        cur = conn.execute(q, params)
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]

# -------------------------
# Recurring Expenses
# -------------------------
@mcp.tool()
def add_recurring_expense(start_date: str, amount: float, category: str, interval: str = "monthly", subcategory: str = "", note: str = "", occurrences: Optional[int] = None, username: Optional[str] = None):
    start_date = parse_date(start_date)
    amount = to_float(amount)
    user_id = get_user_id(username)
    interval = interval.lower()
    if interval not in ("daily", "weekly", "monthly", "yearly"):
        return {"status": "error", "message": "Invalid interval; choose daily/weekly/monthly/yearly"}
    with db_connect() as conn:
        cur = conn.execute("INSERT INTO recurring(user_id, start_date, amount, category, subcategory, note, interval, occurrences) VALUES (?,?,?,?,?,?,?,?)",
                           (user_id, start_date, amount, category, subcategory, note, interval, occurrences))
        return {"status": "ok", "id": cur.lastrowid}

@mcp.tool()
def list_recurring_expenses(username: Optional[str] = None):
    user_id = get_user_id(username)
    with db_connect() as conn:
        cur = conn.execute("SELECT id, start_date, amount, category, subcategory, note, interval, occurrences FROM recurring WHERE user_id=?", (user_id,))
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]

def _advance_date(date_obj: datetime, interval: str) -> datetime:
    if interval == "daily":
        return date_obj + timedelta(days=1)
    if interval == "weekly":
        return date_obj + timedelta(weeks=1)
    if interval == "monthly":
        # crude month increment
        month = date_obj.month + 1
        year = date_obj.year
        if month > 12:
            month = 1; year += 1
        day = min(date_obj.day, 28)  # avoid invalid dates
        return datetime(year, month, day)
    if interval == "yearly":
        return datetime(date_obj.year + 1, date_obj.month, date_obj.day)
    return date_obj

@mcp.tool()
def generate_recurring_until(until_date: str, username: Optional[str] = None):
    """Generate occurrences up to until_date (inclusive). Useful to auto-populate."""
    until_date = parse_date(until_date)
    user_id = get_user_id(username)
    created = 0
    with db_connect() as conn:
        cur = conn.execute("SELECT id, start_date, amount, category, subcategory, note, interval, occurrences FROM recurring WHERE user_id=?", (user_id,))
        rows = cur.fetchall()
        for r in rows:
            rid, start_date, amount, category, subcategory, note, interval, occurrences = r
            dt = datetime.fromisoformat(start_date)
            occ = 0
            # count existing generated entries for this recurring_id
            existing = conn.execute("SELECT COUNT(*) FROM expenses WHERE recurring_id=?", (rid,)).fetchone()[0]
            # generate until
            while dt.date().isoformat() <= until_date:
                if occurrences and occ >= occurrences:
                    break
                # create if not exists for this date
                exists = conn.execute("SELECT 1 FROM expenses WHERE recurring_id=? AND date=?", (rid, dt.date().isoformat())).fetchone()
                if not exists:
                    conn.execute("INSERT INTO expenses(user_id, date, amount, category, subcategory, note, recurring_id) VALUES (?,?,?,?,?,?,?)",
                                 (user_id, dt.date().isoformat(), amount, category, subcategory, note, rid))
                    created += 1
                dt = _advance_date(dt, interval)
                occ += 1
    return {"status": "ok", "created": created}

# -------------------------
# Limits & Alerts
# -------------------------
@mcp.tool()
def set_limit(category: str, period: str, limit_amount: float, username: Optional[str] = None):
    user_id = get_user_id(username)
    period = period.lower()
    if period not in ("daily", "weekly", "monthly"):
        return {"status": "error", "message": "period must be daily/weekly/monthly"}
    with db_connect() as conn:
        conn.execute("INSERT INTO limits(user_id, category, period, limit_amount) VALUES (?,?,?,?)", (user_id, category, period, to_float(limit_amount)))
    return {"status": "ok"}

@mcp.tool()
def smart_limit_alerts(start_date: str, end_date: str, username: Optional[str] = None):
    """Return any limits exceeded between dates"""
    start_date = parse_date(start_date); end_date = parse_date(end_date)
    user_id = get_user_id(username)
    alerts = []
    with db_connect() as conn:
        limits = conn.execute("SELECT id, category, period, limit_amount FROM limits WHERE user_id=?", (user_id,)).fetchall()
        for lid, category, period, limit_amount in limits:
            # compute spent in period slices
            if period == "monthly":
                # check monthly totals overlapping range
                cur = conn.execute("SELECT strftime('%Y-%m', date) AS ym, SUM(amount) FROM expenses WHERE user_id=? AND category=? AND date BETWEEN ? AND ? GROUP BY ym",
                                   (user_id, category, start_date, end_date))
                for ym, total in cur:
                    if total and total > limit_amount:
                        alerts.append({"category": category, "period": "monthly", "period_value": ym, "spent": total, "limit": limit_amount})
            elif period == "weekly":
                # week number
                cur = conn.execute("SELECT strftime('%Y-%W', date) AS yw, SUM(amount) FROM expenses WHERE user_id=? AND category=? AND date BETWEEN ? AND ? GROUP BY yw",
                                   (user_id, category, start_date, end_date))
                for yw, total in cur:
                    if total and total > limit_amount:
                        alerts.append({"category": category, "period": "weekly", "period_value": yw, "spent": total, "limit": limit_amount})
            else:  # daily
                cur = conn.execute("SELECT date, SUM(amount) FROM expenses WHERE user_id=? AND category=? AND date BETWEEN ? AND ? GROUP BY date",
                                   (user_id, category, start_date, end_date))
                for d, total in cur:
                    if total and total > limit_amount:
                        alerts.append({"category": category, "period": "daily", "period_value": d, "spent": total, "limit": limit_amount})
    return alerts

# -------------------------
# Predictive & AI-like Tools
# -------------------------
def _linear_regression_predict(xs: List[float], ys: List[float], future_x: float) -> float:
    # simple least squares (no numpy)
    if not xs or not ys or len(xs) != len(ys):
        return 0.0
    n = len(xs)
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    num = sum((xs[i] - mean_x) * (ys[i] - mean_y) for i in range(n))
    den = sum((xs[i] - mean_x) ** 2 for i in range(n))
    if den == 0:
        return mean_y
    slope = num / den
    intercept = mean_y - slope * mean_x
    return intercept + slope * future_x

@mcp.tool()
def predict_future_expenses(months_ahead: int = 1, category: Optional[str] = None, username: Optional[str] = None):
    """
    Predict total expenses for the next N months using simple trend on monthly totals.
    Returns predicted totals per month.
    """
    user_id = get_user_id(username)
    with db_connect() as conn:
        # get last 12 months of monthly totals
        cur = conn.execute("SELECT strftime('%Y-%m', date) as ym, SUM(amount) FROM expenses WHERE user_id=? {} GROUP BY ym ORDER BY ym ASC".format("AND category=?" if category else ""), (user_id, category) if category else (user_id,))
        rows = cur.fetchall()
        if not rows:
            return {"predictions": []}
        # map ym to numeric x (0..n-1)
        xs = list(range(len(rows)))
        ys = [r[1] or 0.0 for r in rows]
        predictions = []
        for k in range(1, months_ahead + 1):
            pred = _linear_regression_predict(xs, ys, len(xs) + (k - 1))
            predictions.append({"month_offset": k, "predicted_total": round(pred, 2)})
        return {"predictions": predictions, "history": [{"ym": rows[i][0], "total": rows[i][1] or 0.0} for i in range(len(rows))]}

@mcp.tool()
def detect_anomalies(start_date: str, end_date: str, threshold_std: float = 3.0, username: Optional[str] = None):
    """
    Detect anomalies: expenses that are more than threshold_std standard deviations above the mean.
    """
    start_date = parse_date(start_date); end_date = parse_date(end_date)
    user_id = get_user_id(username)
    with db_connect() as conn:
        cur = conn.execute("SELECT id, date, amount, category, note FROM expenses WHERE user_id=? AND date BETWEEN ? AND ?", (user_id, start_date, end_date))
        rows = cur.fetchall()
        amounts = [r[2] for r in rows]
        if not amounts:
            return []
        mean = statistics.mean(amounts)
        stdev = statistics.pstdev(amounts) if len(amounts) > 1 else 0
        anomalies = []
        for r in rows:
            if stdev > 0 and (r[2] - mean) / stdev >= threshold_std:
                anomalies.append({"id": r[0], "date": r[1], "amount": r[2], "category": r[3], "note": r[4], "zscore": round((r[2] - mean) / stdev, 2)})
        return {"mean": mean, "stdev": stdev, "anomalies": anomalies}

# Simple rule-based auto-categorize (replace with ML later)
CATEGORY_KEYWORDS = None
def _load_category_keywords():
    global CATEGORY_KEYWORDS
    if CATEGORY_KEYWORDS is not None:
        return CATEGORY_KEYWORDS
    try:
        with open(CATEGORIES_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        # expected categories.json example: {"Food": ["restaurant", "cafe", "grocer"], ...}
        CATEGORY_KEYWORDS = data
    except Exception:
        CATEGORY_KEYWORDS = {}
    return CATEGORY_KEYWORDS

@mcp.tool()
def auto_categorize_expense(note: str, amount: float = 0.0):
    """
    Attempt to auto-categorize using keywords in categories.json. If not found, returns 'Uncategorized'.
    """
    kwmap = _load_category_keywords()
    lower = note.lower()
    for category, keywords in kwmap.items():
        for kw in keywords:
            if kw.lower() in lower:
                return {"category": category, "confidence": 0.6, "method": "keyword"}
    # fallback: simple heuristics
    if "uber" in lower or "taxi" in lower or "cab" in lower:
        return {"category": "Transport", "confidence": 0.5, "method": "heuristic"}
    if amount and amount > 100000:  # large amount heuristic (PKR example)
        return {"category": "Big Ticket", "confidence": 0.4, "method": "heuristic"}
    return {"category": "Uncategorized", "confidence": 0.1, "method": "fallback"}

@mcp.tool()
def explain_expense_pattern(start_date: str, end_date: str, username: Optional[str] = None):
    """
    Returns a natural-language style explanation (short) of spending patterns.
    This is rule-based; you can replace the logic with an AI model call.
    """
    start_date = parse_date(start_date); end_date = parse_date(end_date)
    user_id = get_user_id(username)
    with db_connect() as conn:
        # top category
        top = conn.execute("SELECT category, SUM(amount) as s FROM expenses WHERE user_id=? AND date BETWEEN ? AND ? GROUP BY category ORDER BY s DESC LIMIT 1",
                           (user_id, start_date, end_date)).fetchone()
        total = conn.execute("SELECT SUM(amount) FROM expenses WHERE user_id=? AND date BETWEEN ? AND ?", (user_id, start_date, end_date)).fetchone()[0] or 0
        if not top:
            return "No expenses recorded in this range."
        cat, s = top[0], top[1]
        pct = (s / total * 100) if total else 0
        msg = f"From {start_date} to {end_date}, you spent {total:.2f}. The top category was {cat} ({s:.2f}, {pct:.1f}% of total). Consider reviewing top transactions in {cat}."
        # add quick advice
        if pct > 40:
            msg += " You are heavily concentrated in this category; consider budgeting or finding cheaper alternatives."
        return {"explanation": msg}

# -------------------------
# Export / Import / Backup
# -------------------------
@mcp.tool()
def export_expenses_csv(start_date: str, end_date: str, filename: str = "expenses_export.csv", username: Optional[str] = None):
    start_date = parse_date(start_date); end_date = parse_date(end_date)
    user_id = get_user_id(username)
    with db_connect() as conn:
        rows = conn.execute("SELECT id, date, amount, category, subcategory, note FROM expenses WHERE user_id=? AND date BETWEEN ? AND ? ORDER BY date ASC", (user_id, start_date, end_date)).fetchall()
    with open(os.path.join(BASE_DIR, filename), "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["id", "date", "amount", "category", "subcategory", "note"])
        writer.writerows(rows)
    return {"status": "ok", "file": os.path.abspath(os.path.join(BASE_DIR, filename))}

@mcp.tool()
def import_expenses_csv(filename: str, username: Optional[str] = None):
    user_id = get_user_id(username)
    path = filename if os.path.isabs(filename) else os.path.join(BASE_DIR, filename)
    with db_connect() as conn:
        with open(path, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                conn.execute("INSERT INTO expenses(user_id, date, amount, category, subcategory, note) VALUES (?,?,?,?,?,?)",
                             (user_id, parse_date(row["date"]), to_float(row["amount"]), row["category"], row.get("subcategory", ""), row.get("note", "")))
    return {"status": "ok", "imported": True}

@mcp.tool()
def export_json(filename: str = "dump.json", username: Optional[str] = None):
    user_id = get_user_id(username)
    with db_connect() as conn:
        data = {
            "expenses": [dict(zip([d[0] for d in conn.execute("PRAGMA table_info(expenses)").fetchall()], r)) for r in conn.execute("SELECT * FROM expenses WHERE user_id=?", (user_id,)).fetchall()],
            "credits": [dict(zip([d[0] for d in conn.execute("PRAGMA table_info(credits)").fetchall()], r)) for r in conn.execute("SELECT * FROM credits WHERE user_id=?", (user_id,)).fetchall()],
            "recurring": [dict(zip([d[0] for d in conn.execute("PRAGMA table_info(recurring)").fetchall()], r)) for r in conn.execute("SELECT * FROM recurring WHERE user_id=?", (user_id,)).fetchall()],
        }
    out = os.path.join(BASE_DIR, filename)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, default=str)
    return {"status": "ok", "file": out}

@mcp.tool()
def import_json(filename: str, username: Optional[str] = None):
    path = filename if os.path.isabs(filename) else os.path.join(BASE_DIR, filename)
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    user_id = get_user_id(username)
    with db_connect() as conn:
        for e in data.get("expenses", []):
            conn.execute("INSERT INTO expenses(user_id, date, amount, category, subcategory, note) VALUES (?,?,?,?,?,?)",
                         (user_id, e.get("date"), to_float(e.get("amount", 0)), e.get("category", ""), e.get("subcategory", ""), e.get("note", "")))
        for c in data.get("credits", []):
            conn.execute("INSERT INTO credits(user_id, date, amount, source, note) VALUES (?,?,?,?,?)",
                         (user_id, c.get("date"), to_float(c.get("amount", 0)), c.get("source", ""), c.get("note", "")))
        for r in data.get("recurring", []):
            conn.execute("INSERT INTO recurring(user_id, start_date, amount, category, subcategory, note, interval, occurrences) VALUES (?,?,?,?,?,?,?,?)",
                         (user_id, r.get("start_date"), to_float(r.get("amount", 0)), r.get("category", ""), r.get("subcategory", ""), r.get("note", ""), r.get("interval", "monthly"), r.get("occurrences")))
    return {"status": "ok", "imported": True}

@mcp.tool()
def backup_db(label: Optional[str] = None):
    label = label or datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
    dst = os.path.join(BACKUP_DIR, f"expenses_{label}.db")
    shutil.copy2(DB_PATH, dst)
    return {"status": "ok", "backup": dst}

@mcp.tool()
def restore_db(backup_file: str):
    src = backup_file if os.path.isabs(backup_file) else os.path.join(BACKUP_DIR, backup_file)
    if not os.path.exists(src):
        return {"status": "error", "message": "backup not found"}
    shutil.copy2(src, DB_PATH)
    return {"status": "ok", "restored": src}

@mcp.tool()
def optimize_db():
    with db_connect() as conn:
        conn.execute("VACUUM")
    return {"status": "ok"}

# -------------------------
# Integration stubs
# -------------------------
@mcp.tool()
def integration_webhook(url: str, payload: dict):
    """
    POST payload to a URL (stub). Replace with requests.post in production.
    Here we just return the payload for safety (no network).
    """
    return {"status": "ok", "note": "network calls are disabled in this environment. Replace with requests.post in production.", "payload": payload}

@mcp.tool()
def sync_google_sheets(sheet_id: str, username: Optional[str] = None):
    """Stub to sync to Google Sheets. Implement with Google API credentials in production."""
    return {"status": "ok", "note": "Implement Google Sheets API flows; this is a stub."}

# -------------------------
# Categories Resource
# -------------------------
@mcp.resource("expense://categories", mime_type="application/json")
def categories():
    if not os.path.exists(CATEGORIES_PATH):
        # default skeleton
        default = {"Food": ["restaurant", "cafe", "grocery"], "Transport": ["uber", "taxi", "bus"], "Utilities": ["electricity", "water"], "Uncategorized": []}
        with open(CATEGORIES_PATH, "w", encoding="utf-8") as f:
            json.dump(default, f, indent=2)
        return json.dumps(default)
    with open(CATEGORIES_PATH, "r", encoding="utf-8") as f:
        return f.read()

# -------------------------
# User management
# -------------------------
@mcp.tool()
def create_user(username: str, display_name: Optional[str] = None, default_currency: str = "PKR"):
    if user_exists(username):
        return {"status": "error", "message": "user exists"}
    with db_connect() as conn:
        conn.execute("INSERT INTO users(username, display_name, default_currency) VALUES (?,?,?)", (username, display_name or username, default_currency))
    return {"status": "ok"}

@mcp.tool()
def list_users():
    with db_connect() as conn:
        cur = conn.execute("SELECT id, username, display_name, default_currency FROM users")
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]

# -------------------------
# Misc Tools
# -------------------------
@mcp.tool()
def generate_monthly_report(year: int, month: int, username: Optional[str] = None):
    """Generate basic CSV report for a month. For PDF add reportlab/fpdf and expand."""
    start = datetime(year, month, 1).date()
    end = (start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    fname = f"report_{year}_{month:02d}.csv"
    res = export_expenses_csv(start.isoformat(), end.isoformat(), fname, username)
    return {"status": "ok", "file": res["file"], "note": "CSV report generated. For PDF report, install reportlab or fpdf and re-run."}

# -------------------------
# Finalize
# -------------------------

@mcp.resource("expense://categories", mime_type="application/json")
def categories():
    """
    Return the categories.json content as JSON.
    Reads fresh each time so you can edit the file without restarting.
    """
    with open(CATEGORIES_PATH, "r", encoding="utf-8") as f:
        return f.read()

if __name__ == "__main__":
    mcp.run(transport="http", host="0.0.0.0", port=8000)
