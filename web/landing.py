"""공개 첫 화면 — 「엘렝코스 웹 초기 화면 상세 설계서 v1.0」과 인터랙티브 프로토타입 반영.

두 트랙(기초 다지기 트랙: 기초 다지기 → 아르케 과정 → 논술학습 6단계 / 실전학습 트랙: 대학별 기출 → 대학별 모의),
문답 체험(전제 점검 → 반례 직면 → 논증 재구성), 시작점 진단을 담는다.
문답 체험은 공개 화면이라 언어 모델을 부르지 않고 규칙으로 질문만 만든다. 모범 답안은 주지 않는다.
"""
from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse

from web.main import current_user, redirect, render

router = APIRouter()

# ---------------------------------------------------------------- 커리큘럼
STAGES = [
    {"id": "basic", "track": 1, "no": 1, "name": "기초 다지기", "en": "FOUNDATION", "href": "/home", "ready": True,
     "short": "제시문 정독, 핵심 개념어 추출, 문장 간 논리적 연결 구조 파악",
     "lead": "논술의 출발점인 문해력과 개념어 해석력을 질문 훈련으로 세우는 입문 과정",
     "objective": "제시문 속 흩어진 서술을 그대로 베끼지 않고, 핵심 개념과 주장·근거의 인과 사슬을 스스로 도식화합니다.",
     "method": "문단을 읽은 뒤 ‘이 문장은 무엇을 근거로 삼고 있는가?’라는 역질문에 답하며 텍스트의 골격을 추출합니다.",
     "steps": ["읽고 한 문장으로 잡기", "주장과 이유 연결하기", "두 글 비교와 추론 점검", "내 주장을 세우고 시험하기", "짧게 쓰고 고치기"],
     "question": "이 제시문이 사용하는 ‘자유’라는 단어는 앞선 문장의 ‘자율’과 같은 뜻인가, 아니면 다른 전제를 품고 있는가?"},
    {"id": "arche", "track": 1, "no": 2, "name": "아르케 과정", "en": "ARCHĒ", "href": "/think", "ready": True,
     "short": "현상의 이면에 숨은 근원(Archē)과 암묵적 전제를 파고드는 심화 사유",
     "lead": "개념의 본질과 가치의 대립 구조를 꿰뚫는 근본 원리 탐구 과정",
     "objective": "‘자유’, ‘정의’, ‘공정’ 같은 핵심 개념이 서로 다른 입장에서 어떻게 달리 정의되는지 대조하고, 그 밑의 가치 충돌을 찾아냅니다.",
     "method": "사고역량 진단으로 지금 수준을 확인한 뒤, 박경귀 박사 저작 지식자산(500여 편)에서 뽑은 논제로 처음 생각 → 갈림길 질문 → 반론 검토를 거칩니다.",
     "steps": ["사고역량 7개 영역 진단", "맞춤 추천 논제", "관심주제 선택 학습", "지적 탐험 학습"],
     "question": "공정은 모두를 똑같이 대하는 것인가, 아니면 처지에 맞게 다르게 대하는 것인가?"},
    {"id": "six", "track": 1, "no": 3, "name": "논술학습 6단계", "en": "PROTOCOL", "href": "/mvp", "ready": True,
     "short": "논제 해부부터 반론·재반박, 완결 서술까지 스스로 완성하는 6단계 논증 프로토콜",
     "lead": "실제 출제 문제 하나를 0단계부터 6-3단계까지 나누어 스스로 답안을 완성하고 고쳐 쓰는 과정",
     "objective": "논제가 요구하는 일을 먼저 파악하고, 근거를 세워 혼자 쓴 뒤, 첨삭 문답과 재평가를 거쳐 최종본을 스스로 확정합니다.",
     "method": "튜터는 한 번에 질문 하나만 던지고, 막히면 보충 사다리를 한 칸씩 오릅니다. 단계 정리는 학생의 말로만 이루어집니다.",
     "steps": ["0 문제 파악·풀이 준비", "1~5 읽기·설명·비교·개요", "6 독립 작성", "6-1 평가기준 적용", "6-2 첨삭·재평가·확정", "6-3 종합평가·복습"],
     "question": "이 논제는 ‘설명하라’고 했나요, ‘평가하라’고 했나요? 그 차이는 답안의 무엇을 바꾸나요?"},
    {"id": "past", "track": 2, "no": 1, "name": "대학별 기출문제 풀기", "en": "PRAXIS", "href": "/praxis", "ready": False,
     "short": "대학별 출제 패턴과 채점 기준을 해부하는 기출 훈련",
     "lead": "목표 대학의 기출문제로 출제 의도와 채점 기준을 익히는 실전 과정",
     "objective": "대학마다 다른 논제 유형·분량·채점 기준을 파악하고, 기출 답안을 같은 기준으로 스스로 점검합니다.",
     "method": "목표 대학을 고르면 기출문제를 6단계 프로토콜로 풀고, 대학별 채점 기준으로 재평가합니다.",
     "steps": ["목표 대학 선택", "기출 출제 패턴 분석", "기출 풀이와 대학별 채점"],
     "question": "이 대학은 비교를 요구할 때 ‘공통점’과 ‘차이점’ 중 무엇에 더 많은 배점을 두나요?"},
    {"id": "mock", "track": 2, "no": 2, "name": "대학별 모의문제 풀기", "en": "PRAXIS", "href": "/praxis", "ready": False,
     "short": "대학별 형식 그대로의 모의문제로 실전 적응",
     "lead": "실제 시험과 같은 문항 수·시간·분량으로 흔들리지 않는 답안을 완성하는 과정",
     "objective": "처음 보는 논제에서도 요구를 파악하고 시간 안에 완결된 답안을 쓰는 실전 감각을 기릅니다.",
     "method": "대학별 모의문제(40개 대학 × 10문제)를 시간 제한으로 풀고, 첨삭 문답으로 고쳐 씁니다.",
     "steps": ["시간 제한 모의 응시", "대학별 기준 재평가", "약점 유형 복습"],
     "question": "시간이 10분 남았다면, 지금 답안에서 반드시 지켜야 할 한 문단은 어디인가요?"},
]
TRACKS = [
    {"no": 1, "en": "FOUNDATION", "name": "기초 다지기 트랙", "target": "논술 입문자와 논리적 사고의 틀을 다지려는 학습자",
     "cta": "기초 트랙 시작하기", "stages": [s for s in STAGES if s["track"] == 1]},
    {"no": 2, "en": "PRAXIS", "name": "실전학습 트랙", "target": "대학별 논술 전형 실전 시험을 앞둔 수험생",
     "cta": "실전 트랙 바로가기", "stages": [s for s in STAGES if s["track"] == 2]},
]

