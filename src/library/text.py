"""원천 글 다루기: 문단 나누기, 앵커, 바이그램, 문장 단위, 파일 읽기(txt·md·docx·hwpx)."""
from __future__ import annotations

import io
import re
import zipfile
from xml.etree import ElementTree as ET

_WS = re.compile(r"\s+")
_KEEP = re.compile(r"[^0-9A-Za-z가-힣ἀ-῾Ͱ-Ͽ]")
# 생략·보충 표시: (…), (...), (중략), (하략), (전략), …(중략)…
OMIT = re.compile(r"\(\s*(?:…+|\.{2,}|중략|하략|전략|생략)\s*\)|…\s*\(중략\)\s*…|\[\s*(?:…|중략)\s*\]")
_PAREN = re.compile(r"\(([^()]{1,40})\)")
_LINE_REF = re.compile(r"^\s*\[?((?:\d+[a-z]?)(?:[.:]\d+[a-z]?){0,3})\]?\s+(.*)$")


def squash(s: str) -> str:
    """공백만 하나로 모은다(글자는 그대로). 원문 대조의 기준."""
    return _WS.sub(" ", s or "").strip()


def letters(s: str) -> str:
    return _KEEP.sub("", s or "")


def bigrams(s: str) -> list[str]:
    """낱말 안에서만 두 글자씩(형태소 분석기 없이 한국어 검색). 한 글자 낱말은 그대로."""
    out = []
    for w in (s or "").split():
        w = letters(w)
        if len(w) == 1:
            out.append(w)
        out += [w[i:i + 2] for i in range(len(w) - 1)]
    return out


def anchor(text: str, n: int = 24) -> str:
    """문단 첫머리 앵커: 앞 n글자(공백 정리)."""
    return squash(text)[:n]


def split_paragraphs(text: str) -> list[str]:
    """빈 줄 또는 줄바꿈 기준 문단. 한 줄짜리 머리글·쪽 번호는 남겨 두되 공백 문단은 버린다."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    blocks = re.split(r"\n\s*\n", text) if re.search(r"\n\s*\n", text) else text.split("\n")
    return [squash(b) for b in blocks if squash(b)]


def sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?。…”’\"'])\s+(?=\S)", squash(text))
    return [p for p in parts if p]


def line_ref(par: str) -> tuple[str, str]:
    """원전 줄 앞의 행·절 번호(예: '1.2.40 …', '[441] …')를 떼어 낸다."""
    m = _LINE_REF.match(par or "")
    return (m.group(1), m.group(2)) if m else ("", par)


def parens(text: str) -> list[str]:
    return _PAREN.findall(text or "")


# ---------------------------------------------------------------- 파일 읽기
def _docx(data: bytes) -> str:
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    pars = []
    for p in root.iter(f"{{{ns['w']}}}p"):
        pars.append("".join(x.text or "" for x in p.iter(f"{{{ns['w']}}}t")))
    return "\n\n".join(x for x in pars if x.strip())


def _hwpx(data: bytes) -> str:
    pars = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = sorted(n for n in z.namelist() if re.match(r"Contents/section\d+\.xml$", n))
        for n in names:
            root = ET.fromstring(z.read(n))
            for p in root.iter():
                if p.tag.endswith("}p"):
                    t = "".join(x.text or "" for x in p.iter() if x.tag.endswith("}t"))
                    if t.strip():
                        pars.append(t)
    return "\n\n".join(pars)


SUPPORTED = (".txt", ".md", ".docx", ".hwpx")


def read_upload(name: str, data: bytes) -> str:
    """업로드 파일을 글로. .hwp(옛 한글)·.pdf 는 받지 않는다(한글에서 .hwpx 나 .docx 로 저장해 올리기)."""
    low = (name or "").lower()
    if low.endswith((".txt", ".md")):
        for enc in ("utf-8-sig", "cp949", "euc-kr"):
            try:
                return data.decode(enc)
            except UnicodeDecodeError:
                continue
        raise ValueError("글자 인코딩을 알 수 없어요(UTF-8 로 저장해 주세요).")
    if low.endswith(".docx"):
        return _docx(data)
    if low.endswith(".hwpx"):
        return _hwpx(data)
    raise ValueError("txt·md·docx·hwpx 파일만 받을 수 있어요. 한글(.hwp)·PDF는 .hwpx 나 .docx 로 저장해 올려 주세요.")
