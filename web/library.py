"""출제 도구 1단계 화면(교육설계자 전용, NF-1·2): 원천 서고 · 후보 검색 · 준칙 점검 · 원문 대조.

학생 화면 모듈(web/arche.py 등)은 이 모듈과 src/library 를 불러오지 않는다. 모든 경로가 designer 권한을 요구한다.
"""
from __future__ import annotations

import re

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from markupsafe import Markup, escape

import web.main as _main
from src.arche.content import common, session, sessions
from src.library import check as check_mod
from src.library.compare import compare, pair_translation
from src.library.models import (
    COPYRIGHT,
    CREDIT_TYPES,
    SOURCE_KINDS,
    Controversy,
    Paragraph,
    Source,
    Term,
    Usage,
)
from src.library.search import BranchQuery, Order, expand_words, order_from_session, search, split_words
from src.library.store import get_library
from src.library.text import SUPPORTED, anchor, line_ref, read_upload, split_paragraphs
from src.mvp import ai as roles_mod
from web.main import Forbidden, redirect, render, require

router = APIRouter()
MAX_UPLOAD = 4 * 1024 * 1024
LABELS = ["가", "나", "다", "라", "마"]


def _lib():
    return get_library()


def _who(user: dict) -> str:
    return user.get("name") or user.get("id", "")


def _provider(user: dict):
    try:
        return roles_mod.get_roles(demo=bool(user.get("is_demo"))).get("provider")
    except Exception:  # noqa: BLE001
        return None


def _mark(text: str, words: list[str]) -> Markup:
    out = str(escape(text or ""))
    for w in sorted(set(words or []), key=len, reverse=True):
        ew = str(escape(w))
        if ew:
            out = out.replace(ew, f"\x00{ew}\x01")
    return Markup(out.replace("\x00", "<mark>").replace("\x01", "</mark>"))


_main.env.filters["libmark"] = _mark


def _new_id(lib, hint: str = "") -> str:
    hint = re.sub(r"[^0-9A-Za-z_-]", "", hint or "")[:24]
    if hint and not lib.get_source(hint):
        return hint
    have = {s.id for s in lib.list_sources()}
    n = len(have) + 1
    while f"L-{n:04d}" in have:
        n += 1
    return f"L-{n:04d}"


def _source_from_form(f, base: Source | None = None) -> tuple[Source | None, str]:
    title = str(f.get("title", "")).strip()
    if base is None and not title:
        return None, "제목을 적어 주세요."
    ck = str(f.get("contro_kind", "")).strip()
    contro = Controversy(kind=ck, basis=str(f.get("contro_basis", "")).strip(),
                         link=str(f.get("contro_link", "")).strip(), checked_on=str(f.get("contro_date", "")).strip())
    if ck and not (contro.basis and contro.checked_on):
        return None, "작가 공적 논란을 표시하려면 근거 자료명과 확인 날짜를 꼭 적어 주세요(링크도 권장)."
    kind = str(f.get("kind", "work"))
    cp = str(f.get("copyright", "own"))
    perm = str(f.get("permission", "")).strip()
    if cp == "licensed" and not perm:
        return None, "'이용 허락 확인'으로 두려면 허락의 근거(계약·서면 동의)를 적어 주세요."
    try:
        ct = int(f.get("credit_type", 1))
    except ValueError:
        ct = 1
    data = {
        "title": title or (base.title if base else ""), "author": str(f.get("author", "")).strip(),
        "book": str(f.get("book", "")).strip(), "kind": kind if kind in SOURCE_KINDS else "work",
        "credit_type": ct if ct in CREDIT_TYPES else 1, "copyright": cp if cp in COPYRIGHT else "unknown",
        "permission": perm, "controversy": contro, "era": str(f.get("era", "")).strip(),
        "region": str(f.get("region", "")).strip(), "lang": str(f.get("lang", "ko")).strip() or "ko",
        "edition": str(f.get("edition", "")).strip(), "note": str(f.get("note", "")).strip(),
    }
    if base:
        return base.model_copy(update=data), ""
    return Source(id="", **data), ""


def _paragraphs(sid: str, text: str, lang: str) -> list[Paragraph]:
    out = []
    for i, par in enumerate(split_paragraphs(text), start=1):
        ref, body = line_ref(par) if lang != "ko" else ("", par)
        out.append(Paragraph(source_id=sid, seq=i, text=body, anchor=anchor(body), line_ref=ref))
    return out


