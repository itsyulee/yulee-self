import unittest
from unittest.mock import AsyncMock, MagicMock

from cogs.security import Security
from modules.identity import IdentityManager


class DummyBot:
    def __init__(self, uid=999000111222333444, username="yulsobad_", display_name="yul", channels=None):
        self.user_id = str(uid)
        self.user = MagicMock()
        self.user.id = int(uid)
        self.user.name = username
        self.user.display_name = display_name
        self.user.global_name = display_name
        self.username = username
        self.display_name = display_name
        self.identifiers = [username.lower(), display_name.lower(), f"<@{uid}>"]
        self.accounts = [{"id": str(uid), "name": "human", "token": "tok"}]
        self.owo_bot_id = "408785106942164992"
        self.channels = channels or ["555555555555555555"]
        self.channel_id = int(self.channels[0])
        self.config = {
            "core": {"monitor_bot_id": "408785106942164992"},
            "security": {
                "enabled": True,
                "captcha_solver": {"enabled": False},
                "notifications": {"desktop": {"enabled": False}, "mobile": {"enabled": False}},
                "webhook": {"enabled": False, "url": ""},
            },
            "boss": {"channels": []},
        }
        self.paused = False
        self.throttle_until = 0.0
        self.is_mobile = False
        self.owo_user = None
        self.stats = {}
        self.logs = []
        self.identity = IdentityManager(self)

    def log(self, level, msg):
        self.logs.append((level, msg))

    def get_cog(self, name):
        return None

    def is_message_for_me(self, message, role="any", keyword=None):
        return self.identity.is_message_for_me(message, role=role, keyword=keyword)


def _make_guild_msg(
    content,
    channel_id=555555555555555555,
    author_id=408785106942164992,
    mentions=None,
    mention_everyone=False,
    nick=None,
):
    msg = MagicMock()
    msg.id = id(msg)
    msg.created_at = None
    msg.content = content
    msg.embeds = []
    msg.attachments = []
    msg.components = []
    msg.reference = None
    msg.mention_everyone = mention_everyone
    msg.author = MagicMock()
    msg.author.id = int(author_id)
    msg.channel = MagicMock()
    msg.channel.id = int(channel_id)
    msg.guild = MagicMock()
    msg.guild.id = 123123123
    if nick is not None:
        member = MagicMock()
        member.nick = nick
        member.display_name = nick
        msg.guild.get_member = MagicMock(return_value=member)
    else:
        msg.guild.get_member = MagicMock(return_value=None)

    mention_objs = []
    for mid in mentions or []:
        u = MagicMock()
        u.id = int(mid)
        mention_objs.append(u)
    msg.mentions = mention_objs
    return msg


