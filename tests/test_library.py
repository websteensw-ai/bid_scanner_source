"""출제 파이프라인 1단계: 원천 서고(FR-1·2) · 후보 검색(FR-4) · 준칙 점검(FR-6) · 원문 대조(FR-7) · NF-1·2·3·4·7·8."""
import io
import random
import zipfile

import pytest
from fastapi.testclient import TestClient

from src.arche.content import common, session, sessions
from src.library import check as check_mod
from src.library.compare import compare, passage_text
from src.library.models import Controversy, Paragraph, Source
from src.library.search import BranchQuery, Order, order_from_session, search
from src.library.store import MemoryLibrary
from src.library.text import anchor, read_upload, split_paragraphs
from web import store as store_mod
from web.accounts import hash_pw
from web.main import app

FILLER = ("바다는 오늘도 잔잔하다. 갈매기 몇 마리가 방파제 위를 맴돌고, 어부들은 그물을 손질한다. "
          "항구의 아침은 늘 비슷하게 시작되지만 사람들의 표정은 날마다 조금씩 다르다.")
DISTRACT = ["요리할 때는 불 조절이 가장 중요하다. 센 불에 볶으면 겉만 타고 속은 익지 않는다.",
            "등산로 입구에는 안내판이 서 있다. 정상까지 두 시간이 걸린다고 적혀 있다.",
            "도서관의 오래된 책에서는 특유의 냄새가 난다. 사람들은 그 냄새를 좋아한다."]


def _pars(sid, text):
    return [Paragraph(source_id=sid, seq=i, text=t, anchor=anchor(t)) for i, t in enumerate(split_paragraphs(text), 1)]


def _library_with_sessions():
    """서고: 회차 제시문을 각각 '원고' 한가운데에 끼워 넣은 원천 + 엉뚱한 원천들."""
    lib = MemoryLibrary()
    for sid, sess in sessions().items():
        for p in sess.passages:
            src_id = f"{sid}-{p.label}"
            body = "\n\n".join([FILLER, passage_text(p).replace("\n", "\n\n"), FILLER])
            lib.put_source(Source(id=src_id, title=f"{sid} ({p.label}) 원고", author="박경귀"), _pars(src_id, body))
    for i, t in enumerate(DISTRACT):
        sid = f"X-{i}"
        lib.put_source(Source(id=sid, title="딴 글", author="누군가"), _pars(sid, "\n\n".join([t] * 6)))
    return lib


# ---------------------------------------------------------------- 글 읽기(FR-1)
def _zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n, t in files.items():
            z.writestr(n, t)
    return buf.getvalue()


def test_read_upload_formats():
    assert read_upload("a.txt", "첫 문단\n\n둘째 문단".encode("cp949")) == "첫 문단\n\n둘째 문단"
    w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    docx = _zip({"word/document.xml": f'<w:document {w}><w:body><w:p><w:r><w:t>정의란</w:t></w:r><w:r><w:t> 무엇인가</w:t></w:r></w:p>'
                                      f'<w:p><w:r><w:t>둘째</w:t></w:r></w:p></w:body></w:document>'})
    assert read_upload("a.docx", docx) == "정의란 무엇인가\n\n둘째"
    h = 'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph"'
    hwpx = _zip({"Contents/section0.xml": f'<hs:sec xmlns:hs="x" {h}><hp:p><hp:run><hp:t>한글 문서</hp:t></hp:run></hp:p>'
                                          f'<hp:p><hp:run><hp:t>둘째 문단</hp:t></hp:run></hp:p></hs:sec>'})
    assert read_upload("a.hwpx", hwpx) == "한글 문서\n\n둘째 문단"
    for bad in ("a.hwp", "a.pdf"):
        with pytest.raises(ValueError):
            read_upload(bad, b"x")


# ---------------------------------------------------------------- 후보 검색(FR-4, P1·NF-8)
def test_search_recalls_session_passages_and_is_deterministic():
    lib = _library_with_sessions()
    for sid, sess in sessions().items():
        order = order_from_session(sess)
        res = search(lib, order)
        found = {c.source_id for cs in res.values() for c in cs}
        want = {f"{sid}-{p.label}" for p in sess.passages}
        assert len(found & want) >= len(want) - 1, (sid, want - found)
        assert not any(c.source_id.startswith("X-") for cs in res.values() for c in cs[:2])
        assert search(lib, order) == res                       # NF-8 같은 주문서 → 같은 결과
        for cs in res.values():
            assert all(c.text and c.chars == len(c.text) for c in cs) or all(c.chars > 0 for c in cs)


def test_search_marks_used_and_excludes():
    lib = MemoryLibrary()
    lib.put_source(Source(id="A", title="정의"), _pars("A", "정의는 각자에게 그의 몫을 주는 것이다. 몫을 정하는 기준이 문제다."))
    from src.library.models import Usage
    lib.add_usage(Usage(source_id="A", seq_from=1, seq_to=1, area="POL", session_id="POL-01", label="가"))
    order = Order(area="POL", branches=[BranchQuery(code="A", words=["정의", "몫"])], exclude_used=False)
    c = search(lib, order)["A"][0]
    assert c.used == ["POL-01(가)"]
    order.exclude_used = True
    assert search(lib, order)["A"] == []