# ---------------------------------------------------------------- 서고
@router.get("/designer/library", response_class=HTMLResponse)
def library_home(request: Request, q: str = "", msg: str = ""):
    require(request, "designer")
    lib = _lib()
    srcs = lib.list_sources()
    if q:
        srcs = [s for s in srcs if q in s.title or q in s.author or q in s.book or q in s.id]
    return render(request, "library_home.html", sources=srcs, q=q, msg=msg, KINDS=SOURCE_KINDS, CREDIT=CREDIT_TYPES,
                  COPY=COPYRIGHT, SUPPORTED=SUPPORTED, sessions=list(sessions().values()), usage=lib.list_usage())


@router.post("/designer/library/upload", response_class=HTMLResponse)
async def library_upload(request: Request):
    user = require(request, "designer")
    lib = _lib()
    f = await request.form()
    files = [x for x in f.getlist("files") if getattr(x, "filename", "")]
    pasted = str(f.get("text", "")).strip()
    if not files and not pasted:
        return redirect("/designer/library?msg=" + "올릴 파일을 고르거나 글을 붙여 넣어 주세요.")
    made, errors = [], []
    items = []
    for up in files:
        data = await up.read()
        if len(data) > MAX_UPLOAD:
            errors.append(f"{up.filename}: 4MB를 넘어요(나눠서 올려 주세요)")
            continue
        try:
            items.append((up.filename, read_upload(up.filename, data)))
        except (ValueError, KeyError) as e:
            errors.append(f"{up.filename}: {e}")
    if pasted:
        items.append(("", pasted))
    for name, text in items:
        stem = re.sub(r"\.[^.]+$", "", name or "")
        form = dict(f)
        given = str(f.get("title", "")).strip()
        form["title"] = given if (given and len(items) == 1) else (stem or given or "제목 없음")
        src, err = _source_from_form(form)
        if err or not src:
            errors.append(f"{name or '붙여 넣은 글'}: {err}")
            continue
        src.id = _new_id(lib, str(f.get("sid", "")) if len(items) == 1 else "")
        src.created_by = _who(user)
        pars = _paragraphs(src.id, text, src.lang)
        if not pars:
            errors.append(f"{name or '붙여 넣은 글'}: 글이 비어 있어요")
            continue
        lib.put_source(src, pars)
        lib.audit(_who(user), "원천 등록", src.id, {"title": src.title, "paragraphs": len(pars), "file": name})
        made.append(f"{src.id} {src.title}({len(pars)}문단)")
    msg = (" · ".join(["등록: " + ", ".join(made)] if made else []) + (" / 못 올림: " + "; ".join(errors) if errors else ""))
    return redirect("/designer/library?msg=" + msg[:600])


@router.get("/designer/library/source/{sid}", response_class=HTMLResponse)
def library_source(request: Request, sid: str, a: int = 0, b: int = 0, msg: str = ""):
    require(request, "designer")
    lib = _lib()
    src = lib.get_source(sid)
    if not src:
        raise Forbidden()
    pars = lib.paragraphs(sid, a or None, b or None)
    ok, why = src.approvable()
    return render(request, "library_source.html", src=src, pars=pars, KINDS=SOURCE_KINDS, CREDIT=CREDIT_TYPES,
                  COPY=COPYRIGHT, ok=ok, why=why, msg=msg, a=a, b=b,
                  usage=[u for u in lib.list_usage() if u.source_id == sid],
                  terms=lib.list_terms() if src.lang != "ko" else [])


@router.post("/designer/library/source/{sid}", response_class=HTMLResponse)
async def library_source_save(request: Request, sid: str):
    user = require(request, "designer")
    lib = _lib()
    src = lib.get_source(sid)
    if not src:
        raise Forbidden()
    f = await request.form()
    new, err = _source_from_form(f, src)
    if err or not new:
        return redirect(f"/designer/library/source/{sid}?msg={err}")
    lib.put_source(new)
    lib.audit(_who(user), "원천 정보 수정", sid, {k: str(v) for k, v in new.model_dump().items() if k != "controversy"})
    return redirect(f"/designer/library/source/{sid}?msg=저장했어요")


@router.post("/designer/library/source/{sid}/delete")
async def library_source_delete(request: Request, sid: str):
    user = require(request, "designer")
    lib = _lib()
    if lib.get_source(sid):
        lib.delete_source(sid)
        lib.audit(_who(user), "원천 삭제", sid)
    return redirect("/designer/library?msg=" + f"{sid} 를 지웠어요")


