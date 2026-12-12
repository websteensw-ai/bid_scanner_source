"""학생 답변 분석기 (Z-049: AI 는 답변 분석과 설명·질문 생성만 담당).

분석기는 '어떤 기준을 충족했는가, 어떤 오류가 보이는가'만 돌려준다.
다음 행동(질문·설명·시범·이동·판정)은 engine 의 정책이 결정한다.

- LLMAnalyzer: Claude/OpenAI 로 분석 (승인된 판단 기준 안에서만)
- DemoAnalyzer: API 키 없이 시연하기 위한 단서(signals) 기반 분석. 실제 평가에 쓰지 않는다.
"""
import inspect
import json
import re

from pydantic import BaseModel, Field

from src.learning.content import Excerpt, Step
from src.learning.intent import ANSWER, ANSWER_REQUEST, OFF_TASK, QUESTION, classify, relevance


class Diagnosis(BaseModel):
    intent: str = "answer"          # answer / question / answer_request / off_task (intent.py)
    asked_word: str | None = None   # 낱말 뜻 질문일 때 그 낱말
    met: list[str] = Field(default_factory=list)
    primary_error: str | None = None
    concept_gap: bool = False       # 과제·개념 자체를 이해하지 못함
    uncertain: bool = False         # 판정이 불확실 (확인 질문 필요)
    rationale: str = ""             # 내부 기록용
    feedback: str = ""              # 학생에게 주는 평가 의견 (충족했을 때)
    question: str = ""              # 학생 답에서 출발한 맞춤 질문 (보완이 필요할 때)


class Analyzer:
    name = "base"

    def analyze(self, step: Step, answer: str, evidence: str, choice: str | None,
                excerpts: list[Excerpt], context: dict[str, str],
                history: list[tuple[str, str]] | None = None, no_hint: bool = False,
                progress: dict | None = None) -> Diagnosis:
        raise NotImplementedError

    def rephrase(self, step: Step, answer: str, excerpts: list[Excerpt],
                 history: list[tuple[str, str]], progress: dict | None = None) -> str:
        """AI 질문이 비었거나 앞 질문을 되풀이할 때 새 맞춤 질문을 한 번 더 받는다. 없으면 빈 문자열."""
        return ""

    def reveal(self, step: Step, excerpts: list[Excerpt], answers: list[str],
               context: dict[str, str]) -> str:
        """여러 번 문답한 뒤에도 답을 완성하지 못했을 때 선생님이 정리해 주는 생각 (5-1).
        '정리하자면' 뒤에 이어질 문장만 돌려준다."""
        return _reveal_from_criteria(step)

    def review_writing(self, step: Step, text: str, excerpts: list[Excerpt],
                       context: dict[str, str]) -> str:
        """학생이 최종 완성한 글에 대한 평가 의견 (4)."""
        return ("끝까지 직접 쓰고 스스로 점검까지 마쳤어요. 중심 주장이 첫 부분에 분명히 드러나는지, "
                "이유마다 제시문의 근거가 붙어 있는지, 반론에 대한 대응이 들어 있는지 세 가지를 "
                "기준으로 다시 읽어 보면 다음 글이 한층 단단해질 거예요.")


def _reveal_from_criteria(step: Step) -> str:
    parts = [c.desc.rstrip(".") for c in step.criteria if c.required]
    if not parts:
        return "제시문이 실제로 말하는 범위 안에서 근거를 들어 답하는 것이 핵심이에요."
    return " 그리고 ".join(parts) + "."


_GIVE_UP = re.compile(r"(모르겠|모름|잘 몰라|어려워요|못 하겠|모르겟)")


def _match(groups: list[list[str]], text: str) -> bool:
    return bool(groups) and all(any(k in text for k in g) for g in groups)


