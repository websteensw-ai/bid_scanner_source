"""서버 검증 V1~V8 (가이드 v4.0 「한 턴의 처리 순서」). 검사를 통과하지 못한 문장은 학생에게 가지 않는다.

V1 인용 일치 · V2 물음 하나 · V3 길이 · V4 금지 표현 · V5 평가어 · V6 정답 누설 · V7 공개 순서 · V8 되풀이
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

from src.arche.content import Common, Session

_NON = re.compile(r"[^0-9A-Za-z가-힣]")
_SENT = re.compile(r"(?<=[.!?。])\s+|\n+")
_Q_END = re.compile(r"(까요|나요|는가요|습니까|을까|는가|인가)\s*[.…]?$")
_LABEL = re.compile(r"\((가|나|다|라|마)\)")
_BOUND = {"수", "것", "때", "줄", "데", "적", "만큼", "뿐", "거", "게", "없는", "있는", "하면", "해서"}
_TRIM = " .,!?…'\"‘’“”()[]·:;~-"


def norm(s: str) -> str:
    return _NON.sub("", s or "")


def words(s: str) -> list[str]:
    return [w for w in re.split(r"\s+", (s or "").strip()) if w]


def bigrams(s: str) -> set[str]:
    n = norm(s)
    return {n[i:i + 2] for i in range(len(n) - 1)}


def sentences(s: str) -> list[str]:
    return [x.strip() for x in _SENT.split(s or "") if x.strip()]


_JOSA = re.compile(r"'([^'\n]+)'(이라고|라고|이라면|라면|이에요|예요|이|가|은|는|을|를|과|와|으로|로)(?=[\s,.?!]|$)")
_PAIR = {"이": ("이", "가"), "가": ("이", "가"), "은": ("은", "는"), "는": ("은", "는"), "을": ("을", "를"),
         "를": ("을", "를"), "과": ("과", "와"), "와": ("과", "와"), "으로": ("으로", "로"), "로": ("으로", "로"),
         "이라고": ("이라고", "라고"), "라고": ("이라고", "라고"), "이라면": ("이라면", "라면"), "라면": ("이라면", "라면"), "이에요": ("이에요", "예요"), "예요": ("이에요", "예요")}


def fix_josa(text: str) -> str:
    """인용 구절 뒤 조사를 받침에 맞춘다: '노력한 만큼'이 / '실적대로'가."""
    def rep(m):
        q, j = m.group(1), m.group(2)
        last = _hangul(q)[-1:]
        if not last or q.rstrip()[-1:] not in "?!.…" + last:
            return m.group(0)
        if not ("가" <= last <= "힣"):
            return m.group(0)
        jong = (ord(last) - 0xAC00) % 28
        with_b, without = _PAIR[j]
        if j in ("으로", "로"):
            pick = without if jong in (0, 8) else with_b      # ㄹ 받침은 '로'
        else:
            pick = with_b if jong else without
        return f"'{q}'{pick}"
    return _JOSA.sub(rep, text or "")


def question_count(text: str) -> int:
    n = text.count("?") + text.count("？")
    for sent in sentences(text):
        if not sent.endswith(("?", "？")) and _Q_END.search(sent):
            n += 1
    return n


def similar(a: str, b: str) -> float:
    a, b = norm(a), norm(b)
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def quote_ok(quote: str, sources: list[str], min_words: int = 2) -> bool:
    q = norm(quote)
    return bool(q) and len(words(quote)) >= min_words and any(q in norm(s) for s in sources if s)


_NATURAL = re.compile(r"(다|요|죠|까|서|고|면|지만|데|며|도|야|지|네|게|듯|든지|든가)$")


def _hangul(w: str) -> str:
    return re.sub(r"[^가-힣]", "", w)


def pick_quote(text: str, keywords: list[str] | None = None, max_words: int = 5, whole: bool = False) -> str:
    """학생 글에서 두 어절 이상을 원문 그대로 고른다. 화두와 닿는 낱말이 든 마디를 먼저 보고,
    인용이 '…것이', '…아닐'처럼 말 중간에서 끊기지 않게 자연스러운 끝(…다, …요, …서, …면 등)에서 자른다.
    whole=True 이면 쉼표에서 나누지 않고 문장 끝 서술어를 우선한다(판·종합 인용)."""
    keywords = [k for k in (keywords or []) if k]
    segs = []
    for sent in sentences(text) or [text]:
        parts = [sent] if whole else re.split(r"[,，]", sent)
        segs += [x.strip(_TRIM) for x in parts]
    segs = [x for x in segs if len(words(x)) >= 2]
    if not segs:
        ws = words(text)
        return " ".join(ws[:max_words]).strip(_TRIM) if len(ws) >= 2 else ""

    def cut(seg: str) -> str:
        ws = words(seg)
        n = len(ws)
        if n <= max_words + 3:
            return seg
        best, best_score = None, None
        for a in range(n - 1):
            if _hangul(ws[a]) in _BOUND:
                continue
            for e in range(a + 2, min(n, a + max_words + (4 if whole else 1)) + 1):
                last = _hangul(ws[e - 1])
                if e < n and (_hangul(ws[e]) in _BOUND or not _NATURAL.search(last) or last in _BOUND):
                    continue
                win = " ".join(ws[a:e])
                score = (10 if any(k in win for k in keywords) else 0) + (3 if e == n else 0)
                score += (20 if whole and e == n else 0) - abs((e - a) - max_words) * (0.3 if whole else 0.5)
                clause = a == 0 or bool(_NATURAL.search(_hangul(ws[a - 1]))) or ws[a - 1].endswith(",")
                score += 2 if clause else 0
                if best_score is None or score > best_score:
                    best, best_score = (a, e), score
        if best is None:
            return " ".join(ws[n - max_words:]).strip(_TRIM)
        return " ".join(ws[best[0]:best[1]]).strip(_TRIM)

    for seg in segs:
        if any(k in seg for k in keywords):
            return cut(seg)
    return cut(segs[-1] if whole else segs[0])


class Verdict:
    def __init__(self):
        self.failed: list[str] = []
        self.reasons: list[str] = []

    def fail(self, code: str, why: str) -> None:
        self.failed.append(code)
        self.reasons.append(f"{code}: {why}")

    @property
    def ok(self) -> bool:
        return not self.failed


def validate(text: str, *, quote: str, quote_sources: list[str], stage: str, sess: Session, com: Common,
             student_texts: list[str], recent_ai: list[str], tool: str = "", prev_tool: str = "",
             max_len: int | None = None, questions: int = 1, check_quote: bool = True) -> Verdict:
    v = Verdict()
    cfg = com.config
    t = (text or "").strip()
    student_all = norm(" ".join(student_texts))
    # V1 인용 일치 — 학생 원문(또는 허용된 저장 판)에 있고, 출력에도 들어 있어야 한다
    if check_quote:
        if not quote_ok(quote, quote_sources, cfg.get("min_quote_words", 2)):
            v.fail("V1", "인용 구절이 학생 원문에 없거나 두 어절이 안 됨")
        elif norm(quote) not in norm(t):
            v.fail("V1", "인용 구절이 문장에 그대로 들어 있지 않음")
    # V2 물음 하나
    qc = question_count(t)
    if qc != questions:
        v.fail("V2", f"물음이 {qc}개(정확히 {questions}개여야 함)")
    # V3 길이
    lim = max_len or cfg.get("max_len", 180)
    if len(t) > lim:
        v.fail("V3", f"{len(t)}자(상한 {lim}자)")
    # V4 금지 표현 + 회차 금지 용어(학생이 먼저 쓴 말은 허용)
    for pat in com.forbidden:
        if re.search(pat, t):
            v.fail("V4", f"금지 표현 '{pat}'")
            break
    for term in sess.pack.forbid_terms:
        if term in t and norm(term) not in student_all:
            v.fail("V4", f"학생이 먼저 쓰지 않은 용어 '{term}'")
            break
    # V5 평가어(이름 붙이기 문형은 예외)
    for sent in sentences(t):
        if any(m in sent for m in com.naming_markers):
            continue
        bad = next((w for w in com.evaluation if w in sent and norm(w) not in norm(quote)), None)
        if bad:
            v.fail("V5", f"평가어 '{bad}'")
            break
    # V6 정답 누설 — 약점·숨은 전제·함정 결함 문장과의 겹침(학생이 먼저 말한 부분과 인용은 뺀다)
    allowed = bigrams(quote) | bigrams(" ".join(student_texts))
    th = cfg.get("v6_threshold", 0.55)
    for sent in sentences(t):
        sb = bigrams(sent) - allowed
        if len(sb) < 10:
            continue
        for leak in sess.leak_sentences():
            lb = bigrams(leak)
            if lb and len(sb & lb) / len(sb) >= th:
                v.fail("V6", "설계서의 약점·숨은 전제 문장과 겹침")
                break
        if "V6" in v.failed:
            break
    # V7 공개 순서 — 1마당에는 제시문 표지, 저자·사상가 이름, 제시문 구절이 없어야 한다
    if stage == "m1":
        if _LABEL.search(t):
            v.fail("V7", "1마당에 제시문 표지")
        name = next((n for n in sess.pack.names if n in t and norm(n) not in student_all), None)
        if name:
            v.fail("V7", f"1마당에 이름 '{name}'")
        pt = norm(sess.all_passage_text())
        body = norm(t)
        for qn in (norm(quote),):
            body = body.replace(qn, "") if qn else body
        for i in range(0, max(0, len(body) - 9)):
            w = body[i:i + 10]
            if w in pt and w not in student_all:
                v.fail("V7", "1마당에 제시문 구절")
                break
    # V8 되풀이 — 직전 두 AI 턴과의 유사도, 같은 논박 도구 연속
    th8 = cfg.get("v8_threshold", 0.72)
    for prev in recent_ai[-2:]:
        if similar(t, prev) >= th8:
            v.fail("V8", "직전 물음과 거의 같음")
            break
    if tool and tool in com.tools and tool == prev_tool:
        v.fail("V8", f"같은 도구 '{tool}' 연속")
    return v
