# -*- coding: utf-8 -*-
"""会员积分接口 —— 性能测试用可运行服务

启动：python app.py [port]

性能测试模式（环境变量 SUT_MODE）：
    baseline  - 每个请求新建 MySQL 连接，监听队列 128
    optimized - 复用 24 个 MySQL 连接的连接池，监听队列 128

主对比把监听队列固定在 128，以单独观察 MySQL 连接池优化的影响；
仍然可以通过 LISTEN_BACKLOG 环境变量覆盖，复现默认队列 5 的行为。

数据库连接参数通过 DB_HOST / DB_PORT / DB_USER / DB_PASSWORD / DB_NAME 覆盖。
config.json 中的功能缺陷开关在本次性能测试中全部为 false。
"""
import hashlib
import json
import os
import queue
import re
import sys
import threading
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import pymysql

HERE = os.path.dirname(os.path.abspath(__file__))
SECRET = "vip@2026"
DB = dict(
    host=os.getenv("DB_HOST", "127.0.0.1"),
    port=int(os.getenv("DB_PORT", "3307")),
    user=os.getenv("DB_USER", "root"),
    password=os.getenv("DB_PASSWORD", ""),
    database=os.getenv("DB_NAME", "vip_member"),
    charset="utf8mb4",
    autocommit=True,
)
PHONE_RE = re.compile(r"^1[3-9]\d{9}$")
MULT = {1: 1.0, 2: 1.2, 3: 1.5}

with open(os.path.join(HERE, "config.json"), encoding="utf-8") as f:
    BUGS = json.load(f)

LEVEL_CACHE = {}
_cache_lock = threading.Lock()
DEFECT_KEYS = ["trim_phone", "refund_points", "lost_update",
               "redeem_idempotent", "utc_time", "level_cache"]
VERSION = "v1.0" if any(BUGS.get(k) for k in DEFECT_KEYS) else "v1.1"
MODE = os.getenv("SUT_MODE", "baseline").strip().lower()
if MODE not in ("baseline", "optimized"):
    MODE = "baseline"
USE_POOL = MODE == "optimized"
LISTEN_BACKLOG = int(os.getenv("LISTEN_BACKLOG", "128"))
POOL_SIZE = int(os.getenv("DB_POOL_SIZE", "24"))
POOL = queue.Queue(maxsize=POOL_SIZE)


def md5(s):
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def token_of(mid):
    return hashlib.sha1(("%s:%s" % (mid, SECRET)).encode()).hexdigest()[:16]


def _new():
    return pymysql.connect(**DB, cursorclass=pymysql.cursors.DictCursor)


def db():
    if not USE_POOL:
        return _new()
    try:
        c = POOL.get_nowait()
        c.ping(reconnect=True)
        return c
    except Exception:
        return _new()