class DemoAnalyzer(Analyzer):
    """키워드 단서 기반 시연용 분석기. 실제 운영 평가에는 LLMAnalyzer 를 쓴다."""
    name = "demo"

    def analyze(self, step, answer, evidence, choice, excerpts, context, history=None, no_hint=False,
                progress=None):
        text = f"{answer}\n{evidence}".strip()
        if not answer.strip() or _GIVE_UP.search(answer) and len(answer) < 40:
            return Diagnosis(concept_gap=True, rationale="(데모) 과제 이해 어려움 표현")
        if not choice and relevance(answer, step, excerpts, context) == 0:
            return Diagnosis(intent=OFF_TASK, rationale="(데모) 과제·제시문과 겹치는 내용이 없음")
        met = []
        for c in step.criteria:
            if c.expected_choice is not None:
                ok = choice == c.expected_choice
                if c.signals:
                    ok = ok and _match(c.signals, text)
                if ok:
                    met.append(c.id)
            elif (not c.signals or _match(c.signals, text)) and not any(a in answer for a in c.absent):
                met.append(c.id)
        error = next((e.id for e in step.errors
                      if (e.on_choice and choice == e.on_choice) or _match(e.signals, text)), None)
        required = [c.id for c in step.criteria if c.required]
        if error is None and not all(r in met for r in required):
            unmet = [c for c in step.criteria if c.required and c.id not in met]
            # 미충족 기준과 연결된 오류를 대표 오류로 사용
            error = next((e.id for e in step.errors if e.id in {u.id for u in unmet}), None)
            if error is None and step.errors:
                error = step.errors[0].id
        uncertain = len(answer.strip()) < 8 and not met
        return Diagnosis(met=met, primary_error=None if all(r in met for r in required) else error,
                         uncertain=uncertain, rationale="(데모) 단서 기반 판정")


