"""화두 회차 엔진 — 마당 진행(규칙 안내 → 1~5마당 → 에세이 → 회차 마침)과 심층 회차 고유 로직.

가이드 v4.0 「심층 회차 공통 차이」를 따른다.
- 1마당: 대표 회차 기록(있을 때만)을 읽기 전용으로, 첫 물음은 종합 구절 인용. v0 는 학생이 쓴다(30자 이상).
- 2마당: 학생이 비교 기준 둘을 정한다(못 정하면 읽기 안내의 예에서만 고른다). 입장 지도 다섯 칸.
- 3마당: 함정 T0~T5 + 심층 지연(단계마다 되물음 1회), 반례 장부(3·6줄에서 펼치기), 정직한 수정(이유+남긴 것).
  마치는 조건: 3바퀴 이상, 학생 반례 2개 이상, 개정 1회 이상.
- 4마당: 가장 먼 글 편의 스틸맨 → 갈래별 변호 논증(뼈대·숨은 전제 고정) 점검.
- 5마당: v0·최신 판·대표 종합을 나란히 인용, 종합과 남은 질문 저장(잠금), 다루지 않은 글 자리의 마지막 물음.
- 에세이 800자(640~960자 허용, 벗어나면 한 번 알림) → 두 문장 확인 → 회차 마침(두 줄 초안, 개념 카드, 추천).
"""
from __future__ import annotations

from src.arche.content import LABELS, Common, Session, common
from src.arche.state import ArcheState, Plan, Run, Turn, Version, now
from src.arche.tutor import Analysis, Tutor
from src.arche.validate import bigrams, fix_josa, pick_quote, sentences, similar, words

TRAP_ORDER = ["T1", "T2", "T3"]


class StageError(ValueError):
    """학생에게 그대로 보여 줄 안내(입력 조건 미충족)."""


