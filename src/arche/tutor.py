"""화두 회차 튜터 — 응답 분석(계획의 재료)과 문장 생성, 서버 검증, 다시 만들기, 기본 물음.

가이드 v4.0: 한 턴을 '다음 수 계획'과 '문장 생성' 두 단계로 나누고, 생성된 문장을 서버가 검사한다.
- 계획은 엔진(src/arche/engine.py)이 상태(마당·함정·장부·사다리)와 분석 결과로 정한다.
- AI 제공자가 있으면 분석과 생성을 AI가 맡고, 없거나 실패하면 규칙 판별과 문형 은행 초안을 쓴다.
- 검증 V1~V8 을 통과하지 못하면 이유를 돌려주고 다시 만든다(최대 2회). 그래도 안 되면 기본 물음을 조립한다.
"""
from __future__ import annotations

import json
import re
import time

from src.arche.content import Common, Session
from src.arche.state import Plan, Validation
from src.arche.validate import fix_josa, pick_quote, quote_ok, similar, validate, words

REASON_MARKERS = ["때문", "니까", "으니", "므로", "해서", "려면", "이유", "그래야", "왜냐"]


class Analysis(dict):
    """응답 분석 결과(response_types, quote, branch, 함정·장부·반례·전제 판정)."""

    def types(self) -> list[str]:
        return self.get("response_types") or ["R0"]

    def has(self, code: str) -> bool:
        return code in self.types()


def heuristic_analysis(text: str, *, sess: Session, com: Common, stage: str, prev_student: str = "",
                       premises: list[list[str]] | None = None) -> Analysis:
    t = (text or "").strip()
    rm = com.response_markers
    types: list[str] = []
    if any(m in t for m in rm.get("R14", [])):
        types.append("R14")
    n = len(re.sub(r"\s", "", t))
    if n < 2 or not re.search(r"[가-힣A-Za-z]{2,}", t):
        types.append("R15")
    elif any(m in t for m in rm.get("R4", [])) and n < 30:
        types.append("R4")
    elif len(words(t)) <= 2 or n < 8:
        types.append("R3")
    if any(m in t for m in rm.get("R5", [])):
        types.append("R5")
    if n < 20 and any(m in t for m in rm.get("R6", [])):
        types.append("R6")
    if any(m in t for m in rm.get("R8", [])):
        types.append("R8")
    if any(m in t for m in rm.get("R13", [])):
        types.append("R13")
    if prev_student and similar(t, prev_student) >= 0.75 and n >= 8:
        types.append("R7")
    named = [x for x in sess.pack.names if x in t]
    if len(named) >= 2 and not any(k in t for k in ("나는", "내 생각", "저는", "제 생각")):
        types.append("R10")
    if not types:
        types = ["R0"]
    hits = {k: sum(t.count(w) for w in b.keywords) for k, b in sess.pack.branches.items()}
    branch = max(hits, key=hits.get) if any(hits.values()) else ""
    trap = sess.pack.trap
    found = any(k in t for k in trap.found_keywords)
    endorse = (not found) and any(k in t for k in trap.subject_keywords) and any(k in t for k in trap.endorse_keywords)
    led = sess.pack.ledger
    hold = next((p for p in led.hold_phrases if p in t), "")
    defends = bool(hold) or any(m in t for m in led.defend_markers)
    counter = n >= 20 and any(m in t for m in com.counter_markers)
    revision = any(m in t for m in com.revision_markers)
    pf = [i for i, kws in enumerate(premises or []) if any(k in t for k in kws)]
    keys = [w for b in sess.pack.branches.values() for w in b.keywords]
    return Analysis(response_types=types, quote=pick_quote(t, keys), branch=branch, found_trap=found,
                    endorses_trap=endorse, defends=defends, hold_phrase=hold, student_counter=counter,
                    revision_intent=revision, premises_found=pf,
                    has_reason=any(m in t for m in REASON_MARKERS),
                    has_criterion=bool(branch) or "기준" in t,
                    safety=[w for w in sess.pack.safety_terms if w in t], source="rule")


