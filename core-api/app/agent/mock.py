"""Mock Gemini for local testing (GEMINI_MOCK=1): canned, rule-based answers, no tokens used.

It stands in for `gemini.generate` and follows the same instructions the real model gets, so
every flow can be clicked through without a Gemini key:

- customer intake: asks for missing details, comments on photos with a severity line, and
  calls create_repair_ticket once it knows the problem, urgency and ZIP code (on SMS only
  after the customer replies OK; in the web app when the Create request button is pressed);
- the handyman assistant: a practical checklist, and short customer-message drafts;
- translation: echoes the text with a "(mock translation)" label.

Every reply starts with a [Mock AI] label so nobody mistakes it for real advice.
The safety rules (gas, fire, ...) run before this, exactly as with the real model.
"""

import re

from app.agent.gemini import FunctionCall, GeminiResult
from app.tickets.schema import TOOL_NAME

LABEL = {"en": "[Mock AI] ", "zh": "[模拟 AI] "}

CATEGORY_WORDS = [  # first match wins: specific appliances before plumbing words
    (
        "APPLIANCE",
        r"dishwasher|washer|dryer|fridge|refrigerator|oven|stove|microwave|garbage disposal"
        r"|冰箱|洗衣机|洗碗机|烤箱|微波炉",
    ),
    (
        "PLUMBING",
        r"leak|drip|sink|faucet|toilet|pipe|drain|clog|shower|tub|water heater|sewer"
        r"|漏|水管|马桶|水龙头|下水|堵",
    ),
    (
        "ELECTRICAL",
        r"outlet|socket|switch|breaker|wiring|electrical|light fixture|lights?\b|power"
        r"|插座|开关|电线|跳闸|灯",
    ),
    ("HVAC", r"\bac\b|a/c|air ?condition|furnace|thermostat|heating|cooling|heater|空调|暖气|供暖"),
    ("CARPENTRY", r"door|cabinet|drawer|shelf|shelves|deck|fence|stair|floorboard|门|柜|抽屉|楼梯"),
]
URGENCY_WORDS = [  # order matters: "not urgent" must win over "urgent"
    (
        "FLEXIBLE",
        r"flexible|this week|next week|whenever|no rush|not urgent|tomorrow|weekend"
        r"|不急|这周|下周|明天|周末",
    ),
    ("EMERGENCY", r"emergency|right now|immediately|紧急|马上"),
    ("SAME_DAY", r"today|tonight|same[- ]day|asap|as soon as possible|urgent|今天|今晚|尽快|急"),
]
YES = r"^\s*(ok|okay|yes|yep|sure|y|go ahead|please do|好|好的|可以|行)[.!！。]*\s*$"
BUTTON_TEXT = "create a repair request."
TIPS = {
    "PLUMBING": "if water is actively leaking, close the shut-off valve under the fixture",
    "ELECTRICAL": "don't touch anything that is warm, buzzing or sparking, and switch off that "
    "circuit at the breaker if it's safe to reach",
    "HVAC": "check the thermostat batteries and settings, and replace a dirty filter",
    "APPLIANCE": "unplug it before looking inside, and note any error code on the display",
    "CARPENTRY": "keep the area clear so nobody trips or gets pinched",
    "GENERAL": "a clear photo of the problem helps the handyman come prepared",
}
LABELS = {
    "PLUMBING": "plumbing",
    "ELECTRICAL": "electrical",
    "HVAC": "heating / cooling",
    "APPLIANCE": "appliance",
    "CARPENTRY": "carpentry",
    "GENERAL": "general repair",
}


# ---------- reading the request ----------
def _texts(content: dict) -> str:
    return " ".join(p.get("text", "") for p in content.get("parts", []) if "text" in p).strip()


def _has_image(content: dict) -> bool:
    return any("inline_data" in p for p in content.get("parts", []))


def _user_texts(contents) -> list[str]:
    """Every user message, split back into the separate messages that were merged."""
    out = []
    for c in contents:
        if c.get("role") == "user":
            out.extend(line.strip() for line in _texts(c).split("\n") if line.strip())
    return out


def _lang(note: str) -> str:
    return "zh" if "Simplified Chinese" in (note or "") else "en"


def _match(table, text: str) -> str | None:
    for value, pattern in table:
        if re.search(pattern, text, re.IGNORECASE):
            return value
    return None


def _zip(user_texts: list[str], note: str) -> str | None:
    for text in reversed(user_texts):
        found = re.findall(r"(?<!\d)\d{5}(?!\d)", text)
        if found:
            return found[-1]
    saved = re.search(r"saved home ZIP code is (\d{5})", note or "")
    return saved.group(1) if saved else None


def _summary(user_texts: list[str]) -> str | None:
    """The customer's own description: their first real messages, not 'OK' or a bare ZIP."""
    parts = []
    for text in user_texts:
        plain = text.replace("[photo attached]", "").strip()
        if (
            not plain
            or plain.lower() == BUTTON_TEXT
            or re.match(YES, plain, re.IGNORECASE)
            or re.fullmatch(r"\d{5}", plain)
        ):
            continue
        parts.append(plain)
        if len(" ".join(parts)) >= 10:
            break
    summary = " ".join(parts)[:300].strip()
    return summary if len(summary) >= 10 else None


def _details(contents, note: str) -> dict:
    texts = _user_texts(contents)
    everything = " ".join(texts)
    summary = _summary(texts)
    return {
        "category": _match(CATEGORY_WORDS, everything) or ("GENERAL" if summary else None),
        "issue_summary": summary,
        "urgency": _match(URGENCY_WORDS, everything),
        "location_zip": _zip(texts, note),
        "photo": "[photo attached]" in everything
        or any(_has_image(c) for c in contents if c.get("role") == "user"),
    }


