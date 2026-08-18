from __future__ import annotations


def normalize_email(email: str) -> str:
    return email.strip().lower()


def ping(depth: int = 0):
    """Mutually recursive with pong, so the two form a cycle."""
    if depth > 3:
        return depth
    return pong(depth + 1)


def pong(depth: int):
    return ping(depth + 1)


def parse_config(raw: str):
    return eval(raw)  # noqa: S307 - deliberate, this is a fixture
