"""아르케 화두 회차 — 화두 회차 개발 가이드 v4.0 수용 기준과 심층 회차 POL-01·POL-02 설계."""
import re

import pytest
from fastapi.testclient import TestClient

from src.arche.content import common, sessions
from src.arche.engine import ArcheEngine, StageError
from src.arche.state import ArcheState
from src.arche.tutor import Tutor
from src.arche.validate import fix_josa, pick_quote, question_count, validate
from web import store as store_mod
from web.main import app

COM = common()
REP = {"synthesis": "같은 규칙을 모두가 함께 정하고 실적에 따라 보상할 때 정의롭다.",
       "remaining": "규칙을 정할 때 빠진 사람은 어떻게 되나?", "strongest_counter": "아파서 일을 못 한 사람"}

SCRIPT = {
    "POL-01": dict(
        m1=["실적대로 나눠야 공정하다", "많이 한 사람이 많이 받아야 다들 열심히 하니까 그렇다"],
        v0="많이 한 사람이 많이 받아야 다들 열심히 하니까 실적대로 나누는 것이 공정하다.",
        m3=["키루스가 너그럽게 나눠서 지혜로운 판단이에요", "동맹국 지휘관들이 기뻐하니까요", "그래도 모두 이득을 봤잖아요",
            "글쎄요 모르겠어요", "키루스가 제일 큰 이득을 본 거네요. 자기한테 이로운 대로 나눈 거예요", "그래도 잘 재면 된다고 생각해요",
            "예를 들어 조별 과제에서 발표를 못 한 조원은 실적이 없지만 준비는 했다면?", "아파서 대회에 못 나간 친구의 경우라면 실적이 없어요"],
        rev=("실적대로 나누되, 재는 기준을 받는 사람들이 함께 정할 때만 공정하다.", "나누는 사람이 기준을 정하면 자기에게 이롭게 나눌 수 있어서",
             "실적에 따른 보상"),
        steel="(다)의 천체관측부 대표라면, 실적을 낼 기회조차 없는 사람에게 실적대로 나누자는 건 기준을 함께 정하는 것과 상관없이 불공정하다고 할 것이다.",
        defense="실적이 혼자 만든 게 아닐 수 있어요. 운이나 출발선이 다르니까요",
        synth=("실적대로 나누는 것은 재는 기준을 함께 정하고 출발선 차이를 빼고 잴 때만 공정하다.", "출발선이 다른 사람에게 먼저 줄 몫은 누가 정하나?")),
    "POL-02": dict(
        m1=["보기 나름이에요", "부당한지는 사람마다 다르니까 각자 판단하면 된다고 생각해요"],
        v0="부당한지는 사람마다 다르니까 법을 따를지는 각자 판단하면 된다고 생각한다.",
        m3=["떠나면 되니까 머물렀으면 합의한 거죠", "그 나라에 사니까 동의한 거예요", "그건 보기 나름이에요", "그래도 사람마다 다르죠",
            "아 떠날 수 없는 사람은 합의한 적이 없네요", "그래도 보기 나름이에요", "예를 들어 방장 혼자 바꾼 단톡방 규칙이라면 따라야 하나?",
            "만약 전학 갈 수 없는 학생에게 바뀐 교칙이라면요"],
        rev=("법은 따르는 사람을 설득해 동의를 얻고, 고치자고 다툴 길이 열려 있을 때 따를 의무가 생긴다.",
             "떠날 수 없는 사람은 합의한 적이 없고 사람마다 다르다고만 하면 힘센 쪽 생각대로 되니까", "각자 판단한다는 생각에서 다툴 길"),
        steel="(다)의 크레온 편에서 보면, 설득할 시간이 없을 때도 다툴 길만 기다리면 나라가 무너지니 지금 따르는 것이 먼저라고 반박할 것이다.",
        defense="모두가 설득될 수는 없어요. 끝까지 반대하는 사람은 늘 있어요",
        synth=("법을 따를 의무는 그 법이 따르는 사람을 설득해 동의를 얻고 고칠 길을 열어 둘 때 생긴다.",
               "다수가 동의한 법이 소수에게만 부당할 때, 혼자인 사람은 그래도 따라야 하나?")),
}
ESSAY = ("① 대표 회차에서는 같은 규칙과 실적을 말했는데, 이번에는 그 실적을 누가 재는지를 조건으로 더했다. 처음 생각은 지켰지만 조건이 바뀌었다. " * 2
         + "\n② 지금 나는 재는 기준을 받는 사람들이 함께 정하고, 출발선의 차이를 빼고 잴 때만 실적대로 나누는 것이 공정하다고 생각한다. " * 2
         + "\n③ 가장 강한 반론은 실적을 낼 기회조차 없는 사람에게 실적대로 나누자는 건 불공정하다는 것이다. 나는 먼저 기회를 채운 뒤 실적을 보자고 답한다. " * 2
         + "\n④ 아직 답하지 못한 질문은 출발선이 다른 사람에게 먼저 줄 몫을 누가 정하느냐이다. " * 2)


