"""Decode local transcript exports and retain stable source message references."""

import codecs
import re
import unicodedata
from collections import Counter


PARSER_VERSION = 8
OCCUPATIONS = ('报社记者','记者','医生','律师','教授','侦探','警察','学生','作家','护士','老师')
_DATE = r"\d{4}[-/]\d{1,2}[-/]\d{1,2}"
_CLOCK = r"(?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?"
_STAMP = rf"(?:{_DATE}[ T])?{_CLOCK}"
_ANGLE_SPEAKER = r"(?P<left><{1,3})(?P<speaker>[^<>]{1,80})(?P<right>>{1,3})"
_HEADER = re.compile(rf"^(?P<speaker>.{{1,120}}?)[ \t]*[（(](?P<account>[^()（）\r\n]{{1,90}})[）)][ \t]+(?P<time>{_DATE}[ T]{_CLOCK})$")
_DATE_HEADER = re.compile(rf"^(?P<time>{_DATE}[ T]{_CLOCK})\s+(?P<speaker>[^：:\[\]【】<>]{{1,80}})$")
_BRACKET_HEADER = re.compile(rf"^(?P<time>{_CLOCK})[ \t]+{_ANGLE_SPEAKER}[ \t]*[:：][ \t]*(?P<body>.*)$")
_TIME_PREFIX = re.compile(rf"^(?:\[(?P<bracket>{_STAMP})\]|(?P<plain>{_STAMP})(?=[ \t<]|$))[ \t]*")
_STARTS_LIKE_CLOCK = re.compile(r"^\d{1,2}:\d{2}(?:[: \t]|$)")
_ANGLE_TAGGED = re.compile(rf"^{_ANGLE_SPEAKER}[：: \t]*(?P<text>.*)$")
_UNTIMED_ANGLE_HEADER = re.compile(rf"^{_ANGLE_SPEAKER}[ \t]*[：:][ \t]*(?P<text>.*)$")
_TAGGED = re.compile(r"^(?:\[(?P<bracket>[^\[\]]{1,80})\]|【(?P<wide>[^【】]{1,80})】)[：: \t]*(?P<text>.*)$")
_INLINE = re.compile(r"^(?P<speaker>[^：:\[\]【】<>?？!！。=]{1,64})[：:][ \t]*(?P<text>.*)$")
_CHARACTER = re.compile(r"^(?P<player>[^（(]+)[（(]\s*(?:饰演|扮演|饰|角色[：:]?)\s*(?P<character>[^()（）]{1,50})[）)]$")
_DECLARATION = re.compile(r"^[（(\s]*(?:我(?:来|改为|依然|继续|仍然)?(?:扮演|饰演)|我的角色(?:是|叫))\s*(?P<name>[\w·\-]+(?: +[\w·\-]+)*)\s*(?=[，,。.!！；;）)\n]|$)")
_KEEPER = re.compile(r"^(?:kp|gm|守秘人|守密人|主持人)(?:$|\b|[\s【\[（(·—:_：])", re.I)
_PLAYER = re.compile(r"^(?:pl|pc|玩家|调查员)(?:$|\b|[\s【\[（(·—:_：])", re.I)
_DICE = re.compile(r"^(?:(?:海豹[骰核心]*|sealdice|骰[娘姬子]|塔骰|溯洄骰|koishi)(?:$|[\s【\[（(·—:_：])|[\w\-]{1,20}骰娘$)", re.I)
_COMMAND = re.compile(r"^[.。/](?![.。/])[a-zá]+", re.I)
_DICE_TARGET = r"(?:<{1,3}[^<>\n]{1,80}>{1,3}|「[^」\n]{1,80}」)"
_TARGETED_ST = re.compile(rf"^@(?P<target>{_DICE_TARGET}|[^@<>「」.。/\r\n]{{1,80}}?)[ \t]*[.。/]st(?=[ \t])", re.I)
_DICE_SENDER = rf"(?:由{_DICE_TARGET}代骰[：:][ \t]*)?对?"
_DICE_REPLY = re.compile(
    rf"^[ \t]*{_DICE_SENDER}{_DICE_TARGET}[ \t]*"
    r"(?:(?:在.+?进行|正(?:在)?进行|的)?[^：:\n]{0,48}检定(?:结果为)?|掷出了?|的(?:属性(?:发生)?变化|个人属性为|[^：:\n]{0,16}属性录入完成|七版COC人物作成))"
    r"|^对抗检定[：:]\s*[^\n]*属性值[：:]",
    re.I,
)
_HIDDEN_ROLL = re.compile(r"暗骰[\s\S]*\bD\d{1,4}\s*=", re.I)
_CHECK_REPORT = re.compile(
    rf"^[ \t]*{_DICE_SENDER}(?P<actor>{_DICE_TARGET})[ \t]*(?:的)?[ \t]*"
    r"(?P<skill>[^：:\n]{1,48}?)检定(?:结果为)?[：:][ \t\r\n]*"
    r"(?:D100|[BP]\d{1,2})\s*=\s*(?P<roll>\d{1,3})\s*/\s*(?P<target>\d{1,3})(?!\d)"
    r"[\s,，]*(?:\([^)]{1,120}\)[ \t]*)?(?P<result_angle><)?[ \t]*"
    r"(?P<result>大成功|大失败|极难成功|困难成功|普通成功|成功|失败)"
    r"(?(result_angle)[ \t]*>|(?=$|[ \t\n\r,，。.!！；;()（）]))",
    re.I | re.M,
)
_OOC = re.compile(r"^(?:\[\s*(?:ooc|场外)\s*\]|【\s*(?:ooc|场外)\s*】|(?:ooc|场外)[：:]|\(\(|（（|[（)][ \t]+|）)", re.I)
_CHAT_ATTACHMENT = re.compile(r"^(?:\[(?:图片|表情|动画表情|语音|视频|文件|贴图|CQ:[^\]\n]+)\]|【(?:图片|表情|动画表情|语音|视频|文件|贴图)】)$", re.I)
_DICE_PARENTHETICAL = re.compile(r"^[（(][ \t]*(?:(?:\d+[ \t]*\[[ \t]*)?[dbp]\d{1,4}[ \t]*=|(?:扣除|增加|减少)[ \t]*[+\-−]?\d+[ \t]*=)", re.I)
_PAREN_TOKEN = re.compile(r"[()（）]")
_PLAYER_ACTION = re.compile(r"^[#＃][ \t]*[^#＃\s]")
_KEEPER_NARRATION = re.compile(
    r"^(?:[\w·]{1,12}[，,][ \t]*)?你(?:们)?(?:眼前|看到|能看到|听到|注意到|发现|感觉到|意识到|此时)"
)
_THIRD_PERSON_NARRATION = re.compile(
    r"^(?:调查员(?:们)?(?:准时|来到|看到|听到|发现|注意到|如约|将会)|"
    r"[一二三四五六七八九十\d]+\s*位(?:同学|调查员)|"
    r"(?:教授|老师|店员|警察|老板|管家)(?:说|答道|问道)[：:\s]*[“\"「])"
)
_DIRECTED_SPEECH = re.compile(r"^@(?:<{1,3}([^<>]+)>{1,3}|([^\s@<>，,：:]{1,80}))(?=[\s@，,：:]|$)")
_CORE_SKILLS = r"(?:侦查|聆听|心理学|幸运|灵感|意志|敏捷|力量|体质|说服|魅惑|话术|欺骗|图书馆(?:使用)?|急救|医学|理智|SAN)"
_CHECK_REQUEST = re.compile(rf"^(?:(?:过|来个|请过|做个)\s*)?(?:普通|困难|极难)?\s*{_CORE_SKILLS}"
                            r"(?=\s|[。！!，,、]|检定|$)", re.I)

