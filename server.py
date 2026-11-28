import json
import hmac
import os
import re
import secrets
from http.cookies import SimpleCookie
import sqlite3
import time
from datetime import datetime
from contextlib import closing
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from matching import Intent, Quote, rank_quotes

ROOT = Path(__file__).resolve().parent
DB = Path(os.environ.get("DATABASE_PATH", ROOT / "demo.db"))
DEMO_EXPIRY_MS = int(datetime.fromisoformat("2026-12-30T23:59:59+08:00").timestamp() * 1000)
ACCOUNTS = {"fund": (1, "公募基金 A"), "insurance": (6, "保险资管 B"), "bank": (7, "银行理财 C"),
            "market-maker": (2, "国际做市商 A"), "broker": (3, "券商自营 B")}
SESSIONS = {}
SESSION_SECRET = os.environ.get("SESSION_SECRET", "").encode()


def signed_session(account_name, expires):
    payload = f"{account_name}.{expires}"
    signature = hmac.digest(SESSION_SECRET, payload.encode(), "sha256").hex()
    return f"{payload}.{signature}"


def read_session(token):
    if not SESSION_SECRET:
        return SESSIONS.get(token)
    parts = token.split(".")
    if len(parts) != 3 or parts[0] not in ACCOUNTS or not re.fullmatch(r"[0-9]{1,16}", parts[1]):
        return None
    account_name, expiry, _ = parts
    expires = int(expiry)
    if not token.isascii() or not hmac.compare_digest(token, signed_session(account_name, expires)):
        return None
    return ACCOUNTS[account_name], expires
TAKERS = (1, 6, 7)
MAKERS = (2, 3, 4, 5)


def connect():
    db = sqlite3.connect(DB)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def initialize():
    with closing(connect()) as db, db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='organizations'").fetchone():
            seed(db)
        for statement in (ROOT / "workflow.sql").read_text(encoding="utf-8").split(";"):
            if statement.strip():
                db.execute(statement)
        db.executemany("INSERT OR IGNORE INTO organizations VALUES (?, ?, 'TAKER', 1)", [
            (6, "保险资管 B"), (7, "银行理财 C"),
        ])
        db.executemany("UPDATE organizations SET name=? WHERE id=?", [
            ("公募基金 A", 1), ("国际做市商 A", 2), ("券商自营 B", 3),
        ])
        db.executemany("INSERT OR IGNORE INTO organizations VALUES (?, ?, 'MAKER', 1)",
                       [(8, "模拟做市商 C"), (9, "模拟券商 D"), (10, "模拟做市商 E")])
        db.execute("CREATE TABLE IF NOT EXISTS demo_fixtures (name TEXT PRIMARY KEY)")
        if db.execute("INSERT OR IGNORE INTO demo_fixtures VALUES ('ranking-v1')").rowcount:
            seed_ranking(db)
        columns = {row["name"] for row in db.execute("PRAGMA table_info(intents)")}
        if "benchmark_type" not in columns:
            db.execute("ALTER TABLE intents ADD COLUMN benchmark_type TEXT")
            db.execute("ALTER TABLE intents ADD COLUMN benchmark_window TEXT")
        if "was_published" not in columns:
            db.execute("ALTER TABLE intents ADD COLUMN was_published INTEGER NOT NULL DEFAULT 1 CHECK (was_published IN (0, 1))")
            db.execute("""UPDATE intents SET was_published=0 WHERE status='DRAFT' OR
                (status='WITHDRAWN' AND NOT EXISTS (SELECT 1 FROM quotes WHERE intent_id=intents.id))""")
        if db.execute("INSERT OR IGNORE INTO demo_fixtures VALUES ('ranking-depth-v2')").rowcount:
            db.execute("""UPDATE quotes SET quantity=800000 WHERE maker_org_id=3
                AND status='ACTIVE' AND quantity=600000 AND intent_id IN (
                    SELECT intents.id FROM intents JOIN quotes q ON q.intent_id=intents.id
                    WHERE intents.etf_code='510300' AND intents.taker_org_id=1 AND q.maker_org_id=10)
                AND NOT EXISTS (SELECT 1 FROM trade_matches WHERE quote_id=quotes.id)""")
        if db.execute("INSERT OR IGNORE INTO demo_fixtures VALUES ('ranking-expiry-dec30')").rowcount:
            extend_ranking_fixtures(db)
        columns = {row["name"] for row in db.execute("PRAGMA table_info(quotes)")}
        if "allow_partial" not in columns:
            db.execute("ALTER TABLE quotes ADD COLUMN allow_partial INTEGER NOT NULL DEFAULT 1 CHECK (allow_partial IN (0, 1))")
        if db.execute("INSERT OR IGNORE INTO demo_fixtures VALUES ('interactive-quotes-v1')").rowcount:
            activate_demo_quotes(db)