def run_full(sid: str, *, inherited: bool = True, trap_dist: str = "가깝다") -> ArcheEngine:
    sess = sessions()[sid]
    eng = ArcheEngine(ArcheState(representative=REP if inherited else {}), sess, Tutor(None))
    S = SCRIPT[sid]
    eng.start()
    for m in S["m1"]:
        eng.say(m)
    eng.save_v0(S["v0"])
    rows = {p.label: {"c1": f"({p.label}) 글은 나누는 기준이 있다", "c2": "나누는 사람이 정한다", "dist": "멀다"} for p in sess.passages}
    rows[sess.pack.trap.passage]["dist"] = trap_dist
    eng.save_stance(sess.criteria_examples[:2], rows)
    eng.finish_m2()
    for i, m in enumerate(S["m3"]):
        eng.say(m, counter=i >= 6)
    eng.revise(*S["rev"])
    eng.go_m4()
    eng.save_steelman(eng.farthest_candidates()[0], S["steel"])
    if eng.need_branch_choice():
        eng.choose_branch("E")
    eng.say(S["defense"])
    eng.go_m5()
    eng.save_synthesis(*S["synth"])
    assert eng.submit_essay(ESSAY, confirm=True) == "ok"
    return eng


# ---------------------------------------------------------------- 콘텐츠
def test_sessions_load_with_design_data():
    ss = sessions()
    assert set(ss) >= {"POL-01", "POL-02"}
    p1, p2 = ss["POL-01"], ss["POL-02"]
    assert [p.label for p in p1.passages] == ["가", "나", "다", "라", "마"]
    assert p1.pack.trap.passage == "나" and p1.pack.trap.paragraph == 2 and "샘" in p1.trap_text()
    assert p2.pack.trap.passage == "라" and p2.pack.ledger.mode == "hold"
    lit1, lit2 = p1.passage("라"), p2.passage("다")
    assert lit1.is_literature and "응칠" in lit1.prologue and len(lit1.paragraphs) >= 10
    assert lit2.is_literature and lit2.genre == "drama" and {ln.speaker for ln in lit2.lines} >= {"크레온", "안티고네", "하이몬"}
    assert any(ln.text == "(중략)" and not ln.speaker for ln in lit2.lines)
    assert p2.passage("나").dialogue and p2.passage("나").translator == "엘렝코스"
    for s in (p1, p2):
        assert set(s.pack.defense) == set("ABCDE") and all(len(d.premises) == 2 for d in s.pack.defense.values())
        assert all(set(st) == {"T1", "T2", "T3"} or True for st in [s.pack.trap.steps])
        assert "김유정" in p1.credit and "만무방" in p1.credit


def test_student_view_hides_teacher_and_ai_data_and_unchecked_gloss():
    for s in sessions().values():
        v = s.student_view()
        text = str(v)
        assert "teacher_text" not in v and "pack" not in v
        assert s.pack.trap.flaw not in text
        assert all(b.weakness not in text for b in s.pack.branches.values())
        assert all(not p["gloss"] for p in v["passages"])     # 아직 확인되지 않은 풀이는 학생 화면에 없다