_SYSTEM = """당신은 논술 기초 과정의 답변 분석기이자 소크라테스식 튜터의 목소리입니다.
교사가 승인한 판단 기준과 오류 유형으로 학생 답변을 분석하고,
학생에게 건넬 평가 의견과 다음 질문을 함께 만들어 JSON 으로만 답합니다.
수업 진행(다음 단계로 넘길지, 설명·시범을 줄지)은 시스템이 정합니다.

분석 규칙
- 예시 문구와 다르더라도 타당한 다른 표현·해석은 충족으로 인정합니다 (특정 문구 일치로 판정하지 않음).
- 제시문만으로 알 수 없는 내용을 거짓으로 판정하지 않습니다.
- 필자 견해에 반대하는 것은 오류가 아닙니다. 독해 기준만 봅니다.
- 판단 근거가 부족하거나 답이 애매하면 uncertain=true 로 둡니다.
- 학생이 과제의 뜻이나 개념 자체를 모른다는 신호가 분명하면 concept_gap=true.
- primary_error 는 실제로 보인 가장 중요한 오류 하나의 id (없으면 null).
- intent: 학생 입력이 과제에 대한 답이면 "answer", 과제·제시문과 무관한 말(잡담·장난·딴 이야기)이면
  "off_task", 튜터에게 묻는 질문이면 "question", 정답을 알려 달라는 요구면 "answer_request".
  틀리거나 부족한 답, 논제에서 벗어났지만 과제에 답하려 한 글은 "answer" 입니다.

feedback (판단 기준을 모두 충족했을 때 학생에게 보여 줄 평가 의견, 2~3문장)
- 학생이 쓴 표현을 따옴표로 짧게 인용하며 무엇이 좋았는지 구체적으로 말합니다.
- 더 다듬으면 좋을 점이 있으면 한 가지만 덧붙입니다. 질문으로 끝내지 않습니다.

question (기준을 다 충족하지 못했거나 판정이 애매할 때 던질 다음 질문) — 이 수업의 성패가 달린 부분입니다.
목표: 학생이 방금 쓴 답에서 출발해, 한 걸음씩 바른 답에 다가가도록 알기 쉽게 이끄는 개인 맞춤 질문.
- 반드시 학생이 방금 쓴 말을 따옴표로 짧게 인용하며 시작합니다. 예) "‘…’라고 썼네요."
- 학생 답에서 맞게 짚은 부분이 있으면 먼저 구체적으로 인정합니다.
  앞 답보다 나아졌으면 무엇이 나아졌는지 말해 줍니다.
- 그다음 아직 빠졌거나 어긋난 판단 기준 하나에만 초점을 맞춰, 학생이 스스로 알아차리게 하는 질문을 합니다.
  핵심이 여러 개인데 하나만 짚었다면 "그것 말고 이 글이 또 무엇을 말하는지"처럼 나머지를 찾게 합니다.
- <문답_진행>의 몇 번째 답인지에 따라 도움의 크기를 한 칸씩 키웁니다 (같은 크기의 질문을 되풀이하지 않음).
  1번째 답 뒤: 무엇이 빠졌는지 스스로 비교해 보게 하는 열린 질문.
  2번째 답 뒤: 실마리가 있는 곳을 "(가)의 둘째 문단"처럼 좁혀 가리킵니다.
  3번째 답 뒤: 그 문단의 핵심 낱말이나 표현 하나를 짚어 그 뜻이나 역할을 묻습니다.
  4번째 답 뒤: 두 가지 읽기 가운데 어느 쪽이 글에 맞는지 고르고 까닭을 말하게 합니다.
  5번째 답 뒤: 답의 틀을 거의 다 주고, 핵심 한 곳만 학생이 채우게 합니다 (빈칸 하나).
- 정답 문장이나 판단 기준의 문구를 그대로 알려 주지 않습니다. 질문은 하나만, 물음표도 하나만 씁니다.
- 고등학생이 한 번 읽고 바로 알아듣는 쉬운 말로, 2~3문장 150자 안팎으로 씁니다.
  추상적인 말("구체적으로", "더 깊이")만으로 묻지 않습니다.
- <이미_한_질문>과 같거나 비슷한 질문은 쓰지 않습니다. 같은 기준을 다시 다루더라도 각도와 표현을 바꿉니다.
- 아래 같은 틀에 박힌 질문은 쓰지 않습니다.
  "그렇게 생각한 이유와 제시문의 어느 부분에서 찾았는지 한 문장으로 알려 줄래요?"
  "방금 말한 내용을 뒷받침하는 대목을 원문에서 찾아 볼까요?"
- 말투는 친절한 선생님의 해요체입니다.
- <힌트_금지>가 true 이면 내용 힌트 없이, 학생이 자기 생각을 더 분명히 말하도록 요청하는 질문만 합니다.

출력 형식: {"intent": "answer", "met": [기준 id...], "primary_error": "오류 id 또는 null",
            "concept_gap": false, "uncertain": false, "rationale": "판단 근거 한두 문장",
            "feedback": "...", "question": "..."}"""

_REVEAL = """당신은 논술 기초 과정의 친절한 선생님입니다. 학생과 여러 번 문답했지만 학생이 과제의 답을 끝내
완성하지 못했습니다. 이제 선생님이 생각하는 답을 정리해 줍니다.

- 승인된 판단 기준이 요구하는 내용을 모두 담아, 학생이 읽고 이해할 수 있는 2~4문장으로 정리합니다.
- 제시문의 어느 문단에서 그렇게 읽을 수 있는지 "(가)의 둘째 문단"처럼 근거를 함께 밝힙니다.
- 학생의 마지막 답에서 맞게 짚은 부분이 있으면 한 문장으로 인정합니다.
- "정리하자면" 다음에 이어질 본문만 씁니다. 인사말이나 질문은 쓰지 않습니다. 해요체."""

_WRITING = """당신은 논술 기초 과정의 친절한 선생님입니다.
학생이 최종 완성한 짧은 글을 읽고 평가 의견을 줍니다.

- 3~5문장. 잘된 점 두 가지를 학생 글의 표현을 짧게 인용하며 구체적으로 말합니다.
- 고치면 더 좋아질 점 한두 가지를 어디를 어떻게 바꾸면 좋은지 말합니다.
- 대신 고쳐 쓴 문장을 통째로 주지 않습니다. 질문으로 끝내지 않습니다. 해요체."""


