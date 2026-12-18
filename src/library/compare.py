"""원문 대조(FR-7)와 발췌 일치 검사(FR-6 유형 1): 제시문 문장을 원천에서 글자 단위로 찾는다.

- 공백만 정리하고 글자는 그대로 비교한다(따옴표 모양·문장부호 하나도 다르면 불일치).
- 괄호 안 말이 원천에 없으면 '보충'으로 보고 떼어 낸 뒤 다시 찾는다.
- 이어지지 않는 두 문장 사이에 생략 표시((…)·(중략))가 없으면 '생략 표시 없음'.
"""
from __future__ import annotations

import difflib
import re

from pydantic import BaseModel, Field

from src.library.models import Paragraph
from src.library.text import OMIT, parens, sentences, squash


class Seg(BaseModel):
    kind: str          # eq | del(원천에만) | ins(제시문에만)
    text: str


class Unit(BaseModel):
    text: str                              # 제시문 문장
    status: str                            # exact | supplement | mismatch
    pos: int = -1
    end: int = -1
    supplements: list[str] = Field(default_factory=list)
    omit_before: bool = False              # 앞에 생략 표시가 있었나
    gap: str = ""                          # 앞 문장과 사이에 원천에서 빠진 글(생략 표시 없을 때)
    order_issue: bool = False
    best: str = ""                         # 불일치일 때 가장 가까운 원천 문장
    ratio: float = 0.0
    diff: list[Seg] = Field(default_factory=list)


class Compare(BaseModel):
    units: list[Unit]
    seq_from: int = -1
    seq_to: int = -1

    @property
    def mismatches(self) -> list[Unit]:
        return [u for u in self.units if u.status == "mismatch"]

    @property
    def missing_omit(self) -> list[Unit]:
        return [u for u in self.units if u.gap]

    @property
    def supplements(self) -> list[str]:
        return [s for u in self.units for s in u.supplements]


def diff_segments(src: str, mine: str) -> list[Seg]:
    sm = difflib.SequenceMatcher(None, src, mine, autojunk=False)
    out: list[Seg] = []
    for op, a1, a2, b1, b2 in sm.get_opcodes():
        if op == "equal":
            out.append(Seg(kind="eq", text=mine[b1:b2]))
        else:
            if a2 > a1:
                out.append(Seg(kind="del", text=src[a1:a2]))
            if b2 > b1:
                out.append(Seg(kind="ins", text=mine[b1:b2]))
    return out


def _units(passage: str) -> list[tuple[str, bool]]:
    """(문장, 앞에 생략 표시가 있었나)."""
    out: list[tuple[str, bool]] = []
    for par in (passage or "").split("\n"):
        pieces = OMIT.split(par)
        for k, piece in enumerate(pieces):
            for j, s in enumerate(sentences(piece)):
                out.append((s, k > 0 and j == 0))
    return out


def _find(src: str, s: str, start: int) -> int:
    i = src.find(s, start)
    return i if i >= 0 else src.find(s)


def compare(passage: str, source_pars: list[Paragraph], *, use_translation: bool = False) -> Compare:
    texts = [(p.final or p.draft) if use_translation else p.text for p in source_pars]
    joined, offsets = "", []
    for p, t in zip(source_pars, texts, strict=True):
        offsets.append((len(joined), p.seq))
        joined += squash(t) + " "
    src_sents = sentences(joined)
    units: list[Unit] = []
    cursor = 0
    prev_end = -1
    for s, omit in _units(passage):
        u = Unit(text=s, status="mismatch", omit_before=omit)
        i = _find(joined, s, cursor)
        probe = s
        if i < 0:
            for p in parens(s):                          # 원천에 없는 괄호 말 = 보충
                if f"({p})" not in joined:
                    probe = squash(probe.replace(f"({p})", ""))
                    u.supplements.append(p)
            if u.supplements:
                i = _find(joined, probe, cursor)
        if i >= 0:
            u.status = "supplement" if u.supplements else "exact"
            u.pos, u.end = i, i + len(probe)
            if prev_end >= 0:
                if i < prev_end:
                    u.order_issue = True
                else:
                    gap = joined[prev_end:i].strip()
                    if gap and not omit:
                        u.gap = gap[:160]
            prev_end, cursor = u.end, u.end
        else:
            best = max(src_sents, key=lambda x: difflib.SequenceMatcher(None, x, s, autojunk=False).ratio(),
                       default="")
            u.best = best
            u.ratio = round(difflib.SequenceMatcher(None, best, s, autojunk=False).ratio(), 3) if best else 0.0
            u.diff = diff_segments(best, s)
            bi = joined.find(best) if best else -1
            if bi >= 0 and u.ratio >= 0.6:            # 불일치 문장도 자리는 이어 간다(다음 생략 판정용)
                prev_end, cursor = bi + len(best), bi + len(best)
        units.append(u)
    found = [u for u in units if u.pos >= 0]
    c = Compare(units=units)
    if found and offsets:
        def seq_at(pos: int) -> int:
            seq = offsets[0][1]
            for off, sq in offsets:
                if off <= pos:
                    seq = sq
            return seq
        c.seq_from, c.seq_to = seq_at(min(u.pos for u in found)), seq_at(max(u.end - 1 for u in found))
    return c


def pair_translation(source_pars: list[Paragraph]) -> list[dict]:
    """번역 제시문: 원문 행과 번역 줄을 짝지어(행·절 번호와 함께)."""
    return [{"ref": p.line_ref or str(p.seq), "orig": p.text, "draft": p.draft, "final": p.final} for p in source_pars]


def passage_text(p) -> str:
    """회차 데이터의 제시문(Passage) → 비교용 글. 희곡은 화자 이름을 떼고 대사만."""
    if p.paragraphs:
        return "\n".join(p.paragraphs)
    return "\n".join(re.sub(r"^\s*", "", ln.text) for ln in p.lines)
