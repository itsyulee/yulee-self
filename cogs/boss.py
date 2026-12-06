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

import asyncio
from collections import OrderedDict
import json
import os
import random
import re
import time
from discord.ext import commands
import core.state as state
from core.storage import write_json
from component_v2_yulee import get_boss_battle_id, parse_v2_message


class Boss(commands.Cog):
    MAX_TICKETS = 3
    FALLBACK_RESET_SECONDS = 72000  # 20 hours fallback if OwO gives no <t:...:R>
    MAX_JOINED_HISTORY = 200

    def __init__(self, bot):
        self.bot = bot
        self.tickets = self.MAX_TICKETS
        self.last_reset = 0.0
        self.reset_at = 0.0
        self.joined_ids = OrderedDict()
        self._in_flight_ids = set()
        self._join_lock = asyncio.Lock()
        self._last_click_time = 0.0
        self._loaded_uid = None

        self.enabled = True
        self.join_chance = 100
        self.join_all = False
        self.ignore_guilds = set()
        self.target_channels = []
        self.playing_guild_ids = set()

        self._sync_config()
        self._ensure_account_state()

    def _current_uid(self):
        if getattr(self.bot, "user", None) and getattr(self.bot.user, "id", None):
            return str(self.bot.user.id)
        uid = getattr(self.bot, "user_id", None)
        return str(uid) if uid else None

    def _get_state_file(self):
        uid = self._current_uid()
        if uid:
            return os.path.join(state.DATA_DIR, f"boss_state_{uid}.json")
        cfg_id = getattr(self.bot, "config_id", None)
        if cfg_id:
            safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(cfg_id))
            if safe_id:
                return os.path.join(state.DATA_DIR, f"boss_state_{safe_id}.json")
        return os.path.join(state.DATA_DIR, "boss_state_default.json")

    def _ensure_account_state(self):
        uid = self._current_uid()
        if uid != self._loaded_uid or not hasattr(self, "state_file"):
            self.state_file = self._get_state_file()
            self._loaded_uid = uid
            self._load_state()
        self._check_reset()

    def _sync_config(self):
        boss_cfg = self.bot.config.get("boss", {})
        if not isinstance(boss_cfg, dict):
            boss_cfg = {}
        boss_cfg.setdefault("channels", [])

        self.enabled = bool(boss_cfg.get("enabled", True))
        try:
            self.join_chance = max(0, min(100, int(boss_cfg.get("join_chance", 100))))
        except (ValueError, TypeError):
            self.join_chance = 100
        self.join_all = bool(boss_cfg.get("join_all_guilds", False))

        raw_ignore = boss_cfg.get("ignore_guilds", [])
        if isinstance(raw_ignore, str):
            raw_ignore = [g.strip() for g in re.split(r"[\s,]+", raw_ignore) if g.strip()]
        self.ignore_guilds = {
            str(g).strip() for g in (raw_ignore or []) if str(g).strip().isdigit()
        }

        raw_channels = boss_cfg.get("channels", boss_cfg.get("target_channels", []))
        if isinstance(raw_channels, str):
            raw_channels = [c.strip() for c in re.split(r"[\s,]+", raw_channels) if c.strip()]
        self.target_channels = [
            str(c).strip()
            for c in (raw_channels or [])
            if str(c).strip().isdigit()
        ]

    async def _refresh_channels_and_guilds(self):
        """Populate playing_guild_ids and ensure target boss channels are fetched/subscribed."""
        self.playing_guild_ids.clear()
        all_channels = []
        seen = set()
        for c_id in list(getattr(self.bot, "channels", [])) + list(self.target_channels):
            s = str(c_id).strip()
            if s.isdigit() and s not in seen:
                seen.add(s)
                all_channels.append(int(s))

        for cid in all_channels:
            ch = self.bot.get_channel(cid)
            if ch is None and getattr(self.bot, "is_ready", False):
                try:
                    ch = await self.bot.fetch_channel(cid)
                except Exception as e:
                    if str(cid) in self.target_channels:
                        self.bot.log("WARN", f"Auto Boss: Cannot access channel {cid} ({e})")
                    continue

            guild = getattr(ch, "guild", None)
            if guild:
                if str(cid) in {str(c) for c in getattr(self.bot, "channels", [])}:
                    self.playing_guild_ids.add(str(guild.id))
                # Subscribe to guild events so Discord Gateway pushes MESSAGE_CREATE for designated boss channels
                if str(cid) in self.target_channels and hasattr(guild, "subscribe"):
                    try:
                        await guild.subscribe()
                    except Exception:
                        pass

        if getattr(self.bot, "guild_id", None):
            self.playing_guild_ids.add(str(self.bot.guild_id))

    async def register_actions(self):
        self._sync_config()
        self._ensure_account_state()
        await self._refresh_channels_and_guilds()
        if not self.enabled:
            self.bot.log("BOSS", "Auto Boss is disabled.")
        elif self.target_channels:
            self.bot.log(
                "BOSS",
                f"Auto Boss active on designated channels: {', '.join(self.target_channels)} "
                f"(Tickets: {self.tickets}/{self.MAX_TICKETS})",
            )
        else:
            mode = "all guilds" if self.join_all else f"{len(self.playing_guild_ids)} playing guild(s)"
            self.bot.log(
                "BOSS",
                f"Auto Boss active ({mode}, Tickets: {self.tickets}/{self.MAX_TICKETS}).",
            )

    def _remember_joined(self, battle_id):
        if not battle_id:
            return
        self.joined_ids[str(battle_id)] = time.time()
        self.joined_ids.move_to_end(str(battle_id))
        while len(self.joined_ids) > self.MAX_JOINED_HISTORY:
            self.joined_ids.popitem(last=False)

    def _load_state(self):
        self.tickets = self.MAX_TICKETS
        self.last_reset = 0.0
        self.reset_at = 0.0
        self.joined_ids = OrderedDict()

        if not os.path.exists(self.state_file):
            return

        try:
            with open(self.state_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            now = time.time()
            last_reset = float(data.get("last_reset", 0) or 0)
            reset_at = float(data.get("reset_at", 0) or 0)

            # Guard against shifted/corrupted future timestamps that permanently lock tickets at 0
            if last_reset > now + 60 or reset_at > now + 90000:
                self.tickets = self.MAX_TICKETS
                self.last_reset = now
                self.reset_at = 0.0
                return

            raw_tickets = int(data.get("tickets", self.MAX_TICKETS))
            self.tickets = max(0, min(self.MAX_TICKETS, raw_tickets))
            self.last_reset = last_reset
            self.reset_at = reset_at if reset_at > 0 else (
                last_reset + self.FALLBACK_RESET_SECONDS if last_reset > 0 and self.tickets < self.MAX_TICKETS else 0.0
            )

            raw_joined = data.get("joined_ids", [])
            if isinstance(raw_joined, dict):
                for k, ts in list(raw_joined.items())[-self.MAX_JOINED_HISTORY:]:
                    # Drop legacy base64 ThumbHash strings (contain '/' or '=')
                    if "/" not in str(k) and "=" not in str(k):
                        self.joined_ids[str(k)] = float(ts or now)
            elif isinstance(raw_joined, list):
                for k in raw_joined[-self.MAX_JOINED_HISTORY:]:
                    if "/" not in str(k) and "=" not in str(k):
                        self.joined_ids[str(k)] = now
        except Exception:
            pass

    def _save_state(self):
        try:
            write_json(
                self.state_file,
                {
                    "tickets": self.tickets,
                    "last_reset": self.last_reset,
                    "reset_at": self.reset_at,
                    "joined_ids": list(self.joined_ids.keys()),
                },
            )
        except Exception:
            pass

    def _check_reset(self):
        now = time.time()
        # Sanitize clock rollback / future timestamps
        if self.last_reset > now + 60 or self.reset_at > now + 90000:
            self.tickets = self.MAX_TICKETS
            self.last_reset = now
            self.reset_at = 0.0
            self.joined_ids.clear()
            self._save_state()
            return

        if self.tickets < self.MAX_TICKETS:
            target = self.reset_at or (
                self.last_reset + self.FALLBACK_RESET_SECONDS if self.last_reset > 0 else 0.0
            )
            if target <= 0 or now >= target:
                self.tickets = self.MAX_TICKETS
                self.last_reset = now
                self.reset_at = 0.0
                self.joined_ids.clear()
                self._save_state()

    @staticmethod
    def _extract_all_text(data, components):
        parts = [data.get("content") or ""]
        for comp in components or []:
            c_text = getattr(comp, "content", "") or ""
            if c_text:
                parts.append(c_text)
        for em in data.get("embeds") or []:
            if em.get("title"):
                parts.append(em["title"])
            author = em.get("author") or {}
            if author.get("name"):
                parts.append(author["name"])
            if em.get("description"):
                parts.append(em["description"])
            for fld in em.get("fields") or []:
                if fld.get("name"):
                    parts.append(fld["name"])
                if fld.get("value"):
                    parts.append(fld["value"])
        return "\n".join(p for p in parts if p)

    def _is_raw_message_for_me(self, raw_text, flags=0):
        # Ephemeral responses (flags & 64) on a selfbot gateway belong exclusively to this user
        if int(flags or 0) & 64:
            return True
        if not raw_text:
            return False
        uid = self._current_uid()
        low = raw_text.lower()
        if uid and (f"<@{uid}>" in low or f"<@!{uid}>" in low):
            return True
        if hasattr(self.bot, "identity"):
            raw_idents, clean_idents = self.bot.identity._collect_identifiers()
            cleaned = self.bot.identity.clean_text(raw_text)
            for r_id in raw_idents:
                if r_id and re.search(rf"(?<!\w){re.escape(r_id)}(?:'s|’s)?(?!\w)", cleaned):
                    return True
            stripped = self.bot.identity._strip_punct(cleaned)
            for c_id in clean_idents:
                if c_id and re.search(rf"\b{re.escape(c_id)}(?:s)?\b", stripped):
                    return True
        return False

    def _try_sync_boss_feedback(self, raw_text, flags=0):
        """Sync ticket count and replenish timestamp from OwO messages (including V2 & ephemeral)."""
        if not raw_text:
            return
        low = raw_text.lower()
        is_ephemeral = bool(int(flags or 0) & 64)
        recent_click = (time.time() - self._last_click_time) < 15.0

        # Handle "already joined" feedback so an optimistic ticket decrement is refunded
        if "already joined" in low and "boss" in low and (is_ephemeral or self._is_raw_message_for_me(raw_text, flags)):
            if recent_click and self.tickets < self.MAX_TICKETS:
                self.tickets = min(self.MAX_TICKETS, self.tickets + 1)
                if self.tickets >= self.MAX_TICKETS:
                    self.reset_at = 0.0
                self._save_state()
                self.bot.log("BOSS", f"Already in this Boss Battle — restored ticket ({self.tickets}/{self.MAX_TICKETS}).")
            return

        if "boss ticket" not in low:
            return

        if not self._is_raw_message_for_me(raw_text, flags) and not (recent_click and is_ephemeral):
            return

        now = time.time()
        ts_match = re.search(r"<t:(\d+)(?::[a-zA-Z])?>", raw_text)
        parsed_reset_at = int(ts_match.group(1)) if ts_match else None

        ticket_match = re.search(r"(\d+)\s*/\s*3\s*boss\s*ticket", low)
        out_of_tickets = any(
            phrase in low
            for phrase in (
                "ran out of boss tickets",
                "don't have any boss tickets",
                "do not have any boss tickets",
                "no boss tickets",
                "out of boss tickets",
            )
        )

        if ticket_match:
            new_tickets = max(0, min(self.MAX_TICKETS, int(ticket_match.group(1))))
        elif out_of_tickets:
            new_tickets = 0
        else:
            return

        self.tickets = new_tickets
        if new_tickets >= self.MAX_TICKETS:
            self.reset_at = 0.0
            self.last_reset = now
        else:
            if parsed_reset_at and parsed_reset_at > now:
                self.reset_at = float(parsed_reset_at)
                self.last_reset = max(0.0, self.reset_at - self.FALLBACK_RESET_SECONDS)
            elif self.reset_at <= now:
                self.last_reset = now
                self.reset_at = now + self.FALLBACK_RESET_SECONDS

        self._save_state()
        self.bot.log("BOSS", f"Synced boss tickets with OwO: {self.tickets}/{self.MAX_TICKETS}")

    def _can_join_location(self, channel_id_str, guild_id_str):
        if guild_id_str and guild_id_str in self.ignore_guilds:
            return False

        # If designated boss channels are configured on Dashboard, ONLY join in those channels
        if self.target_channels:
            return channel_id_str in self.target_channels

        if self.join_all:
            return True

        configured_channels = {str(c) for c in getattr(self.bot, "channels", [])}
        if channel_id_str in configured_channels or channel_id_str == str(getattr(self.bot, "channel_id", "")):
            return True

        if guild_id_str:
            if guild_id_str in self.playing_guild_ids:
                return True
            # Fallback live check in case channel cache populated after startup
            for c_id in configured_channels:
                if c_id.isdigit():
                    ch = self.bot.get_channel(int(c_id))
                    if ch and getattr(ch, "guild", None) and str(ch.guild.id) == guild_id_str:
                        self.playing_guild_ids.add(guild_id_str)
                        return True
        return False

    @commands.Cog.listener()
    async def on_socket_raw_receive(self, msg):
        if not isinstance(msg, str):
            return

        # Fast pre-filter before json.loads() to avoid CPU overhead on unrelated gateway traffic
        if '"MESSAGE_CREATE"' not in msg and '"MESSAGE_UPDATE"' not in msg:
            return

        owo_id = str(getattr(self.bot, "owo_bot_id", "408785106942164992"))
        if owo_id not in msg:
            return

        try:
            payload = json.loads(msg)
        except Exception:
            return

        event_type = payload.get("t")
        if event_type not in ("MESSAGE_CREATE", "MESSAGE_UPDATE"):
            return

        data = payload.get("d") or {}
        author = data.get("author") or {}
        if str(author.get("id") or "") != owo_id:
            return

        self._ensure_account_state()
        components = parse_v2_message(data)
        raw_text = self._extract_all_text(data, components)
        flags = int(data.get("flags", 0) or 0)

        # Always process ticket / already-joined feedback first (works across any channel & ephemeral)
        self._try_sync_boss_feedback(raw_text, flags=flags)

        if not self.enabled or getattr(self.bot, "paused", False) or not components:
            return

        fight_btn = next(
            (
                c
                for c in components
                if getattr(c, "name", None) == "button"
                and (
                    getattr(c, "custom_id", None) == "guildboss_fight"
                    or "guildboss_fight" in (getattr(c, "custom_id", "") or "")
                )
            ),
            None,
        )
        if not fight_btn or getattr(fight_btn, "disabled", False):
            return

        raw_channel_id = data.get("channel_id")
        if not raw_channel_id:
            return
        channel_id = int(raw_channel_id)
        channel_id_str = str(channel_id)
        guild_id_str = str(data.get("guild_id") or "")

        if not self._can_join_location(channel_id_str, guild_id_str):
            return

        msg_id = str(data.get("id") or "")
        if not msg_id:
            return
        battle_id = get_boss_battle_id(components, message_id=msg_id) or f"msg_{msg_id}"

        if battle_id in self.joined_ids or battle_id in self._in_flight_ids:
            return

        self._check_reset()
        if self.tickets <= 0:
            return

        if random.randint(1, 100) > self.join_chance:
            self._remember_joined(battle_id)
            self._save_state()
            self.bot.log("BOSS", f"Skipped Boss Battle in channel {channel_id} (join_chance={self.join_chance}%).")
            return

        # Reserve battle_id immediately before sleeping so concurrent gateway updates cannot double-click
        self._in_flight_ids.add(battle_id)
        try:
            await asyncio.sleep(random.uniform(0.6, 1.6))
            if not self.enabled or getattr(self.bot, "paused", False):
                return

            async with self._join_lock:
                self._check_reset()
                if self.tickets <= 0 or battle_id in self.joined_ids:
                    return

                self._last_click_time = time.time()
                success = await self.bot.interactions.click_button_raw(
                    custom_id=fight_btn.custom_id,
                    message_id=msg_id,
                    channel_id=channel_id,
                    author_id=owo_id,
                    guild_id=guild_id_str or None,
                    flags=flags,
                )

                if success:
                    was_full = self.tickets >= self.MAX_TICKETS
                    self.tickets = max(0, self.tickets - 1)
                    if was_full and self.reset_at <= time.time():
                        self.last_reset = time.time()
                        self.reset_at = self.last_reset + self.FALLBACK_RESET_SECONDS
                    self._remember_joined(battle_id)
                    self._save_state()
                    self.bot.log(
                        "SUCCESS",
                        f"Joined Boss Battle in channel {channel_id} (Tickets left: {self.tickets}/{self.MAX_TICKETS})",
                    )
                else:
                    self.bot.log("ERROR", f"Failed to join Boss Battle in channel {channel_id}.")
        finally:
            self._in_flight_ids.discard(battle_id)


async def setup(bot):
    await bot.add_cog(Boss(bot))
