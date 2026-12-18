"""후보 검색(FR-4): 갈래·개념어별 후보 대목을 원천·앵커·예상 분량·사용 여부와 함께.

점수는 저장소와 상관없이 여기서 똑같이 매긴다(BM25 꼴, 낱말 부분 일치). 같은 주문서와 같은 서고 판이면
같은 목록이 나온다(NF-8): 동점은 원천 ID·문단 번호 순, 언어모델을 쓰지 않는다.
"""
from __future__ import annotations

import json
import math
import re

from pydantic import BaseModel, Field

from src.library.models import Source, Usage
from src.library.store import Library

AVG_LEN = 400.0
WINDOW_MIN, WINDOW_MAX_PARS = 700, 4


class BranchQuery(BaseModel):
    code: str
    name: str = ""
    words: list[str] = Field(default_factory=list)


class Order(BaseModel):
    """출제 주문서 가운데 1단계 검색에 쓰는 부분(FR-3의 일부)."""
    area: str = "POL"
    hwadu: str = ""
    core: list[str] = Field(default_factory=list)          # 화두 개념어(모든 갈래에 낮은 무게로)
    branches: list[BranchQuery] = Field(default_factory=list)
    exclude_used: bool = True
    exclude_sources: list[str] = Field(default_factory=list)
    per_branch: int = 5


class Candidate(BaseModel):
    branch: str
    source_id: str
    title: str
    author: str = ""
    seq_from: int
    seq_to: int
    anchor: str
    chars: int
    score: float
    matched: list[str]
    used: list[str] = Field(default_factory=list)          # 같은 영역에서 쓰인 회차
    approvable: bool = True
    block: str = ""
    controversy: str = ""
    text: str = ""


def split_words(s: str) -> list[str]:
    out = []
    for w in re.split(r"[,\s·/]+", s or ""):
        w = w.strip()
        if len(w) >= 2 and w not in out:
            out.append(w)
    return out


def _score(text: str, weights: dict[str, float], df: dict[str, int], n: int) -> tuple[float, list[str]]:
    dl = max(len(text), 1)
    s, hit = 0.0, []
    for w, wt in weights.items():
        tf = text.count(w)
        if not tf:
            continue
        hit.append(w)
        d = df.get(w, 0)
        idf = math.log((n - d + 0.5) / (d + 0.5) + 1.0)
        s += wt * idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * dl / AVG_LEN))
    s *= 1.0 + 0.15 * (len(hit) - 1) if hit else 0
    return round(s, 4), hit


def _used(usage: list[Usage], area: str, sid: str, a: int, b: int) -> list[str]:
    return sorted({f"{u.session_id}({u.label})" if u.label else u.session_id for u in usage
                   if u.area == area and u.source_id == sid and not (u.seq_to < a or u.seq_from > b)})


