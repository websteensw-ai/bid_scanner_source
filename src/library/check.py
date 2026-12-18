"""준칙 자동 점검(FR-6): 통과·실패·확인 필요. 설계자가 판단하도록 근거를 함께 단다."""
from __future__ import annotations

import re
from functools import lru_cache
from itertools import combinations
from pathlib import Path

import yaml
from pydantic import BaseModel, Field

from src.library.compare import Compare, compare, passage_text
from src.library.models import CREDIT_TYPES
from src.library.store import Library
from src.library.text import bigrams

RULES = Path(__file__).resolve().parents[2] / "content" / "library" / "rules.yaml"
LABELS = ["가", "나", "다", "라", "마"]


@lru_cache
def rules() -> dict:
    return yaml.safe_load(RULES.read_text(encoding="utf-8"))


class SetPassage(BaseModel):
    label: str
    text: str                              # 단락은 줄바꿈으로
    prologue: str = ""
    is_literature: bool = False
    credit_type: int = 0
    era_region: str = ""
    source_id: str = ""
    conflict_with: list[str] = Field(default_factory=list)
    trap: bool = False
    translated: bool = False               # 원전 번역(대조는 확정 번역과)
    gloss_unchecked: int = 0
    length_exception: str = ""             # 설계서가 결정한 분량 예외(실패 → 확인 필요)

    @property
    def paragraphs(self) -> int:
        return len([x for x in self.text.split("\n") if x.strip()])

    @property
    def chars(self) -> int:
        return len(self.text.strip())


class CheckSet(BaseModel):
    session_id: str = ""
    area: str = "POL"
    passages: list[SetPassage]
    credit: str = ""
    student_texts: dict[str, str] = Field(default_factory=dict)


class Item(BaseModel):
    code: str
    title: str
    status: str                            # pass | fail | review
    detail: str = ""
    label: str = ""


class Report(BaseModel):
    items: list[Item]
    compares: dict[str, Compare] = Field(default_factory=dict)

    def count(self, st: str) -> int:
        return sum(1 for i in self.items if i.status == st)


def from_session(sess, links: dict[str, str] | None = None) -> CheckSet:
    trap = sess.pack.trap.passage
    links = links or {}
    ps = []
    for p in sess.passages:
        ps.append(SetPassage(
            label=p.label, text=passage_text(p), prologue=p.prologue, is_literature=p.is_literature,
            credit_type=p.spec.credit_type, era_region=p.spec.era_region,
            source_id=links.get(p.label) or p.spec.source_id,
            conflict_with=p.spec.conflict_with, trap=p.label == trap, translated=bool(p.source_lang),
            gloss_unchecked=sum(1 for g in p.gloss if not g.checked), length_exception=p.spec.length_exception))
    texts = {"규칙 안내": sess.rules_text, "화두": sess.hwadu, "읽기 안내": sess.reading_guide,
             "에세이 문항": sess.essay_prompt}
    return CheckSet(session_id=sess.id, area=sess.id.split("-")[0], passages=ps, credit=sess.credit,
                    student_texts=texts)


def _range(n: int, lo_hi: list[int]) -> bool:
    return lo_hi[0] <= n <= lo_hi[1]


def _jaccard(a: str, b: str) -> float:
    x, y = set(bigrams(a)), set(bigrams(b))
    return len(x & y) / max(1, min(len(x), len(y)))