def activate_demo_quotes(db):
    now = clock()
    rows = db.execute("""SELECT DISTINCT i.id, i.expires_ms FROM intents i JOIN quotes q ON q.intent_id=i.id
        WHERE i.etf_code='588000' AND i.taker_org_id=1 AND i.status='PUBLISHED'
          AND i.expires_ms>? AND q.maker_org_id=10""", (now,)).fetchall()
    for row in rows:
        # The original expired fixtures remain intact as historical quotes.
        for maker, price, qty, partial in ((2, 1001, 400000, 1), (3, 1002, 800000, 0), (8, 1002, 800000, 1)):
            if db.execute("""SELECT 1 FROM quotes WHERE intent_id=? AND maker_org_id=?
                AND status='ACTIVE' AND expires_ms>?""", (row["id"], maker, now)).fetchone():
                continue
            db.execute("""INSERT INTO quotes
                (intent_id,maker_org_id,price_mills,quantity,submitted_ms,expires_ms,allow_partial)
                VALUES (?,?,?,?,?,?,?)""", (row["id"], maker, price, qty, now, row["expires_ms"], partial))


def extend_ranking_fixtures(db):
    expiry = DEMO_EXPIRY_MS
    rows = db.execute("""SELECT DISTINCT i.id, i.expires_ms FROM intents i
        JOIN quotes q ON q.intent_id=i.id
        WHERE i.taker_org_id=1 AND i.status IN ('PUBLISHED','MATCHING')
          AND ((i.id=1 AND i.etf_code='510300' AND q.maker_org_id=2)
            OR (i.etf_code IN ('510300','510500','159915','510050','588000')
                AND q.maker_org_id=10 AND q.expires_ms<i.created_ms+300000))""").fetchall()
    for row in rows:
        db.execute("UPDATE quotes SET expires_ms=? WHERE intent_id=? AND expires_ms=? AND status='ACTIVE'",
                   (expiry, row["id"], row["expires_ms"]))
        db.execute("UPDATE intents SET expires_ms=? WHERE id=?", (expiry, row["id"]))


def seed_ranking(db):
    now = clock()
    for code, side, partial, quantity in [
        ("510300", "BUY", 1, 1000000), ("510500", "SELL", 1, 1000000),
        ("159915", "BUY", 0, 1000000), ("588000", "BUY", 1, 1000000),
    ]:
        expiry = DEMO_EXPIRY_MS if DEMO_EXPIRY_MS > now else now + 180 * 86400000
        intent_id = db.execute("""INSERT INTO intents
            (taker_org_id,etf_code,side,quantity,limit_mills,allow_partial,created_ms,expires_ms)
            VALUES (1,?,?,?,?,?,?,?)""", (code, side, quantity, 1003, partial, now-300000, expiry)).lastrowid
        prices = [1001, 1002, 1002, 1004, 1000] if side == "BUY" else [1005, 1004, 1004, 1002, 1006]
        for index, maker in enumerate((2, 3, 8, 9, 10)):
            qty = (400000, 600000, quantity, quantity, quantity)[index]
            db.execute("""INSERT INTO quotes (intent_id,maker_org_id,price_mills,quantity,submitted_ms,expires_ms)
                VALUES (?,?,?,?,?,?)""", (intent_id, maker, prices[index], qty,
                now - (60, 180, 120, 240, 300)[index]*1000,
                now-1000 if index == 4 or code == "588000" else expiry))