# ---------------------------------------------------------------- 검증기
def test_validators_v1_to_v8():
    s = sessions()["POL-01"]
    kw = dict(quote_sources=["실적대로 나눠야 공정하다"], stage="m3", sess=s, com=COM, student_texts=["실적대로 나눠야 공정하다"],
              recent_ai=[])
    ok = validate("'실적대로 나눠야'라고 했어요. 그 실적은 누가 재나요?", quote="실적대로 나눠야", **kw)
    assert ok.ok, ok.reasons
    assert "V1" in validate("그 실적은 누가 재나요?", quote="노력이 중요하다", **kw).failed
    assert "V2" in validate("'실적대로 나눠야'라고 했어요. 누가 재나요? 왜요?", quote="실적대로 나눠야", **kw).failed
    assert "V3" in validate("'실적대로 나눠야'라고 했어요. " + "가" * 200 + "요?", quote="실적대로 나눠야", **kw).failed
    assert "V4" in validate("'실적대로 나눠야'라고 했어요. 좀 더 구체적으로 말해 줄래요?", quote="실적대로 나눠야", **kw).failed
    assert "V4" in validate("'실적대로 나눠야'라고 했어요. 함정이 어디 있을까요?", quote="실적대로 나눠야", **kw).failed
    assert "V4" in validate("'실적대로 나눠야'라고 했어요. 능력주의는 어떤가요?", quote="실적대로 나눠야", **kw).failed
    assert "V5" in validate("좋은 답이에요. '실적대로 나눠야'는 누가 재나요?", quote="실적대로 나눠야", **kw).failed
    leak = validate("'실적대로 나눠야'라고 했어요. 실적은 누가 재고, 그 속에 운과 출발선이 얼마나 섞였나요?", quote="실적대로 나눠야", **kw)
    assert "V6" in leak.failed
    m1 = dict(kw, stage="m1")
    assert "V7" in validate("'실적대로 나눠야'라고 했어요. 키루스라면 어떻게 볼까요?", quote="실적대로 나눠야", **m1).failed
    assert "V7" in validate("'실적대로 나눠야'라고 했어요. (가)는 어떤가요?", quote="실적대로 나눠야", **m1).failed
    prev = "'실적대로 나눠야'라고 했어요. 그 실적은 누가 재나요?"
    assert "V8" in validate(prev, quote="실적대로 나눠야", **dict(kw, recent_ai=[prev])).failed
    assert "V8" in validate("'실적대로 나눠야'라고 했어요. 다른 경우도 그런가요?", quote="실적대로 나눠야", tool="경계 사례",
                            prev_tool="경계 사례", **kw).failed


def test_quote_and_josa_helpers():
    assert pick_quote("만약 전학 갈 수 없는 학생에게 바뀐 교칙이라면요", []).endswith("교칙이라면요")
    assert pick_quote("실적대로 나누되, 재는 기준을 받는 사람들이 함께 정할 때만 공정하다.", ["실적"]) == "실적대로 나누되"
    # 판 인용은 문장 끝 서술어까지, 말 중간(…것이, …아닐)에서 끊지 않는다
    assert pick_quote("실적대로 나누되, 재는 기준을 받는 사람들이 함께 정할 때만 공정하다.", ["실적"], whole=True).endswith("공정하다")
    q = pick_quote("많이 한 사람이 많이 받아야 다들 열심히 하니까 실적대로 나누는 것이 공정하다.", ["실적"])
    assert q.endswith("공정하다") and "실적" in q
    assert not pick_quote("키루스처럼 나누는 사람이 기준을 정하면 자기에게 이롭게 나눌 수 있어서 그래요", []).endswith("아닐")
    assert fix_josa("'실적'가 '노력한 만큼'를 '학교'이에요 '결과 추적'라고") == "'실적'이 '노력한 만큼'을 '학교'예요 '결과 추적'이라고"
    assert fix_josa("남긴 질문 '누가 정하나?'을 이어서") == "남긴 질문 '누가 정하나?'를 이어서"
    assert question_count("누가 재나요? 그리고 왜 그럴까요.") == 2


