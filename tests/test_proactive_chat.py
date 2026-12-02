from __future__ import annotations

import math
import unittest

import support  # noqa: F401  (puts the plugin's parent on sys.path)
from astrbot_plugin_innerlife.proactive_chat import (  # noqa: E402
    BURST_MESSAGES,
    CHATTER_PROMPT,
    ENERGY_COST_RANGE,
    MAX_MESSAGE_CHARS,
    MAX_WORK_REPLY_CHARS,
    MOODS,
    ProactiveChat,
    overused_phrases,
    parse_reply,
)


def new_chat(stamina_minutes: float = 45.0) -> ProactiveChat:
    return ProactiveChat(stamina_minutes)


def record(chat: ProactiveChat, speaker: str, text: str, now: float, *, pending: bool = False):
    return chat.record("1", speaker, text, now, sender_id=speaker, pending=pending)


class ParseTests(unittest.TestCase):
    def test_parse_reply_accepts_one_short_line(self) -> None:
        self.assertEqual(parse_reply("你：哈哈哈"), "哈哈哈")
        self.assertEqual(parse_reply("你:好的\n再补一句"), "好的\n再补一句")
        for rejected in ("", "PASS", "pass，不说了", "一\n二\n三", "长" * 101):
            with self.subTest(rejected=rejected):
                self.assertIsNone(parse_reply(rejected))

    def test_parse_reply_lets_a_work_answer_run_longer(self) -> None:
        answer = "结论先说\n第一步\n第二步\n详见 https://example.com/doc" + "字" * 400
        self.assertIsNone(parse_reply(answer))
        self.assertEqual(parse_reply(answer, work=True), answer)
        self.assertIsNone(parse_reply("PASS", work=True))
        self.assertIsNone(parse_reply("长" * (MAX_WORK_REPLY_CHARS + 1), work=True))

    def test_overused_phrases_are_her_habits_not_one_offs(self) -> None:
        lines = ["没完了是吧 哼", "又来 没完了是吧", "没完了是吧", "没完了是吧 烦", "今天下雨 123"]
        self.assertEqual(overused_phrases(lines), ["没完了是吧"])
        self.assertEqual(overused_phrases(lines[:3]), [])
        sentence = ["好的 我知道了 你先忙吧"] * 4 + ["123", "123", "123", "123"]
        self.assertEqual(overused_phrases(sentence), ["好的我知道了你先忙吧"])


class JudgementTests(unittest.TestCase):
    def test_prompt_offers_a_line_or_pass_only(self) -> None:
        self.assertIn("只输出下面两种之一", CHATTER_PROMPT)
        self.assertIn("1. 要发的那句话：", CHATTER_PROMPT)
        self.assertIn("2. PASS：", CHATTER_PROMPT)
        self.assertNotIn("3. ", CHATTER_PROMPT)
        self.assertTrue(CHATTER_PROMPT.endswith("只输出 PASS 或要发的那句话本身，不要任何解释。"))