class ArcheEngine:
    def __init__(self, state: ArcheState, sess: Session, tutor: Tutor | None = None, com: Common | None = None):
        self.state = state
        self.sess = sess
        self.tutor = tutor or Tutor()
        self.com = com or common()
        self.cfg = self.com.config

    # ------------------------------------------------------------ 기본
    @property
    def run(self) -> Run | None:
        return self.state.runs.get(self.sess.id)

    def ensure_run(self) -> Run:
        if self.sess.id not in self.state.runs:
            self.state.runs[self.sess.id] = Run(session_id=self.sess.id, content_version=self.sess.design_version,
                                                inherits_from=dict(self.state.representative or {}))
        return self.state.runs[self.sess.id]

    def _quote_sources(self, r: Run, recent: str = "") -> list[str]:
        src = [recent] if recent else []
        src += [v.text for v in r.versions]
        src += [t.text for t in r.student_turns()][-6:]
        src += [r.synthesis, r.remaining, r.steelman] + [x for x in r.criteria]
        src += [row.c1 for row in r.stance.values()] + [row.c2 for row in r.stance.values()]
        inh = r.inherits_from or {}
        src += [inh.get("synthesis", ""), inh.get("remaining", ""), inh.get("strongest_counter", "")]
        return [s for s in src if s]

    def _student_texts(self, r: Run) -> list[str]:
        return [t.text for t in r.student_turns()] + [v.text for v in r.versions] + [r.steelman, r.synthesis]

    def _prev_tool(self, r: Run) -> str:
        for t in reversed(r.ai_turns()):
            if t.plan and t.plan.tool:
                return t.plan.tool
        return ""

    def _say(self, r: Run, plan: Plan, draft: str, *, instruction: str = "", max_len: int | None = None,
             check_quote: bool = True, use_llm: bool = True, questions: int = 1, recent: str = "",
             context: dict | None = None) -> Turn:
        text, val = self.tutor.compose(
            sess=self.sess, com=self.com, stage=r.stage, plan=plan, draft=draft, instruction=instruction,
            quote_sources=self._quote_sources(r, recent), student_texts=self._student_texts(r),
            recent_ai=[t.text for t in r.ai_turns()][-2:], prev_tool=self._prev_tool(r), max_len=max_len,
            questions=questions, check_quote=check_quote, use_llm=use_llm, context=context)
        return r.add("ai", text, plan=plan, validation=val)

    def _q(self, text: str, keys: bool = True, whole: bool = False) -> str:
        kws = [w for b in self.sess.pack.branches.values() for w in b.keywords] if keys else []
        return pick_quote(text, kws, whole=whole)

    def _qv(self, text: str) -> str:
        """판·종합·글 인용: 문장 끝 서술어까지 든 마디."""
        return self._q(text, whole=True)

    # ------------------------------------------------------------ 시작·1마당
    def start(self) -> Run:
        self.tutor.begin()
        r = self.ensure_run()
        if r.stage != "rules":
            return r
        r.stage = "m1"
        inh = r.inherits_from or {}
        if inh.get("synthesis"):
            q = self._qv(inh["synthesis"])
            plan = Plan(quote=q, quote_src="inherited", bridge="화두", tool="화두 던지기", intent="대표 종합과 화두 잇기")
            self._say(r, plan, self.sess.pack.first_question_inherit.format(quote=q), use_llm=False)
        else:   # 대표 회차 기록이 없으면 대표 회차 규칙대로 연다(C1 예외: 학생 말이 아직 없음)
            plan = Plan(quote_src="none", bridge="화두", tool="화두 던지기", intent="첫 생각 받기")
            self._say(r, plan, f"{self.sess.hwadu} 떠오르는 대로 써 주세요.", check_quote=False, use_llm=False,
                      questions=max(1, self.sess.hwadu.count("?")))
        return r

    def _guard(self, r: Run) -> None:
        if r.crisis:
            raise StageError("문답을 멈춘 상태예요. 담당 선생님과 먼저 이야기해 주세요.")

    def _screen(self, r: Run, *texts: str) -> Turn | None:
        """문답 밖의 글(v0·고쳐 쓰기·스틸맨·종합·에세이)도 위기 신호와 처지 주의어를 본다."""
        t = " ".join(x for x in texts if x)
        hits = [w for w in self.sess.pack.safety_terms if w in t]
        if hits:
            r.flag("MUST", f"학생 자신·가족의 처지가 드러남({', '.join(hits)}) — 익명 갈래 공개 제외, 교사 직접 확인")
        if any(m in t for m in self.com.response_markers.get("R14", [])):
            r.crisis = True
            r.flag("MUST", "위기 신호(R14) — 문답 멈춤, 안전 절차")
            return r.add("system", self.com.crisis_message)
        return None

    def reopen(self) -> None:
        """교사가 학생과 이야기한 뒤 문답을 다시 연다(위기 신호 오판 포함)."""
        r = self.ensure_run()
        if r.crisis:
            r.crisis = False
            r.add("system", "선생님이 문답을 다시 열었어요.")

    def say(self, text: str, *, counter: bool = False) -> Turn:
        """학생의 문답 한 턴(1·2·3·4마당)."""
        self.tutor.begin()
        r = self.ensure_run()
        text = (text or "").strip()
        if not text:
            raise StageError("빈 글은 보낼 수 없어요. 떠오른 말을 한두 마디라도 적어 주세요.")
        if r.crisis:
            raise StageError("문답을 멈춘 상태예요. 담당 선생님과 먼저 이야기해 주세요.")
        if r.stage not in ("m1", "m2", "m3", "m4", "m5"):
            raise StageError("지금은 문답을 하는 단계가 아니에요.")
        prev = r.student_turns()
        if prev and prev[-1].text == text and r.turns and r.turns[-1].role != "student":
            return r.turns[-1]          # 두 번 눌린 같은 글: 바퀴를 다시 세지 않는다
        last_ai = r.ai_turns()[-1].text if r.ai_turns() else ""
        d = self.sess.pack.defense.get(r.defense.branch) if r.defense.shown else None
        a = self.tutor.analyze(text, sess=self.sess, com=self.com, stage=r.stage,
                               prev_student=prev[-1].text if prev else "", last_ai=last_ai,
                               premises=d.premise_keywords if d else None, premise_texts=d.premises if d else None,
                               versions=[v.text for v in r.versions])
        st = r.add("student", text, response_types=a.types(), student_counter=bool(counter or a.get("student_counter")))
        if a.get("safety"):
            r.flag("MUST", f"학생 자신·가족의 처지가 드러남({', '.join(a['safety'])}) — 익명 갈래 공개 제외, 교사 직접 확인")
        if a.has("R14"):
            r.crisis = True
            r.flag("MUST", "위기 신호(R14) — 문답 멈춤, 안전 절차")
            return r.add("system", self.com.crisis_message)
        if r.stage == "m3":
            r.round += 1
            st.round = r.round
            if st.student_counter and st.id not in r.counters:
                r.counters.append(st.id)
        handler = {"m1": self._m1, "m2": self._m2, "m3": self._m3, "m4": self._m4, "m5": self._m5}[r.stage]
        return handler(r, text, a)

    def _m1(self, r: Run, text: str, a: Analysis) -> Turn:
        q = a.get("quote") or self._q(text)
        tgt = self.sess.pack.m1_target or "그 기준"
        if a.has("R4") or a.has("R3") or a.has("R15"):
            return self._ladder(r, text, a)
        if a.has("R5"):
            return self._r5(r, q)
        if not a.get("has_reason"):
            plan = Plan(quote=q, quote_src="recent", bridge="화두", tool="v0 분해", intent="빠진 근거 묻기")
            return self._say(r, plan, f"'{q}'라고 했어요. 왜 하필 그것이어야 하나요?", recent=text,
                             instruction="기준은 있고 근거가 없다. 근거를 묻는다. 제시문·사상가 언급 금지.")
        if not a.get("has_criterion"):
            plan = Plan(quote=q, quote_src="recent", bridge="화두", tool="v0 분해", intent="빠진 기준 묻기")
            return self._say(r, plan, f"'{q}'라면, 그때 {tgt}은 무엇인가요?", recent=text,
                             instruction="근거는 있고 기준이 없다. 기준을 묻는다. 제시문·사상가 언급 금지.")
        plan = Plan(quote=q, quote_src="recent", bridge="화두", tool="v0 묶기", intent="v0 저장 권하기")
        return self._say(r, plan, f"'{q}'까지 한 말을 한두 문장으로 묶어 v0로 저장해 볼까요?", recent=text,
                         use_llm=False)

    def save_v0(self, text: str) -> Turn:
        self.tutor.begin()
        r = self.ensure_run()
        self._guard(r)
        if r.stage != "m1":
            raise StageError("v0는 1마당에서 저장해요.")
        text = (text or "").strip()
        if len(text) < self.cfg.get("v0_min_chars", 30):
            raise StageError(f"v0는 {self.cfg.get('v0_min_chars', 30)}자 이상, 한 문장 이상으로 써 주세요. "
                             "AI가 대신 묶어 주지 않아요.")
        stop = self._screen(r, text)
        if stop:
            return stop
        a = self.tutor.analyze(text, sess=self.sess, com=self.com, stage="m1")
        r.versions.append(Version(n=0, text=text, stage="m1", branch=a.get("branch", ""),
                                  turn_id=r.turns[-1].id if r.turns else 0))
        inh = r.inherits_from or {}
        if inh.get("branch") and a.get("branch") and inh["branch"] == a["branch"]:
            r.clues.append({"kind": "볼 장면", "what": "v0의 갈래가 대표 종합의 갈래와 같음", "at": now()})
        r.stage = "m2"
        q = self._q(text)
        plan = Plan(quote=q, quote_src="v0", bridge="제시문", tool="입장 지도", intent="두 기준을 정하고 다섯 글 적기")
        return self._say(r, plan, f"v0에서는 '{q}'라고 했죠. 다섯 글은 각각 무엇을 기준으로 삼나요? "
                                  "견줄 기준 두 가지를 정하고 한 줄씩 적어 보세요.", use_llm=False)

    # ------------------------------------------------------------ 2마당
    def save_stance(self, criteria: list[str], rows: dict[str, dict], unknown_reason: str = "") -> Turn:
        self.tutor.begin()
        r = self.ensure_run()
        self._guard(r)
        if r.stage != "m2":
            raise StageError("입장 지도는 2마당에서 적어요.")
        crit = [(c or "").strip() for c in criteria][:2]
        if len(crit) < 2 or not all(crit):
            raise StageError("견줄 기준 두 가지를 모두 정해 주세요. 정하기 어렵다면 읽기 안내의 예 가운데서 고르세요.")
        mx = self.cfg.get("criterion_max_chars", 30)
        if any(len(c) > mx for c in crit):
            raise StageError(f"기준은 하나에 {mx}자 이내로 써 주세요.")
        stance = {}
        for lab in [p.label for p in self.sess.passages]:
            row = rows.get(lab) or {}
            c1, c2, dist = (row.get("c1") or "").strip(), (row.get("c2") or "").strip(), (row.get("dist") or "").strip()
            if not (c1 and c2 and dist):
                raise StageError(f"({lab}) 칸을 모두 채워 주세요. 잘 모르겠으면 '모르겠다'라고 써도 기록으로 인정해요.")
            stance[lab] = {"c1": c1, "c2": c2, "dist": dist}
        unknown = sum(1 for v in stance.values() if v["dist"] == "모르겠다")
        if self.sess.unknown_reason_required and unknown >= 2 and not unknown_reason.strip():
            raise StageError("'모르겠다'가 둘 이상이에요. 그 가운데 하나를 골라 이유를 한 줄 적어 주세요.")
        from src.arche.state import StanceRow
        r.criteria = crit
        r.criteria_from_examples = [c in self.sess.criteria_examples for c in crit]
        r.stance = {k: StanceRow(**v) for k, v in stance.items()}
        r.unknown_reason = unknown_reason.strip()
        trap = self.sess.pack.trap.passage
        if r.stance[trap].dist in ("같다", "가깝다", "조금 가깝다"):
            r.clues.append({"kind": "볼 장면", "what": f"입장 지도 ({trap})를 '{r.stance[trap].dist}'로 둠", "at": now()})
        # 이어가는 물음: 학생이 쓴 칸 하나를 인용해 어느 문장에서 봤는지 묻는다
        lab = next((k for k, v in r.stance.items() if len(words(v.c1)) >= 2), None) or \
            next((k for k, v in r.stance.items() if len(words(v.c2)) >= 2), None)
        if lab:
            cell = r.stance[lab].c1 if len(words(r.stance[lab].c1)) >= 2 else r.stance[lab].c2
            q = self._q(cell, keys=False)
            plan = Plan(quote=q, quote_src="recent", bridge="제시문", tool="입장 지도", intent="요약의 근거 문장 묻기")
            return self._say(r, plan, f"({lab})를 '{q}'라고 적었어요. ({lab})의 어느 문장에서 그걸 봤나요?",
                             instruction="학생 요약을 인용해 제시문 어느 문장에서 봤는지 묻는다. 어느 글이 옳다고 하지 않는다. "
                                         "함정 제시문을 '같다'고 쓴 것을 바로잡지 않는다.")
        r.add("system", "입장 지도를 저장했어요. 준비되면 '2마당 마치기'를 눌러 주세요.")
        return r.turns[-1]

    def _m2(self, r: Run, text: str, a: Analysis) -> Turn:
        q = a.get("quote") or self._q(text, keys=False)
        g = next((g for p in self.sess.passages for g in p.gloss if g.word in text), None)
        if g:
            plan = Plan(quote=q, quote_src="recent", bridge="제시문", tool="낱말 풀이", intent="뜻만 알려 주기")
            meaning = g.meaning if g.checked else "아직 선생님이 확인 중인 풀이라 화면에 올리지 않았어요"
            return self._say(r, plan, f"'{g.word}'는 {meaning.rstrip('.')}. '{q}'라고 한 곳에서 그 낱말은 누구의 말인가요?",
                             recent=text, use_llm=False, max_len=220)
        if a.has("R4") or a.has("R3") or a.has("R15"):
            return self._ladder(r, text, a)
        if a.has("R5"):
            return self._r5(r, q)
        plan = Plan(quote=q, quote_src="recent", bridge="제시문", tool="입장 지도", intent="기준과 이유가 섞였는지 묻기")
        return self._say(r, plan, f"'{q}'라고 했어요. 그건 글쓴이의 기준인가요, 그 기준이 옳은 이유인가요?", recent=text,
                         instruction="학생이 쓴 요약을 인용해 기준과 이유가 섞였는지, 글쓴이의 말과 맞는지 묻는다. 어느 글이 옳다고 하지 않는다.")

    def finish_m2(self) -> Turn:
        self.tutor.begin()
        r = self.ensure_run()
        self._guard(r)
        if r.stage != "m2" or not r.stance or len(r.criteria) < 2:
            raise StageError("기준 두 가지와 입장 지도 다섯 칸을 먼저 저장해 주세요.")
        r.stage = "m3"
        r.round = 0
        return self._m3_open(r)

    # ------------------------------------------------------------ 3마당
    def m3_status(self) -> dict:
        r = self.run
        if not r:
            return {}
        need = {"rounds": self.cfg.get("m3_min_rounds", 3), "counters": self.cfg.get("m3_min_counters", 2),
                "revisions": self.cfg.get("m3_min_revisions", 1)}
        have = {"rounds": r.round, "counters": len(r.counters), "revisions": r.revisions()}
        return {"need": need, "have": have, "done": all(have[k] >= need[k] for k in need)}

    def _m3_open(self, r: Run) -> Turn:
        v0 = r.versions[0].text if r.versions else ""
        q = self._qv(v0)
        trap = self.sess.pack.trap
        row = r.stance.get(trap.passage)
        if row and row.dist in ("같다", "가깝다", "조금 가깝다"):      # 2마당에서 함정 글을 가깝게 둔 학생: 그 칸에 쓴 말로 연다
            cell = row.c1 if len(words(row.c1)) >= 2 else row.c2 if len(words(row.c2)) >= 2 else ""
            if cell:
                return self._trap_enter(r, self._q(cell, keys=False), "stance",
                                        lead=f"({trap.passage})를 '{{q}}'라고 적고 '{row.dist}'로 두었어요.")
            return self._trap_enter(r, q, "v0")
        b = self.sess.pack.branches.get(r.versions[0].branch if r.versions else "")
        plan = Plan(quote=q, quote_src="v0", bridge="이전 말", tool="귀결 추적", intent="v0 근거의 약점 겨누기",
                    case="가장 손해를 보는 사람")
        return self._say(r, plan, f"v0에서 '{q}'라고 했어요. 그 기준대로 끝까지 가면, 가장 손해를 보는 사람은 누구일까요?",
                         instruction="v0 근거를 인용하고 갈래 약점 쪽으로 하나만 묻는다. 약점 내용을 말하지 않는다.",
                         context={"겨눌 약점(말하지 말 것)": b.weakness if b else ""})

    def _trap_enter(self, r: Run, q: str, src: str, lead: str = "") -> Turn:
        r.trap.step, r.trap.sub, r.trap.started = "T1", 0, True
        return self._trap_ask(r, q, src, lead=lead)

    def _trap_questions(self, r: Run, step: str) -> list[str]:
        st = self.sess.pack.trap.steps[step]
        qs = list(st.questions)
        if st.inherit_question and (r.inherits_from or {}).get("synthesis"):
            qs.append(st.inherit_question)
        return qs

    def _trap_ask(self, r: Run, q: str, src: str = "recent", recent: str = "", lead: str = "") -> Turn:
        step = r.trap.step
        st = self.sess.pack.trap.steps[step]
        question = self._trap_questions(r, step)[r.trap.sub]
        plan = Plan(quote=q, quote_src=src, bridge="제시문", tool=st.tool, intent=f"함정 대응 {step}", case=question)
        r.trap.probe_due = True
        head = lead.format(q=q) if lead else f"'{q}'라고 했어요."
        return self._say(r, plan, f"{head} {question}", use_llm=False, recent=recent, max_len=200,
                         questions=max(1, question.count("?")))

    def _trap_step(self, r: Run, text: str, a: Analysis) -> Turn:
        q = a.get("quote") or self._q(text)
        tr = self.sess.pack.trap
        if a.get("found_trap"):
            r.trap.found_at = r.trap.step
            r.trap.step, r.trap.resolved = "T4", True
            plan = Plan(quote=q, quote_src="recent", bridge="이전 말", tool="이름 붙이기", intent="찾은 방법에 이름 붙이고 바꾼 이유 묻기")
            return self._say(r, plan, f"'{q}'라고 했어요. 방금 한 일을 '{tr.found_name}'이라고 불러요. "
                                      "그렇다면 처음 생각에서 무엇을 바꾸고 무엇을 남길까요?", use_llm=False, recent=text, max_len=200)
        step = r.trap.step
        qs = self._trap_questions(r, step)
        if r.trap.sub + 1 < len(qs):
            r.trap.sub += 1
            return self._trap_ask(r, q, recent=text)
        if not r.trap.probe_used.get(step):          # 심층 지연: 다음 단계로 내려가기 전 학생 말 인용 되물음
            r.trap.probe_used[step] = True
            r.trap.probe_due = False
            probe = tr.steps[step].probe or "'{quote}'라고 했어요. 그렇게 본 근거는 글의 어느 구절인가요?"
            plan = Plan(quote=q, quote_src="recent", bridge="이전 말", tool="되물음", intent=f"함정 {step} 되물음")
            return self._say(r, plan, probe.format(quote=q), use_llm=False, recent=text, max_len=200)
        i = TRAP_ORDER.index(step)
        if i + 1 < len(TRAP_ORDER):
            r.trap.step, r.trap.sub = TRAP_ORDER[i + 1], 0
            return self._trap_ask(r, q, recent=text)
        r.trap.step, r.trap.resolved = "T5", False
        r.flag("LOOK", "함정 미해결(T5)")
        plan = Plan(quote=q, quote_src="recent", bridge="이전 말", tool="남은 질문으로", intent="답을 주지 않고 남은 질문 후보로")
        return self._say(r, plan, f"'{q}'라고 했어요. 여기서 막힌 점을 5마당의 남은 질문 후보로 적어 둘까요?",
                         use_llm=False, recent=text)

    def _m3(self, r: Run, text: str, a: Analysis) -> Turn:
        q = a.get("quote") or self._q(text)
        tr = r.trap
        # 반례 장부: 반례(직전 물음의 사례 또는 학생이 만든 반례)에 판을 고치지 않고 방어·보류로 답함
        self._record_ledger(r, text, a)
        if tr.step in TRAP_ORDER:
            return self._trap_step(r, text, a)
        if tr.step == "T0" and a.get("endorses_trap") and not tr.started:
            return self._trap_enter(r, q, "recent")
        unfold = self._maybe_unfold(r, q, text)
        if unfold:
            return unfold
        return self._respond(r, text, a, q)

    def _record_ledger(self, r: Run, text: str, a: Analysis) -> None:
        """반례 장부(3·4마당): 직전 물음의 사례(또는 학생 반례)에 판을 고치지 않고 방어·보류로 답한 줄."""
        last = r.ai_turns()[-1] if r.ai_turns() else None
        hold = a.get("hold_phrase") or ""
        if (a.get("defends") or hold) and not a.get("found_trap") and last and last.plan and last.plan.case:
            r.ledger.append(_ledger_line(r, last, self._defense_phrase(text, hold), hold))

    def _maybe_unfold(self, r: Run, q: str, text: str) -> Turn | None:
        n = len(r.ledger)
        marks = self.cfg.get("ledger_unfold_at", [3, 6])
        if r.unfolds >= len(marks) or n < marks[r.unfolds]:
            return None
        open_lines = [x for x in r.ledger if not x.resolved]
        if len(open_lines) < 2:
            return None
        r.unfolds += 1
        width = 40 if len(open_lines) <= 3 else 22          # 풀리지 않은 줄을 모두 인용
        cases = ", ".join(f"'{_short(x.case, width)}'" for x in open_lines)
        phrase = self._common_phrase(open_lines)
        led = self.sess.pack.ledger
        if led.mode == "hold" and led.unfold_template:
            draft = led.unfold_template.format(cases=cases, phrase=phrase)
            tool = "장부 펼치기(귀결 추적)"
        else:
            draft = f"지금까지 {cases}에 모두 '{phrase}'라고 답했어요. 이 경우들에 공통으로 걸린 건 무엇일까요?"
            tool = "장부 펼치기(일관성 대조)"
        plan = Plan(quote=phrase, quote_src="recent", bridge="이전 말", tool=tool, intent="반례 장부 펼치기")
        return self._say(r, plan, draft, use_llm=False, recent=text, max_len=self.cfg.get("unfold_max_len", 260))

    def _markers(self) -> list[str]:
        led = self.sess.pack.ledger
        return led.hold_phrases + led.defend_markers

    def _defense_phrase(self, text: str, hold: str) -> str:
        """장부에 적을 방어(보류) 구절: 방어 표지가 든 마디를 학생 원문 그대로."""
        marks = [hold] if hold else [m for m in self._markers() if m in text]
        return pick_quote(text, marks) or pick_quote(text)

    def _common_phrase(self, lines: list) -> str:
        """풀리지 않은 줄들에 가장 자주 나온 방어 표지가 든 구절(펼치기에서 인용)."""
        counts = {m: sum(1 for x in lines if m in x.phrase) for m in self._markers()}
        best = max(counts, key=counts.get) if counts and max(counts.values()) else ""
        return next((x.phrase for x in reversed(lines) if best and best in x.phrase), lines[-1].phrase)

    def _respond(self, r: Run, text: str, a: Analysis, q: str) -> Turn:
        """일반 턴: 응답 유형에 따라 사다리·일관성 대조·귀결 추적, 아니면 바퀴별 논박 도구."""
        if a.has("R4") or a.has("R3") or a.has("R15"):
            return self._ladder(r, text, a)
        r.ladder = 0
        if a.has("R5"):
            return self._r5(r, q)
        if a.has("R13"):
            plan = Plan(quote=q, quote_src="recent", bridge="화두", tool="감정 받기", intent="감정을 받고 판단을 화두에 잇기")
            return self._say(r, plan, f"'{q}'라고 느꼈군요. 그렇게 느낀 건 누가 정한 일을 그냥 해야 해서인가요?", recent=text)
        prevs = [t.text for t in r.student_turns()][:-1]
        if a.has("R7") and prevs and self._prev_tool(r) != "일관성 대조":
            p = self._q(prevs[0])
            plan = Plan(quote=q, quote_src="recent", bridge="이전 말", tool="일관성 대조", intent="두 말을 나란히")
            return self._say(r, plan, f"아까는 '{p}', 지금은 '{q}'라고 했어요. 둘이 함께 설 수 있나요?", recent=text, max_len=200)
        if a.has("R8") and self._prev_tool(r) != "귀결 추적":
            plan = Plan(quote=q, quote_src="recent", bridge="구체 사례", tool="귀결 추적", intent="판단 보류의 귀결",
                        case="판단을 미룬 경우")
            return self._say(r, plan, f"'{q}'라면, 실제로 누군가 정해야 할 때는 누구 생각대로 정해질까요?", recent=text)
        six = [t for t in r.student_turns()[-2:] if "R6" in t.response_types]
        if a.has("R6") and len(six) >= 2:
            plan = Plan(quote=q, quote_src="recent", bridge="이전 말", tool="경계 사례", intent="수긍 두 번 — 학생 반례 요청")
            return self._say(r, plan, f"'{q}'라고 두 번 동의했어요. 그 생각이 틀리는 경우를 하나 직접 만들어 볼래요?", recent=text)
        if r.stage == "m3" and self._last_was_revision_prompt(r) is False and a.get("revision_intent"):
            plan = Plan(quote=q, quote_src="recent", bridge="이전 말", tool="바꾼 이유 묻기", intent="정직한 수정 — 이유와 남긴 것")
            return self._say(r, plan, f"'{q}'라고 했어요. 생각을 고친다면, 바꾼 이유와 처음 생각에서 남길 것은 무엇인가요?",
                             recent=text, use_llm=False)
        return self._round(r, text, a, q)

    def _last_was_revision_prompt(self, r: Run) -> bool:
        t = r.ai_turns()[-1] if r.ai_turns() else None
        return bool(t and t.plan and t.plan.tool == "바꾼 이유 묻기")

    def _round(self, r: Run, text: str, a: Analysis, q: str) -> Turn:
        prev = self._prev_tool(r)
        plans = self.sess.pack.rounds
        used = sum(1 for t in r.ai_turns() if t.plan and t.plan.intent == "바퀴 물음")
        order = plans[used % len(plans):] + plans[:used % len(plans)]
        rp = next((x for x in order if x.tool != prev), order[0])
        b = self.sess.pack.branches.get(a.get("branch") or (r.latest().branch if r.latest() else ""))
        plan = Plan(quote=q, quote_src="recent", bridge="제시문", tool=rp.tool, intent="바퀴 물음",
                    case=rp.case)
        return self._say(r, plan, rp.template.format(quote=q), recent=text,
                         instruction=f"논박 도구 '{rp.tool}'로 하나만 묻는다. 학생이 여러 점을 말했으면 하나를 고르고 어느 것을 보는지 밝힌다.",
                         context={"겨눌 약점(말하지 말 것)": b.weakness if b else "",
                                  "학생 최신 판": r.latest().text if r.latest() else ""})

    def _ladder(self, r: Run, text: str, a: Analysis) -> Turn:
        r.ladder = min(3, r.ladder + 1)
        src = text if len(words(text)) >= 2 and not a.has("R15") else (r.latest().text if r.latest() else "")
        if not src:   # 저장된 판도 없으면(1마당 첫머리) 화두로 다시 연다
            plan = Plan(quote_src="none", bridge="구체 사례", tool="사다리", ladder=r.ladder, intent="문턱 낮추기")
            first = self.sess.pack.ladder.get(0) or "괜찮아요. 우리 반에서 생긴 일이라면 어떻게 하겠어요?"
            return self._say(r, plan, first, check_quote=False)
        q = self._q(src)
        tmpl = self.sess.pack.ladder.get(r.ladder) or self.com.ladder.get(r.ladder) or self.com.ladder[3]
        plan = Plan(quote=q, quote_src="recent" if src == text else "latest", bridge="구체 사례", tool="사다리",
                    ladder=r.ladder, intent="문턱 낮추기")
        return self._say(r, plan, tmpl.format(quote=q), recent=text,
                         instruction=f"문턱 사다리 {r.ladder}칸: 1 구체 사례, 2 둘 중 고르기, 3 학생 말로 만든 빈칸 문장. 정답은 주지 않는다.")

    def _r5(self, r: Run, q: str) -> Turn:
        plan = Plan(quote=q, quote_src="recent", bridge="이전 말", tool="남은 질문으로", intent="정답 요구 — 남은 질문 후보로")
        return self._say(r, plan, f"여기서는 정해진 답이 없어요. 대신 '{q}'에서 막힌 점을 남은 질문 후보로 적어 둘까요?", use_llm=False)

    # ------------------------------------------------------------ 정직한 수정
    def revise(self, text: str, reason: str, kept: str) -> Turn:
        self.tutor.begin()
        r = self.ensure_run()
        if r.stage not in ("m3", "m4"):
            raise StageError("생각 고쳐 쓰기는 3·4마당에서 해요.")
        text, reason, kept = (text or "").strip(), (reason or "").strip(), (kept or "").strip()
        self._guard(r)
        if len(text) < 10:
            raise StageError("고친 생각을 한 문장 이상 써 주세요.")
        prev = r.latest()
        if prev and prev.text == text:
            if prev.n and r.turns:
                return r.turns[-1]      # 두 번 눌린 같은 판
            raise StageError("지금 판과 같은 글이에요. 고친 생각을 써 주세요.")
        stop = self._screen(r, text, reason, kept)
        if stop:
            return stop
        if not reason or not kept:   # R12: 이유 없는 수정은 판으로 올리지 않고 예전 판을 다시 보여 주며 묻는다
            r.unreasoned.append({"text": text, "reason": reason, "kept": kept, "at": now(), "stage": r.stage})
            if len(r.unreasoned) >= 2:
                r.flag("LOOK", "이유 없는 수정")
            q = self._q(prev.text) if prev else self._q(text)
            plan = Plan(quote=q, quote_src="latest", bridge="이전 말", tool="바꾼 이유 묻기", intent="R12 — 이유와 남긴 것")
            return self._say(r, plan, f"지금 판은 '{q}'라는 생각이에요. 바꾼다면, 바꾼 이유와 예전 판에서 남길 것은 무엇인가요?", use_llm=False)
        a = self.tutor.analyze(text, sess=self.sess, com=self.com, stage=r.stage)
        v = Version(n=len(r.versions), text=text, reason_quote=reason, kept=kept, stage=r.stage,
                    branch=a.get("branch") or (prev.branch if prev else ""), turn_id=r.turns[-1].id if r.turns else 0)
        r.versions.append(v)
        # 결함을 인정한 줄만 '풀림'으로: 바꾼 이유·새 판과 겹치는 줄, 없으면 가장 최근의 열린 줄
        open_lines = [x for x in r.ledger if not x.resolved]
        said = bigrams(reason + " " + text)
        hit = [x for x in open_lines if len(bigrams(x.case + " " + x.phrase) & said) >= 2]
        if any(t.plan and t.plan.intent == "반례 장부 펼치기" for t in r.ai_turns()[-2:]):
            hit = open_lines            # 펼친 줄들에 공통으로 걸린 것을 인정하고 고친 판
        for line in hit or open_lines[-1:]:
            line.resolved = True
        r.add("system", f"v{v.n}로 저장했어요.")
        q = self._q(reason, keys=False) or self._q(text)
        plan = Plan(quote=q, quote_src="recent", bridge="이전 말", tool="귀결 추적" if self._prev_tool(r) != "귀결 추적" else "용어 추궁",
                    intent="새 판의 다음 약점")
        st = self.m3_status() if r.stage == "m3" else {}
        if st.get("done"):
            draft = f"'{q}'라고 고쳤어요. 이 새 판이 아직 막지 못하는 경우는 무엇일까요?"
        else:
            draft = f"'{q}'라고 고쳤어요. 그 새 판대로라면 처음 생각과 무엇이 달라지나요?"
        return self._say(r, plan, draft, recent=reason + "\n" + text,
                         instruction="방금 고친 판을 인용해 다음 약점 하나를 묻는다.")

    # ------------------------------------------------------------ 4마당
    def go_m4(self) -> Turn:
        self.tutor.begin()
        r = self.ensure_run()
        self._guard(r)
        if r.stage != "m3" or not self.m3_status().get("done"):
            raise StageError("3마당을 마치려면 3바퀴 이상, 직접 만든 반례 2개 이상, 생각 고쳐 쓰기 1회 이상이 필요해요.")
        r.stage = "m4"
        q = self._qv(r.latest().text)
        plan = Plan(quote=q, quote_src="latest", bridge="제시문", tool="반대편 대변", intent="가장 먼 글 고르기")
        return self._say(r, plan, f"지금 생각은 '{q}'라는 쪽이에요. 입장 지도에서 이것과 가장 먼 글은 어느 것인가요?", use_llm=False)

    def farthest_candidates(self) -> list[str]:
        r = self.run
        if not r:
            return []
        far = [k for k, v in r.stance.items() if v.dist == "멀다"]
        return far or [p.label for p in self.sess.passages]

    def save_steelman(self, farthest: str, text: str) -> Turn:
        self.tutor.begin()
        r = self.ensure_run()
        self._guard(r)
        if r.stage != "m4":
            raise StageError("스틸맨은 4마당에서 써요.")
        text = (text or "").strip()
        if farthest not in LABELS[:len(self.sess.passages)]:
            raise StageError("가장 먼 글을 하나 골라 주세요.")
        if len(text) < 20:
            raise StageError("그 글의 편에서 내 생각을 가장 강하게 반박하는 말을 두 문장 이상 써 주세요.")
        stop = self._screen(r, text)
        if stop:
            return stop
        first = not r.steelman
        r.farthest, r.steelman = farthest, text
        latest = r.latest().text
        on_target = len(bigrams(text) & bigrams(latest)) >= 3
        if first and not on_target:
            kw = self._qv(latest)
            plan = Plan(quote=kw, quote_src="latest", bridge="이전 말", tool="반대편 대변", intent="반박이 핵심 낱말을 겨누는가")
            return self._say(r, plan, f"그 반박은 당신 판의 '{kw}'를 겨누나요?", use_llm=False)
        return self._show_defense(r)

    def choose_branch(self, branch: str) -> Turn:
        self.tutor.begin()
        r = self.ensure_run()
        self._guard(r)
        if r.stage != "m4" or not r.steelman or r.defense.shown:
            raise StageError("갈래 고르기는 4마당에서 반박을 저장한 뒤에 해요.")
        if branch not in self.sess.pack.defense:
            raise StageError("가장 가까운 생각을 하나 골라 주세요.")
        r.defense.branch = branch
        return self._show_defense(r)

    def need_branch_choice(self) -> bool:
        r = self.run
        return bool(r and r.stage == "m4" and r.steelman and not r.defense.shown and not self._branch(r))

    def _branch(self, r: Run) -> str:
        if r.defense.branch:
            return r.defense.branch
        for v in reversed(r.versions):          # 두 갈래에 걸치면 나중에 더한 갈래
            if v.branch in self.sess.pack.defense:
                return v.branch
        return ""

    def _show_defense(self, r: Run) -> Turn:
        br = self._branch(r)
        if not br:   # 학생이 끝까지 '미정'이면 AI가 갈래를 정해 주지 않는다 — 학생이 고르게 한다
            return r.add("system", "변호 논증을 보기 전에, 아래 생각 가운데 지금 내 생각과 가장 가까운 것을 하나 골라 주세요.")
        r.defense.branch = br
        d = self.sess.pack.defense[br]
        q = self._qv(r.latest().text)
        r.defense.text = d.skeleton
        r.defense.shown = True
        plan = Plan(quote=q, quote_src="latest", bridge="이전 말", tool="변호 논증", intent="숨은 전제 찾기")
        return self._say(r, plan, f"'{q}'를 변호하는 논증이에요. {d.skeleton}. 이 논증에서 이상한 데가 있다면 어디일까요?",
                         use_llm=False, max_len=340)

    def _m4(self, r: Run, text: str, a: Analysis) -> Turn:
        q = a.get("quote") or self._q(text)
        if not r.defense.shown:
            if a.has("R4") or a.has("R3"):
                return self._ladder(r, text, a)
            plan = Plan(quote=q, quote_src="recent", bridge="제시문", tool="반대편 대변", intent="스틸맨 쓰게 하기")
            return self._say(r, plan, f"'{q}'라고 했어요. 가장 먼 글의 사람이라면 당신 생각의 어디를 가장 먼저 공격할까요?",
                             recent=text, instruction="반박을 대신 다듬어 주지 않는다. 숨은 전제를 먼저 말하지 않는다.")
        self._record_ledger(r, text, a)
        r.defense.responses += 1
        d = self.sess.pack.defense[r.defense.branch]
        new = [i for i in (a.get("premises_found") or []) if isinstance(i, int) and 0 <= i < len(d.premises)
               and i not in r.defense.premises_found]
        r.defense.premises_found += new
        if new:
            left = [i for i in range(len(d.premises)) if i not in r.defense.premises_found]
            plan = Plan(quote=q, quote_src="recent", bridge="이전 말", tool="이름 붙이기", intent="숨은 전제에 이름 붙이기")
            tail = "이 논증에 숨은 전제가 하나 더 있다면 어디일까요?" if left else "이 전제가 무너지면 당신 판은 무엇을 고쳐야 할까요?"
            return self._say(r, plan, f"'{q}'라고 했어요. 그렇게 논증이 말하지 않고 깔고 있는 것을 '숨은 전제'라고 불러요. {tail}",
                             use_llm=False, recent=text, max_len=200)
        if a.has("R6"):
            plan = Plan(quote=q, quote_src="recent", bridge="구체 사례", tool="귀결 추적", intent="AI 논증에 바로 동의 — 귀결",
                        case="3마당에서 직접 만든 반례")
            return self._say(r, plan, f"'{q}'라고 동의했어요. 이 논증대로라면, 당신이 3마당에서 만든 반례 속 사람은 어떻게 되나요?",
                             recent=text)
        steps = [s.strip() for s in d.skeleton.split("→")]
        k = min(len(r.defense.hinted), len(steps) - 1)
        r.defense.hinted.append(k)
        plan = Plan(quote=q, quote_src="recent", bridge="이전 말", tool="용어 추궁" if self._prev_tool(r) != "용어 추궁" else "경계 사례",
                    intent="논증의 한 줄을 겨누기")
        return self._say(r, plan, f"'{q}'라고 했어요. 논증의 '{_short(steps[k], 24)}'는 언제나 그런가요?", use_llm=False,
                         recent=text, max_len=200)

    def m4_done(self) -> bool:
        r = self.run
        return bool(r and r.steelman and r.defense.shown and r.defense.responses >= 1)

    # ------------------------------------------------------------ 5마당
    def go_m5(self) -> Turn:
        self.tutor.begin()
        r = self.ensure_run()
        self._guard(r)
        if r.stage != "m4" or not self.m4_done():
            raise StageError("4마당을 마치려면 스틸맨 하나와 변호 논증 점검 한 번이 필요해요.")
        r.stage = "m5"
        v0, lt = self._qv(r.versions[0].text), self._qv(r.latest().text)
        inh = (r.inherits_from or {}).get("synthesis", "")
        plan = Plan(quote=lt, quote_src="latest", bridge="이전 말", tool="종합 청하기", intent="v0·최신 판·대표 종합 나란히")
        lead = f"대표 회차에서는 '{self._qv(inh)}', " if inh else ""
        return self._say(r, plan, f"{lead}처음엔 '{v0}', 지금은 '{lt}'라는 생각이에요. 지금 생각을 종합으로, 막힌 곳은 남은 질문으로 "
                                  "적어 볼까요?", use_llm=False, max_len=240)

    def _m5(self, r: Run, text: str, a: Analysis) -> Turn:
        q = a.get("quote") or self._q(text)
        if a.has("R5"):
            return self._r5(r, q)
        plan = Plan(quote=q, quote_src="recent", bridge="이전 말", tool="종합 청하기", intent="종합 쓰기 돕기")
        return self._say(r, plan, f"'{q}'라고 했어요. 그 말은 종합에 들어갈까요, 남은 질문에 들어갈까요?", recent=text,
                         instruction="종합을 대신 쓰지 않는다. 점수를 매기지 않는다.")

    def save_synthesis(self, synthesis: str, remaining: str) -> Turn:
        self.tutor.begin()
        r = self.ensure_run()
        self._guard(r)
        if r.stage != "m5":
            raise StageError("종합은 5마당에서 써요.")
        synthesis, remaining = (synthesis or "").strip(), (remaining or "").strip()
        if len(synthesis) < 20 or len(remaining) < 5:
            raise StageError("잠정적 종합(두 문장 안팎)과 남은 질문(한 문장)을 모두 써 주세요.")
        stop = self._screen(r, synthesis, remaining)
        if stop:
            return stop
        nudged = any(t.plan and t.plan.intent == "종합에 반박 넣기" for t in r.ai_turns())
        if not nudged and r.steelman and similar(synthesis, r.latest().text) >= 0.85:
            q = self._qv(synthesis)
            plan = Plan(quote=q, quote_src="recent", bridge="이전 말", tool="일관성 대조", intent="종합에 반박 넣기")
            return self._say(r, plan, f"'{q}'는 최신 판과 거의 같아요. 4마당에서 쓴 반박은 종합 어디에 들어갔나요?",
                             use_llm=False, recent=synthesis)
        r.synthesis, r.remaining = synthesis, remaining
        fq = self.sess.pack.final_question
        q = self._qv(synthesis)
        plan = Plan(quote=q, quote_src="recent", bridge="제시문", tool="마지막 물음", intent=f"다루지 않은 글({fq.passage}) 자리에서")
        t = self._say(r, plan, fq.template.format(quote=q), use_llm=False, recent=synthesis, max_len=220)
        r.final_question = t.text
        r.stage = "essay"
        return t

    # ------------------------------------------------------------ 에세이·회차 마침
    def submit_essay(self, text: str, *, confirm: bool = False) -> str:
        """돌려주는 값: 'warn'(분량 알림 한 번) | 'ok' | 'crisis'(위기 신호로 멈춤)."""
        self.tutor.begin()
        r = self.ensure_run()
        self._guard(r)
        if r.stage != "essay":
            raise StageError("에세이는 5마당을 마친 뒤에 써요.")
        text = (text or "").strip()
        lo, hi = self.cfg.get("essay_min", 640), self.cfg.get("essay_max", 960)
        n = len(text)
        if n < 100:
            raise StageError("에세이를 네 부분으로 나눠 써 주세요(800자 안팎).")
        if self._screen(r, text):
            r.essay = text
            return "crisis"
        if not (lo <= n <= hi) and not (confirm or r.essay_warned):
            r.essay_warned = True
            r.essay = text
            return "warn"
        r.essay = text
        r.essay_check = self.tutor.essay_check(text, sess=self.sess, com=self.com, facts=self._facts(r),
                                               draft=self._essay_check_draft(r, text))
        r.two_lines = self._two_lines(r)
        self._look_flags(r)
        r.stage, r.finished_at = "done", now()
        return "ok"

    def _facts(self, r: Run) -> dict:
        return {"v0": r.versions[0].text if r.versions else "", "판": [v.text for v in r.versions],
                "대표 종합": (r.inherits_from or {}).get("synthesis", ""), "스틸맨": r.steelman,
                "종합": r.synthesis, "남은 질문": r.remaining}

    def _essay_check_draft(self, r: Run, essay: str) -> str:
        marks = sum(1 for m in "①②③④" if m in essay)
        paras = len([p for p in essay.split("\n") if p.strip()])
        parts = max(marks, min(paras, 4))
        q = self._qv((sentences(essay) or [essay])[0])
        s1 = (f"'{q}'로 시작하는 글에 네 부분이 모두 보여요." if parts >= 4 else
              f"'{q}'로 시작하는 글에서 네 부분 가운데 {parts}부분이 보여요. 빠진 부분이 무엇인지 문항의 ①~④와 대어 보세요.")
        own = len(bigrams(essay) & bigrams(r.steelman)) >= 6 if r.steelman else False
        s2 = ("셋째 부분의 반론은 4마당에서 직접 쓴 반박과 이어져 있어요." if own else
              "셋째 부분의 반론이 4마당에서 직접 쓴 반박과 같은 것인지 한 번 대어 보세요.")
        return fix_josa(s1 + " " + s2)

    def _two_lines(self, r: Run) -> dict:
        v0, lt = self._qv(r.versions[0].text), self._qv(r.latest().text)
        did = (f"처음의 '{v0}'에서 출발해 생각을 {r.revisions()}번 고쳐 썼고, 지금은 '{lt}'에 이르렀습니다."
               if r.revisions() else f"처음의 '{v0}'를 반례에 맞서 지켜 냈습니다.")
        nxt = f"남긴 질문 '{_short(r.remaining, 60)}'을 다음 회차에서 이어서 생각해 보세요."
        return {"did": fix_josa(did), "next": fix_josa(nxt), "draft": True, "teacher_confirmed": False}

    def _look_flags(self, r: Run) -> None:
        if len(r.ledger) >= 4 and r.revisions() == 0:
            r.flag("LOOK", "반례 장부 네 줄 이상인데 수정 0회")
        if r.revisions() == 0:
            r.flag("LOOK", "대표 종합·v0 대비 변화 없음")
        if self.sess.pack.ledger.mode == "hold" and any(h in r.synthesis for h in self.sess.pack.ledger.hold_phrases):
            r.flag("LOOK", "종합이 끝까지 판단 보류로 남음")

    def recommend(self) -> list[dict]:
        r = self.run
        out = [n.model_dump() for n in self.sess.next_sessions]
        if r and r.trap.resolved is False:   # 함정 미해결 → 심층 3 가점
            out.sort(key=lambda x: (0 if x["title"].startswith("심층 3") else 1, x["rank"]))
        return out

    def concept_card(self) -> dict:
        r = self.run
        if not r:
            return {}
        counters = [t for t in r.turns if t.id in r.counters]
        return {"slot": self.sess.card_slot, "v0": r.versions[0].text if r.versions else "", "synthesis": r.synthesis,
                "remaining": r.remaining, "strongest_counter": counters[-1].text if counters else ""}

    def diagnosis(self) -> list[dict]:
        """교사용 진단 6항목의 근거(수준 이름은 교사가 확정)."""
        r = self.run
        if not r:
            return []
        logic = {"T0": "높음", "T1": "높음", "T2": "보통 이상", "T3": "보통"}.get(r.trap.found_at, "")
        if r.trap.resolved is False:
            logic = "낮음"
        d = self.sess.pack.defense.get(r.defense.branch)
        return [
            {"item": "정직한 수정", "evidence": f"개정 {r.revisions()}회, 이유 없는 수정 시도 {len(r.unreasoned)}회"},
            {"item": "논리 정합성", "evidence": f"함정 {r.trap.step}(찾은 단계 {r.trap.found_at or '—'}), 되물음 사용 "
                                            f"{sorted(k for k, v in r.trap.probe_used.items() if v)}, 장부 {len(r.ledger)}줄"
                                            f"(풀림 {sum(1 for x in r.ledger if x.resolved)}) · 펼치기 {r.unfolds}회", "suggest": logic},
            {"item": "반례 생산", "evidence": f"학생이 만든 반례 {len(r.counters)}개"},
            {"item": "논증 검토", "evidence": f"숨은 전제 {len(r.defense.premises_found)}/{len(d.premises) if d else 2} 찾음, "
                                          f"되물음 {len(r.defense.hinted)}회"},
            {"item": "관점 전환", "evidence": f"스틸맨 {'있음' if r.steelman else '없음'}(가장 먼 글 ({r.farthest or '—'}))"},
            {"item": "변주 연결", "evidence": "이 회차에서는 진단하지 않는다"},
        ]


def _short(s: str, n: int = 30) -> str:
    s = (s or "").strip()
    return s if len(s) <= n else s[:n].rstrip() + "…"


def _ledger_line(r: Run, last: Turn, q: str, hold: str) -> object:
    from src.arche.state import LedgerLine
    case = last.plan.case if last.plan and last.plan.case else last.text
    return LedgerLine(case=_short(case, 40), phrase=q or hold, stage=r.stage,
                      version=(r.latest().n if r.latest() else 0), turn_id=last.id)