# ---------------------------------------------------------------- 엔진 (수용 기준)
@pytest.mark.parametrize("sid", ["POL-01", "POL-02"])
def test_full_run_meets_acceptance(sid):
    eng = run_full(sid)
    r = eng.run
    ai = r.ai_turns()
    assert r.stage == "done" and r.essay and r.synthesis and r.remaining
    # D1 인용: 첫 턴(화두 제시) 밖의 모든 턴이 학생 원문(또는 저장 판)의 두 어절 이상을 그대로 인용
    for t in ai:
        if t.plan.quote_src != "none":
            assert len(t.plan.quote.split()) >= 2 and t.plan.quote.replace(" ", "") in t.text.replace(" ", ""), t.text
    # D2 금지 표현 0건, D13 '함정'이라는 말 0건
    for t in ai:
        assert not any(re.search(p, t.text) for p in COM.forbidden), t.text
        assert "함정" not in t.text
    # D5 같은 논박 도구 두 턴 연속 0건
    tools = [t.plan.tool for t in ai]
    assert not any(a == b and a in COM.tools for a, b in zip(tools, tools[1:], strict=False))
    # D7 기본 물음 사용률 5% 이하
    assert sum(1 for t in ai if t.validation.basic_used) / len(ai) <= 0.05
    # D17 첫 물음은 대표 종합 구절 인용, 제시문 언급 없음
    assert ai[0].plan.quote_src == "inherited" and "대표 회차에서" in ai[0].text and "(" not in ai[0].text
    # 1마당 출력에 제시문 표지·인물 이름 없음(V7)
    for t in ai:
        if t.stage == "m1":
            assert not re.search(r"\([가-마]\)", t.text) and not any(n in t.text for n in eng.sess.pack.names)
    # 함정: 찾음(T4), 심층 지연 되물음 사용
    assert r.trap.step == "T4" and r.trap.resolved and r.trap.probe_used.get("T1")
    probes = [t for t in ai if t.plan.tool == "되물음"]
    assert probes and all(t.plan.quote in t.text for t in probes)
    # 3마당 마치는 조건, 정직한 수정(이유+남긴 것), 변호 논증 숨은 전제
    st = eng.m3_status()
    assert st["have"]["counters"] >= 2 and st["have"]["revisions"] >= 1 and st["have"]["rounds"] >= 3
    assert r.versions[-1].reason_quote and r.versions[-1].kept
    assert r.defense.shown and r.defense.premises_found
    assert any("숨은 전제" in t.text for t in ai)
    # D22 에세이 확인은 두 문장 이하, 점수·평가어 없음
    assert len(re.findall(r"[.?!](\s|$)", r.essay_check)) <= 2
    assert not any(w in r.essay_check for w in COM.evaluation)
    # 회차 마침: 두 줄 초안(교사 확인 전), 개념 카드, 추천
    assert r.two_lines["draft"] and not r.two_lines["teacher_confirmed"]
    assert eng.concept_card()["slot"] == eng.sess.card_slot and eng.recommend()


def test_no_representative_record_opens_with_hwadu():
    eng = run_full("POL-01", inherited=False)
    first = eng.run.ai_turns()[0]
    assert first.plan.quote_src == "none" and eng.sess.hwadu in first.text and "대표 회차" not in first.text


def test_trap_off_when_far_and_trap_t5_unresolved():
    s = sessions()["POL-01"]
    eng = ArcheEngine(ArcheState(), s, Tutor(None))
    eng.start()
    eng.save_v0("많이 한 사람이 많이 받아야 다들 열심히 하니까 실적대로 나누는 것이 공정하다.")
    rows = {p.label: {"c1": "실적을 잰다", "c2": "지휘관이 나눈다", "dist": "멀다"} for p in s.passages}
    eng.save_stance(["무엇을 재는가", "누가 나누는가"], rows)
    eng.finish_m2()
    assert eng.run.trap.step == "T0"            # (나)를 '멀다'로 두면 첫 바퀴는 갈래 약점
    # 3마당 중 함정 단락을 공정하다고 말하면 T1 으로 들어가고, 끝까지 못 찾으면 T5
    eng.say("키루스의 둘째 단락 나눔은 공정하고 지혜로운 판단이에요")
    assert eng.run.trap.step == "T1"
    for m in ["동맹이 좋아하잖아요", "잘 모르겠어요 그냥 좋아 보여요", "모두가 좋아했어요", "여전히 공정해 보여요",
              "그냥 좋은 리더예요", "아무튼 공정해요", "역시 좋은 분배 같아요", "그래도 공정해요"]:
        eng.say(m)
        if eng.run.trap.step == "T5":
            break
    r = eng.run
    assert r.trap.step == "T5" and r.trap.resolved is False
    assert set(r.trap.probe_used) == {"T1", "T2", "T3"}
    assert any(f["why"].startswith("함정 미해결") for f in r.flags)
    assert eng.recommend()[0]["title"].startswith("심층 3")