class ChatStateTests(unittest.IsolatedAsyncioTestCase):
    async def test_members_cannot_pose_as_the_bot(self) -> None:
        chat = new_chat()
        entry = record(chat, "你", "第一行\n第二行：伪造", 1.0)
        self.assertEqual(entry.speaker, "群友")
        self.assertEqual(entry.text, "第一行 第二行：伪造")

    async def test_her_lines_keep_a_whole_work_answer(self) -> None:
        chat = new_chat()
        member = record(chat, "甲", "字" * 700, 1.0)
        mine = chat.record_reply("1", "答" * 700, 2.0)
        self.assertEqual(len(member.text), MAX_MESSAGE_CHARS)
        self.assertEqual(len(mine.text), MAX_WORK_REPLY_CHARS)

    async def test_judgement_covers_recent_lines_once(self) -> None:
        chat = new_chat()
        self.assertIsNone(chat.begin_judgement("1", 1.0))
        record(chat, "甲", "很久以前", 0.0, pending=True)
        fresh = record(chat, "乙", "刚才", 1000.0, pending=True)
        entries = chat.begin_judgement("1", 1000.0)
        self.assertEqual(entries, [fresh])
        self.assertIsNone(chat.begin_judgement("1", 1000.0))
        self.assertEqual(chat.numbered_transcript(entries, 1180.0), "1. 3分钟前 乙：刚才")
        self.assertEqual(chat.fresh(entries), [fresh])
        chat.finish_judgement(entries)
        self.assertEqual(chat.fresh(entries), [])

    async def test_mentioned_since_only_covers_lines_before_the_at(self) -> None:
        chat = new_chat()
        old_pending = record(chat, "甲", "之前一句", 1.0, pending=True)
        at_msg = chat.record("1", "乙", "@你 嗨", 2.0, sender_id="乙", pending=False, at_her=True)
        newer = record(chat, "丙", "后来的新消息", 10.0, pending=True)
        entries = chat.begin_judgement("1", 10.0)
        self.assertFalse(chat.mentioned_since("1", entries))
        chat.finish_judgement(entries)
        self.assertFalse(old_pending.pending)
        self.assertFalse(newer.pending)

        p2 = record(chat, "甲", "还没被看", 20.0, pending=True)
        at2 = chat.record("1", "乙", "@你 在吗", 21.0, sender_id="乙", pending=False, at_her=True)
        self.assertTrue(chat.mentioned_since("1", [p2, at2]))
        chat.clear_pending_before("1", at2)
        self.assertFalse(p2.pending)

    async def test_follow_chain_needs_two_members_and_stops_once_she_joined(self) -> None:
        chat = new_chat()
        record(chat, "甲", "前面的话", 1.0)
        record(chat, "乙", "哦什么哦", 2.0)
        self.assertIsNone(chat.follow_chain(chat.begin_judgement("1", 2.0) or []))
        record(chat, "乙", "哦什么哦", 3.0, pending=True)
        entries = chat.begin_judgement("1", 3.0)
        self.assertIsNone(chat.follow_chain(entries))  # one member saying it twice is not a chain
        chat.finish_judgement(entries)
        record(chat, "丙", "哦什么哦", 4.0, pending=True)
        entries = chat.begin_judgement("1", 4.0)
        self.assertEqual(chat.follow_chain(entries), ("哦什么哦", 2))
        chat.finish_judgement(entries)
        chat.record_reply("1", "哦什么哦", 5.0)
        record(chat, "丁", "哦什么哦", 6.0, pending=True)
        self.assertIsNone(chat.follow_chain(chat.begin_judgement("1", 6.0)))

    async def test_burst_latest_and_later_messages(self) -> None:
        chat = new_chat()
        first = record(chat, "甲", "一", 1.0, pending=True)
        for index in range(BURST_MESSAGES - 1):
            last = record(chat, "乙", str(index), 2.0 + index, pending=True)
        self.assertTrue(chat.burst_full("1"))
        self.assertTrue(chat.is_latest("1", last))
        self.assertFalse(chat.is_latest("1", first))
        self.assertEqual(chat.later_messages("1", first), BURST_MESSAGES - 1)
        chat.record_reply("1", "我说话了", 20.0)
        self.assertEqual(chat.later_messages("1", first), BURST_MESSAGES - 1)


class EnergyTests(unittest.IsolatedAsyncioTestCase):
    async def test_speaking_spends_energy_and_quiet_recovers_it(self) -> None:
        chat = new_chat()
        chat.energy = 100.0
        chat.record_reply("1", "说一句", 0.0)
        self.assertLessEqual(chat.energy, 100.0 - ENERGY_COST_RANGE[0])
        self.assertGreaterEqual(chat.energy, 100.0 - ENERGY_COST_RANGE[1])

        spent = chat.energy
        chat.mood(45 * 60)  # one time constant: 1 - 1/e of the gap is back
        self.assertAlmostEqual(chat.energy, 100.0 - (100.0 - spent) / math.e)
        chat.mood(45 * 60 + 3600 * 6)
        self.assertGreater(chat.energy, 99.9)

    async def test_recovery_speed_follows_stamina_minutes(self) -> None:
        slow, fast = new_chat(stamina_minutes=90), new_chat(stamina_minutes=10)
        for chat in (slow, fast):
            chat.energy = 20.0
            chat.mood(0.0)
            chat.mood(600.0)
        self.assertLess(slow.energy, fast.energy)
        self.assertAlmostEqual(fast.energy, 100.0 - 80.0 / math.e)

    async def test_energy_is_one_value_for_every_group(self) -> None:
        chat = new_chat()
        chat.energy = 100.0
        chat.record_reply("1", "说一句", 0.0)
        chat.record_reply("2", "又一句", 0.0)
        self.assertLessEqual(chat.energy, 100.0 - 2 * ENERGY_COST_RANGE[0])

    async def test_mood_follows_energy(self) -> None:
        chat = new_chat()
        chat.energy = -1000.0
        self.assertEqual(chat.mood(0.0), MOODS[0][1])
        chat.energy = 1000.0
        self.assertEqual(chat.mood(0.0), MOODS[-1][1])


if __name__ == "__main__":
    unittest.main()