_REPHRASE = """당신은 논술 기초 과정의 친절한 선생님입니다.
학생의 마지막 답을 보고 다음 질문 하나만 새로 씁니다.
- 학생이 쓴 말을 따옴표로 짧게 인용하며 시작하고, 맞게 짚은 부분을 먼저 인정합니다.
- <아직_빠진_기준> 하나로 생각을 이끌되 정답 문장은 알려 주지 않습니다.
- <문답_진행>이 뒤로 갈수록 실마리를 더 좁혀 줍니다 (문단 → 핵심 표현 → 두 읽기 중 고르기 → 빈칸 하나).
- <이미_한_질문>과 같거나 비슷한 질문은 절대 쓰지 않습니다.
- 쉬운 해요체 2~3문장, 물음표는 하나. 질문 문장만 출력합니다."""


def _progress_block(progress: dict | None) -> str:
    if not progress:
        return ""
    n, mx = progress.get("round", 1), progress.get("max", 5)
    lines = [f"이번이 이 과제에 대한 학생의 {n}번째 답입니다 (최대 {mx}번)."]
    if progress.get("met"):
        lines.append("앞선 답까지 이미 충족한 기준: " + ", ".join(progress["met"]))
    asked = progress.get("asked") or []
    out = "<문답_진행>\n" + "\n".join(lines) + "\n</문답_진행>\n"
    if asked:
        out += "<이미_한_질문>\n" + "\n".join(f"- {q}" for q in asked[-6:]) + "\n</이미_한_질문>\n"
    return out


def _passages(excerpts: list[Excerpt]) -> str:
    out = []
    for e in excerpts:
        paras = "\n".join(f"[{i + 1}문단] {p}" for i, p in enumerate(e.paragraphs))
        out.append(f"{e.label}\n{paras}")
    return "\n\n".join(out)