def search(lib: Library, order: Order) -> dict[str, list[Candidate]]:
    usage = lib.list_usage()
    sources: dict[str, Source] = {s.id: s for s in lib.list_sources()}
    out: dict[str, list[Candidate]] = {}
    for br in order.branches:
        weights = {w: 1.0 for w in br.words}
        for w in order.core:
            weights.setdefault(w, 0.5)
        if not weights:
            out[br.code] = []
            continue
        words = list(weights)
        df, n = lib.df(words)
        pars = lib.search(words, limit=300)
        scored = []
        for p in pars:
            if p.source_id in order.exclude_sources:
                continue
            sc, hit = _score(p.text, weights, df, max(n, 1))
            if sc > 0 and any(weights[h] >= 1.0 for h in hit):
                scored.append((sc, p, hit))
        scored.sort(key=lambda x: (-x[0], x[1].source_id, x[1].seq))
        picked: list[Candidate] = []
        per_source: dict[str, int] = {}
        for sc, p, hit in scored:
            if len(picked) >= order.per_branch:
                break
            if per_source.get(p.source_id, 0) >= 2:
                continue
            if any(c.source_id == p.source_id and c.seq_from <= p.seq <= c.seq_to for c in picked):
                continue
            near = lib.paragraphs(p.source_id, p.seq - 2, p.seq + WINDOW_MAX_PARS)
            by = {x.seq: x for x in near}
            a = b = p.seq
            size = len(p.text)
            while size < WINDOW_MIN and (b - a + 1) < WINDOW_MAX_PARS and (b + 1 in by or a - 1 in by):
                if b + 1 in by:
                    b += 1
                    size += len(by[b].text) + 1
                else:
                    a -= 1
                    size += len(by[a].text) + 1
            used = _used(usage, order.area, p.source_id, a, b)
            if used and order.exclude_used:
                continue
            src = sources.get(p.source_id)
            ok, why = src.approvable() if src else (False, "원천 정보 없음")
            text = "\n".join(by[i].text if i in by else p.text for i in range(a, b + 1))
            picked.append(Candidate(
                branch=br.code, source_id=p.source_id, title=src.title if src else p.source_id,
                author=src.author if src else "", seq_from=a, seq_to=b, anchor=p.anchor or p.text[:24],
                chars=len(text), score=sc, matched=hit, used=used, approvable=ok, block=why,
                controversy=(f"{src.controversy.kind}: {src.controversy.basis}" if src and src.controversy.flagged else ""),
                text=text))
            per_source[p.source_id] = per_source.get(p.source_id, 0) + 1
        out[br.code] = picked
    return out


_STOP = {"어떤", "무엇", "그것", "그때", "여러", "우리", "어느", "자리", "때문", "경우", "모든", "누가", "누구", "자기", "않아", "있어", "없어"}
_HADA = re.compile(r"(하다고|할까요|해야|하는가|하는|하게|하지|할|한|함)$")
_JOSA = re.compile(r"(으로|에서|에게|까지|부터|이란|은|는|이|가|을|를|의|에|도|로)$")


def core_words(hwadu: str, n: int = 6) -> list[str]:
    """화두 문장에서 개념어 후보: 조사 붙은 명사와 '-하다' 말의 뿌리만(설계자가 고쳐 쓰는 초기값)."""
    out: list[str] = []
    for w in re.findall(r"[가-힣]{2,}", hwadu or ""):
        m = _HADA.search(w) or _JOSA.search(w)
        stem = w[:m.start()] if m else ""
        if len(stem) >= 2 and stem not in _STOP and stem not in out:
            out.append(stem)
    return out[:n]


def order_from_session(sess) -> Order:
    """승인된 회차 데이터(content/arche)로 주문서를 채운다 — 수용 기준 P1 시험과 본보기용."""
    core = core_words(sess.hwadu)
    brs = [BranchQuery(code=k, name=b.name, words=list(b.keywords)) for k, b in sess.pack.branches.items()]
    return Order(area=sess.id.split("-")[0], hwadu=sess.hwadu, core=core, branches=brs)


_EXPAND_SYS = """너는 논술 출제를 돕는 조수다. 화두와 갈래 하나를 받으면, 원천 글에서 그 갈래의 대목을 찾는 데 쓸
한국어 검색어를 10개 안팎 낸다. 개념어, 그 개념을 드러내는 사람·사건·고전 이름, 비슷한 말을 섞는다.
두 글자 이상 낱말만, JSON 배열 하나로만 답한다."""


def expand_words(provider, hwadu: str, branch: BranchQuery) -> list[str]:
    """언어모델로 검색어 넓히기(제안만 — 설계자가 고쳐서 주문서에 넣는다. 검색 자체는 결정적)."""
    if provider is None:
        return []
    user = json.dumps({"화두": hwadu, "갈래": branch.name, "지금 검색어": branch.words}, ensure_ascii=False)
    try:
        raw = provider._complete(_EXPAND_SYS, user, max_tokens=300)
        m = re.search(r"\[.*\]", raw or "", re.S)
        arr = json.loads(m.group(0)) if m else []
    except Exception:  # noqa: BLE001 — 제안 도구는 실패하면 빈 목록
        return []
    return [w for w in (str(x).strip() for x in arr if isinstance(x, str)) if 2 <= len(w) <= 20][:15]
