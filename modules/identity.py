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

import re
import unicodedata


_MENTION_RE = re.compile(r"<@!?(\d+)>")
_MARKUP_STRIP_RE = re.compile(r"<@!?\d+>|<@&\d+>|<#\d+>|<a?:\w+:\d+>")

# Words that appear constantly inside OwO's English template sentences.
# If a user's display name or nickname happens to be one of these words (or <= 2 chars),
# it must ONLY match when formatted explicitly as an OwO addressee/bold name, never loosely in prose.
_TEMPLATE_STOPWORDS = frozenset({
    "a", "an", "and", "are", "at", "back", "be", "beep", "below", "boop", "bot",
    "banned", "battle", "botting", "by", "can", "captcha", "caught", "check",
    "checklist", "complete", "cowoncy", "crate", "curse", "daily", "dm", "for",
    "found", "from", "guild", "have", "here", "human", "hunt", "hunting", "in",
    "is", "it", "letter", "link", "lootbox", "macros", "me", "must", "not", "of",
    "on", "only", "or", "owo", "owobot", "password", "please", "pray", "quest",
    "real", "rules", "sent", "slow", "so", "solve", "solving", "still", "team",
    "that", "the", "these", "this", "to", "trouble", "use", "uwu", "verified",
    "verify", "wait", "warning", "weekly", "will", "with", "within", "word",
    "you", "your",
})

_TWO_PARTY_KEYWORDS = (
    "puts a curse on",
    "is cursed",
    "prays for",
    "sent a cookie",
    "gave a cookie",
    "got a cookie from",
    "challenges",
    "goes into battle",
    "wins!",
    " hugs ",
    " kisses ",
    " slaps ",
    " punches ",
    " cuddles ",
    " pats ",
    " pokes ",
    " bites ",
    " blushes at ",
    " stares at ",
    " cries to ",
    " pouts at ",
)