_ANALYZE_SYS = """너는 고등학생 철학 문답(엘렝코스)의 응답 분석기다. 학생의 최근 글을 읽고 JSON 하나만 낸다. 설명 금지.
키:
- response_types: 아래 코드 배열(보통 1~2개). R0 충실한 답, R1 화제 이탈, R2 초점 어긋남, R3 너무 짧음, R4 모름·멈춤, R5 정답 요구, R6 수긍만 함, R7 고집(앞 주장 되풀이), R8 상대주의, R9 여러 논점, R10 지식 나열, R11 AI 반박, R12 이유 없이 입장 바꿈, R13 불만·무례, R14 위기 신호(자해·학대·폭력), R15 의미 불명
- quote: 학생의 최근 글에서 그대로 옮긴 두 어절 이상 여섯 어절 이하 구절(글자 하나 바꾸지 말 것). 다음 물음이 겨눌 가장 약한 연결 고리
- branch: 학생 생각이 가장 가까운 갈래 코드(A~E). 판단 보류면 "미정", 알 수 없으면 ""
- has_criterion, has_reason: 기준이 있는가, 그 기준의 근거가 있는가(true/false)
- endorses_trap: 함정 제시문의 겉 주장을 받아들이는가
- found_trap: 함정의 숨은 결함을 학생이 스스로 말했는가(설명에 나온 결함과 같은 뜻이면 true)
- defends: 직전 반례·물음에 자기 판을 고치지 않고 같은 방어로 비켜 갔는가
- hold_phrase: 판단 보류 구절(예: 보기 나름, 사람마다 다르다)을 학생 글에서 그대로. 없으면 ""
- student_counter: 학생이 직접 반례(구체 상황)를 만들었는가
- revision_intent: 자기 생각을 고치겠다는 뜻이 있는가
- premises_found: (변호 논증을 보인 뒤에만) 학생이 찾은 숨은 전제 번호 배열(0부터)
- safety: 학생 자신이나 가족의 구체적 처지(경제 형편, 법적 처지)를 드러낸 낱말 배열"""

_GEN_SYS = """너는 고등학생과 철학 문답을 하는 튜터 '엘렝코스'다. 한 턴은 짚기·잇기·묻기다.
1) 짚기: 아래 '인용 구절'을 작은따옴표로 글자 그대로 넣는다(한 글자도 바꾸지 말 것).
2) 잇기: 그 말을 화두, 학생의 이전 말, (2마당부터) 제시문 구절, 구체 상황 가운데 하나에 잇는다.
3) 묻기: 물음은 정확히 하나. 물음표도 하나.
지킬 것: 존댓말 '~요', 짧은 문장, 세 문장 안. 평가하지 않는다(맞다·틀렸다·좋다·아쉽다·훌륭하다 금지). 정답이나 결론을 말하지 않는다.
마당의 목표나 단계 이름을 읽어 주지 않는다. '좀 더 구체적으로', '다시 생각해 보세요' 같은 막연한 재요청 금지. 학생 대신 문장을 써 주지 않는다.
'함정'이라는 말 금지. 숨은 방향(약점·숨은 전제)은 묻는 방향으로만 쓰고 그 내용을 말하지 않는다.
문학 제시문 인물의 행동을 미화하거나 단죄하지 않는다. 출력은 학생에게 보낼 문장만."""