def seed(db):
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='organizations'").fetchone():
            return
        db.executescript((ROOT / "schema.sql").read_text(encoding="utf-8"))
        db.executemany("INSERT INTO organizations VALUES (?, ?, ?, 1)", [
            (1, "演示买方", "TAKER"), (2, "演示机构 A", "MAKER"),
            (3, "演示机构 B", "MAKER"), (4, "演示机构 C", "MAKER"),
            (5, "演示机构 D", "MAKER"),
        ])
        now = clock()
        db.execute("""INSERT INTO intents
            (taker_org_id,etf_code,side,quantity,limit_mills,allow_partial,created_ms,expires_ms)
            VALUES (1,'510300','BUY',1000000,1003,1,?,?)""", (now, now + 86400000))
        db.executemany("""INSERT INTO quotes
            (intent_id,maker_org_id,price_mills,quantity,submitted_ms,expires_ms)
            VALUES (1,?,?,?,?,?)""", [
            (2, 1001, 400000, now + 2, now + 86400000),
            (3, 1002, 600000, now, now + 86400000),
        ])


def clock():
    return time.time_ns() // 1000000


def positive(value, maximum=1_000_000_000):
    if type(value) is not int or not 0 < value <= maximum:
        raise ValueError("请输入有效的正整数")
    return value


def spread_key(value):
    amount = Decimal(str(value))
    if not amount.is_finite() or amount != amount.to_integral_value() or abs(amount) > 1000:
        raise ValueError("Expected whole basis points in [-1000, 1000]")
    # Offset signed spreads to reuse the existing positive integer sort key.
    return 1001 + int(amount)


def mills(value):
    amount = Decimal(str(value)) * 1000
    if not amount.is_finite() or not 0 < amount <= 1_000_000_000 or amount != amount.to_integral_value():
        raise ValueError("价格须为正数，最多三位小数")
    return int(amount)


