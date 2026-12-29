import json
import unittest

from archive.analysis import analyze_chunk, chunks, combine_chunks
from archive.parser import parse_log


def message(message_id, text, kind="story", speaker="渡舟"):
    return {"id": message_id, "line": message_id, "kind": kind, "role": "player", "speaker": speaker, "text": text, "time": ""}


def provider_result(data, usage=None):
    return {"choices": [{"message": {"content": json.dumps(data, ensure_ascii=False)}}], "usage": usage or {}}


class AnalysisTest(unittest.TestCase):
    def test_system_and_dice_traffic_do_not_reach_the_plot_analyzer(self):
        messages = [message(1, '故事。')]
        for ref, kind in enumerate(('ooc', 'dice', 'dice_command', 'dice_reply', 'system'), 2):
            messages.append(message(ref, f'{kind} 原文', kind))

        def request(_path, payload):
            sent = json.loads(payload['messages'][1]['content'])
            self.assertEqual([item['id'] for item in sent], [1])
            return provider_result({'events': [{'text': '故事。', 'refs': [1]}, {'text': '系统通知', 'refs': [6]}]})

        result = analyze_chunk(messages, {'text_model': 'model'}, request)
        self.assertEqual(result['events'], [{'text': '故事。', 'refs': [1]}])

    def test_preserves_only_valid_story_refs_and_verbatim_quotes(self):
        calls = []
        messages = [message(2, "渡舟穿一袭青衣。灯亮着。"), message(5, "（有鬼？）", "ooc"), message(6, ".ra 侦查", "dice")]

        def request(path, payload):
            calls.append((path, payload))
            return provider_result({
                "title": {"text": "灯火", "refs": [2]},
                "module": {"text": "不存在的模组", "refs": [99]},
                "events": [{"text": "灯亮着", "refs": [5, "2", 2]}, {"text": "有鬼", "refs": [5, 6, 0]}],
                "clues": [{"text": "虚构线索", "refs": [99]}],
                "quotes": [{"text": "灯亮着。", "refs": [2]}, {"text": "灯灭了。", "refs": [2]}],
                "investigators": [
                    {"name": "渡舟", "appearance": "青衣", "refs": [2], "field_refs": {"appearance": [2]}},
                    {"name": "虚构路人", "refs": [9]},
                ],
            }, {"prompt_tokens": 110, "completion_tokens": 70, "total_tokens": 180})

        result = analyze_chunk(messages, {"text_model": "test-model", "text_prompt": "语言简洁"}, request)
        self.assertEqual(calls[0][0], "/chat/completions")
        self.assertEqual(calls[0][1]["model"], "test-model")
        self.assertIn("语言简洁", calls[0][1]["messages"][0]["content"])
        self.assertNotIn("有鬼？", calls[0][1]["messages"][1]["content"])
        self.assertEqual(result["title"], "灯火")
        self.assertEqual(result["module"], "未知")
        self.assertEqual(result["events"], [{"text": "灯亮着", "refs": [2]}])
        self.assertEqual(result["clues"], [])
        self.assertEqual(result["quotes"], [{"text": "灯亮着。", "refs": [2]}])
        self.assertEqual([p["name"] for p in result["investigators"]], ["渡舟"])
        self.assertEqual(result["usage"]["total_tokens"], 180)

    def test_invalid_provider_payload_fails_for_retry(self):
        with self.assertRaisesRegex(ValueError, "JSON"):
            analyze_chunk([message(1, "门开了")], {"text_model": "model"}, lambda *_: {"choices": [{"message": {"content": "我不会回答"}}]})

    def test_out_of_character_character_setup_only_supports_profiles(self):
        log = "玩家青木： （（我扮演渡舟，是猎人，穿灰衣。\n玩家青木：（（有鬼？\nKP：门打开了。"
        messages = parse_log(log.encode())["messages"]

        def request(path, payload):
            records = json.loads(payload["messages"][1]["content"])
            self.assertEqual([item["id"] for item in records], [1, 3])
            self.assertTrue(records[0]["setup"])
            return provider_result({
                "summary": {"text": "看到了灰衣。", "refs": [1]},
                "events": [{"text": "门打开了。", "refs": [3]}, {"text": "渡舟穿灰衣。", "refs": [1]}],
                "quotes": [{"text": "穿灰衣。", "refs": [1]}],
                "investigators": [{"name": "渡舟", "occupation": "猎人", "appearance": "灰衣", "experience": "换了新衣服。", "refs": [1, 3],
                                   "field_refs": {"name": [1], "occupation": [1], "appearance": [1], "experience": [1]}}],
            })

        result = analyze_chunk(messages, {"text_model": "model"}, request)
        self.assertEqual(result["summary"], "")
        self.assertEqual(result["events"], [{"text": "门打开了。", "refs": [3]}])
        self.assertEqual(result["quotes"], [])
        self.assertEqual(result["investigators"][0]["occupation"], "猎人")
        self.assertEqual(result["investigators"][0]["appearance"], "灰衣")
        self.assertEqual(result["investigators"][0]["experience"], "")

    def test_chunks_keep_ids_and_split_large_single_message(self):
        messages = [message(1, "灯" * 24000), message(2, "灯亮了"), message(3, "我听见钟声")]
        parts = chunks(messages)
        self.assertGreater(len(parts), 2)
        self.assertEqual("".join(m["text"] for part in parts for m in part if m["id"] == 1), messages[0]["text"])
        self.assertEqual([m["id"] for part in parts for m in part if m["id"] != 1], [2, 3])

    def test_chunk_size_includes_characters_that_json_escapes(self):
        body = '"\\\n' * 3000
        parts = chunks([message(1, body)])
        payload_sizes = []

        def request(_path, payload):
            payload_sizes.append(len(payload["messages"][1]["content"]))
            return provider_result({"events": []})

        for part in parts:
            analyze_chunk(part, {"text_model": "test-model"}, request)
        self.assertGreater(len(payload_sizes), 1)
        self.assertLessEqual(max(payload_sizes), 8000)
        self.assertEqual("".join(m["text"] for part in parts for m in part), body)

    def test_verbatim_quotes_do_not_merge_different_spellings(self):
        results = [{"quotes": [{"text": "Red。", "refs": [1]}]}, {"quotes": [{"text": "Ｒｅｄ。", "refs": [2]}]}]
        self.assertEqual(combine_chunks(results)["quotes"], [entry for part in results for entry in part["quotes"]])

    def test_combine_orders_sources_and_keeps_players_who_change_cards_separate(self):
        results = [
            {"title": "首段", "module": "旧灯塔", "summary": "进入灯塔", "recap": "调查员进入灯塔。", "ending": "未知", "events": [{"text": "到达", "refs": [1]}], "investigators": [{"name": "渡舟", "player": "青木", "refs": [1], "experience": "抵达"}], "usage": {"total_tokens": 50, "cost": 0.125}},
            {"title": "尾段", "module": "旧灯塔", "summary": "关闭灯塔", "recap": "灯塔随后关闭。", "ending": "关塔", "events": [{"text": "关塔", "refs": [9]}, {"text": "到达", "refs": [2]}], "investigators": [{"name": "渡舟", "player": "青木", "refs": [9], "experience": "离开"}, {"name": "白桦", "player": "青木", "refs": [10]}], "usage": {"total_tokens": 81, "cost": 0.025}},
        ]
        result = combine_chunks(results)
        self.assertEqual(result["title"], "首段")
        self.assertEqual(result["ending"], "关塔")
        self.assertEqual(result["events"], [{"text": "到达", "refs": [1, 2]}, {"text": "关塔", "refs": [9]}])
        self.assertEqual([p["name"] for p in result["investigators"]], ["渡舟", "白桦"])
        self.assertEqual(result["investigators"][0]["experience"], "抵达\n\n离开")
        self.assertEqual(result["usage"]["total_tokens"], 131)
        self.assertAlmostEqual(result["usage"]["cost"], 0.15)


if __name__ == "__main__":
    unittest.main()
