"""
Configuration — all values come from environment variables (or .env via docker-compose).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field


@dataclass
class BotConfig:
    # --- Matrix ---
    homeserver_url: str
    user_id: str          # full MXID, e.g. @bot:matrix.org
    password: str
    device_name: str = "OllamaBot"
    device_id: str = ""
    command_prefix: str = "!ai "

    # --- Ollama ---
    ollama_host: str = "http://ollama:11434"
    ollama_model: str = "llama3"
    system_prompt: str = (
        "You are a helpful AI assistant running inside a Matrix chat. "
        "Be concise, friendly, and accurate. "
        "Use plain text or light markdown (bold, italic, code blocks)."
    )
    temperature: float = 0.7
    context_window: int = 4096

    # --- Conversation memory ---
    context_messages: int = 20   # how many past turns to send to Ollama

    # --- Storage ---
    db_path: str = "/data/bot.db"
    store_path: str = "/data/store"

    # ----------------------------------------------------------------

    @classmethod
    def from_env(cls) -> "BotConfig":
        def _require(key: str) -> str:
            val = os.environ.get(key, "").strip()
            if not val:
                raise RuntimeError(f"Required environment variable {key!r} is not set.")
            return val

        def _opt(key: str, default: str = "") -> str:
            return os.environ.get(key, default).strip() or default

        return cls(
            # Matrix
            homeserver_url=_require("MATRIX_HOMESERVER_URL"),
            user_id=_require("MATRIX_USER_ID"),
            password=_require("MATRIX_PASSWORD"),
            device_name=_opt("MATRIX_DEVICE_NAME", "OllamaBot"),
            device_id=_opt("MATRIX_DEVICE_ID", ""),
            command_prefix=_opt("BOT_COMMAND_PREFIX", "!ai "),
            # Ollama
            ollama_host=_opt("OLLAMA_HOST", "http://ollama:11434"),
            ollama_model=_opt("OLLAMA_MODEL", "llama3"),
            system_prompt=_opt(
                "BOT_SYSTEM_PROMPT",
                "You are a helpful AI assistant running inside a Matrix chat. "
                "Be concise, friendly, and accurate. "
                "Use plain text or light markdown (bold, italic, code blocks).",
            ),
            temperature=float(_opt("OLLAMA_TEMPERATURE", "0.7")),
            context_window=int(_opt("OLLAMA_CONTEXT_WINDOW", "4096")),
            # Memory
            context_messages=int(_opt("BOT_CONTEXT_MESSAGES", "20")),
            # Storage
            db_path=_opt("BOT_DB_PATH", "/data/bot.db"),
            store_path=_opt("BOT_STORE_PATH", "/data/store"),
        )