# ---------------------------------------------------------------- 문답 체험 (규칙 기반, 모범 답안 없음)
TOPICS = {
    "ai": {"field": "HUMANITIES · AI & HUMANITY", "title": "AI 시대의 인간 고유성",
           "q": "AI가 창작과 판단을 대신하는 시대, 인간 고유성의 기준은 무엇인가?",
           "samples": ["인간만이 감정을 느끼고 공감할 수 있기 때문입니다.", "인간은 스스로 목적과 의미를 설정할 수 있습니다."],
           "concepts": [("감정", "감정"), ("공감", "공감"), ("목적", "스스로 정한 목적"), ("의미", "의미"), ("책임", "책임"),
                        ("창작", "창작"), ("판단", "판단"), ("질문", "질문하는 능력"), ("의식", "의식")],
           "default": "인간 고유성",
           "counter": "감정을 표현하는 말과 표정을 사람과 구별할 수 없을 만큼 정교하게 흉내 내는 AI가 있다면",
           "rival": "고유성은 능력이 아니라 그 결과에 책임을 지는 주체인가에 달려 있다는 입장"},
    "merit": {"field": "SOCIETY · MERIT & JUSTICE", "title": "능력주의와 정의",
              "q": "능력주의에 기반한 공정한 경쟁은 정의로운 사회를 보장하는가?",
              "samples": ["노력한 만큼 보상받는 것이 가장 공정합니다.", "출발선이 다르면 같은 규칙도 공정하지 않습니다."],
              "concepts": [("노력", "노력"), ("능력", "능력"), ("공정", "공정"), ("출발선", "출발선"), ("보상", "보상"),
                           ("기회", "기회"), ("규칙", "같은 규칙"), ("정의", "정의")],
              "default": "공정",
              "counter": "똑같이 노력했지만 태어난 환경 때문에 시험 준비 시간이 절반뿐이었던 두 학생이 있다면",
              "rival": "정의는 결과의 차이보다 가장 불리한 사람의 처지가 나아지는가로 판단해야 한다는 입장"},
    "privacy": {"field": "ETHICS · FREEDOM & SAFETY", "title": "공동체 안전과 개인 정보",
                "q": "공동체의 안전을 위한 개인 정보 활용은 어디까지 정당화될 수 있는가?",
                "samples": ["많은 사람의 생명을 지키려면 일부 정보 활용은 감수해야 합니다.", "한번 허용하면 감시가 일상이 될 위험이 큽니다."],
                "concepts": [("안전", "안전"), ("생명", "생명"), ("정보", "개인 정보"), ("감시", "감시"), ("자유", "자유"),
                             ("동의", "동의"), ("공동체", "공동체"), ("위험", "위험")],
                "default": "정당화",
                "counter": "위기가 끝난 뒤에도 수집한 정보가 지워지지 않고 다른 목적에 쓰였다면",
                "rival": "정당성은 목적의 크기가 아니라 수집 범위·기간·통제 장치가 정해져 있는가에 달려 있다는 입장"},
}
MAX_LEN = 300