def _json(raw: str) -> dict | None:
    m = re.search(r"\{.*\}", raw or "", re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


class LLMAnalyzer(Analyzer):
    name = "llm"

    def __init__(self, provider):
        self.provider = provider
        self.name = f"{provider.name}:{provider.model}"

    def analyze(self, step, answer, evidence, choice, excerpts, context, history=None, no_hint=False,
                progress=None):
        crit = "\n".join(f"- {c.id}: {c.desc}" + (f" (정답 선택지: {c.expected_choice})"
                                                  if c.expected_choice else "")
                         for c in step.criteria)
        errs = "\n".join(f"- {e.id}: {e.name} (승인된 첫 질문 예: {e.first_question})" for e in step.errors)
        prev = "\n".join(f"- {k}: {v}" for k, v in context.items())
        talk = "\n".join(f"{'튜터' if r == 'tutor' else '학생'}: {t}" for r, t in (history or [])[-12:])
        user = (f"<제시문>\n{_passages(excerpts)}\n</제시문>\n"
                + (f"<학습용_해석_문장>{step.sentence}</학습용_해석_문장>\n" if step.sentence else "")
                + f"<과제>{step.prompt}</과제>\n<판단_기준>\n{crit}\n</판단_기준>\n"
                f"<오류_유형>\n{errs}\n</오류_유형>\n"
                + (f"<앞선_산출물>\n{prev}\n</앞선_산출물>\n" if prev else "")
                + (f"<이전_문답>\n{talk}\n</이전_문답>\n" if talk else "")
                + _progress_block(progress)
                + f"<힌트_금지>{'true' if no_hint else 'false'}</힌트_금지>\n"
                + (f"<선택>{choice}</선택>\n" if choice else "")
                + f"<학생_답>\n{answer}\n</학생_답>\n<근거_표시>{evidence}</근거_표시>")
        data = _json(self.provider._complete(_SYSTEM, user, max_tokens=2500, effort="low"))
        if data is None:
            return Diagnosis(uncertain=True, rationale="분석 응답 형식 오류")
        d = Diagnosis.model_validate(data)
        valid_c = {c.id for c in step.criteria}
        valid_e = {e.id for e in step.errors}
        d.met = [x for x in d.met if x in valid_c]
        if d.primary_error not in valid_e:
            d.primary_error = None
        if d.intent not in (ANSWER, QUESTION, ANSWER_REQUEST, OFF_TASK):
            d.intent = ANSWER
        return d

    def rephrase(self, step, answer, excerpts, history, progress=None):
        met = set((progress or {}).get("met") or [])
        missing = "\n".join(f"- {c.desc}" for c in step.criteria if c.required and c.id not in met)
        talk = "\n".join(f"{'튜터' if r == 'tutor' else '학생'}: {t}" for r, t in history[-10:])
        user = (f"<제시문>\n{_passages(excerpts)}\n</제시문>\n<과제>{step.prompt}</과제>\n"
                f"<아직_빠진_기준>\n{missing}\n</아직_빠진_기준>\n" + _progress_block(progress)
                + f"<이전_문답>\n{talk}\n</이전_문답>\n<학생_답>\n{answer}\n</학생_답>")
        try:
            return (self.provider._complete(_REPHRASE, user, max_tokens=800, effort="low") or "").strip()
        except Exception:
            return ""

    def reveal(self, step, excerpts, answers, context):
        crit = "\n".join(f"- {c.desc}" for c in step.criteria if c.required)
        user = (f"<제시문>\n{_passages(excerpts)}\n</제시문>\n<과제>{step.prompt}</과제>\n"
                f"<판단_기준>\n{crit}\n</판단_기준>\n"
                + (f"<보충_설명>{step.explanation}</보충_설명>\n" if step.explanation else "")
                + "<학생의_답들>\n" + "\n".join(f"- {a}" for a in answers[-5:]) + "\n</학생의_답들>")
        try:
            text = (self.provider._complete(_REVEAL, user, max_tokens=1200, effort="low") or "").strip()
        except Exception:
            text = ""
        return text or super().reveal(step, excerpts, answers, context)

    def review_writing(self, step, text, excerpts, context):
        prev = "\n".join(f"- {k}: {v}" for k, v in context.items())
        user = (f"<제시문>\n{_passages(excerpts)}\n</제시문>\n<과제>{step.prompt}</과제>\n"
                + (f"<앞선_산출물>\n{prev}\n</앞선_산출물>\n" if prev else "")
                + f"<학생_글>\n{text}\n</학생_글>")
        try:
            out = (self.provider._complete(_WRITING, user, max_tokens=1500, effort="low") or "").strip()
        except Exception:
            out = ""
        return out or super().review_writing(step, text, excerpts, context)


def diagnose(analyzer: Analyzer, step: Step, answer: str, evidence: str, choice: str | None,
             excerpts: list[Excerpt], context: dict[str, str],
             history: list[tuple[str, str]] | None = None, no_hint: bool = False,
             progress: dict | None = None) -> Diagnosis:
    """분명한 비(非)답변은 규칙으로 즉시 가리고, 나머지만 분석기에 맡긴다 (엔진·평가 공용)."""
    if not choice:
        intent, word = classify(answer, step)
        if intent != ANSWER:
            return Diagnosis(intent=intent, asked_word=word, rationale=f"(규칙) 의도 분류: {intent}")
    params = inspect.signature(analyzer.analyze).parameters
    if "progress" in params:
        return analyzer.analyze(step, answer, evidence, choice, excerpts, context,
                                history=history, no_hint=no_hint, progress=progress)
    if "history" in params:
        return analyzer.analyze(step, answer, evidence, choice, excerpts, context,
                                history=history, no_hint=no_hint)
    return analyzer.analyze(step, answer, evidence, choice, excerpts, context)   # 이전 형식 (테스트·평가용)


def get_analyzer(demo: bool) -> Analyzer:
    from src.ai.factory import get_provider
    from src.core.config import get_settings

    s = get_settings()
    key = s.anthropic_api_key if s.ai_provider == "claude" else s.openai_api_key
    if not key:                 # AI 키가 아직 없으면 (테스트 계정이 아니어도) 데모 분석기로 동작
        return DemoAnalyzer()
    return LLMAnalyzer(get_provider(s))