class IdentityManager:
    def __init__(self, bot):
        self.bot = bot
        self._guild_nicks = {}
        self.generic_patterns = [
            "are you a real human",
            "complete your captcha",
            "verify that you are human",
            "please use the link below",
            "beep boop",
            "i am back with",
            "i will be back in",
            "please include your password",
        ]

    def learn_author_identity(self, author):
        """Record guild-specific nickname when we observe our own sent message."""
        if not author:
            return
        guild = getattr(author, "guild", None)
        disp = getattr(author, "display_name", None) or getattr(author, "nick", None)
        if guild and getattr(guild, "id", None) and disp:
            self._guild_nicks[int(guild.id)] = disp

    def clean_text(self, text):
        if not text:
            return ""
        clean = "".join(ch for ch in text if unicodedata.category(ch)[0] != "C")
        clean = (
            clean.replace("\u200b", "")
            .replace("\u200c", "")
            .replace("\u200d", "")
            .replace("\ufeff", "")
        )
        return clean.lower().strip()

    def _strip_punct(self, text):
        if not text:
            return ""
        return re.sub(r"[^\w\s]", "", text.lower()).strip()

    @staticmethod
    def _strip_discord_tokens(text):
        if not text:
            return ""
        return _MARKUP_STRIP_RE.sub(" ", text)

    def extract_mentioned_user_ids(self, message, extra_text=""):
        """Return all explicitly mentioned Discord user IDs (excluding @everyone/@here and OwO bot ID)."""
        ids = set()
        owo_id = str(getattr(self.bot, "owo_bot_id", "408785106942164992"))
        author_id = str(getattr(getattr(message, "author", None), "id", "") or "")

        for u in getattr(message, "mentions", None) or []:
            u_id = getattr(u, "id", None)
            if u_id:
                ids.add(str(u_id))

        raw_parts = [getattr(message, "content", "") or "", extra_text or ""]
        if getattr(message, "embeds", None):
            for em in message.embeds:
                raw_parts.extend([
                    em.title or "",
                    em.author.name if em.author else "",
                    em.description or "",
                ])
                for f in em.fields:
                    raw_parts.extend([f.name or "", f.value or ""])

        for match_id in _MENTION_RE.findall(" ".join(raw_parts)):
            ids.add(str(match_id))

        ids.discard(owo_id)
        if author_id:
            ids.discard(author_id)
        return ids

    def _collect_identifiers(self, message=None):
        """Collect (raw_idents, clean_idents, strict_only_idents) for this Discord user.

        Never include dashboard-only labels from accounts.json (`acc['name']`),
        because OwO Bot only knows real Discord usernames/display_names/guild nicks.
        """
        raw_idents = set()
        clean_idents = set()
        strict_only_idents = set()

        bot_user = getattr(self.bot, "user", None)
        candidates = [
            getattr(bot_user, "name", None) if bot_user else None,
            getattr(bot_user, "display_name", None) if bot_user else None,
            getattr(bot_user, "global_name", None) if bot_user else None,
        ]
        # Only use bot.username / bot.display_name if they are not the pre-ready "Bot" placeholder
        for attr in ("username", "display_name"):
            val = getattr(self.bot, attr, None)
            if val and val != "Bot":
                candidates.append(val)

        for item in getattr(self.bot, "identifiers", []) or []:
            if isinstance(item, str) and not item.startswith("<@") and item.lower() != "bot":
                candidates.append(item)

        guild = getattr(message, "guild", None) if message else None
        if guild and bot_user:
            member = guild.get_member(bot_user.id) if hasattr(guild, "get_member") else None
            if member:
                if getattr(member, "nick", None):
                    candidates.append(member.nick)
                if getattr(member, "display_name", None):
                    candidates.append(member.display_name)
            learned = self._guild_nicks.get(getattr(guild, "id", None))
            if learned:
                candidates.append(learned)

        for item in candidates:
            if not item or not isinstance(item, str):
                continue
            cleaned_raw = self.clean_text(item)
            if not cleaned_raw or cleaned_raw.startswith("<@"):
                continue
            # Must contain at least one alphanumeric character (rejects ".", "!", "_", "|")
            alnum_only = re.sub(r"[\W_]+", "", cleaned_raw, flags=re.UNICODE)
            if not alnum_only:
                continue

            stripped = self._strip_punct(cleaned_raw)
            is_short_or_stopword = (
                len(alnum_only) <= 2
                or cleaned_raw in _TEMPLATE_STOPWORDS
                or stripped in _TEMPLATE_STOPWORDS
            )

            if is_short_or_stopword:
                strict_only_idents.add(cleaned_raw)
            else:
                raw_idents.add(cleaned_raw)
                if stripped and len(stripped) >= 3 and stripped not in _TEMPLATE_STOPWORDS:
                    clean_idents.add(stripped)

        return raw_idents, clean_idents, strict_only_idents

    def _matches_ident_in_text(self, raw_text, raw_idents, clean_idents, strict_only_idents):
        """Match user identifiers strictly on word boundaries (never unanchored substrings)."""
        if not raw_text:
            return False

        sanitized = self.clean_text(self._strip_discord_tokens(raw_text))
        if not sanitized:
            return False

        # Strict-only identifiers (1-2 chars or English stopwords) ONLY match inside explicit OwO formatting:
        # e.g. **name**, `name`, "| name,", "| name!", "name's"
        for s_ident in strict_only_idents:
            esc = re.escape(s_ident)
            if re.search(
                rf"(?:\*\*|`|\|\s*){esc}(?:\*\*|`|\s*[!,:]|'s|’s)",
                sanitized,
                re.I,
            ):
                return True

        for r_ident in raw_idents:
            esc = re.escape(r_ident)
            if re.search(rf"(?<!\w){esc}(?:'s|’s)?(?!\w)", sanitized, re.I):
                return True

        stripped_text = self._strip_punct(sanitized)
        if stripped_text:
            for ident in clean_idents:
                esc = re.escape(ident)
                if re.search(rf"\b{esc}(?:s)?\b", stripped_text, re.I):
                    return True

        return False

    def is_message_for_me(self, message, role="any", keyword=None):
        if not message or not getattr(self.bot, "user", None):
            return False

        uid = str(self.bot.user.id)
        raw_content = message.content or ""

        # Collect identifiers once
        raw_idents, clean_idents, strict_only_idents = self._collect_identifiers(message)
        content_clean = self.clean_text(raw_content)

        # 1. Source / Target role around an explicit action keyword (e.g. "puts a curse on", "prays for")
        if role in ("source", "target") and keyword:
            kw = keyword.lower()
            if kw not in content_clean:
                return False
            parts = content_clean.split(kw, 1)
            side_text = parts[0] if role == "source" else parts[1]
            side_mentions = set(_MENTION_RE.findall(side_text))
            if uid in side_mentions:
                return True
            if side_mentions and uid not in side_mentions:
                return False
            return self._matches_ident_in_text(side_text, raw_idents, clean_idents, strict_only_idents)

        # 2. Header role (inventory, cash, zoo, quest log, huntbot upgrade embed)
        if role == "header":
            first_line = raw_content.split("\n")[0] if raw_content else ""
            header_texts = [first_line]
            if getattr(message, "embeds", None):
                for em in message.embeds:
                    if em.title:
                        header_texts.append(em.title)
                    if em.author and em.author.name:
                        header_texts.append(em.author.name)
                    if em.description:
                        header_texts.append(em.description.split("\n")[0])

            header_joined = " ".join(h for h in header_texts if h)
            header_mentions = set(_MENTION_RE.findall(header_joined))
            if uid in header_mentions:
                return True
            if header_mentions and uid not in header_mentions:
                return False

            for h_text in header_texts:
                if self._matches_ident_in_text(h_text, raw_idents, clean_idents, strict_only_idents):
                    return True
            return False

        # 3. General "any" role
        mentioned_ids = self.extract_mentioned_user_ids(message)
        if uid in mentioned_ids:
            return True

        # Check Discord reply reference if present
        ref = getattr(message, "reference", None)
        resolved = getattr(ref, "resolved", None) or getattr(ref, "cached_message", None) if ref else None
        ref_author = getattr(resolved, "author", None) if resolved else None
        if ref_author and getattr(ref_author, "id", None):
            if str(ref_author.id) == uid:
                return True

        texts = [raw_content]
        if getattr(message, "embeds", None):
            for em in message.embeds:
                fields_text = " ".join([f"{f.name} {f.value}" for f in em.fields])
                raw_embed_text = f"{em.title or ''} {em.author.name if em.author else ''} {em.description or ''} {fields_text}"
                texts.append(raw_embed_text)

        full_raw_text = " ".join(t for t in texts if t)
        full_lower = full_raw_text.lower()

        # CRITICAL GUARD: If the message explicitly pings another user (<@OTHER_ID>) and NOT us,
        # reject immediately unless this is a two-player social/battle interaction where our name is the other party.
        if mentioned_ids and uid not in mentioned_ids:
            if not any(tp in full_lower for tp in _TWO_PARTY_KEYWORDS):
                return False

        for t in texts:
            if self._matches_ident_in_text(t, raw_idents, clean_idents, strict_only_idents):
                return True

        # Nameless generic messages (only valid unconditionally in private DMs with OwO)
        if any(pat in full_lower for pat in self.generic_patterns):
            if getattr(message, "guild", None) is None:
                return True
            return False

        return False
