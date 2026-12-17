"""아르케 화두 회차 화면 — 학생(문답·입장 지도·고쳐 쓰기·스틸맨·종합·에세이), 교사(진행·진단 근거·설계 자료).

공개 범위(D10): 학생 화면에는 Session.student_view() 와 학생 자신의 기록만 싣는다. 3부(AI 전용), 2부(교사),
열리지 않은 마당의 내용은 보내지 않는다. 반례 장부 줄 수, 갈래 코드, 함정 단계는 학생 화면에 없다.
"""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

import web.main as _main
from src.arche.content import LABELS, common, session, sessions
from src.arche.engine import ArcheEngine, StageError
from src.arche.state import DISTANCES, STAGE_KO, STAGES, ArcheState
from src.arche.tutor import Tutor
from src.mvp import ai as roles_mod
from web.main import Forbidden, redirect, render, require

router = APIRouter()
OPEN_PASSAGES = {"m2", "m3", "m4", "m5", "essay", "done"}


def _provider(user: dict):
    try:
        return roles_mod.get_roles(demo=bool(user.get("is_demo"))).get("provider")
    except Exception:
        return None


def _load(user: dict, sid_session: str, student_id: str | None = None):
    sess = session(sid_session)
    if not sess:
        raise Forbidden()
    state = _main.get_store().load(student_id or user["id"])
    ast = ArcheState.model_validate(state.arche or {})
    eng = ArcheEngine(ast, sess, Tutor(_provider(user)) if not student_id else Tutor(None))
    return state, eng


def _save(state, eng: ArcheEngine, user: dict) -> None:
    state.arche = eng.state.model_dump(mode="json")
    _main.get_store().save(state, is_demo=state.student_id.startswith("demo-"), name=user.get("name", ""))


def _mode_text(text: str, school: bool = True) -> str:
    """'(학교 모드에서만 표시)' / '(개인 모드에서만 표시)' 문장을 학습 방식에 맞게 고른다.
    지금은 모든 학생이 담당 선생님이 있는 학교 모드로 배정된다."""
    import re
    keep, drop = ("학교", "개인") if school else ("개인", "학교")
    out = []
    for sent in re.split(r"(?<=[.。])\s+", text or ""):
        if f"({drop} 모드에서만 표시)" in sent or sent.startswith(f"({drop} 모드)"):
            continue
        out.append(sent.replace(f"({keep} 모드에서만 표시)", "").replace(f"({keep} 모드) ", "").strip())
    return " ".join(x for x in out if x)


def _page(request: Request, user: dict, eng: ArcheEngine, error: str = "", form: dict | None = None,
          **extra) -> HTMLResponse:
    r = eng.run
    sess = eng.sess
    view = sess.student_view()
    view["rules_text"] = _mode_text(view.get("rules_text", ""))
    view["essay_prompt"] = _mode_text(view.get("essay_prompt", ""))
    stage = r.stage if r else "rules"
    return render(request, "arche_session.html", s=view, r=r, stage=stage, STAGE_KO=STAGE_KO, STAGES=STAGES,
                  show_passages=stage in OPEN_PASSAGES, DISTANCES=DISTANCES, m3=eng.m3_status(),
                  m4_done=eng.m4_done(), far=eng.farthest_candidates(), need_branch=eng.need_branch_choice(),
                  branches={k: b.name for k, b in sess.pack.branches.items()}, cfg=common().config,
                  card=eng.concept_card() if stage == "done" else {}, recs=eng.recommend() if stage == "done" else [],
                  variation=sess.variation_notice, inherited=(r.inherits_from if r else {}) or {},
                  error=error, form=form or {}, **extra)


# ---------------------------------------------------------------- 학생
@router.get("/arche", response_class=HTMLResponse)
def arche_home(request: Request):
    user = require(request, "student")
    state = _main.get_store().load(user["id"])
    ast = ArcheState.model_validate(state.arche or {})
    rows = []
    for s in sessions().values():
        run = ast.runs.get(s.id)
        rows.append({"s": s, "run": run, "stage": STAGE_KO.get(run.stage, "") if run else ""})
    return render(request, "arche_home.html", rows=rows, has_rep=bool(ast.representative))


@router.get("/arche/{sid}", response_class=HTMLResponse)
def arche_session(request: Request, sid: str, err: str = ""):
    user = require(request, "student")
    _, eng = _load(user, sid)
    return _page(request, user, eng, error=err)