def _concept(topic: dict, text: str) -> str:
    for key, name in topic["concepts"]:
        if key in text:
            return name
    return topic["default"]


def _brief(text: str, n: int = 40) -> str:
    t = " ".join(text.split())
    return t if len(t) <= n else t[:n].rstrip() + "…"


def lab_question(topic_id: str, step: int, first: str) -> dict:
    """3단계 질문: 전제 점검 → 반례 직면 → 논증 재구성. 학생 말에서 출발하고 답은 주지 않는다."""
    t = TOPICS[topic_id]
    c = _concept(t, first)
    if step == 1:
        return {"phase": "PHASE 01 · 전제 점검",
                "text": f"“{_brief(first)}”라고 했어요. 이 주장이 성립하려면 ‘{c}’을(를) 무엇이라고 정의해야 할까요? "
                        f"그 정의 속에 당연하다고 여긴 전제는 무엇인가요?"}
    if step == 2:
        return {"phase": "PHASE 02 · 반례 직면",
                "text": f"{t['counter']}, 방금 세운 ‘{c}’의 기준은 여전히 유지되나요? 유지된다면 그 이유를, 흔들린다면 어디가 흔들리는지 말해 보세요."}
    return {"phase": "PHASE 03 · 논증 재구성",
            "text": f"‘{t['rival']}’도 있어요. 이 반론을 견디도록 처음 주장을 고친다면, ‘~한 경우에는 ~이다’처럼 조건을 붙여 "
                    f"한 문장으로 다시 써 볼까요? 근거 하나도 함께 적어 주세요."}


# ---------------------------------------------------------------- 시작점 진단
FINDER = [
    ("exp", "현재 논술 학습 경험은 어느 정도인가요?",
     [("new", "처음 시작하거나 글쓰기가 막막함"), ("read", "제시문 독해는 되지만 논리 전개가 약함"), ("real", "기출을 풀며 대학별 실전 감각을 높여야 함")]),
    ("pain", "글을 쓸 때 가장 자주 부딪히는 고민은 무엇인가요?",
     [("concept", "제시문의 숨은 의도와 핵심 개념 파악"), ("structure", "생각은 있는데 문단 구조와 반론 설계가 안 됨"),
      ("time", "시간 내 완성도와 대학별 채점 기준 충족")]),
    ("pace", "목표하는 학습 호흡은 어떻게 되나요?",
     [("deep", "개념부터 차근차근 사고력 축적"), ("fast", "실전 문제 풀이와 집중 첨삭 위주")]),
]
RECS = {
    "basic": {"label": "TRACK 01 / STAGE 01", "title": "기초 다지기 과정부터 시작하세요",
              "why": "글쓰기에 대한 막연한 부담을 걷어내고, 제시문을 정확히 읽어내는 독해와 개념어 추출의 기초 체력을 다지는 것이 가장 먼저입니다.",
              "plan": ["1~2주차: 제시문 문단별 핵심어 및 주장·근거 연결 훈련", "3~4주차: 엘렝코스 기초 질문을 통한 개념 대조 노트 작성",
                       "이후 자연스럽게 ‘아르케 과정’으로 연결"]},
    "arche": {"label": "TRACK 01 / STAGE 02", "title": "아르케 과정에서 개념의 뿌리를 파고드세요",
              "why": "독해의 기본은 갖추었으니, 핵심 개념이 입장마다 어떻게 달리 정의되는지 대조하며 논증의 출발점을 단단히 할 차례입니다.",
              "plan": ["1주차: 사고역량 진단으로 약한 영역 확인", "2~4주차: 맞춤 추천 논제로 개념 대조와 반론 검토",
                       "이후 ‘논술학습 6단계’에서 한 편의 답안으로 완성"]},
    "six": {"label": "TRACK 01 / STAGE 03", "title": "논술학습 6단계로 답안을 완성하세요",
            "why": "생각을 문단 구조와 반론 설계로 옮기는 훈련이 필요합니다. 실제 출제 문제로 논제 해부부터 고쳐 쓰기까지 스스로 완성해 보세요.",
            "plan": ["1~2주차: 0~5단계 문답으로 논제 요구와 개요 세우기", "3주차: 혼자 쓴 답안과 구절별 첨삭 문답",
                     "4주차: 같은 기준 재평가 후 최종본 확정과 관찰 일지"]},
    "praxis": {"label": "TRACK 02 / STAGE 01", "title": "실전학습 트랙 — 대학별 기출문제 풀기",
               "why": "대학별 채점 기준과 시간 안 완성도가 관건입니다. 대학별 기출·모의 과정은 2027년 하반기에 열리며, 그전까지는 논술학습 6단계로 답안 완성 과정을 다져 두세요.",
               "plan": ["지금: 논술학습 6단계로 시간 계획과 독립 작성 연습", "2027 하반기: 목표 대학 기출 출제 패턴 분석",
                        "수시 시즌: 대학별 모의문제로 실전 적응"]},
}