# ---------------------------------------------------------------- 원문 대조(FR-7, P2)
SRC = ("사람은 누구나 자기 몫을 원한다. 그러나 몫을 정하는 사람이 자기 몫부터 챙긴다면 나눔은 공정할 수 없다.\n\n"
       "그래서 옛사람들은 나누는 사람이 마지막에 고르게 했다. 이것이 케이크 자르기의 지혜다. 자른 사람은 남은 조각을 갖는다.")


def test_compare_exact_supplement_and_gap():
    pars = _pars("S", SRC)
    ok = compare("사람은 누구나 자기 몫을 원한다. 그러나 몫을 정하는 사람이 자기 몫부터 챙긴다면 나눔은 공정할 수 없다.", pars)
    assert all(u.status == "exact" for u in ok.units) and (ok.seq_from, ok.seq_to) == (1, 1)
    sup = compare("그래서 옛사람들은 나누는 사람(분배자)이 마지막에 고르게 했다.", pars)
    assert sup.units[0].status == "supplement" and sup.units[0].supplements == ["분배자"]
    gap = compare("사람은 누구나 자기 몫을 원한다. 그래서 옛사람들은 나누는 사람이 마지막에 고르게 했다.", pars)
    assert any(u.gap for u in gap.units)                        # 생략 표시 없이 빠짐
    marked = compare("사람은 누구나 자기 몫을 원한다. (…) 그래서 옛사람들은 나누는 사람이 마지막에 고르게 했다.", pars)
    assert not any(u.gap for u in marked.units)


def test_compare_detects_every_single_char_change():
    """P2: 직접 인용 제시문의 한 글자 변조 20건을 모두 잡는다."""
    pars = _pars("S", SRC)
    excerpt = SRC.replace("\n\n", " ")
    rng = random.Random(7)
    spots = [i for i, ch in enumerate(excerpt) if "가" <= ch <= "힣"]
    for i in rng.sample(spots, 20):
        bad = excerpt[:i] + ("하" if excerpt[i] != "하" else "다") + excerpt[i + 1:]
        c = compare(bad, pars)
        assert any(u.status == "mismatch" for u in c.units), bad


# ---------------------------------------------------------------- 준칙 점검(FR-6)
def _items(rep, code=None, label=None):
    return [i for i in rep.items if (code is None or i.code == code) and (label is None or i.label == label)]


def test_check_pol01_lengths_and_structure():
    rep = check_mod.run(check_mod.from_session(session("POL-01")), None, common().forbidden)
    fails = {(i.code, i.label) for i in rep.items if i.status == "fail"}
    assert any(lbl == "다" for _, lbl in fails) and any(lbl == "마" for _, lbl in fails)
    ga = [i for i in rep.items if i.label == "가" and "분량" in i.title]
    assert ga and ga[0].status == "review"                      # 결정 8 분량 예외 → 실패 대신 확인 필요
    titles = " ".join(i.title for i in rep.items)
    for t in ("함정", "충돌", "문학", "출처", "저작권", "논란"):
        assert t in titles, t


def test_check_new_set_rules():
    long_p = "가" * 400 + "\n" + "나" * 400
    ps = [check_mod.SetPassage(label=x, text=long_p, credit_type=1, era_region="한국") for x in "가나다라마"]
    rep = check_mod.run(check_mod.CheckSet(session_id="T", passages=ps), None, [])
    assert any(i.status == "fail" and "함정" in i.title for i in rep.items)       # 함정 없음
    assert any(i.status == "fail" and "충돌" in i.title for i in rep.items)       # 충돌 쌍 없음
    ps[1].trap, ps[0].conflict_with = True, ["다"]
    rep = check_mod.run(check_mod.CheckSet(session_id="T", passages=ps), None, [])
    assert not any(i.status == "fail" and "함정" in i.title for i in rep.items)
    one = [check_mod.SetPassage(label="가", text="짧은 글")]
    rep = check_mod.run(check_mod.CheckSet(session_id="T", passages=one), None, [])
    assert any(i.status == "fail" and i.label == "가" for i in rep.items)


def test_check_uses_library_for_source_match():
    lib = _library_with_sessions()
    sess = session("POL-01")
    links = {p.label: f"POL-01-{p.label}" for p in sess.passages}
    rep = check_mod.run(check_mod.from_session(sess, links), lib, common().forbidden)
    assert set(rep.compares) == set(links)
    for lbl, c in rep.compares.items():
        assert c.seq_from == 2, lbl                              # 원고 둘째 문단부터


def test_copyright_and_controversy_rules():
    s = Source(id="E", title="외부 원고", copyright="unknown")
    assert s.approvable()[0] is False
    s = Source(id="E", title="외부 원고", copyright="licensed")
    assert s.approvable()[0] is False                           # 이용 허락 근거 없음
    s.permission = "2026-12 서면 동의"
    assert s.approvable()[0] is True
    assert Controversy(kind="친일").complete() is False         # NF-4 근거 없이 표시 불가
    assert Controversy(kind="친일", basis="친일인명사전", link="x", checked_on="2026-12-18").complete()