class SecurityStrangerExclusionTests(unittest.IsolatedAsyncioTestCase):
    async def test_rejects_stranger_mention_even_with_tricky_nicknames_and_labels(self):
        # Reproduce exact message from user screenshot:
        # ⚠️ | <@1399196098324725821>! Please complete your captcha to verify that you are human! (1/5)
        stranger_msg_text = (
            "⚠️ | <@1399196098324725821>! Please complete your captcha to verify that you are human! (1/5)"
        )

        # Test across dangerous display names/nicks that previously triggered substring matches ("!", "y", "to", "human", "15", "1960")
        for tricky_name in ("!", ".", "y", "to", "you", "human", "verify", "15", "1960", "yul"):
            bot = DummyBot(display_name=tricky_name)
            sec = Security(bot)
            sec._run_web_captcha_solver = AsyncMock()
            sec._send_webhook = MagicMock()

            # 1) Stranger pinged in a completely different public channel
            msg_other_ch = _make_guild_msg(
                stranger_msg_text,
                channel_id=888888888888888888,
                mentions=[1399196098324725821],
                nick=tricky_name,
            )
            self.assertFalse(bot.is_message_for_me(msg_other_ch), f"Failed for tricky_name={tricky_name!r}")
            await sec.on_message(msg_other_ch)
            self.assertFalse(bot.paused)
            sec._run_web_captcha_solver.assert_not_awaited()
            sec._send_webhook.assert_not_called()

            # 2) Stranger pinged inside the SAME grinding channel as our bot
            msg_same_ch = _make_guild_msg(
                stranger_msg_text,
                channel_id=555555555555555555,
                mentions=[1399196098324725821],
                nick=tricky_name,
            )
            self.assertFalse(bot.is_message_for_me(msg_same_ch), f"Failed same channel for {tricky_name!r}")
            await sec.on_message(msg_same_ch)
            self.assertFalse(bot.paused)
            sec._run_web_captcha_solver.assert_not_awaited()

    async def test_rejects_unpinged_stranger_and_foreign_channels(self):
        bot = DummyBot(username="yulsobad_", display_name="yul")
        sec = Security(bot)
        sec._run_web_captcha_solver = AsyncMock()

        # Stranger @toilatuan without <@id> in same channel
        msg1 = _make_guild_msg(
            "⚠️ | **toilatuan**! Please complete your captcha to verify that you are human! (1/5)",
            channel_id=555555555555555555,
        )
        await sec.on_message(msg1)
        self.assertFalse(bot.paused)
        sec._run_web_captcha_solver.assert_not_awaited()

        # Someone also named "yul" in an unrelated public server channel where our bot is NOT grinding
        msg2 = _make_guild_msg(
            "⚠️ | **yul**! Please complete your captcha to verify that you are human! (1/5)",
            channel_id=777777777777777777,
        )
        await sec.on_message(msg2)
        self.assertFalse(bot.paused)
        sec._run_web_captcha_solver.assert_not_awaited()

    async def test_detects_genuine_captcha_for_own_account(self):
        my_id = 999000111222333444
        bot = DummyBot(uid=my_id, username="yulsobad_", display_name="yul")
        sec = Security(bot)
        sec._run_web_captcha_solver = AsyncMock()
        sec.play_beep = AsyncMock()

        # Genuine <@my_id> warning
        own_msg = _make_guild_msg(
            f"⚠️ | <@{my_id}>! Please complete your captcha to verify that you are human! (1/5)",
            channel_id=888888888888888888,
            mentions=[my_id],
        )
        self.assertTrue(bot.is_message_for_me(own_msg))
        await sec.on_message(own_msg)
        self.assertTrue(bot.paused)
        sec._run_web_captcha_solver.assert_awaited_once()

        # Genuine unpinged bold display name in our configured grinding channel
        bot.paused = False
        sec._run_web_captcha_solver.reset_mock()
        own_unpinged = _make_guild_msg(
            "⚠️ | **yulsobad_**! Please complete your captcha to verify that you are human! (1/5)",
            channel_id=555555555555555555,
        )
        await sec.on_message(own_unpinged)
        self.assertTrue(bot.paused)
        sec._run_web_captcha_solver.assert_awaited_once()

    def test_two_player_social_interactions_still_match_correctly(self):
        my_id = 999000111222333444
        bot = DummyBot(uid=my_id, username="yulsobad_", display_name="yul")

        # We prayed for a stranger (<@1399196098324725821>)
        pray_msg = _make_guild_msg(
            "🙏 | **yul** prays for <@1399196098324725821>!",
            mentions=[1399196098324725821],
        )
        self.assertTrue(bot.is_message_for_me(pray_msg))
        self.assertTrue(bot.is_message_for_me(pray_msg, role="source", keyword="prays for"))
        self.assertFalse(bot.is_message_for_me(pray_msg, role="target", keyword="prays for"))

        # @everyone must NEVER falsely count as is_message_for_me
        everyone_msg = _make_guild_msg(
            "@everyone Hello world!",
            mention_everyone=True,
        )
        self.assertFalse(bot.is_message_for_me(everyone_msg))

    async def test_deduplicates_concurrent_and_trailing_alerts(self):
        import asyncio
        my_id = 999000111222333444
        bot = DummyBot(uid=my_id, username="yulsobad_", display_name="yul")
        bot.web_solver = MagicMock()
        solve_calls = 0

        async def fake_auto_verify():
            nonlocal solve_calls
            solve_calls += 1
            await asyncio.sleep(0.1)
            bot.paused = False
            return True

        bot.web_solver.auto_verify = fake_auto_verify
        bot.web_solver.active_service_name = "test"
        bot.config["security"]["captcha_solver"] = {"enabled": True, "api_key": "dummy"}

        sec = Security(bot)
        sec.play_beep = AsyncMock()

        msg_a = _make_guild_msg(
            f"⚠️ | <@{my_id}>! Please complete your captcha to verify that you are human! (1/5)",
            mentions=[my_id],
        )
        msg_b = _make_guild_msg(
            f"⚠️ | <@{my_id}>! Please complete your captcha to verify that you are human! (2/5)",
            mentions=[my_id],
        )

        await asyncio.gather(sec.on_message(msg_a), sec.on_message(msg_b))
        self.assertEqual(solve_calls, 1)

        # Immediate trailing echo after verification must also be suppressed
        sec._resume_after_verification("DM confirmed")
        msg_c = _make_guild_msg(
            f"⚠️ | <@{my_id}>! Please complete your captcha to verify that you are human! (2/5)",
            mentions=[my_id],
        )
        await sec.on_message(msg_c)
        self.assertEqual(solve_calls, 1)


if __name__ == "__main__":
    unittest.main()