_ACTIONS = {"start", "say", "v0", "stance", "m2done", "revise", "m4", "steelman", "branch", "m5", "synthesis", "essay"}


@router.get("/arche/{sid}/{action}")
def arche_action_get(request: Request, sid: str, action: str):
    """보내기 뒤 새로고침·뒤로 가기로 동작 주소를 GET으로 열면 회차 화면으로 돌려보낸다."""
    require(request, "student")
    if action not in _ACTIONS:
        raise Forbidden()
    return redirect(f"/arche/{sid}")


def _act(request: Request, sid: str, fn, form=None):
    user = require(request, "student")
    state, eng = _load(user, sid)
    try:
        out = fn(eng)
    except StageError as e:
        _save(state, eng, user)        # 학생 글은 잃지 않는다: 기록을 남기고, 방금 쓴 글은 입력 칸에 되돌려 놓는다
        kept = {k: str(v) for k, v in (form or {}).items()}
        kept["_f"] = request.url.path.rstrip("/").rsplit("/", 1)[-1]
        return _page(request, user, eng, error=str(e), form=kept)
    _save(state, eng, user)
    if isinstance(out, HTMLResponse):
        return out
    return redirect(f"/arche/{sid}#now")


@router.post("/arche/{sid}/start")
async def arche_start(request: Request, sid: str):
    return _act(request, sid, lambda e: e.start())


@router.post("/arche/{sid}/say")
async def arche_say(request: Request, sid: str):
    f = await request.form()
    return _act(request, sid, lambda e: e.say(str(f.get("text", "")), counter=bool(f.get("counter"))), form=f)


@router.post("/arche/{sid}/v0")
async def arche_v0(request: Request, sid: str):
    f = await request.form()
    return _act(request, sid, lambda e: e.save_v0(str(f.get("text", ""))), form=f)


@router.post("/arche/{sid}/stance")
async def arche_stance(request: Request, sid: str):
    f = await request.form()
    crit = [str(f.get("crit1", "")).strip() or str(f.get("pick1", "")), str(f.get("crit2", "")).strip() or str(f.get("pick2", ""))]
    rows = {lab: {"c1": str(f.get(f"c1_{lab}", "")), "c2": str(f.get(f"c2_{lab}", "")), "dist": str(f.get(f"d_{lab}", ""))}
            for lab in LABELS}
    return _act(request, sid, lambda e: e.save_stance(crit, rows, str(f.get("unknown_reason", ""))), form=f)


@router.post("/arche/{sid}/m2done")
async def arche_m2done(request: Request, sid: str):
    return _act(request, sid, lambda e: e.finish_m2())


@router.post("/arche/{sid}/revise")
async def arche_revise(request: Request, sid: str):
    f = await request.form()
    return _act(request, sid, lambda e: e.revise(str(f.get("text", "")), str(f.get("reason", "")), str(f.get("kept", ""))), form=f)


@router.post("/arche/{sid}/m4")
async def arche_m4(request: Request, sid: str):
    return _act(request, sid, lambda e: e.go_m4())


@router.post("/arche/{sid}/steelman")
async def arche_steelman(request: Request, sid: str):
    f = await request.form()
    return _act(request, sid, lambda e: e.save_steelman(str(f.get("farthest", "")), str(f.get("text", ""))), form=f)


@router.post("/arche/{sid}/branch")
async def arche_branch(request: Request, sid: str):
    f = await request.form()
    return _act(request, sid, lambda e: e.choose_branch(str(f.get("branch", ""))), form=f)


@router.post("/arche/{sid}/m5")
async def arche_m5(request: Request, sid: str):
    return _act(request, sid, lambda e: e.go_m5())


@router.post("/arche/{sid}/synthesis")
async def arche_synthesis(request: Request, sid: str):
    f = await request.form()
    return _act(request, sid, lambda e: e.save_synthesis(str(f.get("synthesis", "")), str(f.get("remaining", ""))), form=f)


@router.post("/arche/{sid}/essay")
async def arche_essay(request: Request, sid: str):
    f = await request.form()
    user = require(request, "student")
    state, eng = _load(user, sid)
    try:
        res = eng.submit_essay(str(f.get("text", "")), confirm=bool(f.get("confirm")))
    except StageError as e:
        return _page(request, user, eng, error=str(e), form={"text": str(f.get("text", "")), "_f": "essay"})
    _save(state, eng, user)
    if res == "warn":
        n = len(eng.run.essay)
        cfg = common().config
        return _page(request, user, eng, error=f"지금 {n}자예요. 권장 분량은 {cfg['essay_min']}~{cfg['essay_max']}자예요. "
                                                "그대로 내려면 아래 '이대로 제출'을 눌러 주세요.", essay_confirm=True)
    return redirect(f"/arche/{sid}#now")


