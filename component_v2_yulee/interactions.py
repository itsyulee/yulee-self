# This file is part of YuleeSelf-UwU.
# Copyright (c) 2025-Present Routo
#
# YuleeSelf-UwU is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# You should have received a copy of the GNU General Public License
# along with YuleeSelf-UwU. If not, see <https://www.gnu.org/licenses/>.


"""
Author: Routo
YuleeSelf-UwU - https://github.com/itsyulee/yulee-self
"""

import asyncio
import base64
import json
import random
import re
import time
import uuid
from datetime import datetime
import aiohttp


class InteractionManager:
    _cached_build_number = 346000
    _cached_build_ts = 0.0
    _build_lock = None

    def __init__(self, bot):
        self.bot = bot
        self._installation_id = str(uuid.uuid4()).replace("-", "")[:32]
        self._client_launch_id = str(uuid.uuid4())
        self._launch_signature = str(uuid.uuid4())
        self._heartbeat_session_id = str(uuid.uuid4())
        self._fallback_session = None

        self.chrome_version = f"{random.randint(126, 131)}.0.0.0"
        self.user_agent = (
            f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            f"AppleWebKit/537.36 (KHTML, like Gecko) "
            f"Chrome/{self.chrome_version} Safari/537.36"
        )

    @classmethod
    def _get_build_lock(cls):
        if cls._build_lock is None:
            cls._build_lock = asyncio.Lock()
        return cls._build_lock

    def _proxy_request_kwargs(self):
        """Return per-request proxy kwargs for HTTP(S) proxies.
        SOCKS proxies use ProxyConnector on the ClientSession itself."""
        proxy_url = getattr(self.bot, "proxy_url", None)
        if proxy_url and proxy_url.startswith(("http://", "https://")):
            return {
                "proxy": proxy_url,
                "proxy_auth": getattr(self.bot, "proxy_auth", None),
            }
        return {}

    async def _get_session(self):
        """Reuse the bot's configured aiohttp session (preserving SOCKS/HTTP proxy routing)."""
        bot_session = getattr(self.bot, "session", None)
        if bot_session is not None and not bot_session.closed:
            return bot_session

        if self._fallback_session is None or self._fallback_session.closed:
            proxy_url = getattr(self.bot, "proxy_url", None)
            if proxy_url and proxy_url.startswith(("socks4://", "socks5://")):
                try:
                    from aiohttp_socks import ProxyConnector
                    connector = ProxyConnector.from_url(proxy_url, rdns=True)
                    self._fallback_session = aiohttp.ClientSession(connector=connector)
                except Exception:
                    self._fallback_session = aiohttp.ClientSession()
            else:
                self._fallback_session = aiohttp.ClientSession()
        return self._fallback_session

    async def _fetch_build_number(self):
        now = time.time()
        if now - InteractionManager._cached_build_ts < 43200:
            return InteractionManager._cached_build_number

        lock = self._get_build_lock()
        async with lock:
            now = time.time()
            if now - InteractionManager._cached_build_ts < 43200:
                return InteractionManager._cached_build_number

            # Mark timestamp upfront so failed scrapes don't retry on every button click
            InteractionManager._cached_build_ts = now
            try:
                session = await self._get_session()
                req_kwargs = self._proxy_request_kwargs()
                timeout = aiohttp.ClientTimeout(total=6)
                async with session.get("https://discord.com/login", timeout=timeout, **req_kwargs) as resp:
                    if resp.status != 200:
                        return InteractionManager._cached_build_number
                    text = await resp.text()

                match = re.search(r"assets/(sentry\.\w+)\.js", text) or re.search(
                    r"assets/(\w+\.\w+)\.js", text
                )
                if match:
                    url = f"https://static.discord.com/assets/{match.group(1)}.js"
                    async with session.get(url, timeout=timeout, **req_kwargs) as resp:
                        if resp.status == 200:
                            js = await resp.text()
                            b_match = re.search(r'buildNumber\D+(\d+)"', js)
                            if b_match:
                                InteractionManager._cached_build_number = int(b_match.group(1))
            except Exception:
                pass
        return InteractionManager._cached_build_number

    def _generate_super_properties(self, build_number):
        props = {
            "os": "Windows",
            "browser": "Chrome",
            "device": "",
            "system_locale": "en-US",
            "browser_user_agent": self.user_agent,
            "browser_version": self.chrome_version,
            "os_version": "10",
            "referrer": "",
            "referring_domain": "",
            "referrer_current": "",
            "referring_domain_current": "",
            "release_channel": "stable",
            "client_build_number": build_number,
            "client_event_source": None,
            "has_client_mods": False,
            "client_launch_id": self._client_launch_id,
            "launch_signature": self._launch_signature,
            "client_app_state": "focused",
            "client_heartbeat_session_id": self._heartbeat_session_id,
        }
        return base64.b64encode(json.dumps(props, separators=(",", ":")).encode()).decode()

    async def _get_headers(self, channel_id=None, guild_id=None):
        bn = await self._fetch_build_number()
        sp = self._generate_super_properties(bn)
        tz = datetime.now().astimezone().tzname() or "UTC"

        referer = "https://discord.com/channels/@me"
        if guild_id and channel_id:
            referer = f"https://discord.com/channels/{guild_id}/{channel_id}"
        elif channel_id:
            referer = f"https://discord.com/channels/@me/{channel_id}"

        major_ver = self.chrome_version.split(".")[0]
        return {
            "Authorization": self.bot.token,
            "Content-Type": "application/json",
            "X-Super-Properties": sp,
            "X-Discord-Locale": "en-US",
            "X-Discord-Timezone": tz,
            "User-Agent": self.user_agent,
            "Origin": "https://discord.com",
            "Referer": referer,
            "Sec-CH-UA": f'"Not/A)Brand";v="8", "Chromium";v="{major_ver}", "Google Chrome";v="{major_ver}"',
            "Sec-CH-UA-Mobile": "?0",
            "Sec-CH-UA-Platform": '"Windows"',
            "Sec-CH-UA-Platform-Version": '"15.0.0"',
            "Sec-Fetch-Dest": "empty",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Site": "same-origin",
            "X-Debug-Options": "bugReporterEnabled",
            "X-Discord-Features": "quests",
            "X-Installation-Id": self._installation_id,
        }

    def _resolve_session_id(self):
        ws = getattr(self.bot, "ws", None)
        if ws is not None and getattr(ws, "session_id", None):
            return ws.session_id
        conn = getattr(self.bot, "_connection", None)
        if conn is not None and getattr(conn, "session_id", None):
            return conn.session_id
        return None

    @staticmethod
    def _generate_nonce():
        discord_epoch_ms = int(time.time() * 1000) - 1420070400000
        return str((max(0, discord_epoch_ms) << 22) + random.randint(0, 4194303))

    async def click_button(self, custom_id, message, guild_id=None):
        if not custom_id or not message:
            return False

        return await self.click_button_raw(
            custom_id=custom_id,
            message_id=message.id,
            channel_id=message.channel.id,
            guild_id=guild_id or (message.guild.id if message.guild else None),
            author_id=message.author.id,
            flags=message.flags.value if getattr(message, "flags", None) else 0,
        )

    async def click_button_raw(
        self, custom_id, message_id, channel_id, author_id, guild_id=None, flags=0
    ):
        if not custom_id or not message_id or not channel_id or not author_id:
            return False

        session_id = self._resolve_session_id()
        if not session_id:
            self.bot.log("WARN", "Interaction skipped: Gateway session_id not ready (reconnecting).")
            return False

        payload = {
            "type": 3,
            "nonce": self._generate_nonce(),
            "application_id": str(author_id),
            "channel_id": str(channel_id),
            "message_id": str(message_id),
            "session_id": session_id,
            "message_flags": int(flags or 0),
            "data": {
                "component_type": 2,
                "custom_id": str(custom_id),
            },
        }
        if guild_id:
            payload["guild_id"] = str(guild_id)

        headers = await self._get_headers(channel_id=channel_id, guild_id=guild_id)
        session = await self._get_session()
        req_kwargs = self._proxy_request_kwargs()
        timeout = aiohttp.ClientTimeout(total=12)

        try:
            async with session.post(
                "https://discord.com/api/v9/interactions",
                json=payload,
                headers=headers,
                timeout=timeout,
                **req_kwargs,
            ) as resp:
                if resp.status == 204:
                    return True
                error_text = await resp.text()
                self.bot.log("ERROR", f"Interaction failed ({resp.status}): {error_text[:200]}")
                return False
        except Exception as e:
            self.bot.log("ERROR", f"Interaction error: {e}")
            return False


def setup_interactions(bot):
    return InteractionManager(bot)