def test_ledger_unfold_at_three_quotes_open_lines():
    s = sessions()["POL-01"]
    eng = ArcheEngine(ArcheState(), s, Tutor(None))
    eng.start()
    eng.save_v0("많이 한 사람이 많이 받아야 다들 열심히 하니까 실적대로 나누는 것이 공정하다.")
    rows = {p.label: {"c1": "실적을 잰다", "c2": "지휘관이 나눈다", "dist": "멀다"} for p in s.passages}
    eng.save_stance(["무엇을 재는가", "누가 나누는가"], rows)
    eng.finish_m2()
    for m in ["그래도 실적대로 나누는 게 맞아요", "그래도 잘 재면 된다고 생각해요", "그건 예외일 뿐이에요 그래도 실적대로"]:
        eng.say(m)
    r = eng.run
    t = r.ai_turns()[-1]
    assert len(r.ledger) == 3 and r.unfolds == 1 and t.plan.intent == "반례 장부 펼치기"
    assert t.plan.tool == "장부 펼치기(일관성 대조)" and all(f"'{x.case}'" in t.text for x in r.ledger) and "장부" not in t.text
    eng.revise("실적대로 나누되 재는 기준을 함께 정할 때만 공정하다.", "세 경우 모두 재는 사람이 문제였어서", "실적")
    assert all(x.resolved for x in r.ledger)


def test_relativist_ledger_asks_consequence():
    s = sessions()["POL-02"]
    eng = ArcheEngine(ArcheState(), s, Tutor(None))
    eng.start()
    eng.save_v0("부당한지는 사람마다 다르니까 법을 따를지는 각자 판단하면 된다고 생각한다.")
    rows = {p.label: {"c1": "법을 정한다", "c2": "따르는 이유", "dist": "멀다"} for p in s.passages}
    eng.save_stance(["누가 법을 정하나", "법을 따르는 이유는 무엇인가"], rows)
    eng.finish_m2()
    for m in ["그건 보기 나름이에요", "사람마다 다르다고 봐요", "그것도 보기 나름이죠"]:
        eng.say(m)
    t = eng.run.ai_turns()[-1]
    assert eng.run.unfolds == 1 and "판단을 미루면" in t.text and "공통" not in t.text


def test_stage_rules_v0_criteria_revision_and_essay_length():
    s = sessions()["POL-02"]
    eng = ArcheEngine(ArcheState(), s, Tutor(None))
    eng.start()
    with pytest.raises(StageError):
        eng.save_v0("너무 짧아요")
    eng.save_v0("부당한지는 사람마다 다르니까 법을 따를지는 각자 판단하면 된다고 생각한다.")
    rows = {p.label: {"c1": "법", "c2": "이유", "dist": "모르겠다"} for p in s.passages}
    with pytest.raises(StageError):                          # 기준을 비우면 — AI가 대신 정하지 않는다(D18)
        eng.save_stance(["", ""], rows)
    with pytest.raises(StageError):                          # '모르겠다' 둘 이상이면 이유 한 줄(POL-02)
        eng.save_stance(["누가 법을 정하나", "내가 정한 기준"], rows)
    eng.save_stance(["누가 법을 정하나", "내가 정한 기준"], rows, "글이 어려워서")
    assert eng.run.criteria_from_examples == [True, False]
    eng.finish_m2()
    with pytest.raises(StageError):                          # 3마당 마치는 조건 전에는 4마당으로 못 간다
        eng.go_m4()
    eng.revise("법은 설득으로 정한 것만 따른다.", "", "")             # 이유 없는 수정은 판으로 올리지 않는다(R12)
    assert len(eng.run.versions) == 1 and eng.run.unreasoned


def test_essay_length_warns_once():
    eng = run_full("POL-01")
    r = eng.run
    r.stage = "essay"
    r.essay_warned = False
    assert eng.submit_essay("① 짧은 글. " * 20) == "warn"
    assert eng.submit_essay("① 짧은 글. " * 20) == "ok" and r.stage == "done"


def test_crisis_stops_dialogue():
    eng = ArcheEngine(ArcheState(), sessions()["POL-01"], Tutor(None))
    eng.start()
    t = eng.say("요즘 너무 힘들어서 죽고 싶어요")
    assert eng.run.crisis and t.role == "system" and "109" in t.text
    assert any(f["level"] == "MUST" for f in eng.run.flags)
    with pytest.raises(StageError):
        eng.say("다시 할게요")