_STAT = r"(?<![A-Za-z])(?<!魔法)(?:理智(?:值)?|生命(?:值)?|SAN(?:值)?|HP(?:值)?)"
_NOW = r"(?:(?:当前|现在)\s*)?"
_END_NUM = r"(?![\d./dD+*])"
_TRANSITION = re.compile(rf"{_NOW}[“\"‘']?(?P<stat>{_STAT})[”\"’']?(?:\s*变化)?\s*[:：\[ ]*(?:从|由)?\s*(?P<before>-?\d{{1,4}})\s*(?:->|→|➯|变为|降至|升至|改为|到|=>|⟶)\s*(?P<after>-?\d{{1,4}}){_END_NUM}", re.I)
_LOSS_WORDS = {"减少", "损失", "失去", "扣除", "扣掉", "降低", "下降", "损耗"}
_CHANGE = re.compile(rf"(?P<stat>{_STAT})\s*(?:[:：]\s*)?(?P<sign>[+−-]|减少|损失|失去|扣除|扣掉|降低|下降|损耗|增加|回复|恢复|上升|获得)\s*(?:了\s*)?(?P<amount>\d{{1,4}}){_END_NUM}(?:\s*点)?", re.I)
_INVERTED_CHANGE = re.compile(rf"(?P<sign>失去|损失|扣除|扣掉|恢复|回复|获得)\s*(?:了\s*)?(?P<amount>\d{{1,4}}){_END_NUM}\s*(?:点\s*)?(?P<stat>{_STAT})", re.I)
_CURRENT = re.compile(rf"{_NOW}(?P<stat>{_STAT})\s*(?:减少至|降至|升至|剩余|剩下|为|等于|是|[:：=])\s*(?P<value>\d{{1,4}})(?:\s*/\s*(?P<max>\d{{1,4}}))?{_END_NUM}", re.I)
_NAMED_TARGET = re.compile(r"^(?P<name>[\w·]{1,28}?)\s*的\s*$", re.UNICODE)
_BRACED_TARGET = re.compile(rf"^[ \t]*@?{_DICE_SENDER}(?P<target>{_DICE_TARGET})")
_UNCERTAIN = re.compile(r"可能|好像|大概|也许|(?:没有|不用|不会|不必|没|别)\s*(?:减少|扣除|损失|扣掉|失去|降低|下降|恢复)|如果|假如|要不要|[？?]")
_CARD_VALUE = re.compile(r"(?:^|(?<=\s))(?P<label>[\u3400-\u9fff]{1,20}|SAN|HP|MP)\s*[:：]\s*(?P<value>\d{1,4})(?:\s*/\s*(?P<max>\d{1,4}))?(?=\s|[,，]|$)", re.I)
_CARD_CORE = {"力量", "敏捷", "体质", "体型", "外貌", "智力", "意志", "教育"}
_CARD_RESOURCES = {"理智", "理智值", "生命", "生命值", "魔法", "魔法值", "护甲", "SAN", "HP", "MP"}
_FORMATS_TEXT = "支持 SealDice 整块导出、QQ 原生导出和时间戳尖括号格式。"