@router.post("/designer/library/source/{sid}/translation")
async def library_translation(request: Request, sid: str):
    """원전 번역 초안·확정 번역 저장(FR-2). 바뀐 줄만 기록한다(NF-7)."""
    user = require(request, "designer")
    lib = _lib()
    if not lib.get_source(sid):
        raise Forbidden()
    f = await request.form()
    old = {p.seq: p for p in lib.paragraphs(sid)}
    changed = []
    for key in f:
        m = re.match(r"d_(\d+)$", key)
        if not m:
            continue
        seq = int(m.group(1))
        d, fi = str(f.get(f"d_{seq}", "")), str(f.get(f"f_{seq}", ""))
        p = old.get(seq)
        if p and (p.draft != d or p.final != fi):
            lib.set_translation(sid, seq, d, fi)
            changed.append(seq)
    if changed:
        lib.audit(_who(user), "번역 수정", sid, {"seq": changed})
    return redirect(f"/designer/library/source/{sid}?msg=번역 {len(changed)}줄 저장")


@router.post("/designer/library/terms")
async def library_terms(request: Request):
    user = require(request, "designer")
    f = await request.form()
    src, ko = str(f.get("src", "")).strip(), str(f.get("ko", "")).strip()
    back = str(f.get("back", "/designer/library"))
    if src and ko:
        _lib().put_term(Term(src=src, ko=ko, note=str(f.get("note", "")).strip()))
        _lib().audit(_who(user), "확정 번역어", src, {"ko": ko})
    return redirect(back if back.startswith("/designer/") else "/designer/library")


# ---------------------------------------------------------------- 후보 검색
def _order_from_form(f) -> Order:
    brs = []
    for i in range(1, 9):
        code = str(f.get(f"b{i}_code", "")).strip()
        words = split_words(str(f.get(f"b{i}_words", "")))
        if code and words:
            brs.append(BranchQuery(code=code, name=str(f.get(f"b{i}_name", "")).strip(), words=words))
    return Order(area=str(f.get("area", "POL")).strip() or "POL", hwadu=str(f.get("hwadu", "")).strip(),
                 core=split_words(str(f.get("core", ""))), branches=brs, exclude_used=bool(f.get("exclude_used")),
                 exclude_sources=split_words(str(f.get("exclude_sources", ""))),
                 per_branch=max(3, min(10, int(f.get("per_branch", 5) or 5))))


@router.get("/designer/library/search", response_class=HTMLResponse)
def library_search_form(request: Request, session_id: str = ""):
    require(request, "designer")
    sess = session(session_id) if session_id else None
    order = order_from_session(sess) if sess else Order(branches=[BranchQuery(code=c) for c in "ABCDE"])
    return render(request, "library_search.html", order=order, results=None, sessions=list(sessions().values()),
                  session_id=session_id, suggest={})


@router.post("/designer/library/search", response_class=HTMLResponse)
async def library_search(request: Request):
    user = require(request, "designer")
    f = await request.form()
    order = _order_from_form(f)
    lib = _lib()
    suggest = {}
    want = str(f.get("expand", ""))
    if want:
        br = next((b for b in order.branches if b.code == want), None)
        if br:
            suggest[want] = expand_words(_provider(user), order.hwadu, br)
        results = None
    else:
        results = search(lib, order)
        lib.audit(_who(user), "후보 검색", order.area, {"order": order.model_dump(),
                                                     "hits": {k: len(v) for k, v in results.items()}})
    return render(request, "library_search.html", order=order, results=results, sessions=list(sessions().values()),
                  session_id=str(f.get("session_id", "")), suggest=suggest)


# ---------------------------------------------------------------- 준칙 점검 · 원문 대조
def _blank_set() -> check_mod.CheckSet:
    return check_mod.CheckSet(passages=[check_mod.SetPassage(label=x, text="") for x in LABELS])


def _set_from_form(f) -> check_mod.CheckSet:
    ps = []
    trap = str(f.get("trap", ""))
    for x in LABELS:
        text = str(f.get(f"t_{x}", "")).strip()
        try:
            ct = int(f.get(f"ct_{x}", 0) or 0)
        except ValueError:
            ct = 0
        ps.append(check_mod.SetPassage(
            label=x, text=text, prologue=str(f.get(f"pr_{x}", "")).strip(), is_literature=bool(f.get(f"lit_{x}")),
            credit_type=ct, era_region=str(f.get(f"er_{x}", "")).strip(), source_id=str(f.get(f"src_{x}", "")).strip(),
            conflict_with=[c for c in re.findall(r"[가-마]", str(f.get(f"cw_{x}", ""))) if c != x],
            trap=trap == x, translated=bool(f.get(f"tr_{x}"))))
    texts = {"화두": str(f.get("hwadu", "")), "읽기 안내": str(f.get("reading_guide", "")),
             "에세이 문항": str(f.get("essay_prompt", ""))}
    return check_mod.CheckSet(session_id=str(f.get("session_id", "")).strip() or "새 회차",
                              area=str(f.get("area", "POL")).strip() or "POL", passages=ps,
                              credit=str(f.get("credit", "")), student_texts=texts)