class Handler(BaseHTTPRequestHandler):
    def send(self, status, value, content_type="application/json; charset=utf-8", cookie=None):
        raw = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        self.dispatch(False)

    def do_POST(self):
        self.dispatch(True)

    def dispatch(self, write):
        if not write and self.path == "/":
            self.send(200, (ROOT / "dist/index.html").read_bytes(), "text/html; charset=utf-8")
            return
        try:
            cookie = SimpleCookie(self.headers.get("Cookie", "")).get("etf_session")
            token = cookie.value if cookie else ""
            session = read_session(token)
            if session and session[1] <= clock():
                SESSIONS.pop(token, None)
                session = None
            if self.path == "/session":
                if write:
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length <= 1024:
                        raise ValueError("Invalid login request")
                    login = json.loads(self.rfile.read(length))
                    account = ACCOUNTS.get(login.get("account")) if isinstance(login, dict) else None
                    if not account or login.get("password") != "123456":
                        self.send(401, {"message": "账号或密码错误"})
                        return
                    SESSIONS.pop(token, None)
                    expires = clock() + 8 * 3600000
                    if SESSION_SECRET:
                        token = signed_session(login["account"], expires)
                    else:
                        token = secrets.token_urlsafe(32)
                        SESSIONS[token] = (account, expires)
                    self.send(200, self.identity(account), cookie=f"etf_session={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=28800")
                else:
                    self.send(200, self.identity(session[0]) if session else None)
                return
            if self.path == "/logout" and write:
                SESSIONS.pop(token, None)
                self.send(200, {}, cookie="etf_session=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0")
                return
            actor = session[0][0] if session else None
            if actor is None:
                self.send(401, {"message": "请选择演示角色"})
                return
            with closing(connect()) as db, db:
                if write:
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length <= 8192:
                        raise ValueError("请求大小无效")
                    payload = json.loads(self.rfile.read(length))
                    if not isinstance(payload, dict):
                        raise ValueError("需要 JSON 对象")
                    db.execute("BEGIN IMMEDIATE")
                else:
                    payload = {}
                status, result = self.route(db, actor, write, payload)
            self.send(status, result)
        except (ValueError, ArithmeticError, TypeError):
            self.send(422, {"message": "字段无效，请检查价格、数量或有效期"})

    @staticmethod
    def identity(account):
        return {"id": account[0], "name": account[1], "role": "TAKER" if account[0] in TAKERS else "MAKER"}

    def route(self, db, actor, write, data):
        now = clock()
        if self.path == "/intents":
            if not write:
                rows = db.execute("""SELECT intents.*, organizations.name AS owner FROM intents
                    JOIN organizations ON organizations.id=taker_org_id
                    WHERE (?=1 AND intents.status!='DRAFT') OR taker_org_id=? ORDER BY intents.id DESC""", (int(actor in MAKERS), actor))
                return 200, [dict(row) for row in rows if self.can_access(db, row, actor)]
            if actor not in TAKERS:
                return 403, {"message": "仅 Taker 可以发布意向"}
            recipients = data.get("recipients", [2, 3])
            if not isinstance(recipients, list) or not recipients or any(type(i) is not int or i not in (2, 3) for i in recipients):
                return 422, {"message": "请至少选择一家可用报价机构"}
            code, side = data.get("etf_code"), data.get("side")
            if not isinstance(code, str) or not re.fullmatch("[0-9]{6}", code) or side not in ("BUY", "SELL") or type(data.get("allow_partial")) is not bool:
                raise ValueError("Invalid fields")
            mode = data.get("pricing_mode", "LIMIT")
            benchmark = data.get("benchmark_type") if mode == "BENCHMARK" else None
            window = data.get("benchmark_window") if benchmark else None
            allowed = {"TWAP": ("DAY", "AM", "PM"), "VWAP": ("DAY", "AM", "PM"),
                       "NAV": ("CLOSE",), "MOC": ("CLOSE",)}
            if mode not in ("LIMIT", "BENCHMARK") or (mode == "BENCHMARK" and window not in allowed.get(benchmark, ())):
                raise ValueError("Invalid pricing terms")
            limit = spread_key(data.get("spread_limit")) if benchmark else mills(data.get("limit_price"))
            status = "DRAFT" if data.get("draft") is True else "PUBLISHED"
            if "expires_at" in data:
                from datetime import datetime
                expires = datetime.fromisoformat(data["expires_at"])
                if expires.tzinfo is None:
                    raise ValueError("Timezone required")
                expiry = int(expires.timestamp() * 1000)
                if expiry <= now:
                    raise ValueError("Expired")
            else:
                expiry = now + positive(data.get("minutes"), 43200) * 60000
            cursor = db.execute("""INSERT INTO intents
               (taker_org_id,etf_code,side,quantity,limit_mills,allow_partial,created_ms,expires_ms,status,benchmark_type,benchmark_window,was_published)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""", (actor,code,side,positive(data.get("quantity")),
                     limit,int(data["allow_partial"]),now,expiry,status,benchmark,window,int(status != "DRAFT")))
            db.executemany("INSERT INTO intent_recipients VALUES (?,?)",
                           [(cursor.lastrowid, maker) for maker in set(recipients)])
            return 201, {"intent_id": cursor.lastrowid, "status": status, "quantity": data["quantity"]}
        workflow = re.fullmatch(r"/intents/([0-9]{1,18})/workflow", self.path)
        if workflow:
            return self.workflow(db, actor, int(workflow[1]), now, write, data)
        path = re.fullmatch(r"/intents/([0-9]{1,18})/(matches|quotes)", self.path)
        if not path:
            return 404, {"message": "接口不存在"}
        intent_id, endpoint = int(path[1]), path[2]
        row = db.execute("SELECT * FROM intents WHERE id=?", (intent_id,)).fetchone()
        if not self.can_access(db, row, actor) or (endpoint == "matches" and actor != row["taker_org_id"]):
            return 404, {"message": "意向不可访问"}
        intent = Intent(**{key: row[key] for key in Intent.__dataclass_fields__})
        if write and endpoint == "quotes":
            if actor not in MAKERS:
                return 403, {"message": "仅 Maker 可以报价"}
            if data.get("action") == "withdraw":
                updated = db.execute("""UPDATE quotes SET status='WITHDRAWN' WHERE id=? AND intent_id=?
                    AND maker_org_id=? AND status='ACTIVE' AND expires_ms>?
                    AND NOT EXISTS (SELECT 1 FROM trade_matches WHERE quote_id=quotes.id)""",
                    (positive(data.get("quote_id")), intent_id, actor, now))
                return (200, {"message": "报价已撤回"}) if updated.rowcount else (409, {"message": "报价已失效、已被选中或不可访问"})
            price = spread_key(data.get("spread_bps")) if row["benchmark_type"] else mills(data.get("price"))
            qty = positive(data.get("quantity"))
            partial = data.get("allow_partial", True)
            if type(partial) is not bool:
                raise ValueError("Invalid quote partial-fill option")
            valid_minutes = positive(data.get("valid_minutes", 1440), 43200)
            available = intent.quantity - intent.filled_quantity - intent.reserved_quantity
            if now >= intent.expires_ms or intent.status not in ("PUBLISHED", "MATCHING"):
                return 409, {"message": "意向已关闭"}
            if qty > available or (not intent.allow_partial and qty != available) or (
                price > intent.limit_mills if intent.side == "BUY" else price < intent.limit_mills
            ):
                return 422, {"message": "报价不满足限价或数量要求"}
            db.execute("""UPDATE quotes SET status='WITHDRAWN' WHERE intent_id=? AND maker_org_id=?
                AND status='ACTIVE' AND NOT EXISTS (SELECT 1 FROM trade_matches WHERE quote_id=quotes.id)""", (intent_id, actor))
            cursor = db.execute("""INSERT INTO quotes
                (intent_id,maker_org_id,price_mills,quantity,submitted_ms,expires_ms,allow_partial)
                VALUES (?,?,?,?,?,?,?)""", (intent_id,actor,price,qty,now,min(now+valid_minutes*60000,intent.expires_ms),int(partial)))
            return 201, {"quote_id": cursor.lastrowid}
        if write or (endpoint == "quotes" and actor not in MAKERS):
            return 403, {"message": "角色无权执行此操作"}
        records = db.execute("""SELECT quotes.*, organizations.name FROM quotes
            JOIN organizations ON organizations.id=maker_org_id WHERE intent_id=? AND NOT EXISTS
            (SELECT 1 FROM trade_matches WHERE quote_id=quotes.id)""", (intent_id,)).fetchall()
        def serialize(record, recommended=None):
            return {"quote_id":record["id"], "maker_org_id":record["maker_org_id"], "name":record["name"],
                    "price":None if row["benchmark_type"] else f'{Decimal(record["price_mills"])/1000:.3f}',
                    "spread_bps":record["price_mills"]-1001 if row["benchmark_type"] else None,
                    "quoted_quantity":record["quantity"], "recommended_quantity":recommended,
                    "submitted_ms":record["submitted_ms"], "expires_ms":record["expires_ms"],
                    "allow_partial":bool(record["allow_partial"]),
                    "status":record["status"]}
        if endpoint == "quotes":
            history = db.execute("""SELECT quotes.*, organizations.name,
                EXISTS (SELECT 1 FROM trade_matches WHERE quote_id=quotes.id) AS selected
                FROM quotes JOIN organizations ON organizations.id=maker_org_id
                WHERE intent_id=? AND maker_org_id=? ORDER BY submitted_ms DESC, quotes.id DESC""", (intent_id, actor))
            return 200, [{**serialize(item), "status": "SELECTED" if item["selected"] else
                          "EXPIRED" if item["status"] == "ACTIVE" and item["expires_ms"] <= now else item["status"]}
                         for item in history]
        by_id = {item["id"]: item for item in records}
        result = rank_quotes(intent, [Quote(**{key: item[key] for key in Quote.__dataclass_fields__}) for item in records], now)
        eligible_ids = {item.quote.id for item in result.matches}
        excluded = []
        for item in records:
            if item["id"] in eligible_ids:
                continue
            if intent.status not in ("PUBLISHED", "MATCHING") or now >= intent.expires_ms:
                reason = "意向已关闭"
            elif now >= item["expires_ms"] or item["status"] == "EXPIRED":
                reason = "报价已过期"
            elif item["status"] != "ACTIVE":
                reason = "报价已撤销或已用尽"
            elif (item["price_mills"] > intent.limit_mills if intent.side == "BUY" else item["price_mills"] < intent.limit_mills):
                reason = "超出限价条件"
            elif not intent.allow_partial and item["quantity"] != result.available_quantity:
                reason = "报价数量不满足全量要求"
            elif not item["allow_partial"] and item["quantity"] > result.available_quantity:
                reason = "报价须全量成交，当前可用量不足"
            else:
                reason = "当前不可用"
            excluded.append({**serialize(item), "reason": reason})
        return 200, {"intent_id":intent_id, "available_quantity":result.available_quantity,
                     "quote_count": len(records), "excluded_quotes": excluded,
                     "matches":[serialize(by_id[item.quote.id], item.recommended_quantity) for item in result.matches],
                     "uncovered_quantity":result.uncovered_quantity}


    @staticmethod
    def can_access(db, intent, actor):
        if intent is None:
            return False
        if actor not in MAKERS:
            return actor == intent["taker_org_id"]
        if intent["status"] == "DRAFT" or not intent["was_published"]:
            return False
        invited = {row[0] for row in db.execute("SELECT maker_org_id FROM intent_recipients WHERE intent_id=?", (intent["id"],))}
        return not invited or actor in invited

    def workflow(self, db, actor, intent_id, now, write, data):
        intent = db.execute("SELECT * FROM intents WHERE id=?", (intent_id,)).fetchone()
        if not self.can_access(db, intent, actor):
            return 404, {"message": "意向不可访问"}
        taker = actor == intent["taker_org_id"]
        if not write:
            rows = db.execute("""SELECT trade_matches.*, quotes.maker_org_id, organizations.name AS maker,
                match_cancellations.reason, match_cancellations.requested_ms, match_cancellations.resolved_ms
                FROM trade_matches JOIN quotes ON quotes.id=quote_id
                JOIN organizations ON organizations.id=quotes.maker_org_id
                LEFT JOIN match_cancellations ON match_cancellations.match_id=trade_matches.id
                WHERE quotes.intent_id=? AND (?=1 OR quotes.maker_org_id=?) ORDER BY trade_matches.id""",
                (intent_id, int(taker), actor))
            return 200, [dict(row) for row in rows]
        action = data.get("action")
        if action == "publish" and taker and intent["status"] == "DRAFT" and now < intent["expires_ms"]:
            db.execute("UPDATE intents SET status='PUBLISHED',was_published=1 WHERE id=?", (intent_id,))
            return 200, {"message": "草稿已发布"}
        if action == "withdraw" and taker and intent["status"] in ("DRAFT", "PUBLISHED", "MATCHING") and now < intent["expires_ms"]:
            db.execute("UPDATE intents SET status='WITHDRAWN' WHERE id=?", (intent_id,))
            return 200, {"message": "意向已撤回"}
        if action in ("publish", "withdraw"):
            return 409, {"message": "当前状态不允许此操作"}
        available = intent["quantity"] - intent["filled_quantity"] - intent["reserved_quantity"]
        open_intent = now < intent["expires_ms"] and intent["status"] in ("PUBLISHED", "MATCHING")
        if action == "select" and taker:
            quote = db.execute("""SELECT * FROM quotes WHERE id=? AND intent_id=? AND status='ACTIVE'
                AND submitted_ms<=? AND expires_ms>? AND NOT EXISTS
                (SELECT 1 FROM trade_matches WHERE quote_id=quotes.id)""",
                (positive(data.get("quote_id")), intent_id, now, now)).fetchone()
            qty = positive(data.get("quantity"))
            if not open_intent or quote is None or qty > min(available, quote["quantity"]) or (
                not quote["allow_partial"] and qty != quote["quantity"]
            ) or (
                not intent["allow_partial"] and qty != available
            ) or (quote["price_mills"] > intent["limit_mills"] if intent["side"] == "BUY"
                  else quote["price_mills"] < intent["limit_mills"]):
                return 409, {"message": "报价或可用量已变化，请刷新"}
            db.execute("INSERT INTO trade_matches (quote_id,quantity,price_mills,selected_ms) VALUES (?,?,?,?)",
                       (quote["id"], qty, quote["price_mills"], now))
            db.execute("UPDATE intents SET status='MATCHING' WHERE id=?", (intent_id,))
            return 201, {"message": "已选报价，等待双方确认"}
        match = db.execute("""SELECT trade_matches.*, quotes.maker_org_id, quotes.expires_ms
            FROM trade_matches JOIN quotes ON quotes.id=quote_id
            WHERE trade_matches.id=? AND quotes.intent_id=?""", (positive(data.get("match_id")), intent_id)).fetchone()
        if match is None or (not taker and actor != match["maker_org_id"]):
            return 404, {"message": "确认单不可访问"}
        if match["executed_ms"] is not None:
            return 409, {"message": "该确认单已回填"}
        both = match["taker_confirmed_ms"] is not None and match["maker_confirmed_ms"] is not None
        qty = match["quantity"]
        cancellation = db.execute("SELECT * FROM match_cancellations WHERE match_id=?", (match["id"],)).fetchone()
        if action == "request_cancel" and not taker and both and cancellation is None:
            reason = data.get("reason")
            if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 300:
                return 422, {"message": "请填写 1–300 字的取消原因"}
            db.execute("INSERT INTO match_cancellations VALUES (?,?,?,NULL)", (match["id"], reason.strip(), now))
            return 200, {"message": "取消待核实，数量继续预留"}
        if action == "resolve_cancel" and taker and both and cancellation and cancellation["resolved_ms"] is None:
            db.execute("UPDATE match_cancellations SET resolved_ms=? WHERE match_id=?", (now, match["id"]))
            db.execute("UPDATE intents SET reserved_quantity=reserved_quantity-? WHERE id=?", (qty,intent_id))
            return 200, {"message": "已模拟核实未成交并释放预留"}
        if cancellation:
            return 409, {"message": "确认单已进入取消处理"}
        if action == "confirm":
            column = "taker_confirmed_ms" if taker else "maker_confirmed_ms"
            other = match["maker_confirmed_ms"] if taker else match["taker_confirmed_ms"]
            if match[column] is not None or not open_intent or now >= match["expires_ms"] or (other is not None and qty > available):
                return 409, {"message": "已确认、已过期或可用量不足"}
            db.execute(f"UPDATE trade_matches SET {column}=? WHERE id=?", (now, match["id"]))
            if other is not None:
                db.execute("UPDATE intents SET reserved_quantity=reserved_quantity+? WHERE id=?", (qty,intent_id))
            return 200, {"message": "已确认价格及数量"}
        if action == "execute" and taker and both:
            if intent["benchmark_type"]:
                return 409, {"message": "基准价意向需先取得最终参考价，原型暂未接入取价回填"}
            db.execute("UPDATE trade_matches SET executed_ms=?,execution_ref=? WHERE id=?",
                       (now, f"SIM-{match['id']:06}", match["id"]))
            db.execute("""INSERT INTO execution_reports
                (match_id,source,external_execution_id,quantity,price_mills,executed_ms)
                VALUES (?,'SIMULATION',?,?,?,?)""",
                (match["id"], f"SIM-{match['id']:06}", qty, match["price_mills"], now))
            db.execute("""UPDATE intents SET reserved_quantity=reserved_quantity-?, filled_quantity=filled_quantity+?,
                status=CASE WHEN filled_quantity+?=quantity THEN 'FILLED'
                       WHEN expires_ms<=? THEN 'EXPIRED' ELSE 'MATCHING' END WHERE id=?""",
                       (qty, qty, qty, now, intent_id))
            return 200, {"message": "已记录模拟交易所成交"}
        return 409, {"message": "请先完成双方确认，或检查操作权限"}


if __name__ == "__main__":
    from threading import Event, Thread
    from urllib.error import URLError
    from urllib.request import ProxyHandler, build_opener

    initialize()
    if "PORT" in os.environ:
        with ThreadingHTTPServer(("0.0.0.0", int(os.environ["PORT"])), Handler) as httpd:
            httpd.serve_forever()
        raise SystemExit
    opener = build_opener(ProxyHandler({}))
    for port in (8765, 8000, 8080, 0):
        try:
            httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        except OSError as error:
            print(f"Port {port}: {error}", flush=True)
            continue
        with httpd:
            url = f"http://127.0.0.1:{httpd.server_port}/"
            Thread(target=httpd.serve_forever, daemon=True).start()
            try:
                with opener.open(url, timeout=2) as response:
                    print(f"Local HTTP {response.status}: {url}", flush=True)
                print("Keep this window open. Press Ctrl+C to stop.", flush=True)
                Event().wait()
            except URLError as error:
                print(f"Local connection check failed at {url}: {error.reason}", flush=True)
                continue
            except KeyboardInterrupt:
                pass
            finally:
                httpd.shutdown()
            break
    else:
        print("Local HTTP did not respond on any tested port.", flush=True)