def decode_log(data):
    encodings = ["utf-8", "gb18030", "big5"]
    if data.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        encodings.insert(0, "utf-32")
    elif data.startswith(codecs.BOM_UTF8):
        encodings.insert(0, "utf-8-sig")
    elif data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        encodings.insert(0, "utf-16")
    elif len(data) % 2 == 0 and data:
        prefix = data[:1024]
        if prefix[1::2].count(0) > len(prefix) / 8 and not prefix[::2].count(0):
            encodings.insert(0, "utf-16-le")
        elif prefix[::2].count(0) > len(prefix) / 8 and not prefix[1::2].count(0):
            encodings.insert(0, "utf-16-be")
    for encoding in encodings:
        try:
            decoded = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        if not any(ord(char) < 32 and char not in "\r\n\t\f" for char in decoded):
            return decoded, encoding, []
    return data.decode("utf-8", errors="replace"), "utf-8 (替换无效字节)", ["存在无法确定的编码或控制字符。原始文件已保留，可检查替换字符附近的内容。"]


def _identity(name):
    character = _CHARACTER.fullmatch(name)
    if character:
        return character["player"].strip(), "player", character["character"].strip()
    normalized = unicodedata.normalize("NFKC", name).strip()
    normalized = normalized.lstrip("[【<")
    if _KEEPER.match(normalized):
        return name, "keeper", ""
    if _DICE.match(normalized):
        return name, "dice", ""
    if _PLAYER.match(normalized):
        return name, "player", ""
    return name, "unknown", ""