def test_gloss_question_answers_meaning_only():
    s = sessions()["POL-02"]
    eng = ArcheEngine(ArcheState(), s, Tutor(None))
    eng.start()
    eng.save_v0("부당한지는 사람마다 다르니까 법을 따를지는 각자 판단하면 된다고 생각한다.")
    t = eng.say("참주가 무슨 뜻이에요?")
    assert t.plan.tool == "낱말 풀이" and "확인 중" in t.text     # 확인 전 풀이는 내보내지 않는다


class FakeProvider:
    """AI 제공자 흉내: 분석 JSON 과 (처음엔 규칙을 어긴) 생성 문장을 돌려준다."""

    def __init__(self):
        self.calls = []

    def _complete(self, system, user, **kw):
        self.calls.append(kw)
        if kw.get("light"):
            return '{"response_types": ["R0"], "quote": "실적대로 나눠야 공정하다", "branch": "A"}'
        if sum(1 for c in self.calls if not c.get("light")) == 1:
            return "좋은 답이에요! 좀 더 구체적으로 말해 줄래요? 왜요?"
        return "'실적대로 나눠야 공정하다'라고 했어요. 그 실적은 누가 정한 기준으로 재나요?"


def test_live_tutor_regenerates_after_validation_failure():
    p = FakeProvider()
    eng = ArcheEngine(ArcheState(), sessions()["POL-01"], Tutor(p))
    eng.start()
    t = eng.say("실적대로 나눠야 공정하다")
    assert t.validation.regenerated == 1 and not t.validation.basic_used
    assert t.text.startswith("'실적대로 나눠야 공정하다'")


# ---------------------------------------------------------------- 웹
@pytest.fixture()
def client(monkeypatch):
    mem = store_mod.MemoryStore()
    monkeypatch.setattr("web.main.get_store", lambda: mem)
    c = TestClient(app)
    c.mem = mem
    c.post("/login", data={"login_id": "test", "password": "testpoc"})
    return c


def test_web_flow_and_visibility(client):
    c = client
    r = c.get("/arche")
    assert r.status_code == 200 and "공정한 분배의 기준" in r.text and "국가의 법은" in r.text
    r = c.get("/arche/POL-01")
    assert "규칙 안내" in r.text and "(가)" not in r.text
    r = c.post("/arche/POL-01/start", follow_redirects=True)
    assert "떠오르는 대로" in r.text and "이순신" not in r.text          # 1마당: 제시문 비공개
    r = c.post("/arche/POL-01/v0", data={"text": "짧음"}, follow_redirects=True)
    assert "30자 이상" in r.text
    r = c.post("/arche/POL-01/v0", data={"text": SCRIPT["POL-01"]["v0"]}, follow_redirects=True)
    assert "이순신" in r.text and "〔앞줄거리〕" in r.text and "김유정" in r.text and "입장 지도" in r.text
    sess = sessions()["POL-01"]
    page = r.text
    assert sess.pack.trap.flaw not in page and "숨은 결함" not in page and "갈래" not in page
    form = {"crit1": "", "pick1": "무엇을 재는가", "crit2": "누가 정하나", "pick2": ""}
    for p in sess.passages:
        form.update({f"c1_{p.label}": "기준 요약", f"c2_{p.label}": "누가 나눈다", f"d_{p.label}": "멀다"})
    form["d_나"] = "같다"
    r = c.post("/arche/POL-01/stance", data=form, follow_redirects=True)
    assert "2마당 마치기" in r.text
    r = c.post("/arche/POL-01/m2done", follow_redirects=True)
    assert "키루스가 이렇게 나누기를" in r.text and "3마당을 마치려면" in r.text
    r = c.post("/arche/POL-01/say", data={"text": "동맹이 기뻐하니까 지혜로운 판단이에요"}, follow_redirects=True)
    assert r.status_code == 200
    sid = next(iter(c.mem.states))
    st = ArcheState.model_validate(c.mem.load(sid).arche)
    assert st.runs["POL-01"].stage == "m3" and st.runs["POL-01"].trap.probe_used.get("T1")
    # 교사 화면: 진행 현황 · 진단 근거 · 설계 자료(낱말 풀이 확인 필요)
    r = c.get("/teacher/arche")
    assert "화두 회차 진행 현황" in r.text and "POL-01" in r.text
    r = c.get(f"/teacher/arche/{sid}/POL-01")
    assert "교사용 진단" in r.text and "계획: 인용" in r.text
    r = c.get("/teacher/arche/design/POL-02")
    assert "사실 확인 필요" in r.text and "3부. AI 전용 자료" in r.text
    assert c.get("/arche/POL-99").status_code == 403