# ---------------------------------------------------------------- 화면(NF-1·2·7)
@pytest.fixture()
def web(monkeypatch):
    m = store_mod.MemoryStore()
    monkeypatch.setattr("web.main.get_store", lambda: m)
    lib = MemoryLibrary()
    monkeypatch.setattr("web.library.get_library", lambda: lib)
    for aid, lid, role in (("u-s", "stud1", "student"), ("u-d", "des1", "designer"), ("u-t", "teach1", "teacher")):
        m.account_create(aid, lid, hash_pw("pass-1234"), role, lid, "seed")
        m.account_update(aid, {"must_change_pw": False})

    def as_(lid):
        c = TestClient(app)
        c.post("/login", data={"login_id": lid, "password": "pass-1234"})
        return c
    return as_, lib


def test_only_designer_reaches_library(web):
    as_, lib = web
    for lid in ("stud1", "teach1"):
        c = as_(lid)
        for path in ("/designer/library", "/designer/library/search", "/designer/library/check", "/designer/library/audit"):
            assert c.get(path, follow_redirects=False).status_code in (303, 403), (lid, path)
        assert c.post("/designer/library/upload", data={"text": "x"}, follow_redirects=False).status_code in (303, 403)
        assert "/designer/library" not in c.get("/").text
    assert lib.list_sources() == []


def test_designer_flow(web):
    as_, lib = web
    d = as_("des1")
    assert "출제 도구" in d.get("/designer/library").text
    body = SRC + "\n\n" + FILLER
    r = d.post("/designer/library/upload", files=[("files", ("몫.txt", body.encode("utf-8"), "text/plain"))],
               data={"author": "박경귀", "kind": "work", "credit_type": "1", "copyright": "own", "lang": "ko"})
    assert r.status_code == 200 and "등록" in r.text
    src = lib.list_sources()[0]
    assert src.title == "몫" and src.paragraphs == 3
    page = d.get(f"/designer/library/source/{src.id}").text
    assert "케이크 자르기" in page
    r = d.post("/designer/library/search", data={"area": "POL", "b1_code": "A", "b1_name": "분배", "b1_words": "몫, 나눔",
                                                  "per_branch": "5"})
    assert src.id in r.text and "<mark>" in r.text
    assert "POL-01" in d.get("/designer/library/check?session_id=POL-01").text
    r = d.post("/designer/library/check", data={"session_id": "T", "t_가": SRC, "ct_가": "1", "src_가": src.id})
    assert "점검 결과" in r.text and "실패" in r.text
    actions = [a["action"] for a in lib.list_audit()]
    assert {"원천 등록", "후보 검색", "준칙 점검"} <= set(actions)  # NF-7
    assert "원천 등록" in d.get("/designer/library/audit").text


def test_student_pages_do_not_import_library():
    """NF-2: 학생 화면 모듈은 서고를 불러오지 않는다."""
    import pathlib
    for f in ("web/arche.py", "web/mvp.py", "web/think.py", "src/arche/engine.py", "src/arche/tutor.py"):
        t = pathlib.Path(f).read_text(encoding="utf-8")
        assert "src.library" not in t and "from web import library" not in t, f
    sess = session("POL-01")
    view = sess.passages[0].student_view() if hasattr(sess.passages[0], "student_view") else {}
    assert "spec" not in view


def test_clean_blog_keeps_body_drops_noise():
    from src.library.text import clean_blog
    raw = ("classic 14 장 보댕의 국가론/박경귀의 행복한 고전읽기\n프로파일\n 박경귀 ・ 2012. 1. 24. 12:08\nURL 복사  통계\n"
           "본문 기타 기능\n국가론\n저자\n장 보댕\n출판\n책세상\n\ufeff\n\u200b\n프랑스의 장 보댕\n"
           "정치사상에 관한 고전 읽기의 가장 큰 고충중의 하나는 당대의 정치사회상을 파악하는 일이다.\n")
    body, meta = clean_blog(raw)
    assert body == "정치사상에 관한 고전 읽기의 가장 큰 고충중의 하나는 당대의 정치사회상을 파악하는 일이다."
    assert meta["posted"] == "2012-01-24" and "장 보댕" in meta["book"] and "보댕" in meta["heading"]


def test_memory_search_ranks_before_limit():
    """앞 ID 원천이 결과를 다 차지하지 않는다(맞은 낱말 수로 먼저 줄 세움)."""
    lib = MemoryLibrary()
    for i in range(5):
        lib.put_source(Source(id=f"A-{i}", title="a"), _pars(f"A-{i}", "정의에 관한 짧은 이야기."))
    lib.put_source(Source(id="Z", title="z"), _pars("Z", "정의와 공정과 분배를 함께 다룬 글이다."))
    got = lib.search(["정의", "공정", "분배"], limit=2)
    assert got[0].source_id == "Z"
