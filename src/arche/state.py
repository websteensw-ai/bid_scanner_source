"""화두 회차 학습 기록 — 가이드 v4.0 데이터 모델(SessionRun, DefinitionRevision, StanceMap, RefutationRound,
CounterLedger, Steelman, ArgumentCheck, Synthesis, Essay, Clues, ConceptCard, Diagnosis)과 턴 기록.

LearnerState.arche 에 ArcheState JSON 으로 저장한다. 갈래 코드·수준 숫자는 내부 값이다(학생 화면에 갈래 코드 없음).
"""
from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel, Field

STAGES = ["rules", "m1", "m2", "m3", "m4", "m5", "essay", "done"]
STAGE_KO = {"rules": "규칙 안내", "m1": "1마당 화두 던지기", "m2": "2마당 상대 만나기", "m3": "3마당 논박 루프",
            "m4": "4마당 역할 바꾸기", "m5": "5마당 멈추기와 종합", "essay": "사유 에세이", "done": "회차 마침"}
DISTANCES = ["같다", "가깝다", "조금 가깝다", "멀다", "모르겠다"]


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Plan(BaseModel):
    quote: str = ""
    quote_src: str = ""          # recent | v0 | latest | inherited | none
    bridge: str = ""             # 화두 | 이전 말 | 제시문 | 구체 사례
    tool: str = ""               # 논박 도구 또는 마당 고유 동작
    ladder: int = 0
    intent: str = ""
    advance: bool = False
    case: str = ""               # 반례 장부에 적을 사례(이번 물음이 반례일 때)


class Validation(BaseModel):
    passed: bool = True
    failed: list[str] = Field(default_factory=list)
    regenerated: int = 0
    basic_used: bool = False


class Turn(BaseModel):
    id: int
    role: str                    # ai | student | system
    stage: str
    round: int = 0
    text: str
    at: str = Field(default_factory=now)
    response_types: list[str] = Field(default_factory=list)
    plan: Plan | None = None
    validation: Validation | None = None
    student_counter: bool = False


class Version(BaseModel):
    n: int                       # 0 = v0
    text: str
    reason_quote: str = ""
    kept: str = ""
    stage: str = "m1"
    turn_id: int = 0
    branch: str = ""
    at: str = Field(default_factory=now)


class StanceRow(BaseModel):
    c1: str = ""
    c2: str = ""
    dist: str = ""


class LedgerLine(BaseModel):
    case: str
    phrase: str
    stage: str
    version: int
    resolved: bool = False
    turn_id: int = 0


class TrapState(BaseModel):
    step: str = "T0"
    sub: int = 0                 # 단계 안 물음 순번
    probe_due: bool = False      # 다음 하강 전에 되물음을 둘 차례인가
    probe_used: dict[str, bool] = Field(default_factory=dict)
    found_at: str = ""
    resolved: bool | None = None
    started: bool = False


class DefenseCheck(BaseModel):
    branch: str = ""
    text: str = ""
    shown: bool = False
    responses: int = 0
    premises_found: list[int] = Field(default_factory=list)
    hinted: list[int] = Field(default_factory=list)
    extra_flaws: list[str] = Field(default_factory=list)


class Run(BaseModel):
    session_id: str
    content_version: str = ""
    mode: str = "개인"
    stage: str = "rules"
    started_at: str = Field(default_factory=now)
    paused_at: str = ""
    inherits_from: dict = Field(default_factory=dict)    # 대표 회차 기록(없으면 빈 값 — 칸을 띄우지 않음)
    turns: list[Turn] = Field(default_factory=list)
    versions: list[Version] = Field(default_factory=list)
    unreasoned: list[dict] = Field(default_factory=list)  # 이유 없는 수정 시도
    criteria: list[str] = Field(default_factory=list)
    criteria_from_examples: list[bool] = Field(default_factory=list)
    stance: dict[str, StanceRow] = Field(default_factory=dict)
    unknown_reason: str = ""
    round: int = 0
    counters: list[int] = Field(default_factory=list)    # 학생이 만든 반례가 있는 턴 id
    ladder: int = 0
    trap: TrapState = Field(default_factory=TrapState)
    ledger: list[LedgerLine] = Field(default_factory=list)
    unfolds: int = 0
    farthest: str = ""
    steelman: str = ""
    defense: DefenseCheck = Field(default_factory=DefenseCheck)
    synthesis: str = ""
    remaining: str = ""
    final_question: str = ""
    essay: str = ""
    essay_warned: bool = False
    essay_check: str = ""
    two_lines: dict = Field(default_factory=dict)
    clues: list[dict] = Field(default_factory=list)
    flags: list[dict] = Field(default_factory=list)       # MUST/LOOK 표시
    offtopic_streak: int = 0
    crisis: bool = False
    finished_at: str = ""

    # ---- 편의
    def next_id(self) -> int:
        return (self.turns[-1].id + 1) if self.turns else 1

    def add(self, role: str, text: str, **kw) -> Turn:
        t = Turn(id=self.next_id(), role=role, stage=self.stage, round=self.round, text=text, **kw)
        self.turns.append(t)
        return t

    def latest(self) -> Version | None:
        return self.versions[-1] if self.versions else None

    def ai_turns(self) -> list[Turn]:
        return [t for t in self.turns if t.role == "ai"]

    def student_turns(self, stage: str | None = None) -> list[Turn]:
        return [t for t in self.turns if t.role == "student" and (stage is None or t.stage == stage)]

    def revisions(self) -> int:
        return max(0, len(self.versions) - 1)

    def flag(self, level: str, why: str) -> None:
        if not any(f["level"] == level and f["why"] == why for f in self.flags):
            self.flags.append({"level": level, "why": why, "at": now()})


class ArcheState(BaseModel):
    runs: dict[str, Run] = Field(default_factory=dict)
    representative: dict = Field(default_factory=dict)    # 대표 회차(POL-00) 기록: synthesis, remaining, strongest_counter