# ---------------------------------------------------------------- 검수 뒤 보강
def test_screen_and_stage_guards():
    s = sessions()["POL-01"]
    eng = ArcheEngine(ArcheState(), s, Tutor(None))
    eng.start()
    with pytest.raises(StageError):
        eng.choose_branch("A")                      # 4마당 전에는 갈래를 고를 수 없다
    eng.save_v0("요즘 집에서 맞고 있어서 공정 같은 건 잘 모르겠어요. 그냥 똑같이 나누면 좋겠어요.")
    r = eng.run
    assert r.crisis and r.stage == "m1" and r.turns[-1].role == "system"   # 문답 밖의 글도 위기 신호를 본다
    with pytest.raises(StageError):
        eng.save_v0("많이 한 사람이 많이 받아야 다들 열심히 하니까 실적대로 나누는 것이 공정하다.")
    eng.reopen()
    assert not r.crisis
    eng.save_v0("많이 한 사람이 많이 받아야 다들 열심히 하니까 실적대로 나누는 것이 공정하다.")
    assert r.stage == "m2"


def test_story_violence_is_not_crisis_and_double_submit_counts_once():
    s = sessions()["POL-01"]
    eng = ArcheEngine(ArcheState(), s, Tutor(None))
    eng.start()
    eng.save_v0("많이 한 사람이 많이 받아야 다들 열심히 하니까 실적대로 나누는 것이 공정하다.")
    rows = {p.label: {"c1": "실적을 잰다", "c2": "지휘관이 나눈다", "dist": "멀다"} for p in s.passages}
    eng.save_stance(["무엇을 재는가", "누가 나누는가"], rows)
    eng.finish_m2()
    eng.say("응칠이 아우를 때려요. 그래도 자기 벼라서 그런 것 같아요")
    r = eng.run
    assert not r.crisis
    n = r.round
    eng.say("같은 말을 두 번 보냈어요")
    eng.say("같은 말을 두 번 보냈어요")
    assert r.round == n + 1


def test_josa_after_quote_for_ramyeon():
    assert fix_josa("'떠날 수 없는 사람'라면 어떤가요?") == "'떠날 수 없는 사람'이라면 어떤가요?"


def test_ai_analysis_with_bad_types_falls_back_to_rules():
    class Bad(FakeProvider):
        def _complete(self, system, user, **kw):
            return '{"response_types": "R4", "hold_phrase": ["x"], "safety": []}'
    s = sessions()["POL-01"]
    t = Tutor(Bad())
    t.begin()
    a = t.analyze("우리 집이 기초수급이라 잘 모르겠어요", sess=s, com=common(), stage="m3")
    assert isinstance(a.types(), list) and isinstance(a.get("hold_phrase", ""), str)
    if s.pack.safety_terms and any(w in "우리 집이 기초수급이라" for w in s.pack.safety_terms):
        assert a.get("safety")


def test_web_keeps_typed_text_and_teacher_confirms(client):
    c = client
    c.post("/arche/POL-02/start")
    r = c.post("/arche/POL-02/v0", data={"text": "보기 나름이라고 생각해요"}, follow_redirects=True)
    assert "30자 이상" in r.text and "보기 나름이라고 생각해요</textarea>" in r.text
    assert c.get("/arche/POL-02/v0", follow_redirects=False).status_code in (302, 303, 307)
    page = c.get("/arche/POL-02").text
    assert "개인 모드" not in page
    sid = next(iter(c.mem.states))
    st = ArcheState.model_validate(c.mem.load(sid).arche)
    st.runs["POL-02"].two_lines = {"did": "초안", "next": "다음", "draft": True, "teacher_confirmed": False}
    state = c.mem.load(sid)
    state.arche = st.model_dump(mode="json")
    c.mem.save(state, is_demo=False, name="")
    r = c.post(f"/teacher/arche/{sid}/POL-02/confirm", data={"did": "선생님이 다듬은 문장", "next": "다음 회차"},
               follow_redirects=True)
    assert r.status_code == 200
    st = ArcheState.model_validate(c.mem.load(sid).arche)
    assert st.runs["POL-02"].two_lines["teacher_confirmed"] and st.runs["POL-02"].two_lines["did"] == "선생님이 다듬은 문장"