# ---------- replies ----------
QUESTIONS = {
    "en": {
        "issue_summary": "What's the problem, in a sentence or two?",
        "location_zip": "What's the 5-digit ZIP code where the repair is?",
        "urgency": "How soon do you need someone: today, or is later this week fine?",
    },
    "zh": {
        "issue_summary": "请用一两句话描述一下问题。",
        "location_zip": "维修地点的5位邮编是多少？",
        "urgency": "您需要多快有人上门：今天，还是这周内都可以？",
    },
}


def _ask_missing(d: dict, lang: str) -> str:
    missing = [k for k in ("issue_summary", "urgency", "location_zip") if not d[k]][:2]
    asks = " ".join(QUESTIONS[lang][k] for k in missing)
    if lang == "zh":
        return LABEL[lang] + "我还需要一些信息才能创建维修请求。" + asks
    return LABEL[lang] + "I need a little more before I can create the request. " + asks


def _complete(d: dict) -> bool:
    return all(d[k] for k in ("category", "issue_summary", "urgency", "location_zip"))


def _ticket_call(d: dict) -> GeminiResult:
    args = {k: d[k] for k in ("category", "issue_summary", "urgency", "location_zip")}
    if d["photo"]:
        args["severity"] = "MEDIUM"
    return GeminiResult("", FunctionCall(TOOL_NAME, args))


def _intake(contents, tools, note: str) -> GeminiResult:
    lang = _lang(note)
    d = _details(contents, note)
    latest = contents[-1] if contents else {}
    latest_text = _texts(latest).split("\n")[-1].strip() if latest else ""
    category = d["category"] or "GENERAL"

    if "was already created" in note:
        number = re.search(r"#(\d+)", note)
        n = f" #{number.group(1)}" if number else ""
        if lang == "zh":
            return GeminiResult(
                LABEL[lang] + f"您的维修请求{n}已在处理中。有新进展时我们会通知您。"
            )
        return GeminiResult(
            LABEL[lang] + f"Your repair request{n} is in progress. We'll let you know as soon as "
            "a handyman picks it up. Anything else I can help with on it?"
        )

    if tools:  # allowed to create a ticket now
        if not _complete(d):
            return GeminiResult(_ask_missing(d, lang))
        sms = "texting by SMS" in note
        if sms and not re.match(YES, latest_text, re.IGNORECASE):
            if lang == "zh":
                return GeminiResult(
                    LABEL[lang] + f"总结：{d['issue_summary']}，邮编 {d['location_zip']}。"
                    "需要我为您创建维修请求吗？请回复 OK。"
                )
            return GeminiResult(
                LABEL[lang] + f"Summary: {d['issue_summary']} (ZIP {d['location_zip']}). "
                "Would you like me to create a repair request? Reply OK."
            )
        return _ticket_call(d)

    # Web chat before the Create request button: help with the problem only.
    if _has_image(latest):
        if lang == "zh":
            return GeminiResult(
                LABEL[lang] + "谢谢您的照片。看起来可能是需要处理的损坏。Severity: Medium"
                "（模拟评估，并非真实分析）。准备好后请点击“创建请求”。"
            )
        return GeminiResult(
            LABEL[lang] + f"Thanks for the photo. It looks like {LABELS[category]} damage that "
            "should be looked at soon. Severity: Medium (mock estimate, not a real analysis). "
            "Tap Create request when you're ready."
        )
    if lang == "zh":
        return GeminiResult(
            LABEL[lang]
            + "明白了。能告诉我问题具体在哪里、从什么时候开始的吗？准备好后请点击“创建请求”。"
        )
    return GeminiResult(
        LABEL[lang]
        + f"Got it, that sounds like a {LABELS[category]} issue. Tip: {TIPS[category]}. "
        "Where exactly is it, and when did it start? Tap Create request when you're ready."
    )


def _pro(contents, note: str) -> GeminiResult:
    lang = _lang(note)
    ask = _texts(contents[-1]) if contents else ""
    if "Write one short, friendly message from me to the customer" in ask:
        if lang == "zh":
            return GeminiResult("您好！感谢您的留言。请问什么时间方便我上门看一下？")
        return GeminiResult(
            "Hi! Thanks for your message about this job. What time would suit you for me to "
            "come and take a look?"
        )
    if lang == "zh":
        return GeminiResult(
            LABEL[lang] + "建议：1）到场后先确认问题；2）开工前关闭相关的水、电或气；"
            "3）带上常用工具和备件；4）完成后向客户说明处理情况。"
        )
    return GeminiResult(
        LABEL[lang] + "Suggested plan: 1) confirm the problem with the customer on arrival; "
        "2) isolate water, power or gas before starting; 3) bring your standard kit plus common "
        "parts for this job type; 4) test the fix and explain what you did before leaving."
    )


def _translate(contents, system: str) -> GeminiResult:
    text = _texts(contents[-1]) if contents else ""
    if "Simplified Chinese" in system:
        return GeminiResult(f"（模拟翻译）{text}")
    return GeminiResult(f"(mock translation) {text}")


def generate(
    contents: list[dict],
    tools: list[dict] | None = None,
    note: str = "",
    system: str | None = None,
) -> GeminiResult:
    """Same signature and result type as `gemini.generate`."""
    note = note or ""
    if system and system.startswith("You translate chat messages"):
        return _translate(contents, system)
    if system and system.startswith("You are Alche Home's assistant for handymen"):
        return _pro(contents, note)
    return _intake(contents, tools, note)
