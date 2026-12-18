"""원천 글 다루기: 문단 나누기, 앵커, 바이그램, 문장 단위, 파일 읽기(txt·md·docx·hwpx·hwp), 블로그 잡음 정리."""
from __future__ import annotations

import io
import re
import struct
import zipfile
import zlib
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


# HWP 5.0(옛 한글, OLE 복합 문서): BodyText/Section* 레코드 중 문단 글자(HWPTAG_PARA_TEXT=67)만 읽는다.
_HWP_EXT = {1, 2, 3, 11, 12, 14, 15, 16, 17, 18, 21, 22, 23}       # 확장 컨트롤(8 글자 자리)
_HWP_INL = {4, 5, 6, 7, 8, 9, 19, 20}                              # 인라인 컨트롤(8 글자 자리)


def _hwp_para(buf: bytes) -> str:
    n = len(buf) // 2
    ws = struct.unpack(f"<{n}H", buf[:n * 2])
    out, i = [], 0
    while i < n:
        c = ws[i]
        if c in _HWP_EXT or c in _HWP_INL:
            if c == 9:
                out.append(" ")
            i += 8
            continue
        if c in (10, 13):
            out.append("\n")
        elif c >= 32:
            out.append(chr(c))
        i += 1
    return "".join(out)


def _hwp(data: bytes) -> str:
    import olefile
    if not olefile.isOleFile(io.BytesIO(data)):
        raise ValueError("한글(.hwp) 파일을 읽을 수 없어요(HWP 5.0 형식만).")
    with olefile.OleFileIO(io.BytesIO(data)) as ole:
        head = ole.openstream("FileHeader").read()
        flags = struct.unpack("<I", head[36:40])[0]
        if flags & 0x2:
            raise ValueError("암호가 걸린 한글 파일이에요.")
        if flags & 0x4 or not ole.exists("BodyText"):
            raise ValueError("배포용 한글 문서는 읽을 수 없어요(.hwpx 나 .docx 로 저장해 올려 주세요).")
        secs = sorted((e for e in ole.listdir() if len(e) == 2 and e[0] == "BodyText"),
                      key=lambda e: int(re.sub(r"\D", "", e[1]) or 0))
        pars = []
        for e in secs:
            raw = ole.openstream(e).read()
            if flags & 0x1:
                raw = zlib.decompress(raw, -15)
            pos = 0
            while pos + 4 <= len(raw):
                h = struct.unpack("<I", raw[pos:pos + 4])[0]
                pos += 4
                tag, size = h & 0x3FF, (h >> 20) & 0xFFF
                if size == 0xFFF:
                    size = struct.unpack("<I", raw[pos:pos + 4])[0]
                    pos += 4
                if tag == 67:
                    t = _hwp_para(raw[pos:pos + size]).strip()
                    if t:
                        pars.append(t)
                pos += size
    return "\n\n".join(pars)


# 블로그에서 옮긴 글의 잡음(머리 정보·책 정보 상자·이미지 설명·꼬리)
_ZW = re.compile(r"[\u200b\u200c\u200d\ufeff\u00ad]")
_NOISE = re.compile(r"^(?:프로파일|URL 복사\s*통계|본문 기타 기능|공감|댓글\s*\d*|이웃추가|저작자 명시 필수.*|"
                    r"영리적 사용 불가.*|내용 변경 불가.*|태그.*|#.*|.{1,20}\s*[・·]\s*\d{4}\.\s*\d{1,2}\.\s*\d{1,2}\..*)$")
_BOOKBOX = ("저자", "출판", "발매", "지은이", "옮긴이", "역자", "출판사", "펴낸곳", "펴낸날")


def clean_blog(text: str) -> tuple[str, dict]:
    """블로그 내보내기 글에서 본문만 남긴다. 반환: (본문, {'heading', 'posted', 'book'}).

    본문 문장은 손대지 않는다(원문 대조 기준). 문장 부호로 끝나지 않는 짧은 줄(이미지 설명·소제목)은 뺀다.
    """
    meta: dict = {}
    lines = [_ZW.sub("", ln).strip() for ln in (text or "").replace("\r", "").split("\n")]
    lines = [ln for ln in lines if ln]
    if lines and ("행복한 고전읽기" in lines[0] or "/" in lines[0]) and len(lines[0]) < 120:
        meta["heading"] = lines.pop(0)
    out, i, book = [], 0, []
    while i < len(lines):
        ln = lines[i]
        m = re.search(r"(\d{4})\.\s*(\d{1,2})\.\s*(\d{1,2})\.", ln)
        if m and "posted" not in meta and len(ln) < 40:
            meta["posted"] = f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
        if ln in _BOOKBOX and i + 1 < len(lines):
            book.append(f"{ln} {lines[i + 1]}")
            i += 2
            continue
        if _NOISE.match(ln):
            i += 1
            continue
        if len(ln) < 40 and not re.search(r"[.?!」』\"”’…]$", ln):
            i += 1                                     # 짧은 설명·제목 줄
            continue
        out.append(ln)
        i += 1
    if book:
        meta["book"] = " · ".join(book)
    return "\n\n".join(out), meta


SUPPORTED = (".txt", ".md", ".docx", ".hwpx", ".hwp")


def read_upload(name: str, data: bytes) -> str:
    """업로드 파일을 글로. .pdf 는 받지 않는다(쪽 머리·줄바꿈이 섞여 원문 대조가 흐트러진다)."""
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
    if low.endswith(".hwp"):
        return _hwp(data)
    raise ValueError("txt·md·docx·hwpx·hwp 파일만 받을 수 있어요. PDF는 한글·워드에서 .hwpx 나 .docx 로 저장해 올려 주세요.")
