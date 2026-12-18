"""아르케 화두 회차 콘텐츠 — 회차 설계서(1부 학생 화면 · 2부 교사 · 3부 AI 전용)와 공통 개발 가이드 v4.0 설정.

content/arche/common.yaml   : 공통 규칙(금지 표현, 평가어, 문형 은행, 사다리, 기본 물음, 검증 설정값)
content/arche/POL-*.yaml    : 회차 데이터. 제시문은 설계서 원문 줄을 그대로 옮긴 것이다(손 전사 없음).

공개 범위(D10): 학생에게 가는 것은 `student_view()` 뿐이다. teacher_text·pack_text·pack 은 학생 화면에 싣지 않는다.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[2] / "content" / "arche"
LABELS = ["가", "나", "다", "라", "마"]


class Gloss(BaseModel):
    word: str
    meaning: str
    checked: bool = False          # 설계자가 확인한 뜻만 학생 화면에 뜬다
    note: str = ""


class Line(BaseModel):
    speaker: str = ""
    text: str


class PassageSpec(BaseModel):
    """설계서 5부 제시문 명세(출제 도구 전용 — 학생 화면에 나가지 않는다)."""
    credit_type: int = 0
    credit_note: str = ""
    era_region: str = ""
    source_anchor: str = ""
    conflict_with: list[str] = Field(default_factory=list)
    conflict_note: str = ""
    role: str = ""
    form: str = ""
    source_id: str = ""          # 원천 서고에 등록된 원천 ID(등록 뒤 채움)
    length_exception: str = ""   # 분량 기준의 예외로 설계서가 결정한 근거


class Passage(BaseModel):
    label: str
    spec: PassageSpec = Field(default_factory=PassageSpec)
    paragraphs: list[str] = Field(default_factory=list)
    lines: list[Line] = Field(default_factory=list)       # 희곡: 화자별 줄
    is_literature: bool = False
    genre: str = ""
    dialogue: bool = False
    prologue: str = ""
    gloss: list[Gloss] = Field(default_factory=list)
    public_domain: bool = False
    edition_note: str = ""
    source_lang: str = ""
    translator: str = ""
    reviewer: str = ""

    def text(self) -> str:
        return "\n".join(self.paragraphs + [ln.text for ln in self.lines])

    def paragraph(self, n: int) -> str:
        """n 은 1부터. 0 이면 글 전체."""
        if n <= 0:
            return self.text()
        return self.paragraphs[n - 1] if n <= len(self.paragraphs) else self.text()


class Branch(BaseModel):
    name: str
    basis: str
    weakness: str
    keywords: list[str] = Field(default_factory=list)


class TrapStep(BaseModel):
    tool: str
    questions: list[str]
    probe: str = ""
    inherit_question: str = ""


class Trap(BaseModel):
    passage: str
    paragraph: int = 0
    found_name: str
    surface: str
    flaw: str
    steps: dict[str, TrapStep]
    subject_keywords: list[str]
    endorse_keywords: list[str]
    found_keywords: list[str]


class Ledger(BaseModel):
    mode: str = "defend"                       # defend(고집형 방어) | hold(상대주의형 판단 보류)
    hold_phrases: list[str] = Field(default_factory=list)
    defend_markers: list[str] = Field(default_factory=list)
    unfold_template: str = ""


class Defense(BaseModel):
    skeleton: str
    premises: list[str]
    premise_keywords: list[list[str]]
    next: str


class RoundPlan(BaseModel):
    tool: str
    case: str = ""
    template: str


class FinalQ(BaseModel):
    passage: str
    template: str


class Pack(BaseModel):
    m1_target: str = ""
    ladder: dict[int, str] = Field(default_factory=dict)
    core_question: str
    branches: dict[str, Branch]
    misreadings: dict[str, str]
    trap: Trap
    ledger: Ledger
    relativist_label: str = ""
    defense: dict[str, Defense]
    rounds: list[RoundPlan]
    final_question: FinalQ
    first_question_inherit: str
    names: list[str]
    forbid_terms: list[str]
    safety_terms: list[str]
    cautions: list[str]


class NextSession(BaseModel):
    rank: int
    title: str
    session: str = ""


class Session(BaseModel):
    id: str
    area: str
    kind: str
    order: int
    design_version: str
    title: str
    card_slot: str
    inherits: str = ""
    rules_text: str
    inherit_note: str
    hwadu: str
    reading_guide: str
    criteria_examples: list[str]
    unknown_reason_required: bool = False
    passages: list[Passage]
    credit: str
    essay_prompt: str
    finish_items: list[str]
    recommend_example: str
    next_sessions: list[NextSession]
    next_sessions_note: str = ""
    variation_notice: str
    teacher_text: list[str]
    pack_text: list[str]
    pack: Pack

    def passage(self, label: str) -> Passage | None:
        return next((p for p in self.passages if p.label == label), None)

    def trap_text(self) -> str:
        p = self.passage(self.pack.trap.passage)
        return p.paragraph(self.pack.trap.paragraph) if p else ""

    def all_passage_text(self) -> str:
        return "\n".join(p.prologue + "\n" + p.text() for p in self.passages)

    def leak_sentences(self) -> list[str]:
        """V6 정답 누설 대조 대상: 갈래 약점, 숨은 전제, 함정의 숨은 결함."""
        out = [b.weakness for b in self.pack.branches.values()]
        for d in self.pack.defense.values():
            out += d.premises
        out.append(self.pack.trap.flaw)
        return out

    def student_view(self) -> dict:
        """학생 화면에 나가도 되는 값만(D10). 확인되지 않은 낱말 풀이는 뺀다."""
        ps = []
        for p in self.passages:
            d = p.model_dump(exclude={"edition_note", "public_domain", "spec"})
            d["gloss"] = [g.model_dump(include={"word", "meaning"}) for g in p.gloss if g.checked]
            ps.append(d)
        return {"id": self.id, "title": self.title, "hwadu": self.hwadu, "rules_text": self.rules_text,
                "reading_guide": self.reading_guide, "criteria_examples": self.criteria_examples,
                "passages": ps, "credit": self.credit, "essay_prompt": self.essay_prompt}


class Common(BaseModel):
    guide_version: str
    config: dict
    tools: list[str]
    bank: dict[str, str]
    ladder: dict[int, str]
    basic: list[str]
    forbidden: list[str]
    evaluation: list[str]
    naming_markers: list[str]
    response_markers: dict[str, list[str]]
    counter_markers: list[str]
    revision_markers: list[str]
    crisis_message: str


@lru_cache
def common() -> Common:
    return Common.model_validate(yaml.safe_load((ROOT / "common.yaml").read_text(encoding="utf-8")))


@lru_cache
def sessions() -> dict[str, Session]:
    out = {}
    for f in sorted(ROOT.glob("POL-*.yaml")):
        s = Session.model_validate(yaml.safe_load(f.read_text(encoding="utf-8")))
        out[s.id] = s
    return out


def session(sid: str) -> Session | None:
    return sessions().get(sid)