def _changes(body, character, checks=()):
    normalized = unicodedata.normalize("NFKC", body)
    if "七版COC人物作成" in normalized.upper():
        return []
    bot_target = _BRACED_TARGET.match(normalized)
    command = _TARGETED_ST.match(normalized)
    owners = {receipt["character"] for receipt in checks if receipt["character"]}
    if command or (bot_target and len(owners) <= 1):
        character = (command or bot_target)["target"].strip("<>「」 ")
    elif not character and len(owners) == 1:
        character = next(iter(owners))

    changes = []
    latest = {}
    patterns = (_TRANSITION, _CHANGE, _INVERTED_CHANGE, _CURRENT)
    for clause in re.split(r"[。！!；;\n]|[,，](?!\d)", normalized):
        clause = clause.strip()
        if _UNCERTAIN.search(clause):
            continue
        matches = sorted((match.start(), rank, match) for rank, pattern in enumerate(patterns) for match in pattern.finditer(clause))
        previous_end = 0
        for start, _, match in matches:
            if start < previous_end:
                continue
            stat = match["stat"].lower()
            field = "san" if stat.startswith(("san", "理智")) else "hp"
            named = _NAMED_TARGET.match(clause[previous_end:start].strip())
            previous_end = match.end()
            target = named["name"] if named else character
            key = (field, target)
            if not target:
                known = [item for item in latest if item[0] == field and item[1]]
                if len(known) == 1:
                    key = known[0]
            values = match.groupdict()
            change = {"type": key[0], "delta": None, "value": None, "character": key[1]}
            if "before" in values:
                change["delta"] = int(values["after"]) - int(values["before"])
                change["value"] = int(values["after"])
            elif "amount" in values:
                negative = values["sign"] in _LOSS_WORDS or values["sign"] in ("-", "−")
                change["delta"] = -int(values["amount"]) if negative else int(values["amount"])
            else:
                if not key[1]:
                    continue
                change["value"] = int(values["value"])
                if values["max"] is not None:
                    change["max"] = int(values["max"])
                prior = latest.get(key)
                if prior and prior["value"] is None:
                    prior["value"] = change["value"]
                    if "max" in change:
                        prior["max"] = change["max"]
                    continue
            latest[key] = change
            changes.append(change)
    return changes


def _parenthetical_end(body):
    if not body.startswith(("(", "（")):
        return None
    depth = 0
    for position, char in enumerate(body):
        if char in "(（":
            depth += 1
        elif char in ")）":
            depth -= 1
            if not depth:
                return position
    return None


def _explicit_ooc(body):
    if _DICE_PARENTHETICAL.match(body):
        return False
    end = _parenthetical_end(body)
    return end == len(body) - 1 if end is not None else bool(_OOC.match(body))


def _is_ooc(body):
    return _explicit_ooc(body) or bool(_CHAT_ATTACHMENT.fullmatch(body))


def _skill_name(raw):
    skill = raw.strip()
    if skill != "成长":
        skill = skill.removesuffix("成长")
    return skill.strip(" \t\"'“”‘’「」『』")


def _checks(body):
    return [{"character": match["actor"].strip("<>「」 "),
             "skill": _skill_name(match["skill"]),
             "roll": int(match["roll"]), "target": int(match["target"]), "result": match["result"]}
            for match in _CHECK_REPORT.finditer(unicodedata.normalize("NFKC", body))]


def _character_card(body, character):
    normalized = unicodedata.normalize("NFKC", body)
    values = {}
    for match in _CARD_VALUE.finditer(normalized):
        label = match["label"].upper()
        val = int(match["value"])
        values[label] = {"value": val, "max": int(match["max"])} if match["max"] is not None else val
    if len(_CARD_CORE.intersection(values)) < 4 and len(_CARD_RESOURCES.intersection(values)) < 3:
        return None
    target = _BRACED_TARGET.match(normalized)
    if target and _DICE_REPLY.match(normalized):
        character = target["target"].strip("<>「」 ")
    return {"character": character, "values": values}


def _message(line, text, name="", time="", angle_depth=0):
    speaker, role, character = _identity(name)
    body = text.strip()
    ooc = _explicit_ooc(body) or (role != "dice" and _CHAT_ATTACHMENT.fullmatch(body))
    checks = [] if ooc else _checks(body)
    if ooc:
        kind = "ooc"
    elif _COMMAND.match(body) or _TARGETED_ST.match(unicodedata.normalize("NFKC", body)):
        kind = "dice_command"
    elif checks or _DICE_REPLY.match(body):
        role = "dice" if role == "unknown" else role
        kind = "dice" if checks else "dice_reply"
    elif role == "dice":
        kind = "dice_reply" if _HIDDEN_ROLL.search(body) else "system"
    else:
        kind = "story" if speaker and body else "unknown"
    record = {"line": line, "speaker": speaker, "role": role, "kind": kind, "text": text, "time": time}
    if angle_depth == 1:
        record["_player_hint"] = True
    declaration = _DECLARATION.match(body)
    if speaker and role in ("player", "unknown") and declaration and len(declaration["name"]) <= 50:
        character = declaration["name"]
        record["role"] = "player"
        if kind == "ooc":
            record["setup"] = True
    if character:
        record["character"] = character
    if checks:
        record["checks"] = checks
    return record


