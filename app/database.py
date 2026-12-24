import hmac
import os

import psycopg

from app.accounts import PROFILES


def reader_credentials(employee: str):
    if employee not in PROFILES:
        raise ValueError("Unknown demo account")
    name = "desk_" + employee.lower()
    password = hmac.digest(
        os.environ["LEAVE_PASSWORD"].encode(), name.encode(), "sha256"
    ).hex()
    return name, password


def connect(role: str):
    if role == "leave":
        user = os.environ["DESK_READER"]
        password = os.environ["DESK_READER_PASSWORD"]
    else:
        user = {"owner": "postgres", "policy": "policy_reader"}[role]
        password = os.environ[role.upper() + "_PASSWORD"]
    return psycopg.connect(
        user=user,
        password=password,
        connect_timeout=3,
        options="-c statement_timeout=10000",
    )
