"""Klien kecil untuk Telegram Bot API. Token ada di URL, jadi URL tidak boleh bocor ke log."""
import logging
import os
import re
from pathlib import Path

import httpx

# httpx mencatat URL lengkap setiap permintaan, termasuk token bot.
for _name in ("httpx", "httpcore"):
    logging.getLogger(_name).setLevel(logging.WARNING)


class TelegramError(Exception):
    def __init__(self, message: str, unreachable: bool = False):
        super().__init__(message)
        self.unreachable = unreachable  # chat ini tidak bisa dikirimi lagi sampai dihubungkan ulang


class Telegram:
    def __init__(self, http: httpx.Client, token: str):
        if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
            raise TelegramError("Format token bot salah")
        self._http, self._base = http, f"https://api.telegram.org/bot{token}"

    def _call(self, method: str, **params):
        try:
            response = self._http.post(f"{self._base}/{method}", json=params)
        except httpx.HTTPError as e:
            # `from None`: pesan httpx bisa memuat URL beserta token.
            raise TelegramError(f"Telegram tidak bisa dihubungi ({type(e).__name__})") from None
        try:
            body = response.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        if response.status_code == 200 and body.get("ok"):
            return body.get("result")
        reason = str(body.get("description", ""))
        if response.status_code in (401, 404):
            raise TelegramError("Token bot ditolak Telegram")
        if response.status_code == 403 or "chat not found" in reason:
            raise TelegramError("Bot diblokir atau chat dihapus. Hubungkan lagi.", unreachable=True)
        raise TelegramError(f"Telegram membalas {response.status_code}")

    def username(self) -> str:
        return self._call("getMe")["username"]

    def updates(self, offset: int) -> list[dict]:
        return self._call("getUpdates", offset=offset, timeout=0, allowed_updates=["message"])

    def send(self, chat_id: int, html: str) -> None:
        self._call(
            "sendMessage", chat_id=chat_id, text=html, parse_mode="HTML",
            link_preview_options={"is_disabled": True},
        )


def read_token(path: Path) -> str | None:
    try:
        return path.read_text().strip() or None
    except FileNotFoundError:
        return None


def write_token(path: Path, token: str) -> None:
    partial = path.with_suffix(".tmp")
    partial.unlink(missing_ok=True)
    with os.fdopen(os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        f.write(token)
    partial.replace(path)
