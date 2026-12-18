"""원천 서고의 자료 모양(FR-1·2, NF-3·4)."""
from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel, Field

SOURCE_KINDS = {"work": "저작(출간)", "manuscript": "미출간 원고", "public": "공유저작물 원전", "translation": "번역",
                "external": "외부 원고"}
CREDIT_TYPES = {1: "1 직접 인용", 2: "2 재구성", 3: "3 미출간 원고", 4: "4 (영역 설계 개요 2-5절 확인)",
                5: "5 공유저작물"}
COPYRIGHT = {"own": "박사님 저작(이용 가능)", "public": "공유저작물", "licensed": "이용 허락 확인", "unknown": "확인 안 됨"}


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Controversy(BaseModel):
    """작가 공적 논란 표시(NF-4): ① 친일 행적 논란 ② 사회적으로 큰 물의. 근거 출처 필수."""
    kind: str = ""            # "친일" | "물의" | ""
    basis: str = ""           # 근거 자료명
    link: str = ""
    checked_on: str = ""      # 확인 날짜

    @property
    def flagged(self) -> bool:
        return bool(self.kind)

    def complete(self) -> bool:
        return not self.kind or bool(self.basis and self.checked_on)


class Source(BaseModel):
    id: str
    title: str
    author: str = ""
    book: str = ""                     # 수록서
    kind: str = "work"                 # SOURCE_KINDS
    credit_type: int = 1               # 출처 표기 유형 1~5
    copyright: str = "own"             # COPYRIGHT
    permission: str = ""               # 이용 허락의 근거(계약·서면 동의) — 외부 원고(NF-3)
    controversy: Controversy = Field(default_factory=Controversy)
    era: str = ""                      # 시대(고대 그리스, 조선, 근대 한국 …)
    region: str = ""                   # 지역(그리스, 중국, 한국, 서양 …)
    lang: str = "ko"                   # 원전 언어(grc 등)
    edition: str = ""                  # 판본 메모(공유저작물·원전)
    note: str = ""
    created_at: str = Field(default_factory=now)
    created_by: str = ""
    paragraphs: int = 0
    chars: int = 0

    def approvable(self) -> tuple[bool, str]:
        """후보로는 보이되 승인할 수 없는 경우(NF-3·4)."""
        if self.copyright == "unknown":
            return False, "저작권 상태가 확인되지 않음"
        if self.copyright == "licensed" and not self.permission:
            return False, "이용 허락의 근거가 없음"
        if not self.controversy.complete():
            return False, "작가 공적 논란 표시의 근거 출처가 없음"
        return True, ""


class Paragraph(BaseModel):
    source_id: str
    seq: int
    text: str                          # 원문(원전이면 원어 본문)
    anchor: str = ""
    line_ref: str = ""                 # 행·절 번호(원전, 학생 화면 비표시)
    draft: str = ""                    # 번역 초안(FR-2)
    final: str = ""                    # 확정 번역


class Usage(BaseModel):
    source_id: str
    seq_from: int
    seq_to: int
    area: str                          # 영역(POL …)
    session_id: str
    label: str = ""
    at: str = Field(default_factory=now)


class Term(BaseModel):
    """확정 번역어 목록(FR-2)."""
    src: str
    ko: str
    note: str = ""