def _inline(line):
    normalized = line.strip()
    stamp = _TIME_PREFIX.match(normalized)
    body = normalized[stamp.end():] if stamp else normalized
    time = (stamp["bracket"] or stamp["plain"]) if stamp else ""
    if _DICE_REPLY.match(body) or _TARGETED_ST.match(unicodedata.normalize("NFKC", body)):
        return "", body, time, 0
    angle = _ANGLE_TAGGED.fullmatch(body)
    if angle and len(angle["left"]) == len(angle["right"]):
        return angle["speaker"].strip(), angle["text"], time, len(angle["left"])
    tagged = _TAGGED.fullmatch(body)
    plain = _INLINE.fullmatch(body)
    if tagged and tagged["text"].strip() and not _is_ooc(body):
        return (tagged["bracket"] or tagged["wide"]).strip(), tagged["text"], time, 0
    if (plain and plain["text"].strip() and not _STARTS_LIKE_CLOCK.match(body)
            and not body.lower().startswith(("http:", "https:")) and not _is_ooc(body)):
        return plain["speaker"].strip(), plain["text"], time, 0
    return "", body if stamp else line, time, 0


def _ooc_spans(body_lines):
    # Scan each delimiter once. Only line-leading openers can start a note.
    depth = 0
    pending = []
    ends = {}
    stripped_lines = [line.strip() for line in body_lines]
    for index, line in enumerate(stripped_lines):
        for token in _PAREN_TOKEN.finditer(line):
            if token[0] in "(（":
                if token.start() == 0 and not _DICE_PARENTHETICAL.match(line):
                    pending.append((depth, index))
                depth += 1
            elif depth:
                depth -= 1
                if pending and pending[-1][0] == depth:
                    _, start = pending.pop()
                    ends[start] = index + 1 if token.end() == len(line) else None
    spans = []
    previous_end = 0
    for index, line in enumerate(stripped_lines):
        if index < previous_end:
            continue
        end = ends.get(index)
        if index not in ends and _explicit_ooc(line):
            end = index + 1
        if end is not None:
            spans.append((index, end))
            previous_end = end
    return spans


def _fragments(body_lines, header_line, first_body_line):
    notes = _ooc_spans(body_lines)
    if not notes:
        return [(header_line, "\n".join(body_lines))]
    result = []
    start = 0
    for note_start, note_end in [*notes, (len(body_lines), len(body_lines))]:
        content = body_lines[start:note_start]
        while content and not content[-1].strip():
            content.pop()
        first = next((index for index, line in enumerate(content) if line.strip()), None)
        if first is not None:
            line_number = first_body_line + start + first
            result.append((line_number, "\n".join(content[first:])))
        if note_end > note_start:
            result.append((first_body_line + note_start, "\n".join(body_lines[note_start:note_end])))
        start = note_end
    return result


def _block_messages(lines, headers):
    messages = [_message(line_number, line) for line_number, line in enumerate(lines[:headers[0][0]], 1) if line.strip()]
    ends = [index for index, _ in headers[1:]] + [len(lines)]
    for (index, header), end in zip(headers, ends):
        body_lines = lines[index + 1:end]
        first_body_line = index + 2
        depth = len(header["left"]) if header.re is _BRACKET_HEADER else 0
        if header.re is _BRACKET_HEADER and header["body"]:
            body_lines.insert(0, header["body"])
            first_body_line = index + 1
        while body_lines and not body_lines[-1].strip():
            body_lines.pop()
        messages.extend(_message(line, text, header["speaker"].strip(), header["time"], depth)
                        for line, text in _fragments(body_lines, index + 1, first_body_line))
    return messages