@router.get("/designer/library/check", response_class=HTMLResponse)
def library_check(request: Request, session_id: str = "", msg: str = ""):
    require(request, "designer")
    lib = _lib()
    sess = session(session_id) if session_id else None
    if sess:
        cs = check_mod.from_session(sess, lib.links(sess.id))
        rep = check_mod.run(cs, lib, common().forbidden)
    else:
        cs, rep = _blank_set(), None
    return render(request, "library_check.html", cs=cs, rep=rep, sess=sess, sessions=list(sessions().values()),
                  sources=lib.list_sources(), CREDIT=CREDIT_TYPES, msg=msg, LABELS=LABELS)


@router.post("/designer/library/check", response_class=HTMLResponse)
async def library_check_new(request: Request):
    """설계 중인 새 세트(붙여 넣기)를 점검한다."""
    user = require(request, "designer")
    f = await request.form()
    cs = _set_from_form(f)
    lib = _lib()
    rep = check_mod.run(cs, lib, common().forbidden)
    lib.audit(_who(user), "준칙 점검", cs.session_id, {"pass": rep.count("pass"), "fail": rep.count("fail"),
                                                     "review": rep.count("review")})
    return render(request, "library_check.html", cs=cs, rep=rep, sess=None, sessions=list(sessions().values()),
                  sources=lib.list_sources(), CREDIT=CREDIT_TYPES, msg="", LABELS=LABELS, posted=True)


@router.post("/designer/library/check/link")
async def library_link(request: Request):
    user = require(request, "designer")
    f = await request.form()
    sid = str(f.get("session_id", ""))
    if not session(sid):
        raise Forbidden()
    lib = _lib()
    for x in LABELS:
        if f"src_{x}" in f:
            lib.set_link(sid, x, str(f.get(f"src_{x}", "")).strip())
    lib.audit(_who(user), "제시문-원천 연결", sid, lib.links(sid))
    return redirect(f"/designer/library/check?session_id={sid}&msg=원천 연결을 저장했어요")


@router.post("/designer/library/check/usage")
async def library_usage(request: Request):
    """점검한 회차의 대목을 사용 이력에 남긴다(같은 영역 후보 검색에서 '사용됨'으로)."""
    user = require(request, "designer")
    f = await request.form()
    sid = str(f.get("session_id", ""))
    sess = session(sid)
    if not sess:
        raise Forbidden()
    lib = _lib()
    rep = check_mod.run(check_mod.from_session(sess, lib.links(sid)), lib, common().forbidden)
    have = {(u.session_id, u.label) for u in lib.list_usage()}
    n = 0
    links = lib.links(sid)
    for label, c in rep.compares.items():
        src_id = links.get(label) or next((p.spec.source_id for p in sess.passages if p.label == label), "")
        if c.seq_from >= 0 and src_id and (sid, label) not in have:
            lib.add_usage(Usage(source_id=src_id, seq_from=c.seq_from, seq_to=c.seq_to, area=sid.split("-")[0],
                                session_id=sid, label=label))
            n += 1
    lib.audit(_who(user), "사용 이력 기록", sid, {"count": n})
    return redirect(f"/designer/library/check?session_id={sid}&msg=사용 이력 {n}건을 남겼어요")


@router.get("/designer/library/compare", response_class=HTMLResponse)
def library_compare(request: Request, session_id: str, label: str):
    require(request, "designer")
    sess = session(session_id)
    if not sess or label not in LABELS:
        raise Forbidden()
    lib = _lib()
    cs = check_mod.from_session(sess, lib.links(session_id))
    p = next((x for x in cs.passages if x.label == label), None)
    src = lib.get_source(p.source_id) if p and p.source_id else None
    if not p or not src:
        return redirect(f"/designer/library/check?session_id={session_id}&msg=({label})에 원천을 먼저 연결해 주세요")
    pars = lib.paragraphs(src.id)
    c = compare(p.text, pars, use_translation=p.translated)
    lo, hi = (max(1, c.seq_from - 1), c.seq_to + 1) if c.seq_from >= 0 else (1, 12)
    ctx = [x for x in pars if lo <= x.seq <= hi]
    return render(request, "library_compare.html", sess=sess, p=p, src=src, c=c, ctx=ctx,
                  pairs=pair_translation(ctx) if p.translated else [])


@router.get("/designer/library/audit", response_class=HTMLResponse)
def library_audit(request: Request):
    require(request, "designer")
    return render(request, "library_audit.html", rows=_lib().list_audit(300))
