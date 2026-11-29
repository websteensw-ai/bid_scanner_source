"""공개 첫 화면 — 웹 초기 화면 상세 설계서 v1.0 (두 트랙·문답 체험·시작점 진단)."""
from fastapi.testclient import TestClient

from web.landing import STAGES, TOPICS, finder_rec, lab_question
from web.main import app


def test_anonymous_root_shows_landing_with_two_tracks():
    c = TestClient(app)
    r = c.get("/", follow_redirects=False)
    assert r.status_code == 200
    for s in ("답을 주지 않는다", "기초 다지기 트랙", "실전학습 트랙", "아르케 과정", "논술학습 6단계",
              "대학별 기출문제 풀기", "대학별 모의문제 풀기", "SOCRATIC DIALOGUE LAB", "DIAGNOSTIC FINDER"):
        assert s in r.text
    assert "2027 하반기 개설" in r.text            # 실전학습 트랙은 아직 열리지 않았음을 밝힌다


def test_logged_in_root_goes_to_learning_and_intro_stays_open():
    c = TestClient(app)
    c.post("/login", data={"login_id": "test", "password": "testpoc"})
    assert c.get("/", follow_redirects=False).headers["location"] == "/mvp"
    assert "학습으로 돌아가기" in c.get("/intro").text
    assert "실전학습 트랙" in c.get("/praxis").text


def test_lab_three_questions_without_model_answer():
    c = TestClient(app)
    first = "인간만이 감정을 느끼고 공감할 수 있기 때문입니다."
    r = c.post("/lab", data={"topic": "ai", "text": first})
    assert "PHASE 01 · 전제 점검" in r.text and "감정" in r.text and "1 / 3" in r.text
    r = c.post("/lab", data={"topic": "ai", "a0": first, "text": "감정은 스스로 느끼는 내면의 상태라고 봐요."})
    assert "PHASE 02 · 반례 직면" in r.text
    r = c.post("/lab", data={"topic": "ai", "a0": first, "a1": "x" * 10, "text": "흉내만으로는 느낀다고 할 수 없어요."})
    assert "PHASE 03 · 논증 재구성" in r.text
    r = c.post("/lab", data={"topic": "ai", "a0": first, "a1": "x" * 10, "a2": "y" * 10, "text": "책임을 지는 주체일 때 고유하다."})
    assert "다시 세운 주장" in r.text and "모범 답안을 보여 주지 않습니다" in r.text
    assert "한 문장 이상" in c.post("/lab", data={"topic": "ai", "text": "네"}).text
    assert "PHASE" not in c.post("/lab", data={"topic": "merit", "reset": "1", "a0": first}).text
    assert "<script>" not in c.post("/lab", data={"topic": "ai", "text": "<script>alert(1)</script> 입니다"}).text


def test_lab_questions_follow_student_words():
    for k in TOPICS:
        qs = [lab_question(k, i, "공정은 노력한 만큼 보상받는 것이다")["text"] for i in (1, 2, 3)]
        assert all("?" in q for q in qs) and len(set(qs)) == 3
    assert "‘노력’" in lab_question("merit", 1, "노력한 만큼 보상받아야 한다")["text"]


def test_finder_recommends_start_stage():
    assert finder_rec("new", "concept", "deep") == "basic"
    assert finder_rec("read", "concept", "deep") == "arche"
    assert finder_rec("read", "structure", "deep") == "six"
    assert finder_rec("real", "time", "fast") == "praxis"
    r = TestClient(app).post("/finder", data={"exp": "read", "pain": "concept", "pace": "deep"})
    assert "아르케 과정" in r.text and "TRACK 01 / STAGE 02" in r.text
    assert [s["id"] for s in STAGES if s["ready"]] == ["basic", "arche", "six"]