# ---------------------------------------------------------------- 교사
def _students(user: dict) -> list[dict]:
    from web.accounts import visible_students
    return visible_students(user)


@router.get("/teacher/arche", response_class=HTMLResponse)
def teacher_arche(request: Request):
    user = require(request, "teacher")
    rows = []
    for s in sorted(_students(user), key=lambda x: x.get("display_name") or x["id"]):   # 이름순 (서열표 금지)
        st = _main.get_store().load(s["id"])
        ast = ArcheState.model_validate(st.arche or {})
        for run in ast.runs.values():
            ai = run.ai_turns()
            rows.append({"s": s, "run": run, "stage": STAGE_KO.get(run.stage, run.stage),
                         "basic": sum(1 for t in ai if t.validation and t.validation.basic_used), "ai": len(ai)})
    return render(request, "arche_teacher.html", rows=rows, sessions=list(sessions().values()))


@router.get("/teacher/arche/design/{sid}", response_class=HTMLResponse)
def teacher_arche_design(request: Request, sid: str):
    require(request, "teacher")
    sess = session(sid)
    if not sess:
        raise Forbidden()
    return render(request, "arche_design.html", sess=sess, com=common())


@router.get("/teacher/arche/{student}/{sid}", response_class=HTMLResponse)
def teacher_arche_run(request: Request, student: str, sid: str):
    user = require(request, "teacher")
    if student not in {s["id"] for s in _students(user)}:
        raise Forbidden()
    _, eng = _load(user, sid, student_id=student)
    if not eng.run:
        return redirect("/teacher/arche")
    return render(request, "arche_teacher_run.html", r=eng.run, sess=eng.sess, STAGE_KO=STAGE_KO,
                  diag=eng.diagnosis(), m3=eng.m3_status(), student=student, card=eng.concept_card(),
                  defense=eng.sess.pack.defense.get(eng.run.defense.branch), internals=user["role"] == "admin")


def _teacher_act(request: Request, student: str, sid: str, fn):
    user = require(request, "teacher")
    who = next((s for s in _students(user) if s["id"] == student), None)
    if not who:
        raise Forbidden()
    state, eng = _load(user, sid, student_id=student)
    if not eng.run:
        return redirect("/teacher/arche")
    fn(eng)
    state.arche = eng.state.model_dump(mode="json")
    _main.get_store().save(state, is_demo=student.startswith("demo-"), name=who.get("display_name", ""))
    return redirect(f"/teacher/arche/{student}/{sid}")


@router.post("/teacher/arche/{student}/{sid}/confirm")
async def teacher_arche_confirm(request: Request, student: str, sid: str):
    """두 줄 진단을 교사가 다듬어 확정한다(학교 모드: 확정한 뒤에만 학생에게 보인다)."""
    f = await request.form()

    def go(eng):
        tl = dict(eng.run.two_lines or {})
        if not tl:
            return
        tl["did"] = str(f.get("did", "")).strip() or tl.get("did", "")
        tl["next"] = str(f.get("next", "")).strip() or tl.get("next", "")
        tl["teacher_confirmed"], tl["draft"] = True, False
        eng.run.two_lines = tl
    return _teacher_act(request, student, sid, go)


@router.post("/teacher/arche/{student}/{sid}/reopen")
async def teacher_arche_reopen(request: Request, student: str, sid: str):
    """위기 신호로 멈춘 문답을, 교사가 학생과 이야기한 뒤 다시 연다."""
    return _teacher_act(request, student, sid, lambda eng: eng.reopen())


def _gloss(text: str, gl: list[dict]):
    """확인된 낱말 풀이만 점선 밑줄과 뜻 풍선으로 단다(뜻은 title·aria 속성)."""
    from markupsafe import Markup, escape
    out = str(escape(text or ""))
    for g in gl or []:
        w = str(escape(g["word"]))
        out = out.replace(w, f'<span class="gloss" tabindex="0" title="{escape(g["meaning"])}" '
                             f'aria-label="{w}: {escape(g["meaning"])}">{w}</span>', 1)
    return Markup(out)


_main.env.filters["gloss"] = _gloss
