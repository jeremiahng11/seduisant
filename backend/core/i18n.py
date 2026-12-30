"""Simplified Chinese for things the server writes itself: push notifications, the notification list, invoice and
payslip PDFs. The dictionary is the same one the screens use (core/zh.json = web/src/zh.json; a test keeps them in
step). Each person's language is User.language ("en" / "zh"), set from the EN | 中文 switch."""
import json
import os
import re
from functools import lru_cache

LANGS = ("en", "zh")


@lru_cache(maxsize=1)
def _lower():
    return {k.lower(): v for k, v in _dict().items()}


@lru_cache(maxsize=1)
def _dict():
    with open(os.path.join(os.path.dirname(__file__), "zh.json"), encoding="utf-8") as f:
        return json.load(f)


WEEKDAYS = {"Mon": "周一", "Tue": "周二", "Wed": "周三", "Thu": "周四", "Fri": "周五", "Sat": "周六", "Sun": "周日"}
MONTHS = {m: f"{i}月" for i, m in enumerate(["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1)}
LONG_MONTHS = {m: f"{i}月" for i, m in enumerate(["January", "February", "March", "April", "May", "June", "July", "August",
                                                   "September", "October", "November", "December"], 1)}

# Messages with names, amounts or dates in them. Groups are translated again where they're known phrases.
PATTERNS = [
    (r"^Pay (RM [\d,.]+) to keep your (.+) booking at (.+)$", "请支付 {0} 以保留您在 {2} 的 {1} 预约"),
    (r"^(RM [\d,.]+) for (\S+)\. Balance (RM [\d,.]+)\.$", "已收 {0}（{1}）。余额 {2}。"),
    (r"^(RM [\d,.]+) · (.+)\. Receipt (\S+)\.$", "{0} · {1}。收据 {2}。"),
    (r"^(\S+ [\d,.]+) to your (.+)$", "{0} 已退至您的{1}"),
    (r"^(\d{1,2}:\d{2}) at (.+)$", "{0} · {1}"),
    (r"^(RM [\d,.]+) by (.+) on (.+)\.$", "{0}，已于 {2} 以{1}支付。"),
    (r"^Your payslip for (\w+) (\d{4}) is ready$", "您 {1} 年 {0} 的工资单已备妥"),
    (r"^Salary for (\w+) (\d{4}) paid$", "{1} 年 {0} 的薪资已支付"),
    (r"^Leave approved$", "假期已批准"), (r"^Leave rejected$", "假期被拒绝"),
    (r"^(.+) cancelled$", "{0}已取消"),
    (r"^Next appointment in (\d+) min$", "{0} 分钟后有下一个预约"),
    (r"^Today: (\d+) appointments?$", "今天：{0} 个预约"),
    (r"^First at (\S+) · (.+)$", "第一个在 {0} · {1}"),
    (r"^Stand-in needed: (.+) is on leave$", "需要替班：{0} 正在休假"),
    (r"^PIN for (.+) today: (\d+)$", "{0} 今日 PIN：{1}"),
    (r"^PIN request · (.+)$", "PIN 申请 · {0}"),
    (r"^Blocked clock-in · (.+)$", "打卡被拦截 · {0}"),
    (r"^(.+) will take care of you$", "{0} 将为您服务"),
    (r"^(.+) recorded (.+) for you$", "{0} 为您记录了{1}"),
    (r"^(\S+) at (.+) · scanned by (.+)$", "{0} 于 {1} · 扫描人 {2}"),
    (r"^(.+) at (.+)$", "{0} · {1}"),
    (r"^(.+)–(.+) with (.+)\. (.+)$", "{0}–{1}，美容师 {2}。{3}"),
    (r"^(.+)–(.+) with (.+)$", "{0}–{1}，美容师 {2}"),
    (r"^(.+) · pay (RM [\d,.]+) at the outlet$", "{0} · 到店支付 {1}"),
    (r"^From now on, sign in with (\S+)\. Your password stays the same\. If you didn't ask for this, tell HQ\.$",
     "从现在起请使用 {0} 登录。密码不变。如非您本人申请，请告知总部。"),
    (r"^We couldn't apply your payment for (\S+) \((.+)\), so (RM [\d,.]+) is on its way back to you\.$",
     "我们无法将您的付款套用到 {0}（{1}），{2} 正在退回给您。"),
    (r"^(\d+) session\(s\) unlocked\.$", "{0} 次疗程已解锁。"),
    (r"^Unpaid leave \(([\d.]+) days?\)$", "无薪假（{0} 天）"),
    (r"^Lateness: time missed \((.+)\)$", "迟到：缺勤时间（{0}）"),
    (r"^Lateness \((\d+) days? × (.+)\)$", "迟到（{0} 天 × {1}）"),
    (r"^Attendance allowance not paid \((\d+) lates, limit (\d+)\)$", "全勤津贴未发放（迟到 {0} 次，上限 {1}）"),
    (r"^(\d+)h (\d+)m$", "{0} 小时 {1} 分"), (r"^(\d+) min$", "{0} 分钟"),
    (r"^(\d+(?:\.\d+)?) h credit$", "{0} 小时积分"),
]
_COMPILED = [(re.compile(p), t) for p, t in PATTERNS]


def _dates(s):
    s = re.sub(r"\b(Mon|Tue|Wed|Thu|Fri|Sat|Sun)\b", lambda m: WEEKDAYS[m.group(1)], s)
    s = re.sub(r"\b(\d{1,2}) (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\b", lambda m: f"{MONTHS[m.group(2)]}{int(m.group(1))}日", s)
    s = re.sub(r"\b(January|February|March|April|May|June|July|August|September|October|November|December)\b",
               lambda m: LONG_MONTHS[m.group(1)], s)
    return re.sub(r"\b(\d{1,2}:\d{2}) ?(AM|PM)\b", lambda m: ("上午" if m.group(2) == "AM" else "下午") + m.group(1), s)


def _one(s):
    d = _dict()
    if s in d:
        return d[s]
    if s.lower() in _lower():
        return _lower()[s.lower()]
    m = re.match(r"^(.*?)([:.…!?]+)$", s)
    if m and m.group(1) in d:
        return d[m.group(1)] + m.group(2).replace(":", "：").replace(".", "。")
    for rx, tpl in _COMPILED:
        m = rx.match(s)
        if m:
            return tpl.format(*[_part(g or "") for g in m.groups()])
    return None


def _part(p):
    return _one(p.strip()) or _dates(p)


def tr(text, lang="zh"):
    """The Chinese for a message, or the message unchanged (English, or nothing known)."""
    if lang != "zh" or not text:
        return text
    s = " ".join(str(text).split())
    hit = _one(s)
    if hit is not None:
        return _dates(hit)
    sentences = re.findall(r"[^.!?]+[.!?]+(?:\s|$)", s)
    if len(sentences) > 1 and "".join(sentences).strip() == s:
        parts = [_one(x.strip()) for x in sentences]
        if all(parts):
            return "".join(parts)
    if " · " in s:
        return " · ".join(_part(x) for x in s.split(" · "))
    return _dates(s)


def lang_of(user):
    return getattr(user, "language", "en") if user is not None else "en"