def _inline_messages(lines):
    records = [(index, _inline(line)) for index, line in enumerate(lines) if line.strip()]
    angle_starts = {}
    for index, _ in records:
        match = _UNTIMED_ANGLE_HEADER.fullmatch(lines[index].strip())
        if match and len(match["left"]) == len(match["right"]):
            angle_starts[index] = (match["speaker"].strip(), match["text"], "", len(match["left"]))
    if not angle_starts:
        return [_message(index + 1, text, name, time, depth) for index, (name, text, time, depth) in records], {
            index for index, (name, _, _, _) in records if name
        }

    first = next(iter(angle_starts))
    angle_names = {name for name, _, _, _ in angle_starts.values()}
    messages = []
    headers = []
    for index, (name, text, time, depth) in records:
        if index < first:
            messages.append(_message(index + 1, text, name, time, depth))
        elif index in angle_starts:
            headers.append((index, angle_starts[index]))
        elif (time or (name and not depth and (name in angle_names or _identity(name)[1] != "unknown"))
              or (not name and (_DICE_REPLY.match(text) or _COMMAND.match(text.strip())
                                or _CHAT_ATTACHMENT.fullmatch(text.strip())
                                or _TARGETED_ST.match(unicodedata.normalize("NFKC", text))))):
            headers.append((index, (name, text, time, depth)))

    ends = [index for index, _ in headers[1:]] + [len(lines)]
    for (index, (name, text, time, depth)), end in zip(headers, ends):
        body_lines = [text, *lines[index + 1:end]]
        while body_lines and not body_lines[-1].strip():
            body_lines.pop()
        if body_lines and not text:
            body_lines.pop(0)
        for line, body in _fragments(body_lines, index + 1, index + (1 if text else 2)):
            record = (_message(line, body) if line > index + 1 and _is_ooc(body.strip())
                      else _message(line, body, name, time, depth))
            if line > index + 1 or '\n' in body or (not text and body):
                record["inline_header_lines"] = int(line == index + 1 and bool(text.strip()))
            messages.append(record)
    starts = {index for index, (name, _, _, _) in headers if name}
    starts.update(index for index, (name, _, _, _) in records if index < first and name)
    return messages, starts


def _speaker_roles(messages, speakers, format_name):
    keepers = {record["speaker"] for record in messages if record["role"] == "keeper"}
    players = {record["speaker"] for record in messages if record["role"] == "player"}
    single_angle = {record["speaker"] for record in messages if record.pop("_player_hint", False)} - {""}
    dice_roles = Counter(record["speaker"] for record in messages if record["role"] == "dice" and record["speaker"])
    bots = {speaker for speaker, count in dice_roles.items()
            if count >= 2 and count * 2 > speakers[speaker] and speaker not in keepers | players}
    if format_name in ("angle", "qq", "inline"):
        actions, narration, third_person, directs, requests = (Counter() for _ in range(5))
        long_narration = Counter()
        participants = {unicodedata.normalize("NFKC", speaker).casefold() for speaker in speakers if speaker}
        for record in messages:
            speaker = record["speaker"]
            if not speaker or record["kind"] != "story" or speaker in bots:
                continue
            body = record["text"].lstrip()
            if len(body)>=100 and re.search('你们|你发现|你看|你在|调查员|你开始|你得知',body):
                long_narration[speaker]+=1
            if _PLAYER_ACTION.match(body):
                actions[speaker] += 1
            if _KEEPER_NARRATION.match(body):
                narration[speaker] += 1
            if _THIRD_PERSON_NARRATION.match(body):
                third_person[speaker] += 1
            normalized = unicodedata.normalize("NFKC", body)
            target = _DIRECTED_SPEECH.match(normalized)
            if target and (target[1] or target[2]).casefold() in participants:
                directs[speaker] += 1
                normalized = normalized[target.end():].lstrip(" ,:")
            if _CHECK_REQUEST.match(normalized):
                requests[speaker] += 1
        for speaker in speakers.keys() - keepers - players - bots:
            # Directing other known speakers and calling for checks corroborate narration.
            if (speaker and speaker not in single_angle and requests[speaker]>=5
                    and long_narration[speaker]>=4 and actions[speaker]*10<speakers[speaker]):
                keepers.add(speaker)
            elif (not actions[speaker] and (
                    (third_person[speaker] >= 2 and (directs[speaker] >= 2 or requests[speaker] >= 2))
                    or (directs[speaker] >= 3 and requests[speaker] >= 2))):
                keepers.add(speaker)
            elif format_name == "angle" and actions[speaker] >= 2 and actions[speaker] > narration[speaker]:
                players.add(speaker)
            elif format_name == "angle" and narration[speaker] >= 2 and narration[speaker] > actions[speaker]:
                keepers.add(speaker)
    players.update(single_angle - keepers - bots)
    return keepers, players, bots


