"""
Matrix-Ollama Bot
Connects to a Matrix homeserver, listens for messages, and responds using Ollama.
Conversation history is stored per-room in SQLite.
"""

import asyncio
import json
import logging
import os
import signal
import sys
from pathlib import Path

import ollama
from nio import (
    AsyncClient,
    AsyncClientConfig,
    InviteMemberEvent,
    KeyVerificationEvent,
    LoginResponse,
    MatrixRoom,
    MegolmEvent,
    RoomMessageText,
    SyncError,
    crypto,
)

from config import BotConfig
from database import Database

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("matrix-ollama-bot")


class MatrixOllamaBot:
    def __init__(self, config: BotConfig):
        self.config = config
        self.db = Database(config.db_path)
        self.ollama_client = ollama.AsyncClient(host=config.ollama_host)

        # Configure nio client with E2EE support
        client_config = AsyncClientConfig(
            max_limit_exceeded=0,
            max_timeouts=0,
            store_sync_tokens=True,
            encryption_enabled=True,
        )

        store_path = Path(config.store_path)
        store_path.mkdir(parents=True, exist_ok=True)

        self.client = AsyncClient(
            homeserver=config.homeserver_url,
            user=config.user_id,
            device_id=config.device_id or None,
            store_path=str(store_path),
            config=client_config,
        )

        # Register callbacks
        self.client.add_event_callback(self._on_message, RoomMessageText)
        self.client.add_event_callback(self._on_invite, InviteMemberEvent)
        self.client.add_event_callback(self._on_undecrypted, MegolmEvent)

    # ------------------------------------------------------------------
    # Auth & session
    # ------------------------------------------------------------------

    async def login(self):
        """Log in and persist the access token for future restarts."""
        token_file = Path(self.config.store_path) / "access_token.json"

        if token_file.exists():
            data = json.loads(token_file.read_text())
            self.client.access_token = data["access_token"]
            self.client.user_id = data["user_id"]
            self.client.device_id = data["device_id"]
            logger.info("Reused saved session for %s", self.client.user_id)
            return

        resp = await self.client.login(
            password=self.config.password,
            device_name=self.config.device_name,
        )

        if isinstance(resp, LoginResponse):
            token_file.write_text(
                json.dumps(
                    {
                        "access_token": resp.access_token,
                        "user_id": resp.user_id,
                        "device_id": resp.device_id,
                    }
                )
            )
            logger.info("Logged in as %s (device: %s)", resp.user_id, resp.device_id)
        else:
            raise RuntimeError(f"Login failed: {resp}")

    # ------------------------------------------------------------------
    # Event callbacks
    # ------------------------------------------------------------------

    async def _on_invite(self, room: MatrixRoom, event: InviteMemberEvent):
        """Auto-join rooms the bot is invited to."""
        if event.membership == "invite" and event.state_key == self.client.user_id:
            logger.info("Invited to %s — joining", room.room_id)
            await self.client.join(room.room_id)

    async def _on_undecrypted(self, room: MatrixRoom, event: MegolmEvent):
        """Log undecrypted messages — usually means missing keys for old sessions."""
        logger.warning(
            "Received undecrypted message in %s from %s. "
            "This is normal on first join; keys are exchanged going forward.",
            room.room_id,
            event.sender,
        )

    async def _on_message(self, room: MatrixRoom, event: RoomMessageText):
        """Handle incoming text messages."""
        # Ignore our own messages
        if event.sender == self.client.user_id:
            return

        # Only respond to mentions or DMs (rooms with 2 members)
        is_dm = room.member_count == 2
        bot_mention = (
            self.config.user_id.lower() in event.body.lower()
            or event.body.startswith(self.config.command_prefix)
        )

        if not is_dm and not bot_mention:
            return

        # Strip prefix / mention from the actual query
        body = event.body
        if body.startswith(self.config.command_prefix):
            body = body[len(self.config.command_prefix) :].strip()
        # Remove mention (e.g. "@bot:server.com")
        mention = self.config.user_id
        body = body.replace(mention, "").strip()

        if not body:
            return

        logger.info("[%s] %s: %s", room.room_id, event.sender, body[:80])

        # Show typing indicator
        await self.client.room_typing(room.room_id, typing_state=True, timeout=30000)

        try:
            reply = await self._get_ollama_reply(room.room_id, event.sender, body)
            await self._send_message(room.room_id, reply)
        except Exception as exc:
            logger.exception("Error generating reply: %s", exc)
            await self._send_message(
                room.room_id,
                f"⚠️ Sorry, I hit an error: {exc}",
            )
        finally:
            await self.client.room_typing(room.room_id, typing_state=False)

    # ------------------------------------------------------------------
    # Ollama integration
    # ------------------------------------------------------------------

    async def _get_ollama_reply(self, room_id: str, sender: str, user_message: str) -> str:
        """Build the message history and call Ollama."""
        # Persist the user turn
        self.db.add_message(room_id, "user", user_message, sender)

        # Fetch recent history for context window
        history = self.db.get_history(room_id, limit=self.config.context_messages)

        messages = [{"role": "system", "content": self.config.system_prompt}]
        messages += [{"role": m["role"], "content": m["content"]} for m in history]

        # Stream the response
        full_reply = ""
        stream = await self.ollama_client.chat(
            model=self.config.ollama_model,
            messages=messages,
            stream=True,
            options={
                "num_ctx": self.config.context_window,
                "temperature": self.config.temperature,
            },
        )

        async for chunk in stream:
            delta = chunk["message"]["content"]
            full_reply += delta

        # Persist assistant turn
        self.db.add_message(room_id, "assistant", full_reply)
        return full_reply

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    async def _send_message(self, room_id: str, text: str):
        """Send a plain-text (+ markdown fallback) message."""
        await self.client.room_send(
            room_id=room_id,
            message_type="m.room.message",
            content={
                "msgtype": "m.text",
                "body": text,
                # Optionally render markdown for clients that support it
                "format": "org.matrix.custom.html",
                "formatted_body": _text_to_html(text),
            },
        )

    # ------------------------------------------------------------------
    # Main loop
    # ------------------------------------------------------------------

    async def run(self):
        await self.login()

        # Load E2EE keys if present
        if self.client.should_upload_keys:
            await self.client.keys_upload()

        logger.info("Starting sync loop…")

        # First sync to catch up without processing old messages
        await self.client.sync(full_state=True, timeout=0)
        logger.info("Initial sync complete. Listening for messages.")

        # Ongoing sync
        while True:
            resp = await self.client.sync(timeout=30000, full_state=False)
            if isinstance(resp, SyncError):
                logger.warning("Sync error: %s — retrying in 5s", resp.message)
                await asyncio.sleep(5)

    async def close(self):
        await self.client.close()
        self.db.close()


# ---------------------------------------------------------------------------
# Tiny markdown→HTML helper (no extra deps)
# ---------------------------------------------------------------------------

def _text_to_html(text: str) -> str:
    """Very light markdown → HTML for Matrix formatted messages."""
    import re
    import html as _html

    text = _html.escape(text)
    # Bold **text**
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
    # Italic *text*
    text = re.sub(r"\*(.+?)\*", r"<em>\1</em>", text)
    # Inline code `text`
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
    # Code blocks ```...```
    text = re.sub(r"```(?:\w+)?\n?(.*?)```", r"<pre><code>\1</code></pre>", text, flags=re.DOTALL)
    # Newlines
    text = text.replace("\n", "<br/>")
    return text


# ---------------------------------------------------------------------------
# Entry-point
# ---------------------------------------------------------------------------

async def main():
    config = BotConfig.from_env()
    bot = MatrixOllamaBot(config)

    loop = asyncio.get_running_loop()

    def _shutdown(*_):
        logger.info("Shutting down…")
        loop.create_task(bot.close())
        sys.exit(0)

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    await bot.run()


if __name__ == "__main__":
    asyncio.run(main())