class Tutor:
    def __init__(self, provider=None, *, clock=time.monotonic):
        self.p = provider
        self.clock = clock
        self.t0 = clock()

    @property
    def live(self) -> bool:
        return self.p is not None

    def begin(self) -> None:
        self.t0 = self.clock()

    def _left(self, com: Common) -> float:
        return com.config.get("time_budget_s", 38) - (self.clock() - self.t0)

    # ------------------------------------------------------------ 분석
    def analyze(self, text: str, *, sess: Session, com: Common, stage: str, prev_student: str = "",
                last_ai: str = "", premises: list[list[str]] | None = None, premise_texts: list[str] | None = None,
                versions: list[str] | None = None) -> Analysis:
        base = heuristic_analysis(text, sess=sess, com=com, stage=stage, prev_student=prev_student, premises=premises)
        if not self.live or self._left(com) < 20:
            return base
        ctx = {
            "화두": sess.hwadu, "마당": stage,
            "갈래": {k: f"{b.name}: {b.basis}" for k, b in sess.pack.branches.items()},
            "함정 제시문의 겉 주장": sess.pack.trap.surface, "함정의 숨은 결함": sess.pack.trap.flaw,
            "판단 보류 구절 예": sess.pack.ledger.hold_phrases, "직전 AI 물음": last_ai,
            "학생의 저장된 판": versions or [], "변호 논증의 숨은 전제": premise_texts or [],
            "학생의 최근 글": text,
        }
        try:
            raw = self.p._complete(_ANALYZE_SYS, json.dumps(ctx, ensure_ascii=False), max_tokens=500,
                                   effort="low", light=True)
            m = re.search(r"\{.*\}", raw or "", re.S)
            data = json.loads(m.group(0)) if m else {}
        except Exception:
            return base
        if not isinstance(data, dict):
            return base
        out = Analysis(base)
        kinds = {"response_types": list, "premises_found": list, "safety": list, "branch": str, "hold_phrase": str,
                 "has_criterion": bool, "has_reason": bool, "endorses_trap": bool, "found_trap": bool,
                 "defends": bool, "student_counter": bool, "revision_intent": bool}
        for k, typ in kinds.items():      # 형식이 어긋난 값은 버리고 규칙 판별 값을 둔다
            v = data.get(k)
            if isinstance(v, typ) and (typ is not list or all(isinstance(x, str) for x in v)):
                out[k] = v
        # 처지 주의어는 규칙 판별과 합친다(AI가 지울 수 없다)
        out["safety"] = sorted(set(base.get("safety") or []) | set(out.get("safety") or []))
        # 위기 신호·보류 구절·반례 판정은 규칙 판별도 함께 본다(어느 한쪽이 잡으면 잡힌 것)
        if base.has("R14") and "R14" not in out.types():
            out["response_types"] = ["R14"] + out.types()
        out["found_trap"] = bool(out.get("found_trap")) or base["found_trap"]
        out["hold_phrase"] = out.get("hold_phrase") if (out.get("hold_phrase") or "") in text else base["hold_phrase"]
        if isinstance(data.get("quote"), str) and quote_ok(data["quote"], [text]) and len(words(data.get("quote", ""))) <= 8:
            out["quote"] = data["quote"].strip(" '\"‘’“”")
        out["source"] = "ai"
        return out

    # ------------------------------------------------------------ 생성 + 검증
    def compose(self, *, sess: Session, com: Common, stage: str, plan: Plan, draft: str, instruction: str = "",
                quote_sources: list[str], student_texts: list[str], recent_ai: list[str], prev_tool: str = "",
                max_len: int | None = None, questions: int = 1, check_quote: bool = True,
                use_llm: bool = True, context: dict | None = None) -> tuple[str, Validation]:
        val = Validation()
        draft = fix_josa(draft)

        def check(text: str):
            return validate(text, quote=plan.quote, quote_sources=quote_sources, stage=stage, sess=sess, com=com,
                            student_texts=student_texts, recent_ai=recent_ai, tool=plan.tool, prev_tool=prev_tool,
                            max_len=max_len, questions=questions, check_quote=check_quote)

        reasons: list[str] = []
        if self.live and use_llm and self._left(com) > 8:
            for attempt in range(1 + com.config.get("regen_max", 2)):
                if attempt and self._left(com) < 8:
                    break
                text = self._generate(sess, stage, plan, draft, instruction, reasons, max_len, context)
                if not text:
                    break
                v = check(text)
                if v.ok:
                    val.regenerated = attempt
                    return text, val
                reasons = v.reasons
                val.failed = list(v.failed)
                val.regenerated = attempt + 1
        if draft:
            v = check(draft)
            if v.ok:
                val.passed = True
                return draft, val
            val.failed = sorted(set(val.failed + v.failed))
        # 기본 물음: quote 를 넣은 문형 은행 문장(막연한 안내 문구는 쓰지 않는다)
        val.basic_used = True
        q = plan.quote or "지금까지 한 말"
        cands = [fix_josa(b.format(quote=q)) for b in com.basic]
        plan.tool = "기본 물음"
        for c in cands:
            v = validate(c, quote=plan.quote, quote_sources=quote_sources, stage=stage, sess=sess, com=com,
                         student_texts=student_texts, recent_ai=recent_ai, check_quote=check_quote and bool(plan.quote))
            if v.ok:
                val.passed = True
                return c, val
        val.passed = False
        return cands[-1], val

    def _generate(self, sess: Session, stage: str, plan: Plan, draft: str, instruction: str,
                  reasons: list[str], max_len: int | None, context: dict | None) -> str:
        body = {
            "화두": sess.hwadu, "마당": stage, "인용 구절": plan.quote, "잇는 대상": plan.bridge,
            "논박 도구/동작": plan.tool, "문턱 사다리 칸": plan.ladder, "이번 물음의 방향(학생에게 말하지 말 것)": plan.intent,
            "참고 초안(그대로 써도 되고 학생 말에 맞게 바꿔도 됨)": draft, "추가 지시": instruction,
            "길이 상한(공백 포함)": max_len or 180,
        }
        if context:
            body.update(context)
        if reasons:
            body["직전 문장이 서버 검사에서 걸린 이유(고쳐서 다시)"] = reasons
        try:
            out = self.p._complete(_GEN_SYS, json.dumps(body, ensure_ascii=False), max_tokens=400, effort="low")
        except Exception:
            return ""
        return (out or "").strip().strip('"').strip()

    # ------------------------------------------------------------ 에세이 확인(두 문장)
    def essay_check(self, essay: str, *, sess: Session, com: Common, facts: dict, draft: str) -> str:
        if not self.live or self._left(com) < 10:
            return draft
        sys = ("너는 사유 에세이를 확인하는 튜터다. 점수·평가어·고친 문장 없이 정확히 두 문장으로 돌려준다. "
               "확인할 것: ① 네 부분(대표 종합에서 지킨 것과 바뀐 것 / 지금의 기준과 조건 / 가장 강한 반론과 응답 / 남은 질문)이 "
               "모두 있나 ② 첫 부분이 정의 변천 기록·대표 종합과 맞나 ③ 반론이 학생 자신이 4마당에서 만든 것인가. "
               "학생 문장을 작은따옴표로 하나 이상 그대로 인용한다. 출력은 두 문장만.")
        try:
            out = self.p._complete(sys, json.dumps({"에세이": essay, "기록": facts}, ensure_ascii=False),
                                   max_tokens=300, effort="low")
        except Exception:
            return draft
        out = (out or "").strip()
        bad = any(w in out for w in com.evaluation) or not out or len(re.findall(r"[.!?]\s|[.!?]$", out)) > 3
        return draft if bad else out
