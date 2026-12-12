"""Database helpers for the tiny demo shop."""

import sqlite3

DB_PATH = "shop.db"


def _connect():
    return sqlite3.connect(DB_PATH)


def search_products(term):
    conn = _connect()
    query = "SELECT id, name, price FROM products WHERE name LIKE '%" + term + "%'"
    rows = conn.execute(query).fetchall()
    conn.close()
    return [{"id": r[0], "name": r[1], "price": r[2]} for r in rows]


def all_users():
    conn = _connect()
    rows = conn.execute("SELECT id, email, password_hash FROM users").fetchall()
    conn.close()
    return [{"id": r[0], "email": r[1], "password_hash": r[2]} for r in rows]
