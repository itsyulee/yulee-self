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
from types import SimpleNamespace
from discord.ext import commands
import core.state as state
from core.storage import write_json
from component_v2_yulee import get_boss_battle_id, parse_v2_message


class Boss(commands.Cog):
    MAX_TICKETS = 3
    FALLBACK_RESET_SECONDS = 72000  # 20 hours fallback if OwO gives no <t:...:R>
    MAX_JOINED_HISTORY = 200
    PERIODIC_SYNC_INTERVAL = 7200   # Re-verify real ticket count every 2 hours

    def __init__(self, bot):
        self.bot = bot
        self.tickets = self.MAX_TICKETS
        self.last_reset = 0.0
        self.reset_at = 0.0
        self.joined_ids = OrderedDict()
        self._in_flight_ids = set()
        self._join_lock = asyncio.Lock()
        self._last_click_time = 0.0
        self._last_ticket_sync_at = 0.0
        self._last_ticket_query_at = 0.0
        self._pending_verify_task = None
        self._monitor_task = None
        self._loaded_uid = None

        self.enabled = True
        self.join_chance = 100
        self.join_all = False
        self.ignore_guilds = set()
        self.target_channels = []
        self.playing_guild_ids = set()

        self._sync_config()
        self._ensure_account_state()

    async def cog_unload(self):
        for task in (self._pending_verify_task, self._monitor_task):
            if task and not task.done():
                task.cancel()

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
                if str(cid) in self.target_channels and hasattr(guild, "subscribe"):
                    try:
                        await guild.subscribe()
                    except Exception:
                        pass

        if getattr(self.bot, "guild_id", None):
            self.playing_guild_ids.add(str(self.bot.guild_id))

    async def request_ticket_check(self, reason="sync", min_gap=45.0):
        """Enqueue `boss t` in the bot's primary grinding channel to sync real ticket count from OwO."""
        if not self.enabled or not getattr(self.bot, "active", True) or getattr(self.bot, "paused", False):
            return False
        if not getattr(self.bot, "channel_id", None) or not hasattr(self.bot, "yulee_enqueue"):
            return False
        now = time.time()
        if (now - self._last_ticket_query_at) < min_gap or (now - self._last_ticket_sync_at) < min_gap:
            return False

        self._last_ticket_query_at = now
        pfx = str(getattr(self.bot, "prefix", "owo ") or "owo ").strip()
        boss_cmd = "owo boss t" if pfx.lower() in ("", "o", "owo") else f"{pfx} boss t"
        self.bot.log("BOSS", f"Checking boss tickets via '{boss_cmd}' ({reason})...")
        await self.bot.yulee_enqueue(boss_cmd, priority=3, _cmd_id="boss_ticket_check")
        return True

    def _schedule_delayed_ticket_check(self, delay_s=18.0, reason="post-join verify"):
        """Schedule a debounced `boss t` check so optimistic decrements self-heal against OwO's real count."""
        if self._pending_verify_task and not self._pending_verify_task.done():
            return

        async def _runner():
            try:
                queued_at = time.time()
                await asyncio.sleep(delay_s)
                # Skip if OwO already sent us a fresh ticket sync after we queued this check
                if self._last_ticket_sync_at >= queued_at:
                    return
                await self.request_ticket_check(reason=reason, min_gap=20.0)
            except asyncio.CancelledError:
                return
            except Exception:
                return

        try:
            self._pending_verify_task = asyncio.create_task(_runner())
        except RuntimeError:
            pass

    async def _ticket_monitor_loop(self):
        """Startup sync + replenish timer watcher + periodic 2-hour ticket sync."""
        if hasattr(self.bot, "wait_until_ready"):
            await self.bot.wait_until_ready()
        await asyncio.sleep(random.uniform(12.0, 22.0))

        # Initial startup check so stale 0/3 states on disk immediately sync with OwO (e.g. 2/3)
        if self.enabled and self._last_ticket_sync_at == 0.0:
            await self.request_ticket_check(reason="startup sync", min_gap=10.0)

        while getattr(self.bot, "active", True):
            try:
                await asyncio.sleep(30.0)
                if not self.enabled or getattr(self.bot, "paused", False):
                    continue

                prev_tickets = self.tickets
                self._check_reset()
                now = time.time()

                # Confirm replenish with OwO right after timer resets or every 2 hours
                if prev_tickets == 0 and self.tickets > 0:
                    await self.request_ticket_check(reason="replenish timer", min_gap=30.0)
                elif now - max(self._last_ticket_sync_at, self._last_ticket_query_at) >= self.PERIODIC_SYNC_INTERVAL:
                    await self.request_ticket_check(reason="periodic sync", min_gap=60.0)
            except asyncio.CancelledError:
                break
            except Exception:
                await asyncio.sleep(30.0)

    async def register_actions(self):
        self._sync_config()
        self._ensure_account_state()
        await self._refresh_channels_and_guilds()
        if not self.enabled:
            self.bot.log("BOSS", "Auto Boss is disabled.")
            return

        if self._monitor_task is None or self._monitor_task.done():
            try:
                self._monitor_task = asyncio.create_task(self._ticket_monitor_loop())
            except RuntimeError:
                pass
        elif self.tickets <= 0 and (time.time() - self._last_ticket_sync_at) > 60.0:
            self._schedule_delayed_ticket_check(delay_s=5.0, reason="re-sync 0/3 tickets")

        if self.target_channels:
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

            if last_reset > now + 60 or reset_at > now + 95000:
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
        if self.last_reset > now + 60 or self.reset_at > now + 95000:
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
            if (em.get("footer") or {}).get("text"):
                parts.append(em["footer"]["text"])
            for fld in em.get("fields") or []:
                if fld.get("name"):
                    parts.append(fld["name"])
                if fld.get("value"):
                    parts.append(fld["value"])
        return "\n".join(p for p in parts if p)

    @staticmethod
    def _extract_message_raw_text(message):
        """Preserve original Discord markdown/timestamps (<t:...:R>, **2/3**) from a discord.Message."""
        parts = [getattr(message, "content", "") or ""]
        for em in getattr(message, "embeds", None) or []:
            if em.title:
                parts.append(em.title)
            if em.author and em.author.name:
                parts.append(em.author.name)
            if em.description:
                parts.append(em.description)
            if em.footer and em.footer.text:
                parts.append(em.footer.text)
            for fld in em.fields:
                if fld.name:
                    parts.append(fld.name)
                if fld.value:
                    parts.append(fld.value)
        if getattr(message, "components", None):
            def _walk(comp):
                txt = getattr(comp, "content", None)
                if isinstance(txt, str) and txt:
                    parts.append(txt)
                for attr in ("children", "components"):
                    sub = getattr(comp, attr, None)
                    if sub:
                        for item in sub:
                            _walk(item)
                acc = getattr(comp, "accessory", None)
                if acc:
                    _walk(acc)
            for c in message.components:
                _walk(c)
        return "\n".join(p for p in parts if p)

    def _is_raw_message_for_me(self, raw_text, flags=0, guild_id=None):
        if int(flags or 0) & 64:
            return True
        if not raw_text:
            return False
        uid = self._current_uid()
        mentioned = set(re.findall(r"<@!?(\d+)>", raw_text))
        if uid and uid in mentioned:
            return True
        if mentioned and (not uid or uid not in mentioned):
            return False
        if hasattr(self.bot, "identity"):
            msg_ctx = None
            if guild_id and str(guild_id).isdigit() and hasattr(self.bot, "get_guild"):
                guild_obj = self.bot.get_guild(int(guild_id))
                if guild_obj is not None:
                    msg_ctx = SimpleNamespace(guild=guild_obj)
            raw_idents, clean_idents, strict_idents = self.bot.identity._collect_identifiers(msg_ctx)
            return self.bot.identity._matches_ident_in_text(raw_text, raw_idents, clean_idents, strict_idents)
        return False

    def _try_sync_boss_feedback(self, raw_text, flags=0, guild_id=None, explicit_for_me=None):
        """Sync ticket count and replenish timestamp from OwO messages (embed, V2, or ephemeral).

        Handles markdown bold formatting such as:
            **wynwo**, you currently have **2/3** boss tickets!
            Replenishes <t:1765411200:R>
        """
        if not raw_text:
            return False

        low = raw_text.lower()
        clean_no_md = re.sub(r"[\*_`~]+", "", low)
        is_ephemeral = bool(int(flags or 0) & 64)
        recent_click = (time.time() - self._last_click_time) < 20.0

        is_mine = (
            explicit_for_me
            if explicit_for_me is not None
            else self._is_raw_message_for_me(raw_text, flags=flags, guild_id=guild_id)
        )

        # Handle "already joined" feedback so an optimistic ticket decrement is refunded
        if "already joined" in clean_no_md and "boss" in clean_no_md and (is_ephemeral or is_mine):
            if recent_click and self.tickets < self.MAX_TICKETS:
                self.tickets = min(self.MAX_TICKETS, self.tickets + 1)
                if self.tickets >= self.MAX_TICKETS:
                    self.reset_at = 0.0
                self._save_state()
                self.bot.log("BOSS", f"Already in this Boss Battle — restored ticket ({self.tickets}/{self.MAX_TICKETS}).")
            return True

        if "boss ticket" not in clean_no_md:
            return False

        if not is_mine and not (recent_click and is_ephemeral):
            return False

        now = time.time()
        ts_match = re.search(r"<t:(\d+)(?::[a-zA-Z])?>", raw_text)
        parsed_reset_at = int(ts_match.group(1)) if ts_match else None

        # Match `**2/3** boss tickets!`, `0/3 boss ticket`, `2 / 3 boss tickets`, etc.
        ticket_match = re.search(r"(\d+)\s*/\s*(\d+)\s*boss\s*tickets?\b", clean_no_md)
        out_of_tickets = any(
            phrase in clean_no_md
            for phrase in (
                "ran out of boss tickets",
                "don't have any boss tickets",
                "do not have any boss tickets",
                "no boss tickets",
                "out of boss tickets",
            )
        )

        if ticket_match:
            max_t = int(ticket_match.group(2))
            if max_t > 0:
                self.MAX_TICKETS = max_t
            new_tickets = max(0, min(self.MAX_TICKETS, int(ticket_match.group(1))))
        elif out_of_tickets:
            new_tickets = 0
        else:
            return False

        prev_tickets = self.tickets
        self.tickets = new_tickets
        self._last_ticket_sync_at = now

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
        if prev_tickets != self.tickets or (now - self._last_ticket_query_at) < 30.0:
            self.bot.log("BOSS", f"Synced boss tickets with OwO: {self.tickets}/{self.MAX_TICKETS}")
        return True

    @commands.Cog.listener()
    async def on_message(self, message):
        """Catch standard/embed `owo boss t` responses in any channel (manual or automated)."""
        if not message or not getattr(message, "author", None):
            return

        # Learn own guild display name if user manually types `owoboss t` / `o boss t`
        if getattr(self.bot, "user", None) and message.author.id == self.bot.user.id:
            if hasattr(self.bot, "identity") and hasattr(self.bot.identity, "learn_author_identity"):
                self.bot.identity.learn_author_identity(message.author)
            return

        owo_id = str(getattr(self.bot, "owo_bot_id", "408785106942164992"))
        if str(message.author.id) != owo_id:
            return

        raw_text = self._extract_message_raw_text(message)
        if not raw_text or "boss" not in raw_text.lower():
            return

        self._ensure_account_state()
        flags = message.flags.value if getattr(message, "flags", None) else 0
        is_for_me = bool(flags & 64) or self.bot.is_message_for_me(message)
        guild_id = str(message.guild.id) if getattr(message, "guild", None) else None
        self._try_sync_boss_feedback(raw_text, flags=flags, guild_id=guild_id, explicit_for_me=is_for_me)

    def _can_join_location(self, channel_id_str, guild_id_str):
        if guild_id_str and guild_id_str in self.ignore_guilds:
            return False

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
        guild_id_str = str(data.get("guild_id") or "")

        # Always process ticket / already-joined feedback first (works across any channel, V2 & ephemeral)
        self._try_sync_boss_feedback(raw_text, flags=flags, guild_id=guild_id_str or None)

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
            # If we haven't verified tickets directly with OwO recently, trigger a background re-check
            if (time.time() - self._last_ticket_sync_at) > 900.0:
                self._schedule_delayed_ticket_check(delay_s=3.0, reason="verify 0/3 state")
            return

        if random.randint(1, 100) > self.join_chance:
            self._remember_joined(battle_id)
            self._save_state()
            self.bot.log("BOSS", f"Skipped Boss Battle in channel {channel_id} (join_chance={self.join_chance}%).")
            return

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
                    # Schedule a real `boss t` verification ~18s later so tickets & reset_at stay 100% accurate
                    self._schedule_delayed_ticket_check(delay_s=random.uniform(15.0, 24.0), reason="post-join verify")
                else:
                    self.bot.log("ERROR", f"Failed to join Boss Battle in channel {channel_id}.")
        finally:
            self._in_flight_ids.discard(battle_id)


async def setup(bot):
    await bot.add_cog(Boss(bot))
