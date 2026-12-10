import asyncio
import json
import os
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import core.state as state
from cogs.boss import Boss
from component_v2_yulee import InteractionManager, get_boss_battle_id, parse_v2_message


def _make_boss_payload(msg_id, channel_id="111111", guild_id="999999", disabled=False, thumbhash="z/eBAYBJxDqFaLDgl8N/V3d3hYiAiEc="):
    return {
        "t": "MESSAGE_CREATE",
        "d": {
            "id": str(msg_id),
            "channel_id": str(channel_id),
            "guild_id": str(guild_id),
            "flags": 32768,
            "author": {"id": "408785106942164992"},
            "content": "",
            "components": [
                {
                    "type": 17,
                    "components": [
                        {"type": 10, "content": "A wild Guild Boss appeared!"},
                        {
                            "type": 12,
                            "items": [
                                {
                                    "media": {
                                        "url": "https://cdn.discordapp.com/attachments/1/2/reward_crate.png",
                                        "placeholder": thumbhash,
                                    }
                                }
                            ],
                        },
                        {
                            "type": 1,
                            "components": [
                                {
                                    "type": 2,
                                    "custom_id": "guildboss_fight",
                                    "label": "Fight!",
                                    "disabled": disabled,
                                }
                            ],
                        },
                    ],
                }
            ],
        },
    }


class FakeBot:
    def __init__(self, uid="100001", channels=None, config=None, proxy_url=None):
        self.user_id = str(uid)
        self.user = MagicMock()
        self.user.id = int(uid)
        self.user.name = f"user_{uid}"
        self.user.display_name = f"User {uid}"
        self.username = self.user.name
        self.display_name = self.user.display_name
        self.identifiers = [self.username, f"<@{uid}>"]
        self.owo_bot_id = "408785106942164992"
        self.channels = channels or ["111111"]
        self.channel_id = int(self.channels[0])
        self.config = config or {
            "boss": {
                "enabled": True,
                "join_chance": 100,
                "join_all_guilds": True,
                "ignore_guilds": [],
                "channels": [],
            }
        }
        self.paused = False
        self.is_ready = True
        self.token = "fake-token"
        self.proxy_url = proxy_url
        self.proxy_auth = None
        self.session = None
        self.ws = MagicMock(session_id="sess_abc123")
        self.logs = []
        self.interactions = MagicMock()
        self.interactions.click_button_raw = AsyncMock(return_value=True)

    def log(self, level, msg):
        self.logs.append((level, msg))

    def get_channel(self, cid):
        return None


class AutobossAndFixesTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.orig_data_dir = state.DATA_DIR
        state.DATA_DIR = self.tmpdir.name

    def tearDown(self):
        state.DATA_DIR = self.orig_data_dir
        self.tmpdir.cleanup()

    def test_thumbhash_no_longer_causes_boss_id_collision(self):
        p1 = _make_boss_payload("1001", thumbhash="SAME_THUMBHASH==")
        p2 = _make_boss_payload("1002", thumbhash="SAME_THUMBHASH==")
        c1 = parse_v2_message(p1["d"])
        c2 = parse_v2_message(p2["d"])
        id1 = get_boss_battle_id(c1, message_id=p1["d"]["id"])
        id2 = get_boss_battle_id(c2, message_id=p2["d"]["id"])
        self.assertNotEqual(id1, id2)

    async def test_joins_consecutive_bosses_with_identical_reward_thumbhash(self):
        bot = FakeBot("200001")
        cog = Boss(bot)
        with patch("asyncio.sleep", new=AsyncMock()):
            await cog.on_socket_raw_receive(json.dumps(_make_boss_payload("5001")))
            await cog.on_socket_raw_receive(json.dumps(_make_boss_payload("5002")))
        self.assertEqual(bot.interactions.click_button_raw.await_count, 2)
        self.assertEqual(cog.tickets, 1)

    async def test_multi_account_state_isolation_and_future_timestamp_recovery(self):
        # Write a corrupted future timestamp for account A
        corrupted_file = os.path.join(self.tmpdir.name, "boss_state_300001.json")
        with open(corrupted_file, "w", encoding="utf-8") as f:
            json.dump({"tickets": 0, "last_reset": time.time() + 9999999, "joined_ids": []}, f)

        bot_a = FakeBot("300001")
        bot_b = FakeBot("300002")
        cog_a = Boss(bot_a)
        cog_b = Boss(bot_b)

        # Corrupted future timestamp should auto-recover to 3 tickets
        self.assertEqual(cog_a.tickets, 3)

        # Exhaust account A tickets; account B must remain at 3
        cog_a.tickets = 0
        cog_a.reset_at = time.time() + 3600
        cog_a._save_state()

        cog_b_reloaded = Boss(bot_b)
        self.assertEqual(cog_b_reloaded.tickets, 3)

    async def test_concurrent_duplicate_events_click_once_and_skip_disabled(self):
        bot = FakeBot("400001")
        cog = Boss(bot)

        # Disabled button must never click
        await cog.on_socket_raw_receive(json.dumps(_make_boss_payload("6001", disabled=True)))
        self.assertEqual(bot.interactions.click_button_raw.await_count, 0)

        # Two simultaneous events for the same boss message must only click once
        msg_raw = json.dumps(_make_boss_payload("6002"))
        await asyncio.gather(
            cog.on_socket_raw_receive(msg_raw),
            cog.on_socket_raw_receive(msg_raw),
        )
        self.assertEqual(bot.interactions.click_button_raw.await_count, 1)
        self.assertEqual(cog.tickets, 2)

    async def test_ephemeral_feedback_syncs_tickets_and_already_joined_refund(self):
        bot = FakeBot("500001")
        cog = Boss(bot)
        with patch("asyncio.sleep", new=AsyncMock()):
            await cog.on_socket_raw_receive(json.dumps(_make_boss_payload("7001")))
        self.assertEqual(cog.tickets, 2)

        # Ephemeral "already joined" response restores optimistic ticket decrement
        ephemeral_already = {
            "t": "MESSAGE_CREATE",
            "d": {
                "id": "7002",
                "channel_id": "111111",
                "flags": 64 | 32768,
                "author": {"id": "408785106942164992"},
                "components": [{"type": 10, "content": "🚫 | You have already joined this boss battle!"}],
            },
        }
        await cog.on_socket_raw_receive(json.dumps(ephemeral_already))
        self.assertEqual(cog.tickets, 3)

        # Ephemeral "ran out of boss tickets" with Discord timestamp <t:...:R>
        future_ts = int(time.time()) + 12345
        ephemeral_empty = {
            "t": "MESSAGE_CREATE",
            "d": {
                "id": "7003",
                "channel_id": "999888",
                "flags": 64 | 32768,
                "author": {"id": "408785106942164992"},
                "components": [
                    {"type": 10, "content": f"🚫 | You ran out of boss tickets! Replenishes <t:{future_ts}:R>"}
                ],
            },
        }
        await cog.on_socket_raw_receive(json.dumps(ephemeral_empty))
        self.assertEqual(cog.tickets, 0)
        self.assertEqual(int(cog.reset_at), future_ts)

    async def test_designated_channels_filter(self):
        bot = FakeBot(
            "600001",
            config={
                "boss": {
                    "enabled": True,
                    "join_chance": 100,
                    "join_all_guilds": True,
                    "ignore_guilds": [],
                    "channels": ["777777"],
                }
            },
        )
        cog = Boss(bot)
        with patch("asyncio.sleep", new=AsyncMock()):
            # Non-designated channel -> ignored
            await cog.on_socket_raw_receive(json.dumps(_make_boss_payload("8001", channel_id="111111")))
            self.assertEqual(bot.interactions.click_button_raw.await_count, 0)
            # Designated channel -> joined
            await cog.on_socket_raw_receive(json.dumps(_make_boss_payload("8002", channel_id="777777")))
            self.assertEqual(bot.interactions.click_button_raw.await_count, 1)

    async def test_interaction_manager_uses_proxy_and_nonce(self):
        bot = FakeBot("700001", proxy_url="http://127.0.0.1:8888")
        mgr = InteractionManager(bot)
        InteractionManager._cached_build_ts = time.time()

        fake_resp = MagicMock()
        fake_resp.status = 204
        fake_ctx = MagicMock()
        fake_ctx.__aenter__ = AsyncMock(return_value=fake_resp)
        fake_ctx.__aexit__ = AsyncMock(return_value=False)

        fake_session = MagicMock()
        fake_session.closed = False
        fake_session.post = MagicMock(return_value=fake_ctx)
        bot.session = fake_session

        ok = await mgr.click_button_raw(
            custom_id="guildboss_fight",
            message_id="12345",
            channel_id="67890",
            author_id="408785106942164992",
            guild_id="99999",
            flags=32768,
        )
        self.assertTrue(ok)
        _, kwargs = fake_session.post.call_args
        self.assertEqual(kwargs.get("proxy"), "http://127.0.0.1:8888")
        self.assertIn("nonce", kwargs["json"])
        self.assertTrue(kwargs["json"]["nonce"].isdigit())

    def test_shortform_stats_counting(self):
        uid = "800001"
        state.account_stats[uid] = state.get_empty_stats()
        with patch("utils.history_tracker.track_command"):
            state.log_command("CMD", "Sent: oh (1.25s)", bot_id=uid)
            state.log_command("CMD", "Sent: ob (1.10s)", bot_id=uid)
            state.log_command("CMD", "Sent: owo", bot_id=uid)
            state.log_command("CMD", "Sent: owo cash", bot_id=uid)
        st = state.account_stats[uid]
        self.assertEqual(st["hunt_count"], 1)
        self.assertEqual(st["session_hunt_count"], 1)
        self.assertEqual(st["battle_count"], 1)
        self.assertEqual(st["session_battle_count"], 1)
        self.assertEqual(st["owo_count"], 1)
        self.assertEqual(st["other_count"], 1)
        self.assertEqual(st["session_other_count"], 1)

    async def test_markdown_bold_ticket_sync_and_auto_query_from_zero(self):
        from modules.identity import IdentityManager

        bot = FakeBot("900001")
        bot.user.name = "wynwo"
        bot.user.display_name = "wynwo"
        bot.username = "wynwo"
        bot.display_name = "wynwo"
        bot.identifiers = ["wynwo", "<@900001>"]
        bot.prefix = "o"
        bot.active = True
        bot.identity = IdentityManager(bot)
        bot.is_message_for_me = lambda m, role="any", keyword=None: bot.identity.is_message_for_me(m, role, keyword)
        bot.yulee_enqueue = AsyncMock()

        cog = Boss(bot)
        # Simulate stuck 0/3 state
        cog.tickets = 0
        cog._save_state()

        # 1) Automatic ticket check command should enqueue "owo boss t"
        sent = await cog.request_ticket_check(reason="test startup", min_gap=1.0)
        self.assertTrue(sent)
        bot.yulee_enqueue.assert_awaited_once()
        self.assertEqual(bot.yulee_enqueue.call_args[0][0], "owo boss t")

        # 2) Simulate exact OwO response from user's screenshot:
        # "**wynwo**, you currently have **2/3** boss tickets!\nReplenishes <t:...:R>"
        replenish_ts = int(time.time()) + 43200
        embed = MagicMock()
        embed.title = None
        embed.author = None
        embed.footer = None
        embed.fields = []
        embed.description = (
            "<:bt:1><:bt:2><:bte:3>\n"
            f"**wynwo**, you currently have **2/3** boss tickets!\n"
            f"Replenishes <t:{replenish_ts}:R>"
        )

        msg = MagicMock()
        msg.content = ""
        msg.embeds = [embed]
        msg.components = []
        msg.flags = MagicMock(value=0)
        msg.author = MagicMock(id=408785106942164992)
        msg.guild = MagicMock(id=999999)
        msg.guild.get_member = MagicMock(return_value=None)
        msg.mentions = []
        msg.reference = None

        await cog.on_message(msg)
        self.assertEqual(cog.tickets, 2)
        self.assertEqual(int(cog.reset_at), replenish_ts)


if __name__ == "__main__":
    unittest.main()