def release(c):
    if not USE_POOL:
        c.close()
        return
    try:
        POOL.put_nowait(c)
    except Exception:
        c.close()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "VipMember/" + VERSION

    # ---------- plumbing ----------
    def log_message(self, fmt, *args):
        pass

    def _send(self, code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def ok(self, data=None):
        self._send(200, {"code": 0, "data": data or {}})

    def err(self, code, msg, http=200):
        self._send(http, {"code": code, "msg": msg})

    def body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return {}

    def query(self):
        return {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}

    # ---------- routing ----------
    def do_GET(self):
        path = urlparse(self.path).path
        try:
            if path == "/health":
                return self.ok(
                    {
                        "version": VERSION,
                        "mode": MODE,
                        "pool": USE_POOL,
                        "listen_backlog": LISTEN_BACKLOG,
                    }
                )
            if path == "/api/points":
                return self.points()
            if path == "/api/redeem/list":
                return self.redeem_list()
        except Exception as e:
            return self.err(500, "server error: %s" % e, 500)
        self.err(404, "not found", 404)

    def do_POST(self):
        path = urlparse(self.path).path
        try:
            if path == "/api/register":
                return self.register()
            if path == "/api/login":
                return self.login()
            if path == "/api/consume":
                return self.consume()
            if path == "/api/refund":
                return self.refund()
            if path == "/api/redeem":
                return self.redeem()
            if path == "/api/admin/downgrade":
                return self.downgrade()
        except Exception as e:
            return self.err(500, "server error: %s" % e, 500)
        self.err(404, "not found", 404)

    # ---------- 注册 ----------
    def register(self):
        b = self.body()
        phone = b.get("phone", "")
        if not BUGS["trim_phone"]:
            phone = phone.strip()
        if not PHONE_RE.match(phone):
            return self.err(1001, "手机号格式错误")
        if b.get("code") != "123456":
            return self.err(1002, "验证码错误或已过期")
        pwd = b.get("password", "")
        if not (6 <= len(pwd) <= 20):
            return self.err(1003, "密码长度需为 6-20 位")
        c = db()
        try:
            with c.cursor() as cur:
                cur.execute(
                    "INSERT INTO members(phone,password) VALUES(%s,%s)",
                    (phone, md5(pwd)))
                mid = cur.lastrowid
        except pymysql.err.IntegrityError:
            return self.err(1004, "手机号已注册")
        finally:
            release(c)
        self.ok({"memberId": mid})

    # ---------- 登录 ----------
    def login(self):
        b = self.body()
        phone = b.get("phone", "")
        if not BUGS["trim_phone"]:
            phone = phone.strip()
        c = db()
        try:
            with c.cursor() as cur:
                cur.execute(
                    "SELECT id,password,level,points FROM members WHERE phone=%s",
                    (phone,))
                m = cur.fetchone()
        finally:
            release(c)
        if not m or m["password"] != md5(b.get("password", "")):
            return self.err(1005, "手机号或密码错误")
        with _cache_lock:
            LEVEL_CACHE[m["id"]] = m["level"]
        self.ok({"memberId": m["id"], "token": token_of(m["id"]),
                 "level": m["level"], "points": m["points"]})

    # ---------- 积分查询 ----------
    def points(self):
        q = self.query()
        mid, tok = q.get("memberId"), q.get("token")
        if not mid or tok != token_of(mid):
            return self.err(401, "未授权", 401)
        c = db()
        try:
            with c.cursor() as cur:
                cur.execute("SELECT points,level FROM members WHERE id=%s", (mid,))
                m = cur.fetchone()
        finally:
            release(c)
        if not m:
            return self.err(1009, "会员不存在")
        self.ok({"points": m["points"], "level": m["level"]})

    # ---------- 消费累计积分 ----------
    def consume(self):
        b = self.body()
        mid, amount = b.get("memberId"), float(b.get("amount", 0))
        order_no = b.get("orderNo")
        if amount <= 0:
            return self.err(1010, "金额必须大于 0")
        c = db()
        try:
            with c.cursor() as cur:
                cur.execute(
                    "SELECT points,level,total_amount FROM members WHERE id=%s", (mid,))
                m = cur.fetchone()
                if not m:
                    return self.err(1009, "会员不存在")
                lv = LEVEL_CACHE.get(mid, m["level"]) if BUGS["level_cache"] else m["level"]
                gain = int(round(amount * MULT[lv]))
                if BUGS["lost_update"]:
                    time.sleep(0.002)  # 模拟业务处理耗时：读-算-写之间没有锁
                    newp = m["points"] + gain
                    cur.execute(
                        "UPDATE members SET points=%s,total_amount=total_amount+%s,"
                        "last_consume_at=NOW() WHERE id=%s", (newp, amount, mid))
                else:
                    cur.execute(
                        "UPDATE members SET points=points+%s,total_amount=total_amount+%s,"
                        "last_consume_at=NOW() WHERE id=%s", (gain, amount, mid))
                total = float(m["total_amount"]) + amount
                lvl = 3 if total >= 5000 else (2 if total >= 2000 else 1)
                cur.execute("UPDATE members SET level=%s WHERE id=%s AND level<%s",
                            (lvl, mid, lvl))
                cur.execute("SELECT points FROM members WHERE id=%s", (mid,))
                bal = cur.fetchone()["points"]
                cur.execute(
                    "INSERT INTO points_log(member_id,type,amount,balance,order_no)"
                    " VALUES(%s,'consume',%s,%s,%s)", (mid, gain, bal, order_no))
        finally:
            release(c)
        self.ok({"gain": gain, "balance": bal})

    # ---------- 退款 ----------
    def refund(self):
        b = self.body()
        order_no = b.get("orderNo")
        c = db()
        try:
            with c.cursor() as cur:
                cur.execute(
                    "SELECT member_id,amount FROM points_log WHERE order_no=%s"
                    " AND type='consume' ORDER BY id DESC LIMIT 1", (order_no,))
                log = cur.fetchone()
                if not log:
                    return self.err(1008, "订单不存在")
                mid, amt = log["member_id"], log["amount"]
                if BUGS["refund_points"]:
                    cur.execute("SELECT points FROM members WHERE id=%s", (mid,))
                    bal = cur.fetchone()["points"]
                    cur.execute(
                        "INSERT INTO points_log(member_id,type,amount,balance,order_no)"
                        " VALUES(%s,'refund',0,%s,%s)", (mid, bal, order_no))
                else:
                    cur.execute(
                        "UPDATE members SET points=GREATEST(points-%s,0)"
                        " WHERE id=%s", (amt, mid))
                    cur.execute("SELECT points FROM members WHERE id=%s", (mid,))
                    bal = cur.fetchone()["points"]
                    cur.execute(
                        "INSERT INTO points_log(member_id,type,amount,balance,order_no)"
                        " VALUES(%s,'refund',%s,%s,%s)", (mid, -amt, bal, order_no))
        finally:
            release(c)
        self.ok({"refunded": amt, "balance": bal})

    # ---------- 兑换 ----------
    def redeem(self):
        b = self.body()
        mid, gid = b.get("memberId"), b.get("giftId")
        item_key = b.get("idemKey")
        c = db()
        try:
            with c.cursor() as cur:
                if not BUGS["redeem_idempotent"] and item_key:
                    cur.execute("SELECT id FROM redeem_orders WHERE idem_key=%s",
                                (item_key,))
                    hit = cur.fetchone()
                    if hit:
                        return self.ok({"duplicate": True, "orderId": hit["id"]})
                cur.execute("SELECT points FROM members WHERE id=%s", (mid,))
                m = cur.fetchone()
                if not m:
                    return self.err(1009, "会员不存在")
                cur.execute("SELECT cost,stock FROM gifts WHERE id=%s", (gid,))
                g = cur.fetchone()
                if not g:
                    return self.err(1011, "礼品不存在")
                if m["points"] < g["cost"]:
                    return self.err(1006, "积分不足")
                if g["stock"] <= 0:
                    return self.err(1007, "礼品已兑完")
                key = None if BUGS["redeem_idempotent"] else item_key
                try:
                    cur.execute(
                        "INSERT INTO redeem_orders(member_id,gift_id,cost,idem_key)"
                        " VALUES(%s,%s,%s,%s)", (mid, gid, g["cost"], key))
                except pymysql.err.IntegrityError:
                    cur.execute("SELECT id FROM redeem_orders WHERE idem_key=%s",
                                (item_key,))
                    return self.ok({"duplicate": True,
                                    "orderId": cur.fetchone()["id"]})
                oid = cur.lastrowid
                cur.execute("UPDATE gifts SET stock=stock-1 WHERE id=%s", (gid,))
                cur.execute("UPDATE members SET points=points-%s WHERE id=%s",
                            (g["cost"], mid))
                cur.execute("SELECT points FROM members WHERE id=%s", (mid,))
                bal = cur.fetchone()["points"]
                cur.execute(
                    "INSERT INTO points_log(member_id,type,amount,balance,order_no)"
                    " VALUES(%s,'redeem',%s,%s,%s)",
                    (mid, -g["cost"], bal, "R%d" % oid))
        finally:
            release(c)
        self.ok({"orderId": oid, "balance": bal})

    def redeem_list(self):
        q = self.query()
        mid, tok = q.get("memberId"), q.get("token")
        if not mid or tok != token_of(mid):
            return self.err(401, "未授权", 401)
        c = db()
        try:
            with c.cursor() as cur:
                cur.execute(
                    "SELECT id,gift_id,cost,created_at FROM redeem_orders"
                    " WHERE member_id=%s ORDER BY id", (mid,))
                rows = cur.fetchall()
        finally:
            release(c)
        out = []
        for r in rows:
            dt = r["created_at"]
            if BUGS["utc_time"]:
                # 把库里的本地时间直接按 UTC 输出，未做 +8 转换
                ts = (dt - timedelta(hours=8)).strftime("%Y-%m-%dT%H:%M:%SZ")
            else:
                ts = dt.strftime("%Y-%m-%dT%H:%M:%S+08:00")
            out.append({"orderId": r["id"], "giftId": r["gift_id"],
                        "cost": r["cost"], "createdAt": ts})
        self.ok({"orders": out})

    # ---------- 后台：降级任务 ----------
    def downgrade(self):
        tok = self.headers.get("X-Token", "")
        admin = 1
        if tok != token_of(admin):
            return self.err(403, "无权限", 403)
        c = db()
        try:
            with c.cursor() as cur:
                cur.execute(
                    "UPDATE members SET level=1 WHERE level>1 AND last_consume_at"
                    " IS NOT NULL AND last_consume_at < NOW() - INTERVAL 365 DAY")
                n = cur.rowcount
        finally:
            release(c)
        self.ok({"downgraded": n})


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8080
    if USE_POOL:
        for _ in range(POOL_SIZE):
            try:
                POOL.put_nowait(_new())
            except Exception:
                break
    ThreadingHTTPServer.request_queue_size = LISTEN_BACKLOG
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.daemon_threads = True
    print("VipMember %s [%s] listening on http://127.0.0.1:%d" % (VERSION, MODE, port), flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
