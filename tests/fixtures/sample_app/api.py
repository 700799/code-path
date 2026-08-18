"""A small service that looks like something an agent would produce."""

from __future__ import annotations

import os
import subprocess

import requests
from fastapi import FastAPI
from openai import OpenAI

from .store import OrderStore
from .util import normalize_email

app = FastAPI()
client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
store = OrderStore()


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/orders")
def create_order(payload: dict):
    email = normalize_email(payload["email"])
    order = store.insert(email, payload["items"])
    _notify_warehouse(order)
    return {"id": order["id"]}


@app.get("/orders/{order_id}/summary")
async def summarize_order(order_id: str):
    order = store.fetch(order_id)
    reply = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": str(order)}],
    )
    return {"summary": reply.choices[0].message.content}


def _notify_warehouse(order):
    return requests.post(
        "https://warehouse.internal.example.com/v1/orders",
        json=order,
        timeout=10,
        verify=False,
    )


def run_migrations():
    """Called from the deploy script, not from this repo."""
    subprocess.run("alembic upgrade head", shell=True, check=False)


# --- written during an earlier attempt, never wired up ---------------------


def build_invoice(order):
    lines = _invoice_lines(order)
    return {"total": _invoice_total(lines), "lines": lines}


def _invoice_lines(order):
    return [{"sku": item["sku"], "price": item["price"]} for item in order["items"]]


def _invoice_total(lines):
    return sum(line["price"] for line in lines)