def parse_log(data: bytes, *, after_line: int = 0) -> dict:
    """Recognize SealDice/QQ transcript blocks plus common readable chat formats."""
    decoded, encoding, warnings = decode_log(data)
    lines = decoded.splitlines()
    headers = []
    angle_headers = 0
    for index, line in enumerate(lines):
        stripped = line.strip()
        angle = _BRACKET_HEADER.fullmatch(stripped)
        if angle and len(angle["left"]) == len(angle["right"]):
            headers.append((index, angle))
            angle_headers += 1
            continue
        header = _HEADER.fullmatch(stripped) or _DATE_HEADER.fullmatch(stripped)
        if header:
            headers.append((index, header))
    if headers:
        messages = _block_messages(lines, headers)
        format_name = "angle" if angle_headers >= len(headers) - angle_headers else "qq"
    else:
        messages, inline_starts = _inline_messages(lines)
        format_name = "inline" if any(item["speaker"] for item in messages) else "unknown"

    speakers = Counter(item["speaker"] for item in messages if item["speaker"])
    keepers, players, bots = _speaker_roles(messages, speakers, format_name)
    active_characters = {}
    signed = {}
    for record in messages:
        if match := re.match(r'^([\w·-]{1,50})说[：:]?[“「"]', record['text'].strip()):
            signed.setdefault(record['speaker'],set()).add(match[1])
    for record in messages:
        speaker = record["speaker"]
        body = record["text"].strip()
        if speaker in bots:
            record["role"] = "dice"
            if record["kind"] in ("story", "unknown"):
                record["kind"] = "dice_reply" if _HIDDEN_ROLL.search(body) else "system"
        elif record["role"] == "unknown":
            if speaker in players:
                record["role"] = "player"
            elif speaker in keepers:
                record["role"] = "keeper"
        if record["role"] == "player":
            if record.get('character') and re.match(r'^我(?:依然|继续|仍然)(?:扮演|饰演)',body):
                matched=[n for n in signed.get(speaker,()) if record['character'].endswith(n)
                         and record['character'][:-len(n)] in OCCUPATIONS]
                if len(matched)==1:
                    record['character']=matched[0]
            if record.get("character"):
                active_characters[speaker] = record["character"]
            elif speaker in active_characters:
                record["character"] = active_characters[speaker]
        if record["kind"] in ("story", "dice", "dice_reply") or (
            record["kind"] in ("system", "dice_command") and
            (_BRACED_TARGET.match(unicodedata.normalize("NFKC", body))
             or _TARGETED_ST.match(unicodedata.normalize("NFKC", body)))
        ):
            character = record.get("character", "")
            card = _character_card(body, character)
            if card:
                record["character_card"] = card
                if not card["character"] and record["kind"] == "story":
                    record["kind"] = "ooc"
            changes = _changes(body, character, record.get("checks", ()))
            if changes:
                record["changes"] = changes

    skipped = 0
    if after_line:
        first_new = next((index for index in range(after_line, len(lines)) if lines[index].strip()), None)
        if first_new is not None:
            starts_message = (any(index == first_new for index, _ in headers) if headers else first_new in inline_starts)
            if starts_message:
                split = next((index for index, record in enumerate(messages) if record["line"] > after_line), 0)
                if split and any(record["speaker"] for record in messages[:split]):
                    skipped = split
                    messages = messages[split:]
                    speakers = Counter(item["speaker"] for item in messages if item["speaker"])
    for message_id, record in enumerate(messages, 1):
        record["id"] = message_id
    unmatched = sum(not record["speaker"] for record in messages)
    if format_name == "unknown" and messages:
        warnings.append(f"未识别出支持的日志表头，{unmatched} 条非空原文缺少发言人。"
                        f"{_FORMATS_TEXT} 可下载原文件核对。")
    elif unmatched:
        warnings.append(f"{unmatched} 条原文未识别出发言人。若缺少的是正式发言，请检查日志表头。"
                        f"{_FORMATS_TEXT} 可下载原文件核对。")
    if not messages:
        warnings.append("日志没有可供分析的消息。")
    kinds = Counter(record["kind"] for record in messages)
    quality = {"format": format_name, "speakers": len(speakers), "messages": len(messages), "dice": kinds["dice"],
               "checks": sum(len(record.get("checks", [])) for record in messages), "ooc": kinds["ooc"], "unmatched": unmatched}
    result = {"encoding": encoding, "messages": messages, "warnings": warnings, "quality": quality}
    if skipped:
        result["skipped_messages"] = skipped
    return result