def run(cs: CheckSet, lib: Library | None = None, forbidden: list[str] | None = None) -> Report:
    R = rules()
    L = R["length"]
    items: list[Item] = []
    add = items.append

    # 1. 분량
    lit = [p for p in cs.passages if p.is_literature]
    for p in cs.passages:
        if p.is_literature:
            pr, bd = len(p.prologue.strip()), p.chars
            ok = _range(pr, L["literature_prologue"]) and _range(bd, L["literature_body"])
            add(Item(code="분량", label=p.label, status="pass" if ok else "fail",
                     title=f"({p.label}) 문학 제시문 분량",
                     detail=f"앞줄거리 {pr}자(기준 {L['literature_prologue'][0]}~{L['literature_prologue'][1]}), "
                            f"본문 {bd}자(기준 {L['literature_body'][0]:,}~{L['literature_body'][1]:,})"))
        else:
            ok_len = _range(p.chars, L["general"])
            ok_par = p.paragraphs >= L["general_min_paragraphs"]
            st = "pass" if ok_len and ok_par else ("review" if p.length_exception else "fail")
            add(Item(code="분량", label=p.label, status=st, title=f"({p.label}) 일반 제시문 분량",
                     detail=f"{p.chars}자 · {p.paragraphs}단락(기준 {L['general'][0]}~{L['general'][1]:,}자, "
                            f"{L['general_min_paragraphs']}단락 이상)" +
                            (f" · 설계 예외: {p.length_exception}" if st == "review" else "")))
    total = sum(p.chars + len(p.prologue.strip()) for p in cs.passages)
    lo, hi = L["total"]
    sl = L.get("total_slack", 0.05)
    st = "pass" if lo <= total <= hi else ("review" if lo * (1 - sl) <= total <= hi * (1 + sl) else "fail")
    add(Item(code="분량", title="회차 합계 분량", status=st, detail=f"{total:,}자(기준 {lo:,}~{hi:,}자 안팎, 앞줄거리 포함)"))
    add(Item(code="문학", title="문학 제시문 수", status="pass" if len(lit) <= L["literature_max"] else "fail",
             detail=f"{len(lit)}편(회차당 {L['literature_max']}편까지)"))

    # 2. 함정·충돌 쌍
    traps = [p.label for p in cs.passages if p.trap]
    add(Item(code="구성", title="함정 제시문 1편", status="pass" if len(traps) == 1 else "fail",
             detail=f"함정: {', '.join(traps) or '없음'}"))
    pairs = {tuple(sorted((p.label, o))) for p in cs.passages for o in p.conflict_with if o != p.label}
    add(Item(code="구성", title="충돌 쌍 1개 이상", status="pass" if pairs else "fail",
             detail=", ".join(f"({a})↔({b})" for a, b in sorted(pairs)) or "충돌 상대가 적히지 않음"))

    # 3. 원문 대조 · 생략·보충 표시 · 사용 이력
    compares: dict[str, Compare] = {}
    usage = lib.list_usage() if lib else []
    for p in cs.passages:
        ctype = CREDIT_TYPES.get(p.credit_type, "유형 미기재")
        if not p.source_id or not lib or not lib.get_source(p.source_id):
            add(Item(code="원문 일치", label=p.label, status="review", title=f"({p.label}) 원문 대조 ({ctype})",
                     detail="원천이 서고에 등록·연결되지 않아 대조하지 못함 — 원천을 올리고 제시문에 연결해 주세요"))
            continue
        pars = lib.paragraphs(p.source_id)
        use_tr = p.translated
        if use_tr and not any(x.final or x.draft for x in pars):
            add(Item(code="원문 일치", label=p.label, status="review", title=f"({p.label}) 번역 대조 ({ctype})",
                     detail="원전 번역(초안·확정)이 서고에 없어 대조하지 못함"))
            continue
        c = compare(p.text, pars, use_translation=use_tr)
        compares[p.label] = c
        strict = p.credit_type in (1, 3) and not use_tr
        bad = c.mismatches
        if not bad:
            st, det = "pass", f"{len(c.units)}문장 모두 원천과 글자 단위로 일치"
        else:
            st = "fail" if strict else "review"
            det = (f"{len(bad)}/{len(c.units)}문장 불일치" + (" — 재구성·번역은 설계자가 판단" if not strict else "") +
                   f" · 첫 불일치: '{bad[0].text[:40]}'")
        add(Item(code="원문 일치", label=p.label, status=st, title=f"({p.label}) 원문 대조 ({ctype})", detail=det))
        miss = c.missing_omit
        add(Item(code="생략·보충", label=p.label, title=f"({p.label}) 생략·보충 표시",
                 status=("fail" if strict else "review") if miss else "pass",
                 detail=("생략 표시 없이 건너뛴 곳: " + " / ".join(f"'{u.gap[:30]}…'" for u in miss[:3])) if miss else
                        ("보충: " + ", ".join(f"({s})" for s in c.supplements) if c.supplements else "건너뛴 곳 없음")))
        if c.seq_from >= 0:
            used = sorted({u.session_id for u in usage if u.area == cs.area and u.source_id == p.source_id
                           and u.session_id != cs.session_id and not (u.seq_to < c.seq_from or u.seq_from > c.seq_to)})
            add(Item(code="중복", label=p.label, title=f"({p.label}) 같은 영역에서 이미 쓴 대목",
                     status="review" if used else "pass",
                     detail=f"문단 {c.seq_from}~{c.seq_to}" + (f" · 이미 쓰인 회차: {', '.join(used)}" if used else "")))

    # 4. 세트 안 같은 대목 중복
    th = R.get("duplicate_overlap", 0.35)
    dups = [(a.label, b.label, round(_jaccard(a.text, b.text), 2)) for a, b in combinations(cs.passages, 2)]
    hit = [d for d in dups if d[2] >= th]
    add(Item(code="중복", title="세트 안 같은 대목", status="fail" if hit else "pass",
             detail=", ".join(f"({a})·({b}) 겹침 {r}" for a, b, r in hit) or "겹치는 대목 없음"))

    # 5. 시대·지역 겹침
    eras = {p.label: p.era_region.strip() for p in cs.passages}
    missing = [k for k, v in eras.items() if not v]
    same = [(a, b) for a, b in combinations(eras, 2) if eras[a] and eras[a] == eras[b]]
    add(Item(code="다양성", title="시대·지역 겹침", status="review" if (missing or same) else "pass",
             detail=("같은 시대·지역: " + ", ".join(f"({a})({b})" for a, b in same) + " " if same else "") +
                    (f"시대·지역 미기재: {', '.join(missing)}" if missing else "") or
                    " · ".join(f"({k}) {v}" for k, v in eras.items())))

    # 6. 출처 표기 형식
    cr = cs.credit or ""
    probs = []
    for p in cs.passages:
        m = re.search(rf"{p.label}\s*[–-]\s*([^·]+)", cr)
        if not m:
            probs.append(f"({p.label}) 출처 없음")
            continue
        seg = m.group(1).strip()
        if p.credit_type == 5 and not (re.search(r"\(\d{4}\)", seg) or "옮김" in seg):
            probs.append(f"({p.label}) 유형 5는 '작가, 〈작품〉(연도)' 또는 '…, 엘렝코스 옮김'")
        if p.credit_type == 2 and "재구성" not in seg:
            probs.append(f"({p.label}) 유형 2(재구성)인데 '재구성' 표기가 없음")
        if p.credit_type in (1, 2) and "〈" not in seg:
            probs.append(f"({p.label}) 수록서 〈 〉 표기가 없음")
        if p.is_literature and "앞줄거리" not in seg:
            probs.append(f"({p.label}) 문학 제시문은 앞줄거리를 쓴 사람도 적음")
        if not p.credit_type:
            probs.append(f"({p.label}) 출처 표기 유형 미기재")
    add(Item(code="출처", title="출처 표기 형식", status="fail" if probs else "pass",
             detail=" / ".join(probs) or "다섯 편 모두 형식에 맞음"))

    # 7. 시사 논평·특정 집단 겨냥 문장
    words = R.get("current_affairs", [])
    hits = []
    for p in cs.passages:
        body = p.prologue + "\n" + p.text
        hw = [w for w in words if w in body]
        yrs = re.findall(R.get("current_year_pattern", r"20[0-9]{2}년"), body)
        if hw or yrs:
            hits.append(f"({p.label}) {', '.join(hw + yrs[:2])}")
    add(Item(code="안전", title="시사 논평·특정 집단 겨냥", status="review" if hits else "pass",
             detail=" / ".join(hits) or "해당 낱말 없음"))

    # 8. 작가 공적 논란 · 저작권(NF-3·4)
    flags, blocks = [], []
    for p in cs.passages:
        src = lib.get_source(p.source_id) if (lib and p.source_id) else None
        if not src:
            continue
        if src.controversy.flagged:
            flags.append(f"({p.label}) {src.controversy.kind}: {src.controversy.basis or '근거 출처 없음'}")
        ok, why = src.approvable()
        if not ok:
            blocks.append(f"({p.label}) {why}")
    add(Item(code="안전", title="작가 공적 논란 표시", status="review" if flags else "pass",
             detail=" / ".join(flags) or "표시된 원천 없음(서고에 연결된 원천 기준)"))
    add(Item(code="권리", title="저작권·이용 허락", status="fail" if blocks else "pass",
             detail=" / ".join(blocks) or "연결된 원천은 승인 가능 상태"))

    # 9. 학생 화면 문구의 금지 표현
    fb = []
    for name, t in cs.student_texts.items():
        for pat in forbidden or []:
            m = re.search(pat, t or "")
            if m:
                fb.append(f"{name}: '{m.group(0)}'")
    add(Item(code="표현", title="학생 화면 문구의 금지 표현", status="fail" if fb else "pass",
             detail=" / ".join(fb) or "없음"))

    # 10. 사실 확인 필요(NF-4)
    gl = [f"({p.label}) {p.gloss_unchecked}개" for p in cs.passages if p.gloss_unchecked]
    add(Item(code="사실", title="사실 확인 필요(낱말 풀이)", status="review" if gl else "pass",
             detail=("확인 안 된 풀이: " + ", ".join(gl)) if gl else "모두 확인됨"))
    return Report(items=items, compares=compares)
