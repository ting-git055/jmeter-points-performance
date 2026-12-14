# -*- coding: utf-8 -*-
"""初始化会员积分系统测试数据库，并生成 JMeter 使用的 2000 个账号 CSV。

环境变量：
    DB_HOST (默认 127.0.0.1)
    DB_PORT (默认 3307)
    DB_USER (默认 root)
    DB_PASSWORD (默认空)
    DB_NAME (默认 vip_member)
"""
from __future__ import annotations

import csv
import hashlib
import os
import random
import re
from pathlib import Path

import pymysql

ROOT = Path(__file__).resolve().parent.parent
CSV_PATH = ROOT / "jmeter" / "accounts.csv"
ACCOUNT_COUNT = 2000
DEFAULT_PASSWORD = "123456"

HOST = os.getenv("DB_HOST", "127.0.0.1")
PORT = int(os.getenv("DB_PORT", "3307"))
USER = os.getenv("DB_USER", "root")
PASSWORD = os.getenv("DB_PASSWORD", "")
DATABASE = os.getenv("DB_NAME", "vip_member")
if not re.fullmatch(r"[A-Za-z0-9_]+", DATABASE):
    raise SystemExit("DB_NAME 只能包含字母、数字和下划线")

DDL = [
    f"DROP DATABASE IF EXISTS `{DATABASE}`",
    f"CREATE DATABASE `{DATABASE}` DEFAULT CHARSET utf8mb4",
]

TABLES = [
    """
    CREATE TABLE members (
      id INT AUTO_INCREMENT PRIMARY KEY,
      phone VARCHAR(20) NOT NULL UNIQUE,
      password VARCHAR(64) NOT NULL,
      role VARCHAR(10) NOT NULL DEFAULT 'member',
      level TINYINT NOT NULL DEFAULT 1,
      points INT NOT NULL DEFAULT 0,
      total_amount DECIMAL(12,2) NOT NULL DEFAULT 0,
      last_consume_at DATETIME NULL,
      created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
    ) ENGINE=InnoDB
    """,
    """
    CREATE TABLE points_log (
      id BIGINT AUTO_INCREMENT PRIMARY KEY,
      member_id INT NOT NULL,
      type VARCHAR(16) NOT NULL,
      amount INT NOT NULL,
      balance INT NOT NULL,
      order_no VARCHAR(40) NULL,
      created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
      KEY idx_member (member_id),
      KEY idx_order (order_no)
    ) ENGINE=InnoDB
    """,
    """
    CREATE TABLE gifts (
      id INT AUTO_INCREMENT PRIMARY KEY,
      name VARCHAR(64) NOT NULL,
      cost INT NOT NULL,
      stock INT NOT NULL
    ) ENGINE=InnoDB
    """,
    """
    CREATE TABLE redeem_orders (
      id BIGINT AUTO_INCREMENT PRIMARY KEY,
      member_id INT NOT NULL,
      gift_id INT NOT NULL,
      cost INT NOT NULL,
      idem_key VARCHAR(64) NULL,
      status VARCHAR(16) NOT NULL DEFAULT 'created',
      created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
      KEY idx_member (member_id)
    ) ENGINE=InnoDB
    """,
]


def md5(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def connect(database: str | None = None):
    return pymysql.connect(
        host=HOST,
        port=PORT,
        user=USER,
        password=PASSWORD,
        database=database,
        charset="utf8mb4",
        autocommit=True,
    )


def main() -> None:
    conn = connect()
    try:
        with conn.cursor() as cur:
            for sql in DDL:
                cur.execute(sql)
            cur.execute(f"USE `{DATABASE}`")
            for sql in TABLES:
                cur.execute(sql)

            cur.execute(
                "INSERT INTO members(phone,password,role,level,points) VALUES(%s,%s,'admin',3,0)",
                ("13900000000", md5("admin123")),
            )

            rng = random.Random(202603)
            rows = []
            for i in range(ACCOUNT_COUNT):
                phone = "138%08d" % i
                rows.append((phone, md5(DEFAULT_PASSWORD), "member", 1, rng.randint(100, 5000)))
            cur.executemany(
                "INSERT INTO members(phone,password,role,level,points) VALUES(%s,%s,%s,%s,%s)",
                rows,
            )
            cur.executemany(
                "INSERT INTO gifts(name,cost,stock) VALUES(%s,%s,%s)",
                [
                    ("保温杯", 800, 100),
                    ("数据线", 300, 500),
                    ("帆布袋", 200, 0),
                    ("会员礼盒", 1500, 50),
                    ("折扣券", 500, 1000),
                ],
            )
            cur.execute("SELECT COUNT(*) FROM members")
            members = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM gifts")
            gifts = cur.fetchone()[0]
    finally:
        conn.close()

    CSV_PATH.parent.mkdir(parents=True, exist_ok=True)
    with CSV_PATH.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["phone", "password"])
        for i in range(ACCOUNT_COUNT):
            writer.writerow(["138%08d" % i, DEFAULT_PASSWORD])

    print(f"database: {DATABASE}@{HOST}:{PORT}")
    print(f"members: {members} (admin + {ACCOUNT_COUNT} test accounts)")
    print(f"gifts: {gifts}")
    print(f"accounts csv: {CSV_PATH}")


if __name__ == "__main__":
    main()
