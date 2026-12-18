"""원천 서고 저장소. 운영은 Supabase(elenchos 스키마, 서버 키로만 읽고 쓰는 함수), 개발·시험은 메모리.

검색 색인: 문단 글을 낱말 안 바이그램으로 바꿔 tsvector 로 둔다(형태소 분석기 없이 한국어 검색).
낱말 하나는 그 바이그램들의 붙은 구(phrase, <->)로 찾는다. 점수 매기기는 search.py 가 두 저장소에서 똑같이 한다.
"""
from __future__ import annotations

import os
from functools import lru_cache

import httpx

from src.library.models import Paragraph, Source, Term, Usage, now
from src.library.text import bigrams


def word_query(word: str) -> str:
    """낱말 → tsquery 구. '공정성' → '공정 <-> 정성'."""
    g = bigrams(word)
    return " <-> ".join(g) if g else ""


class Library:
    # 자료
    def put_source(self, src: Source, paragraphs: list[Paragraph] | None = None) -> None: ...
    def get_source(self, sid: str) -> Source | None: ...
    def list_sources(self) -> list[Source]: ...
    def delete_source(self, sid: str) -> None: ...
    def paragraphs(self, sid: str, a: int | None = None, b: int | None = None) -> list[Paragraph]: ...
    def set_translation(self, sid: str, seq: int, draft: str, final: str) -> None: ...
    # 검색
    def search(self, words: list[str], limit: int = 300) -> list[Paragraph]: ...
    def df(self, words: list[str]) -> tuple[dict[str, int], int]: ...
    # 사용 이력·번역어·감사 기록
    def add_usage(self, u: Usage) -> None: ...
    def list_usage(self) -> list[Usage]: ...
    def put_term(self, t: Term) -> None: ...
    def list_terms(self) -> list[Term]: ...
    # 회차 제시문 ↔ 원천 연결(설계자가 정함)
    def set_link(self, session_id: str, label: str, source_id: str) -> None: ...
    def links(self, session_id: str) -> dict[str, str]: ...
    def audit(self, who: str, action: str, target: str = "", detail: dict | None = None) -> None: ...
    def list_audit(self, limit: int = 100) -> list[dict]: ...


class MemoryLibrary(Library):
    def __init__(self):
        self.sources: dict[str, Source] = {}
        self.pars: dict[str, list[Paragraph]] = {}
        self.usage: list[Usage] = []
        self.terms: dict[str, Term] = {}
        self.audits: list[dict] = []
        self._links: dict[str, dict[str, str]] = {}
        self._gcache: dict[tuple[str, int], str] = {}

    def set_link(self, session_id, label, source_id):
        d = self._links.setdefault(session_id, {})
        if source_id:
            d[label] = source_id
        else:
            d.pop(label, None)

    def links(self, session_id):
        return dict(self._links.get(session_id, {}))

    def put_source(self, src, paragraphs=None):
        if paragraphs is not None:
            self.pars[src.id] = list(paragraphs)
            self._gcache = {k: v for k, v in self._gcache.items() if k[0] != src.id}
            src.paragraphs, src.chars = len(paragraphs), sum(len(p.text) for p in paragraphs)
        self.sources[src.id] = src

    def get_source(self, sid):
        return self.sources.get(sid)

    def list_sources(self):
        return sorted(self.sources.values(), key=lambda s: s.id)

    def delete_source(self, sid):
        self.sources.pop(sid, None)
        self.pars.pop(sid, None)
        self._gcache = {k: v for k, v in self._gcache.items() if k[0] != sid}

    def paragraphs(self, sid, a=None, b=None):
        return [p for p in self.pars.get(sid, []) if (a is None or p.seq >= a) and (b is None or p.seq <= b)]

    def set_translation(self, sid, seq, draft, final):
        for p in self.pars.get(sid, []):
            if p.seq == seq:
                p.draft, p.final = draft, final

    def _grams(self, p: Paragraph) -> str:
        key = (p.source_id, p.seq)
        if key not in self._gcache:
            self._gcache[key] = " " + " ".join(bigrams(p.text)) + " "
        return self._gcache[key]

    def _hit(self, word: str, p: Paragraph) -> int:
        q = word_query(word)
        return self._grams(p).count(" " + q.replace(" <-> ", " ") + " ") if q else 0

    def search(self, words, limit=300):
        """SQL 판과 같게: 맞은 낱말 수·횟수로 먼저 줄 세운 뒤 자른다(원천 ID·문단 순으로 동점 정리)."""
        scored = []
        for sid in sorted(self.pars):
            for p in self.pars[sid]:
                hits = [self._hit(w, p) for w in words]
                if any(hits):
                    scored.append((-sum(1 for h in hits if h), -sum(hits), sid, p.seq, p))
        scored.sort(key=lambda x: x[:4])
        return [x[4] for x in scored[:limit]]

    def df(self, words):
        allp = [p for ps in self.pars.values() for p in ps]
        return {w: sum(1 for p in allp if self._hit(w, p)) for w in words}, len(allp)

    def add_usage(self, u):
        self.usage.append(u)

    def list_usage(self):
        return list(self.usage)

    def put_term(self, t):
        self.terms[t.src] = t

    def list_terms(self):
        return sorted(self.terms.values(), key=lambda t: t.src)

    def audit(self, who, action, target="", detail=None):
        self.audits.append({"at": now(), "who": who, "action": action, "target": target, "detail": detail or {}})

    def list_audit(self, limit=100):
        return list(reversed(self.audits))[:limit]


