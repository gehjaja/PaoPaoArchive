import unittest

from archive.parser import parse_log


class ParserTest(unittest.TestCase):
    def test_receipt_target_after_flavor_text_and_plain_st_target(self):
        messages = parse_log((
            '20:00:00 <骰娘>: 不安的律动。\n————————\n<<甲>>的理智检定:\n'
            'd100=74/65 <失败>\n理智变化: 65 ➯ 64 (扣除1=1点)\n'
            '20:00:01 <守密人>: @乙.st hp-6\n'
            '20:00:02 <骰娘>: <<甲>>的“数学”成长检定：\nD100=68/50 成功\n'
            '20:00:03 <骰娘>: 杂音仍在蔓延。\n<甲>的理智检定:\nD100=90/65 失败\n'
            '<乙>的理智检定:\nD100=90/60 失败\n理智变化: 60 ➯ 50\n'
        ).encode())['messages']
        self.assertEqual(messages[0]['changes'], [{'character': '甲', 'type': 'san', 'delta': -1, 'value': 64}])
        self.assertEqual(messages[1]['kind'], 'dice_command')
        self.assertEqual(messages[1]['changes'], [{'character': '乙', 'type': 'hp', 'delta': -6, 'value': None}])
        self.assertEqual(messages[2]['checks'][0]['skill'], '数学')
        self.assertEqual(messages[3]['changes'][0]['character'], '')

    def test_multiline_receipts_quoted_negative_vitals_and_targeted_st(self):
        messages = parse_log((
            '20:00:00 <骰娘>: <<许安pro>>的理智检定:\n'
            'd100=74/65 <失败>\n理智变化: 65 ➯ 64 (扣除1=1点)\n'
            '20:00:01 <骰娘>: <<星砂>>的“生命值”变化: 1 ➯ -3\n'
            '20:00:02 <守密人>: @<星砂>.st hp-4\n'
            '20:00:03 <骰娘>: <<星砂>>的成长检定：\nD100=68/50 成功\n'
            '20:00:04 <骰娘>: <莫雨离>的个人属性为: 生命值:12/12\nmp魔法hp:12\n'
        ).encode())['messages']
        sanity, hp, command, growth, card = messages
        self.assertEqual(sanity['checks'][0]['result'], '失败')
        self.assertEqual(sanity['changes'], [{'type': 'san', 'delta': -1, 'value': 64, 'character': '许安pro'}])
        self.assertEqual(hp['changes'], [{'type': 'hp', 'delta': -4, 'value': -3, 'character': '星砂'}])
        self.assertEqual(command['changes'], [{'type': 'hp', 'delta': -4, 'value': None, 'character': '星砂'}])
        self.assertEqual(growth['checks'], [{'character': '星砂', 'skill': '成长', 'roll': 68, 'target': 50, 'result': '成功'}])
        self.assertEqual(len(card['changes']), 1)

    def test_sealdice_qq_multiline_export_with_stable_source_lines(self):
        source = (
            "海豹日志导出示例\r\n"
            "守密人(QQ:800000001) 2026-11-25 20:13:01\r\n"
            "仓库的灯亮着。\r\n第二盏灯挂在门上。\r\n\r\n"
            "青木 (夜班)(800000002) 2026-11-25 20:14:22\r\n"
            "（我出去接个电话）\r\n\r\n"
            "海豹核心(QQ:800000003) 2026-11-25 20:14:23\r\n"
            "<渡舟>的理智检定：D100=79/50 失败\r\n"
            "理智减少了3点，当前理智为47。\r\n"
        ).encode("gb18030")
        result = parse_log(source)
        self.assertEqual(result["encoding"], "gb18030")
        messages = result["messages"]
        self.assertEqual([m["id"] for m in messages], [1, 2, 3, 4])
        self.assertEqual([m["line"] for m in messages], [1, 2, 7, 9])
        self.assertEqual(messages[0]["kind"], "unknown")
        self.assertEqual(messages[1]["time"], "2026-11-25 20:13:01")
        self.assertEqual(messages[1]["text"], "仓库的灯亮着。\n第二盏灯挂在门上。")
        self.assertEqual(messages[1]["role"], "keeper")
        self.assertEqual((messages[2]["speaker"], messages[2]["kind"]), ("青木 (夜班)", "ooc"))
        self.assertEqual(messages[3]["kind"], "dice")
        self.assertEqual(messages[3]["changes"], [{"type": "san", "delta": -3, "value": 47, "character": "渡舟"}])

    def test_brackets_and_inline_separate_roleplay_and_dice(self):
        source = "[21:00] [KP]：天花板滴着水。\n青木（饰 渡舟）：我环视房间（没看到人）。\n青木: .st hp-2\n[21:01] 青木: ..我不说话了\nKP: 渡舟的HP由9变为7。"
        result = parse_log(source.encode("utf-16"))
        self.assertIn("utf-16", result["encoding"])
        messages = result["messages"]
        self.assertEqual([m["kind"] for m in messages], ["story", "story", "dice_command", "story", "story"])
        self.assertEqual((messages[1]["speaker"], messages[1]["character"]), ("青木", "渡舟"))
        self.assertEqual(messages[2].get("changes", []), [])
        self.assertEqual(messages[4]["changes"], [{"type": "hp", "delta": -2, "value": 7, "character": "渡舟"}])

    def test_fallback_keeps_unrecognized_content(self):
        result = parse_log("未识别第一行\n\n[图片]\n原样保留末行".encode())
        self.assertEqual([m["line"] for m in result["messages"]], [1, 3, 4])
        self.assertEqual([m["text"] for m in result["messages"]], ["未识别第一行", "[图片]", "原样保留末行"])
        self.assertTrue(result["warnings"])

    def test_seal_default_sanity_report_and_delegated_hp(self):
        source = (
            "<渡舟>的理智检定: d100=13/40 成功 理智变化: 40 ➯ 39 (扣除1=1点)\n"
            "由<春生>代骰: <渡舟>的属性变化: 生命值: 10 ➯ 8 (扣除-2=-2)\n"
            "骰娘: <渡舟>的个人属性为: 生命值:8/10\n"
            "骰娘: <渡舟>的七版COC人物作成: 力量:65 HP:14\n"
            "KP：渡舟的HP没降低，HP还会减少3点吗？"
        )
        messages = parse_log(source.encode())["messages"]
        self.assertEqual([m["kind"] for m in messages], ["dice", "dice_reply", "dice_reply", "dice_reply", "story"])
        self.assertEqual(messages[0]["changes"], [{"type": "san", "delta": -1, "value": 39, "character": "渡舟"}])
        self.assertEqual(messages[1]["changes"], [{"type": "hp", "delta": -2, "value": 8, "character": "渡舟"}])
        self.assertEqual(messages[2]["changes"], [{"type": "hp", "delta": None, "value": 8, "max": 10, "character": "渡舟"}])
        self.assertEqual(messages[3].get("changes", []), [])
        self.assertEqual(messages[4].get("changes", []), [])

    def test_if_a_session_has_no_explicit_actors_unknown_is_conservative(self):
        records = parse_log("阿盐：道具箱已经关上。\nKP：）我确认一下\n约好了几点开始？".encode())["messages"]
        self.assertEqual(records[0]["role"], "unknown")

    def test_explicit_player_declaration_connects_subsequent_character_and_role(self):
        source = "阿雾：等我一下。\n阿雾： （（我扮演渡舟，是猎人，穿灰衣。\n阿雾：我走到门前。\n阿雾： （（我改为扮演白桦。\n阿雾：我拿起书。\n阿雾：（（我去喝水。"
        records = parse_log(source.encode())["messages"]
        self.assertEqual([item["role"] for item in records], ["player"] * 6)
        self.assertEqual([item.get("character", "") for item in records], ["", "渡舟", "渡舟", "白桦", "白桦", "白桦"])
        self.assertEqual([bool(item.get("setup")) for item in records], [False, True, False, True, False, False])

    def test_repeated_stat_changes_are_reported_in_source_order(self):
        source = "青木（饰 渡舟）：SAN从50降至48，SAN从48降至47。生命值从8降至7 生命值从7降至6。"
        changes = parse_log(source.encode())["messages"][0]["changes"]
        self.assertEqual([(item["type"], item["delta"], item["value"]) for item in changes],
                         [("san", -2, 48), ("san", -1, 47), ("hp", -1, 7), ("hp", -1, 6)])
        self.assertTrue(all(item["character"] == "渡舟" for item in changes))

    def test_angle_clock_headers_join_blank_and_inline_bodies(self):
        source = (
            "20:58:17 <<主持人·代号>>:\n第一段。\n\n第二段。\n第三段。\n"
            "21:01:06 <玩家·代号>: （我出去接个电话\n马上回来）\n"
            "21:01:07 <<主持人·代号>>：# 通道被水淹没。\n"
            "21:01:10 <玩家·代号>: # 查看门框。"
        )
        result = parse_log(source.encode())
        records = result["messages"]
        self.assertEqual(result["quality"], {"format": "angle", "speakers": 2, "messages": 4,
                                             "ooc": 1, "dice": 0, "checks": 0, "unmatched": 0})
        self.assertEqual([record["line"] for record in records], [1, 6, 8, 9])
        self.assertEqual([record["id"] for record in records], [1, 2, 3, 4])
        self.assertEqual(records[0]["text"], "第一段。\n\n第二段。\n第三段。")
        self.assertEqual([record["role"] for record in records], ["keeper", "player", "keeper", "player"])
        self.assertEqual([record["kind"] for record in records], ["story", "ooc", "story", "story"])

    def test_untimed_angle_lines_keep_wrapped_text_and_separate_real_boundaries(self):
        source = (
            "导出附注\n"
            "<<守密人>>: 雨刮器疯狂抽动，伴随\n"
            "着迫近的雷声。\n"
            "提示：水幕挡住视野。\n\n"
            "灯在雨中忽明忽暗。\n"
            "（等一下，我接电话。）\n"
            "<小甲（饰 甲）>：我推开门。\n"
            "<甲>的理智检定: D100=13/40 成功\n"
            "理智变化: 40 ➯ 39 (扣除1=1点)\n"
            "<小甲（饰 甲）>: # 我走进去。"
        )
        parsed = parse_log(source.encode())
        messages = parsed["messages"]
        self.assertEqual(parsed["quality"]["format"], "inline")
        self.assertEqual(parsed["quality"]["speakers"], 2)
        self.assertEqual([m["line"] for m in messages], [1, 2, 7, 8, 9, 11])
        self.assertEqual(messages[1]["text"], "雨刮器疯狂抽动，伴随\n着迫近的雷声。\n提示：水幕挡住视野。\n\n灯在雨中忽明忽暗。")
        self.assertEqual((messages[1]["speaker"], messages[1]["role"]), ("守密人", "keeper"))
        self.assertEqual((messages[2]["speaker"], messages[2]["kind"]), ("", "ooc"))
        self.assertEqual((messages[4]["speaker"], messages[4]["kind"]), ("", "dice"))
        self.assertEqual(messages[4]["changes"][0]["delta"], -1)
        self.assertEqual(messages[5]["character"], "甲")

    def test_untimed_angle_standalone_commands_and_attachments_are_not_story(self):
        source = "<甲>: 查看桌面。\n.ra 侦查\n[图片]\n<KP>: 雨声减弱。"
        records = parse_log(source.encode())["messages"]
        self.assertEqual([(m["speaker"], m["kind"], m["text"]) for m in records], [
            ("甲", "story", "查看桌面。"), ("", "dice_command", ".ra 侦查"),
            ("", "ooc", "[图片]"), ("KP", "story", "雨声减弱。"),
        ])

    def test_untimed_angle_continuation_requires_a_real_next_message(self):
        first = "<KP>: 抬眼望去\n尽头没有人。\n"
        next_line = len(first.splitlines())
        valid = parse_log((first + "<甲>: #进门。\n我看见了钟。").encode(), after_line=next_line)
        self.assertEqual(valid["skipped_messages"], 1)
        self.assertEqual([(m["id"], m["line"], m["text"]) for m in valid["messages"]], [(1, 3, "#进门。\n我看见了钟。")])
        invalid = parse_log((first + "注：人群早就散了。").encode(), after_line=next_line)
        self.assertEqual(invalid.get("skipped_messages", 0), 0)
        self.assertIn("注：人群早就散了。", invalid["messages"][0]["text"])

    def test_inline_unbracketed_clock_never_becomes_a_speaker(self):
        records = parse_log("21:02:03 青木: 灯亮了。\n21:03 没有名字的发言\n[21:04] <<岚>>: 门是关的。".encode())["messages"]
        self.assertEqual([(record["speaker"], record["time"]) for record in records],
                         [("青木", "21:02:03"), ("", "21:03"), ("岚", "21:04")])
        self.assertEqual(records[2]["role"], "unknown")

    def test_checks_are_structured_and_bot_identity_is_inferred(self):
        source = (
            '20:58:17 <无人知晓的昵称>: <渡舟>的"侦查"检定结果为: D100=67/60 <失败>\n'
            '20:59:17 <无人知晓的昵称>: <<主持昵称>>的“聆听”检定结果为：D100=1/60\n<大成功>\n附注。\n'
            '21:00:17 <无人知晓的昵称>: 掷骰服务通知。\n'
            '21:01:17 <玩家·青木>: .ra 侦查\n'
            '21:02:17 <玩家·青木>: # 检查门框。'
        )
        parsed = parse_log(source.encode())
        records = parsed["messages"]
        self.assertEqual([r["role"] for r in records], ["dice", "dice", "dice", "player", "player"])
        self.assertEqual([r["kind"] for r in records], ["dice", "dice", "system", "dice_command", "story"])
        self.assertEqual(parsed["quality"]["dice"], 2)
        self.assertEqual(parsed["quality"]["checks"], 2)
        self.assertEqual(records[0]["checks"], [{"character": "渡舟", "skill": "侦查", "roll": 67,
                                                  "target": 60, "result": "失败"}])
        self.assertEqual(records[1]["checks"][0]["result"], "大成功")

    def test_character_card_keeps_caps_and_omits_unowned_current_changes(self):
        source = (
            "20:58:17 <<主持昵称>>: 理智:58/99 生命:12/12 魔法:0/12 护甲:0\n"
            "20:59:17 <骰娘>: <渡舟>的个人属性为:\n"
            "力量:50 敏捷:70 体质:60 体型:60\n"
            "外貌:50 智力:70 意志:60 教育:60\n"
            "理智:58/99 生命:12/12 魔法:0/12 护甲:0\n"
            "侦查:74 信用评级:13 图书馆使用:70"
        )
        records = parse_log(source.encode())["messages"]
        self.assertFalse(records[0].get("changes"))
        self.assertEqual(records[1]["character_card"]["character"], "渡舟")
        card = records[1]["character_card"]["values"]
        self.assertEqual((card["力量"], card["侦查"], card["图书馆使用"]), (50, 74, 70))
        self.assertEqual((card["理智"], card["生命"]), ({"value": 58, "max": 99}, {"value": 12, "max": 12}))

    def test_check_outcome_requires_a_complete_result(self):
        source = ('20:01:00 <骰娘>: <渡舟>的侦查检定结果为: D100=10/60 <成功与否未定>\n'
                  '20:02:00 <骰娘>: <渡舟>的聆听检定结果为: D100=90/60 <失败>')
        result = parse_log(source.encode())
        self.assertFalse(result['messages'][0].get('checks'))
        self.assertEqual(result['quality']['checks'], 1)

    def test_mixed_messages_preserve_ooc_and_surrounding_continuation_lines(self):
        source = (
            "20:58:17 <骰娘>: 日志准备就绪。\n"
            "（此段由记录员补录）\n"
            "开始记录。\n"
            "20:59:17 <<玩家·岑>>: # 探进房间。\n"
            "柜门半开。\n"
            "[场外] 等一下。\n"
            "我继续检查柜门。\n"
            "门里有一封信（封口裂开）。\n"
            "（2 分钟后回来。）\n"
            "（门轴难看）我把门再推开一些（防止卡住）。\n"
        )
        records = parse_log(source.encode())["messages"]
        self.assertEqual([(r["line"], r["kind"], r["role"]) for r in records],
                         [(1, "system", "dice"), (2, "ooc", "dice"), (3, "system", "dice"),
                          (4, "story", "player"), (6, "ooc", "player"), (7, "story", "player"),
                          (9, "ooc", "player"), (10, "story", "player")])
        self.assertEqual(records[3]["text"], "# 探进房间。\n柜门半开。")
        self.assertEqual(records[5]["text"], "我继续检查柜门。\n门里有一封信（封口裂开）。")

    def test_angle_count_never_decides_a_role(self):
        source = (
            "20:58:17 <<海桐>>: # 我推开门。\n"
            "20:58:18 <江松>: 你们看到了打翻的桌子。\n"
            "20:58:19 <<海桐>>: # 我从桌旁经过。\n"
            "20:58:20 <江松>: 你们听到脚步声越来越近。\n"
            "20:58:21 <<白杨>>: 雨下大了。\n"
        )
        records = parse_log(source.encode())["messages"]
        self.assertEqual([r["role"] for r in records], ["player", "keeper", "player", "keeper", "unknown"])

    def test_single_angle_supports_single_unspecified_player_with_split_body(self):
        source = "20:58:17 <海桐>:\n我查看记事本。\n（等一下。）\n我继续翻页。\n"
        records = parse_log(source.encode())["messages"]
        self.assertEqual([(r["line"], r["kind"], r["role"]) for r in records],
                         [(2, "story", "player"), (3, "ooc", "player"), (4, "story", "player")])

    def test_header_with_only_ooc_points_to_note_body(self):
        source = "20:58:17 <海桐>:\n\n（等一下。）\n"
        records = parse_log(source.encode())["messages"]
        self.assertEqual([(r["line"], r["kind"], r["text"]) for r in records], [(3, "ooc", "（等一下。）")])

    def test_mixed_block_keeps_balanced_multiline_ooc_together(self):
        for opening, closing in (("（", "）"), ("（（", "））"), ("((", "))")):
            with self.subTest(opening=opening):
                note = (f"{opening}场外备注\n我去接电话。\n"
                        '<海桐>的"侦查"检定结果为: D100=67/60 <失败>\n'
                        f"{closing}")
                source = f"20:58:17 <海桐>: 我查看记事本。\n{note}\n我继续翻页。\n"
                records = parse_log(source.encode())["messages"]
                self.assertEqual([(r["line"], r["kind"], r["text"]) for r in records],
                                 [(1, "story", "我查看记事本。"), (2, "ooc", note), (6, "story", "我继续翻页。")])
                self.assertFalse(records[1].get("checks"))

    def test_unclosed_openers_do_not_absorb_later_balanced_note(self):
        source = "20:58:17 <海桐>: 我查看记事本。\n（纸页歪斜\n（字迹潦草\n（等一下。）\n我继续翻页。\n"
        records = parse_log(source.encode())["messages"]
        self.assertEqual([(r["line"], r["kind"], r["text"]) for r in records],
                         [(1, "story", "我查看记事本。\n（纸页歪斜\n（字迹潦草"),
                          (4, "ooc", "（等一下。）"), (5, "story", "我继续翻页。")])

    def test_hidden_roll_and_attribute_reply_are_not_checks(self):
        source = (
            "20:58:17 <骰娘>: 准备就绪。\n"
            "20:58:18 <骰娘>: 暗骰结果如下。\nD100=20\n"
            "20:58:19 <骰娘>: <白杨>的属性变化: HP:12→11\n"
            "20:58:20 <骰娘>: <白杨>的侦查检定结果为: b1=12/60,\n(12[D100=62,奖励骰1]) <极难成功>\n"
        )
        result = parse_log(source.encode())
        records = result["messages"]
        self.assertEqual([r["kind"] for r in records], ["system", "dice_reply", "dice_reply", "dice"])
        self.assertEqual(result["quality"]["dice"], 1)
        self.assertEqual(records[-1]["checks"][0]["result"], "极难成功")


if __name__ == "__main__":
    unittest.main()
