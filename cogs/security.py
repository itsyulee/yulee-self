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



import sys
import asyncio
import time
import re
import os
import subprocess
import threading
import unicodedata
import requests
import random
import json
import discord
from discord.ext import commands
from plyer import notification
import core.state as state

class Security(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        cfg = bot.config.get('security', {})
        self.enabled = cfg.get('enabled', True)
        self.notifications_enabled = cfg.get('notifications', {}).get('enabled', True)
        self.notification_title = cfg.get('notifications', {}).get('desktop', {}).get('title', "YULEESELF Security Alert")
        self.webhook_url = cfg.get('webhook_url')
        self.monitor_id = str(bot.config.get('core', {}).get('monitor_bot_id', '408785106942164992'))
        self.beep_file = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "beeps", "security_beep.mp3")
        self.ban_keywords = [
            "youhavebeenbanned",
            "bannedforbotting",
            "bannedformacros"
        ]
        self.captcha_keywords = [
            "areyouarealhuman",
            "verifythatyouarehuman",
            "pleasecompletethiswithin",
            "pleaseusethelinkbelow",
            "completeyourcaptcha",
            "pleasedmmewiththefollowing",
            "pleasedmmewithonly",
            "ifyouhavetroublesolvingthecaptcha",
            "pleasecomplete",
            "tocheckthatyouareahuman"
        ]
        self.warning_pattern = re.compile(r'\(\s*(\d+)\s*/\s*(\d+)\s*\)')
        self.captcha_url_pattern = re.compile(r'https?://owobot\.com/captcha(?:/\S*)?', re.I)
        self.image_captcha_keywords = [
            "pleasedmme",
            "dmme",
            "beepboop",
            "checkthatyouareahuman",
            "solvingthecaptcha",
            "letterword"
        ]
        self._alert_lock = asyncio.Lock()
        self._seen_alert_msg_ids = set()
        self._last_verified_at = 0.0

    async def register_actions(self):
        cfg = self.bot.config.get('security', {})
        self.enabled = cfg.get('enabled', True)
        self.notifications_enabled = cfg.get('notifications', {}).get('enabled', True)
        self.notification_title = cfg.get('notifications', {}).get('desktop', {}).get('title', "YULEESELF Security Alert")
        self.webhook_url = cfg.get('webhook_url')
        self.monitor_id = str(self.bot.config.get('core', {}).get('monitor_bot_id', '408785106942164992'))
        self.bot.log("SYS", "Security Module settings refreshed (Live Sync).")

    def _normalize(self, text):
        if not text:
            return ""
        text = unicodedata.normalize("NFKD", text)
        return re.sub(r'[^a-zA-Z0-9]', '', text.lower())

    def _show_desktop_notification(self, message):
        if not self.notifications_enabled:
            return
        sec_cfg = self.bot.config.get('security', {})
        notif_cfg = sec_cfg.get('notifications', {})
        if self.bot.is_mobile:
            mobile = notif_cfg.get('mobile', {})
            if mobile.get('enabled', True):
                try:
                    subprocess.run(["termux-notification", "--title", str(self.notification_title), "--content", str(message)], check=False)
                    vib = mobile.get('vibrate', {})
                    if vib.get('enabled', True):
                        duration = str(int(vib.get('time', 0.5) * 1000))
                        subprocess.run(["termux-vibrate", "-d", duration], check=False)
                    toast = mobile.get('toast', {})
                    if toast.get('enabled', True):
                        bg = str(toast.get('bg_color', 'black'))
                        fg = str(toast.get('text_color', 'white'))
                        pos = str(toast.get('position', 'middle'))
                        subprocess.run(["termux-toast", "-b", bg, "-c", fg, "-g", pos, str(message)], check=False)
                    tts = mobile.get('tts', {})
                    if tts.get('enabled', False):
                        subprocess.run(["termux-tts-speak", str(message)], check=False)
                except Exception:
                    pass
            return
        desktop = notif_cfg.get('desktop', {})
        if desktop.get('enabled', True):
            try:
                notification.notify(title=self.notification_title, message=message, timeout=10)
            except:
                pass

    def _send_webhook(self, title, message):
        cfg = self.bot.config.get('security', {})
        wh_cfg = cfg.get('webhook', {})
        if not wh_cfg.get('enabled', True): return
        url = wh_cfg.get('url')
        if not url: return
        payload = {
            "content": "@everyone @here",
            "embeds": [{
                "title": title,
                "description": message,
                "color": 0xFF3B3B,
                "author": {
                    "name": f"YULEESELF Security - {self.bot.username}",
                    "icon_url": "https://media.discordapp.net/attachments/1357951011456684252/1524069544401047773/networkogo.png?ex=6a4e67df&is=6a4d165f&hm=21deba052462f712808661dc8aac4204eecb781cfcaa1ff189861b79c7db0c92"
                },
                "footer": {"text": f"YULEESELF • Account: {self.bot.username}"},
                "timestamp": time.strftime('%Y-%m-%dT%H:%M:%S')
            }]
        }
        try:
            requests.post(url, json=payload, timeout=5)
        except:
            pass

    async def play_beep(self):
        def _play():
            if not os.path.exists(self.beep_file):
                return
            if self.bot.is_mobile:
                try:
                    subprocess.run(["termux-media-player", "play", str(self.beep_file)], check=False)
                except Exception:
                    pass
                return
            try:
                from playsound3 import playsound
                playsound(self.beep_file, block=False)
            except:
                pass
        threading.Thread(target=_play, daemon=True).start()

    def _contains_keyword(self, text, keywords):
        cleaned = self._normalize(text)
        return any(k in cleaned for k in keywords)

    def _get_allowed_security_channels(self):
        allowed = set()
        for ch in getattr(self.bot, "channels", []) or []:
            if str(ch).strip().isdigit():
                allowed.add(int(str(ch).strip()))
        if getattr(self.bot, "channel_id", None):
            try:
                allowed.add(int(self.bot.channel_id))
            except (ValueError, TypeError):
                pass
        boss_channels = self.bot.config.get("boss", {}).get("channels", [])
        if isinstance(boss_channels, str):
            boss_channels = [c.strip() for c in re.split(r"[\s,]+", boss_channels) if c.strip()]
        for ch in boss_channels or []:
            if str(ch).strip().isdigit():
                allowed.add(int(str(ch).strip()))
        last_manual_ch = getattr(self.bot, "last_manual_channel_id", None)
        last_manual_ts = getattr(self.bot, "last_manual_channel_time", 0.0)
        if last_manual_ch and (time.time() - last_manual_ts) < 90.0:
            allowed.add(int(last_manual_ch))
        return allowed

    def _is_guild_security_message_for_me(self, message, text_to_check):
        """Strict recipient verification for guild-channel security/captcha/ban alerts.

        1. If any <@user_id> mention is present: MUST contain our exact user.id.
           Messages mentioning a stranger (e.g. <@1399196098324725821> / @toilatuan) are ALWAYS rejected.
        2. If a reply reference author is resolved: MUST match our user.id.
        3. If no <@user_id> mention exists at all (name-only header):
           - MUST occur in one of this account's active/configured channels (never random public servers).
           - MUST match our identity in the greeting header before the security prompt body.
        """
        if not getattr(self.bot, "user", None):
            return False
        my_uid = str(self.bot.user.id)

        mentioned_ids = self.bot.identity.extract_mentioned_user_ids(message, extra_text=text_to_check)
        if mentioned_ids:
            return my_uid in mentioned_ids

        ref = getattr(message, "reference", None)
        resolved = getattr(ref, "resolved", None) or getattr(ref, "cached_message", None) if ref else None
        ref_author = getattr(resolved, "author", None) if resolved else None
        if ref_author and getattr(ref_author, "id", None):
            return str(ref_author.id) == my_uid

        # No explicit <@id> ping: restrict strictly to channels where this account operates
        allowed_channels = self._get_allowed_security_channels()
        if allowed_channels and message.channel.id not in allowed_channels:
            return False

        # Match only against the addressee prefix before the security warning text
        header_cut = re.split(
            r"(?:please\s+complete|are\s+you\s+a\s+real\s+human|verify\s+that\s+you|"
            r"beep\s+boop|please\s+dm\s+me|please\s+use\s+the\s+link|you\s+have\s+been\s+banned|"
            r"banned\s+for\s+botting|banned\s+for\s+macros)",
            text_to_check,
            maxsplit=1,
            flags=re.IGNORECASE,
        )[0]
        if not header_cut.strip():
            return False

        raw_idents, clean_idents, strict_idents = self.bot.identity._collect_identifiers(message)
        return self.bot.identity._matches_ident_in_text(header_cut, raw_idents, clean_idents, strict_idents)

    def _get_captcha_url(self, message):
        if not getattr(message, "components", None):
            return None
        def _walk_comp(comp):
            url = str(getattr(comp, "url", "") or "")
            if "owobot.com/captcha" in url:
                return url
            for attr in ("children", "components"):
                children = getattr(comp, attr, None)
                if children:
                    for ch in children:
                        found = _walk_comp(ch)
                        if found:
                            return found
            accessory = getattr(comp, "accessory", None)
            if accessory:
                found = _walk_comp(accessory)
                if found:
                    return found
            return None

        for comp in message.components:
            found = _walk_comp(comp)
            if found:
                return found
        return None

    def _image_letter_count(self, text):
        # Discord markdown, spaces and hyphens all disappear in normalization.
        match = re.search(r'(\d+)letterword', self._normalize(text))
        return int(match.group(1)) if match else None

    async def _handle_image_captcha(self, message, text):
        # Only the configured OwO bot may receive a prediction.
        if str(message.author.id) != self.monitor_id:
            return
        self.bot.paused = True
        self.bot.throttle_until = float('inf')
        self.bot.stats['last_captcha_msg'] = text[:200]
        seen = getattr(self, '_image_captcha_messages', set())
        if message.id in seen or getattr(self.bot, '_solving_captcha', False):
            return
        if len(seen) >= 100:
            seen.clear()
        seen.add(message.id)
        self._image_captcha_messages = seen
        self.bot._solving_captcha = True
        submitted = False
        try:
            await self.play_beep()
            letter_count = self._image_letter_count(text)
            if letter_count is None or not 1 <= letter_count <= 26:
                raise ValueError("Cannot determine the required letter count")
            answer = await self.bot.captcha_solver.solve_image(
                message.attachments[0].url, letter_count)
            if not answer or re.fullmatch(r'[a-z]{%d}' % letter_count, answer) is None:
                raise ValueError("Model did not return the required number of letters")
            # This also works when the challenge was posted in a guild channel.
            await message.author.send(answer)
            submitted = True
            self.bot.log("SECURITY", "Image CAPTCHA answer sent to OwO DM; awaiting verification.")
            self._show_desktop_notification("Answer sent to OwO DM. Waiting for verification.")
        except Exception as e:
            self.bot.log("ERROR", f"Image CAPTCHA needs manual solving: {e}")
            self._show_desktop_notification("Solve the image CAPTCHA manually in OwO DM.")
        finally:
            # Always release _solving_captcha lock so subsequent retries/warnings are not blocked.
            self.bot._solving_captcha = False

    def _is_duplicate_or_stale_alert(self, message):
        """Deduplicate identical or stale pre-verification Discord alert events."""
        msg_id = getattr(message, "id", None)
        if msg_id is not None:
            if msg_id in self._seen_alert_msg_ids:
                return True
            if len(self._seen_alert_msg_ids) >= 200:
                self._seen_alert_msg_ids.clear()
            self._seen_alert_msg_ids.add(msg_id)

        # Ignore delayed Discord gateway events that were created before our latest verification completed
        created_at = getattr(message, "created_at", None)
        if created_at is not None and hasattr(created_at, "timestamp") and self._last_verified_at > 0:
            try:
                if created_at.timestamp() <= self._last_verified_at + 1.0:
                    return True
            except Exception:
                pass

        # If verification just succeeded moments ago, ignore trailing duplicate echo within 8s
        if self._last_verified_at > 0 and (time.time() - self._last_verified_at) < 8.0:
            return True
        return False

    def _resume_after_verification(self, reason="Verified"):
        self._last_verified_at = time.time()
        self.bot.web_solver.mark_verification_done(str(self.bot.user.id))
        self.bot._solving_captcha = False
        try:
            from dashboard.app import clear_captcha_challenge
            clear_captcha_challenge(str(self.bot.user.id))
        except Exception as e:
            self.bot.log("ERROR", f"Failed to clear captcha challenge: {e}")
        self.bot.paused = False
        self.bot.throttle_until = 0.0
        self.bot.last_sent_time = time.time()
        # Add a 4s safety warmup so queued commands do not fire before OwO's shard syncs verification
        self.bot.warmup_until = time.time() + 4.0
        grinding_cog = self.bot.get_cog('Grinding')
        if grinding_cog:
            grinding_cog.cooldowns['hunt'] = 0
            grinding_cog.cooldowns['battle'] = 0
            grinding_cog.cooldowns['owo'] = 0
        self.bot.log("SUCCESS", f"{reason}. Captcha solved successfully. Resuming...")

    async def _run_web_captcha_solver(self, captcha_url, alert_title="CAPTCHA DETECTED", context_label="Channel"):
        solve_link = captcha_url or "https://owobot.com/captcha"
        sec_cfg = self.bot.config.get("security", {})
        sol_cfg = sec_cfg.get("captcha_solver", {})

        if self._alert_lock.locked() or getattr(self.bot, '_solving_captcha', False):
            self.bot.log("SECURITY", f"[GUARD] Alert already being handled – skipping duplicate {context_label} event.")
            return

        async with self._alert_lock:
            if getattr(self.bot, '_solving_captcha', False) or (
                self._last_verified_at > 0 and (time.time() - self._last_verified_at) < 8.0
            ):
                self.bot.log("SECURITY", f"[GUARD] Duplicate {context_label} alert suppressed.")
                return

            self.bot._solving_captcha = True
            try:
                from dashboard.app import register_captcha_challenge
                register_captcha_challenge(
                    str(self.bot.user.id),
                    {
                        "account_name": self.bot.username,
                        "captcha_url": solve_link
                    }
                )
                self.bot.log("SYS", f"Captcha registered for dashboard display (account_id={self.bot.user.id})")
            except Exception as e:
                self.bot.log("ERROR", f"Failed to register captcha for dashboard: {e}")

            autosolved = False
            try:
                has_key = bool(
                    sol_cfg.get("yescaptcha_api_key") or
                    sol_cfg.get("nopecha_api_key") or
                    sol_cfg.get("anticaptcha_api_key") or
                    sol_cfg.get("captchaly_api_key") or
                    sol_cfg.get("api_key")
                )
                if sol_cfg.get("enabled", True) and has_key:
                    service_name = self.bot.web_solver.active_service_name.capitalize()
                    self.bot.log("SYS", f"Attempting {service_name} auto-solve ({context_label})...")
                    autosolved = await self.bot.web_solver.auto_verify()
                    if autosolved:
                        self.bot.log("SUCCESS", f"{service_name} solved successfully ({context_label})!")
                        self._show_desktop_notification(f"{service_name} solved successfully!")
                        # Wait up to 10s for OwO's DM confirmation before falling back to auto-resume
                        for _ in range(20):
                            if not self.bot.paused:
                                break
                            await asyncio.sleep(0.5)
                        if self.bot.paused:
                            self._resume_after_verification(f"{service_name} web verification completed")
                    else:
                        self.bot.log("ERROR", f"{service_name} auto-solve failed ({context_label})!")
                        self._show_desktop_notification(f"{service_name} failed! Solve manually.")
            finally:
                self.bot._solving_captcha = False

            if not autosolved:
                self._send_webhook(alert_title, f"Solve: {solve_link}")
                if not getattr(self.bot, 'is_mobile', False):
                    auto_open = sec_cfg.get("open_captcha_url_on_pc", False)
                else:
                    auto_open = sec_cfg.get("open_captcha_url_on_mobile", False)
                if auto_open:
                    self.bot.log("SYS", f"Queuing manual solve for {context_label} captcha...")
                    self.bot.web_solver.enqueue_manual_solve(str(self.bot.user.id), solve_link)
                    self._show_desktop_notification(f"Manual solve queued for {self.bot.username}")

    @commands.Cog.listener()
    async def on_message(self, message):
        if not self.enabled: return
        if (message.guild is None or isinstance(message.channel, discord.DMChannel)) and message.author.id == int(self.monitor_id):
            if (discord.utils.utcnow() - message.created_at).total_seconds() > 30: return
            if "i have verified that you are human" in message.content.lower():
                self._resume_after_verification("Verified detected in DM")
                self.bot.log("INFO", "All cooldowns reset. Bot will resume in 2 seconds...")
                await asyncio.sleep(2)
                return

            if message.attachments and self._contains_keyword(message.content, self.image_captcha_keywords):
                await self._handle_image_captcha(message, message.content)
                return
            captcha_url = self._get_captcha_url(message)
            if not captcha_url:
                url_match = self.captcha_url_pattern.search(message.content or "")
                if url_match: captcha_url = url_match.group(0)

            if captcha_url or self._contains_keyword(message.content or "", self.captcha_keywords):
                self.bot.paused = True
                self.bot.throttle_until = float('inf')
                if self._is_duplicate_or_stale_alert(message) or self._alert_lock.locked() or getattr(self.bot, '_solving_captcha', False):
                    self.bot.log("SECURITY", "[GUARD] Duplicate/concurrent DM alert suppressed.")
                    return
                self.bot.log("ALARM", "LINK CAPTCHA DETECTED IN DM!")
                asyncio.create_task(self.play_beep())
                self._show_desktop_notification("DM Captcha detected!")
                await self._run_web_captcha_solver(captcha_url, alert_title="DM CAPTCHA", context_label="DM")
                return

        if str(message.author.id) != self.monitor_id: return

        if self.bot.owo_user is None:
            self.bot.owo_user = message.author

        content = message.content or ""
        embed_text = ""
        if message.embeds:
            parts = []
            for e in message.embeds:
                if e.title: parts.append(e.title)
                if e.description: parts.append(e.description)
                if e.footer and e.footer.text: parts.append(e.footer.text)
            embed_text = " ".join(parts)
        text_to_check = f"{content} {embed_text}"

        is_security_event = (
            self._contains_keyword(text_to_check, self.ban_keywords) or
            self.warning_pattern.search(text_to_check) is not None or
            (len(message.attachments) > 0 and self._contains_keyword(text_to_check, self.image_captcha_keywords)) or
            self._contains_keyword(text_to_check, self.captcha_keywords) or
            self._get_captcha_url(message) is not None or
            self.captcha_url_pattern.search(text_to_check) is not None
        )
        if not is_security_event:
            return

        if not self._is_guild_security_message_for_me(message, text_to_check):
            return

        if self._contains_keyword(text_to_check, self.ban_keywords):
            self.bot.paused = True
            self.bot.throttle_until = float('inf')
            self.bot.stats['bans_detected'] = self.bot.stats.get('bans_detected', 0) + 1
            self.bot.log("ALARM", "BAN DETECTED!")
            await self.play_beep()
            self._show_desktop_notification("Ban detected!")
            self._send_webhook("BAN DETECTED", f"Message:\n{content}")
            return

        if message.attachments and self._contains_keyword(text_to_check, self.image_captcha_keywords):
            await self._handle_image_captcha(message, text_to_check)
            return

        warning_match = self.warning_pattern.search(text_to_check)
        if warning_match:
            current_warning = int(warning_match.group(1))
            max_warnings = int(warning_match.group(2))
            normalized = self._normalize(text_to_check)
            captcha_url = self._get_captcha_url(message)
            if not captcha_url:
                url_match = self.captcha_url_pattern.search(text_to_check)
                if url_match:
                    captcha_url = url_match.group(0)

            if captcha_url or any(kw in normalized for kw in ["pleasecomplete", "captcha", "verify", "human"]):
                self.bot.paused = True
                self.bot.throttle_until = float('inf')
                if self._is_duplicate_or_stale_alert(message) or self._alert_lock.locked() or getattr(self.bot, '_solving_captcha', False):
                    self.bot.log("SECURITY", f"[GUARD] Duplicate/concurrent warning ({current_warning}/{max_warnings}) suppressed.")
                    return
                self.bot.stats['last_captcha_msg'] = text_to_check[:200]
                self.bot.stats['warnings_detected'] = self.bot.stats.get('warnings_detected', 0) + 1
                self.bot.log("ALARM", f"CAPTCHA WARNING DETECTED ({current_warning}/{max_warnings})!")
                asyncio.create_task(self.play_beep())
                self._show_desktop_notification(f"Captcha warning {current_warning}/{max_warnings} detected!")
                self._send_webhook("CAPTCHA WARNING", f"Warning {current_warning}/{max_warnings}\nMessage:\n{content}")

                # Always trigger web solver on warning captcha even if button URL was not extracted
                await self._run_web_captcha_solver(
                    captcha_url or "https://owobot.com/captcha",
                    alert_title="CAPTCHA WARNING",
                    context_label=f"Warning {current_warning}/{max_warnings}"
                )
                return

        captcha_keywords_hit = self._contains_keyword(text_to_check, self.captcha_keywords)
        captcha_url = self._get_captcha_url(message)
        if not captcha_url:
            url_match = self.captcha_url_pattern.search(text_to_check)
            if url_match:
                captcha_url = url_match.group(0)

        if captcha_url or captcha_keywords_hit:
            self.bot.paused = True
            self.bot.throttle_until = float('inf')
            if self._is_duplicate_or_stale_alert(message) or self._alert_lock.locked() or getattr(self.bot, '_solving_captcha', False):
                self.bot.log("SECURITY", "[GUARD] Duplicate/concurrent channel alert suppressed.")
                return
            self.bot.stats['last_captcha_msg'] = text_to_check[:200]
            self.bot.log("ALARM", "CAPTCHA DETECTED!")
            asyncio.create_task(self.play_beep())
            self._show_desktop_notification("Captcha detected!")
            await self._run_web_captcha_solver(
                captcha_url or "https://owobot.com/captcha",
                alert_title="CAPTCHA DETECTED",
                context_label="Channel"
            )
            return

async def setup(bot):
    await bot.add_cog(Security(bot))