class SupabaseLibrary(Library):
    def __init__(self, url: str, anon_key: str, db_key: str):
        self.url = url.rstrip("/") + "/rest/v1/rpc/"
        self.headers = {"apikey": anon_key, "Authorization": f"Bearer {anon_key}", "Content-Type": "application/json"}
        self.db_key = db_key
        self.client = httpx.Client(timeout=30)

    def _rpc(self, fn: str, **params):
        r = self.client.post(self.url + fn, headers=self.headers, json={"p_key": self.db_key, **params})
        if r.status_code >= 400:
            raise RuntimeError(f"원천 서고 오류 {fn}: {r.status_code} {r.text[:200]}")
        return r.json() if r.content else None

    def put_source(self, src, paragraphs=None):
        rows = None
        if paragraphs is not None:
            src.paragraphs, src.chars = len(paragraphs), sum(len(p.text) for p in paragraphs)
            rows = [{"seq": p.seq, "text": p.text, "anchor": p.anchor, "line_ref": p.line_ref, "draft": p.draft,
                     "final": p.final, "grams": " ".join(bigrams(p.text))} for p in paragraphs]
        self._rpc("elenchos_lib_put_source", p_id=src.id, p_data=src.model_dump(mode="json"), p_rows=rows)

    def get_source(self, sid):
        d = self._rpc("elenchos_lib_get_source", p_id=sid)
        return Source.model_validate(d) if d else None

    def list_sources(self):
        return [Source.model_validate(d) for d in (self._rpc("elenchos_lib_list_sources") or [])]

    def delete_source(self, sid):
        self._rpc("elenchos_lib_delete_source", p_id=sid)

    def paragraphs(self, sid, a=None, b=None):
        rows = self._rpc("elenchos_lib_paragraphs", p_id=sid, p_from=a if a is not None else 0,
                         p_to=b if b is not None else 1_000_000) or []
        return [Paragraph.model_validate(r) for r in rows]

    def set_translation(self, sid, seq, draft, final):
        self._rpc("elenchos_lib_set_translation", p_id=sid, p_seq=seq, p_draft=draft, p_final=final)

    def search(self, words, limit=300):
        q = " | ".join(f"({x})" for x in (word_query(w) for w in words) if x)
        if not q:
            return []
        return [Paragraph.model_validate(r) for r in (self._rpc("elenchos_lib_search", p_query=q, p_limit=limit) or [])]

    def df(self, words):
        qs = [word_query(w) for w in words]
        d = self._rpc("elenchos_lib_df", p_queries=[q for q in qs if q]) or {}
        return {w: int(d.get(q, 0)) for w, q in zip(words, qs, strict=True)}, int(d.get("_total", 0))

    def add_usage(self, u):
        self._rpc("elenchos_lib_add_usage", p_data=u.model_dump(mode="json"))

    def list_usage(self):
        return [Usage.model_validate(d) for d in (self._rpc("elenchos_lib_list_usage") or [])]

    def put_term(self, t):
        self._rpc("elenchos_lib_put_term", p_src=t.src, p_ko=t.ko, p_note=t.note)

    def list_terms(self):
        return [Term.model_validate(d) for d in (self._rpc("elenchos_lib_list_terms") or [])]

    def set_link(self, session_id, label, source_id):
        self._rpc("elenchos_lib_set_link", p_session=session_id, p_label=label, p_source=source_id or "")

    def links(self, session_id):
        return self._rpc("elenchos_lib_links", p_session=session_id) or {}

    def audit(self, who, action, target="", detail=None):
        self._rpc("elenchos_lib_audit", p_who=who, p_action=action, p_target=target, p_detail=detail or {})

    def list_audit(self, limit=100):
        return self._rpc("elenchos_lib_list_audit", p_limit=limit) or []


@lru_cache(maxsize=1)
def get_library() -> Library:
    url, anon, key = (os.getenv("SUPABASE_URL"), os.getenv("SUPABASE_ANON_KEY"), os.getenv("ELENCHOS_DB_KEY"))
    if url and anon and key:
        return SupabaseLibrary(url, anon, key)
    return MemoryLibrary()