def finder_rec(exp: str, pain: str, pace: str) -> str:
    if exp == "real" or (pain == "time" and pace == "fast"):
        return "praxis"
    if exp == "new":
        return "basic"
    if pain == "structure" or pace == "fast":
        return "six"
    if pain == "concept" and exp == "read":
        return "arche"
    return "basic" if pace == "deep" and pain == "concept" else "six"


# ---------------------------------------------------------------- 라우트
def why_pages() -> list[dict]:
    """첫 화면 '왜 논술인가' 섹션: 학습 안내에서 옮겨 온 세 쪽 (수정보완 10)."""
    from src.mvp.pack import guide_pages
    out = []
    for _stem, text in guide_pages(intro=True):
        lines = text.strip().splitlines()
        title = lines[0].lstrip("# ").strip()
        body = "\n".join(ln for ln in lines[1:] if "지금은 한 문제를" not in ln).strip()
        out.append({"title": title, "body": body})
    return out


def _landing(request: Request, **ctx):
    return render(request, "landing.html", tracks=TRACKS, stages=STAGES, topics=TOPICS, finder=FINDER, why=why_pages(),
                  user=current_user(request), t=TOPICS["ai"], topic="ai", turns=[], n=0, hidden=["", "", ""],
                  done=False, error=None, **ctx)


@router.get("/", response_class=HTMLResponse)
def index(request: Request):
    user = current_user(request)
    if user:
        home = {"student": "/mvp", "admin": "/mvp", "designer": "/teacher/knowledge"}
        return redirect(home.get(user["role"], "/teacher/mvp"))
    return _landing(request)


@router.get("/intro", response_class=HTMLResponse)
def intro(request: Request):
    """로그인한 사람도 볼 수 있는 소개 화면."""
    return _landing(request)


@router.post("/lab", response_class=HTMLResponse)
def lab(request: Request, topic: str = Form("ai"), a0: str = Form(""), a1: str = Form(""), a2: str = Form(""),
        text: str = Form(""), reset: str = Form("")):
    """처음 생각 → 질문 1 → 답 → 질문 2 → 답 → 질문 3 → 다시 쓴 주장. 상태는 숨은 칸으로만 주고받고 저장하지 않는다."""
    topic = topic if topic in TOPICS else "ai"
    answers = [] if reset else [x.strip()[:MAX_LEN] for x in (a0, a1, a2) if x.strip()]
    text = text.strip()[:MAX_LEN]
    error = None
    if len(text) >= 5:
        answers.append(text)
    elif not reset:
        error = "생각을 한 문장 이상 적어 주세요. 정답을 찾는 게 아니에요."
    answers = answers[:4]
    first = answers[0] if answers else ""
    turns = [{"me": ans, "q": lab_question(topic, i + 1, first) if i < 3 else None} for i, ans in enumerate(answers)]
    hidden = (answers + ["", "", ""])[:3]
    return render(request, "_lab.html", t=TOPICS[topic], topic=topic, turns=turns, n=len(answers),
                  hidden=hidden, done=len(answers) >= 4, error=error)


@router.post("/finder", response_class=HTMLResponse)
def finder(request: Request, exp: str = Form("new"), pain: str = Form("concept"), pace: str = Form("deep")):
    key = finder_rec(exp, pain, pace)
    stage = {"basic": "basic", "arche": "arche", "six": "six", "praxis": "past"}[key]
    return render(request, "_finder.html", rec=RECS[key], stage=next(s for s in STAGES if s["id"] == stage))


@router.get("/praxis", response_class=HTMLResponse)
def praxis(request: Request):
    return render(request, "praxis.html", tracks=TRACKS, user=current_user(request))
