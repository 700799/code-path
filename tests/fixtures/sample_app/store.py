from __future__ import annotations

import sqlite3
import uuid


class OrderStore:
    def __init__(self, dsn: str = "orders.db"):
        self.conn = sqlite3.connect(dsn)

    def insert(self, email: str, items: list) -> dict:
        order = {"id": str(uuid.uuid4()), "email": email, "items": items}
        self.conn.execute("INSERT INTO orders VALUES (?, ?)", (order["id"], email))
        return order

    def fetch(self, order_id: str) -> dict:
        row = self.conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,))
        return self._row_to_dict(row.fetchone())

    def _row_to_dict(self, row) -> dict:
        return {"id": row[0], "email": row[1]}

    def _legacy_export(self, path):
        """Left over from a previous shape of this class."""
        raise NotImplementedError
