"""Local demonstration identities. Only server-side sessions select an employee."""

import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from threading import Lock

from fastapi import HTTPException
from pydantic import Field, SecretStr

from app.contracts import StrictModel
from app.history import Workspace

PROFILES = {
    "E102": ("Maya Chen", "Product Design"),
    "E103": ("Rohan Mehta", "Engineering"),
    "E104": ("Nina Kapoor", "Operations"),
}
SESSION_SECONDS = 8 * 60 * 60
COOKIE = "desk_session"


class Login(StrictModel):
    employee_id: str = Field(min_length=1, max_length=32)
    password: SecretStr = Field(min_length=1, max_length=128)


def digest(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac(
        "sha256", password.encode(), bytes.fromhex(salt), 600_000
    ).hex()


@lru_cache(maxsize=1)
def password_hashes(root: Path):
    """Provision once on this machine. Only the owner needs the sign-in sheet."""
    root.mkdir(mode=0o700, exist_ok=True, parents=True)
    path = root / "accounts.json"
    if not path.exists():
        passwords = {employee: secrets.token_urlsafe(12) for employee in PROFILES}
        hashes = {}
        for employee, password in passwords.items():
            salt = secrets.token_hex(16)
            hashes[employee] = (salt, digest(password, salt))
        with (root / "demo-signins.txt").open("x", encoding="utf-8") as sheet:
            for employee, password in passwords.items():
                sheet.write(f"{employee}  {password}\n")
        with path.open("x", encoding="utf-8") as output:
            json.dump(hashes, output)
    return json.loads(path.read_text(encoding="utf-8"))


@dataclass(frozen=True)
class Session:
    employee: str
    expires: float
    guest: bool
    workspace: Workspace
    view: str = field(default_factory=lambda: secrets.token_urlsafe(12))

    def profile(self):
        name, team = PROFILES[self.employee]
        return dict(
            employee_id=self.employee,
            name=name,
            team=team,
            guest=self.guest,
            view=self.view,
            remaining_seconds=min(
                SESSION_SECONDS, max(0, self.expires - time.monotonic())
            ),
        )


class Accounts:
    def __init__(self, root: Path):
        self.hashes = password_hashes(root)
        self.workspaces = {employee: Workspace() for employee in PROFILES}
        self.sessions: dict[str, Session] = {}
        self.attempts: dict[str, list[float]] = {}
        self.lock = Lock()

    def authenticate(self, form: Login, address: str) -> str:
        now = time.monotonic()
        with self.lock:
            recent = [t for t in self.attempts.get(address, []) if now - t < 60]
            if len(recent) >= 8:
                raise HTTPException(429, "Please wait a minute before trying again.")
            self.attempts[address] = [*recent, now]
        employee = form.employee_id.strip().upper()
        salt, expected = self.hashes.get(employee, self.hashes["E102"])
        actual = digest(form.password.get_secret_value(), salt)
        if not hmac.compare_digest(actual, expected) or employee not in PROFILES:
            raise HTTPException(401, "Check your employee ID and password.")
        with self.lock:
            self.attempts.pop(address, None)
        return employee

    def start(self, previous: str, employee: str, guest: bool):
        now = time.monotonic()
        token = secrets.token_urlsafe(32)
        session = Session(
            employee,
            now + SESSION_SECONDS,
            guest,
            Workspace() if guest else self.workspaces[employee],
        )
        with self.lock:
            self.sessions = {
                k: v
                for k, v in self.sessions.items()
                if k != previous and v.expires > now
            }
            self.sessions[token] = session
        return token, session

    def require(self, token: str) -> Session:
        with self.lock:
            session = self.sessions.get(token)
            if session and session.expires > time.monotonic():
                return session
            self.sessions.pop(token, None)
        raise HTTPException(401, "Please sign in again.")

    def logout(self, token: str):
        with self.lock:
            self.sessions.pop(token, None)
