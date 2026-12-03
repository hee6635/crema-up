"""키즈노트·하이클래스 글 → 크레마용 짧은 요약.

흐름: 키워드로 관련 문장만 고르기 → 이름·번호 가리기 → (선택) Gemini로 정리.
외부 패키지 없이 표준 라이브러리만 쓴다 (AppDaemon/Windows 어디서든 실행).

사용:
    d = digest(texts, names={"박민준": "아이", "김선영": "선생님"}, api_key=..., source="키즈노트")
    # → {"supplies": [...], "notices": [{"text": ..., "due": ...}], "by": "gemini" | "keyword"}
"""
import json
import re
import urllib.request

KEYWORDS = ("준비물", "지참", "챙겨", "챙기", "가져오", "가져와", "보내주", "제출", "마감", "까지",
            "신청", "휴원", "휴업", "행사", "체험", "견학", "소풍", "발표", "공연", "입고", "복장", "도시락")
PHONE = re.compile(r"0\d{1,2}[-. ]?\d{3,4}[-. ]?\d{4}")
CLASS = re.compile(r"\d+\s*학년\s*\d+\s*반")
MODEL = "gemini-flash-lite-latest"


def sentences(text):
    return [s.strip() for s in re.split(r"(?<=[.!?。])\s+|\n+", text) if s.strip()]


def pick(text):
    """키워드가 들어간 문장만."""
    return [s for s in sentences(text) if any(k in s for k in KEYWORDS)]


def mask(text, names):
    """names: {"박민준": "아이", "○○초등학교": "학교", ...}. 성을 뺀 이름과 호칭(이/아/야)까지 가린다."""
    for full, alias in sorted(names.items(), key=lambda x: -len(x[0])):
        given = full[1:] if len(full) == 3 and re.fullmatch(r"[가-힣]+", full) else None
        pat = re.escape(full) + r"(?:이|아|야)?"
        if given:
            pat = rf"(?:{re.escape(full)}|{re.escape(given)})(?:이(?=[가는를도의랑와한]|에게|$|\s)|아|야)?"
        text = re.sub(pat, alias, text)
    text = PHONE.sub("[전화번호]", text)
    return CLASS.sub("[반]", text)


def gemini(lines, source, api_key, model=MODEL):
    schema = {
        "type": "OBJECT",
        "properties": {
            "supplies": {"type": "ARRAY", "items": {"type": "STRING"}},
            "notices": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
                "text": {"type": "STRING"}, "due": {"type": "STRING"}}, "required": ["text"]}},
        },
        "required": ["supplies", "notices"],
    }
    prompt = (f"다음은 {source} 알림장/공지에서 뽑은 문장이다. 전자잉크 화면에 띄울 수 있게 정리해라.\n"
              "- supplies: 아이가 챙겨갈 물건, 각 12자 이내 명사형 (예: '실내화', '리코더·음악책')\n"
              "- notices: 부모가 할 일이나 일정, 각 22자 이내. due는 '12/4' 같은 날짜, 없으면 빈 문자열\n"
              "- 중복은 합치고, 없는 내용은 지어내지 마라.\n\n" + "\n".join(f"- {l}" for l in lines))
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json", "responseSchema": schema, "temperature": 0}}
    req = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        data=json.dumps(body).encode(), headers={"Content-Type": "application/json", "x-goog-api-key": api_key})
    with urllib.request.urlopen(req, timeout=60) as r:
        out = json.load(r)
    return json.loads(out["candidates"][0]["content"]["parts"][0]["text"])


def digest(texts, names, api_key=None, source="알림장", filter_lines=True):
    """filter_lines=False: 이미 준비물로 뽑힌 문장(키즈노트 키트 센서)이라 키워드 거르기를 건너뜀."""
    lines = [mask(s, names) for t in texts for s in (pick(t) if filter_lines else sentences(t))]
    lines = list(dict.fromkeys(lines))  # 순서 유지 중복 제거
    if not lines:
        return {"supplies": [], "notices": [], "by": "keyword"}
    if api_key:
        try:
            d = gemini(lines, source, api_key)
            d["by"] = "gemini"
            return d
        except Exception:  # Gemini 실패해도 화면은 비우지 않는다
            pass
    return {"supplies": [], "notices": [{"text": l, "due": ""} for l in lines], "by": "keyword"}


if __name__ == "__main__":
    import os
    names = {"박민준": "아이", "김선영": "선생님"}
    assert mask("박민준 어머님, 민준이가 오늘 잘 놀았어요. 민준아 안녕", names) == "아이 어머님, 아이가 오늘 잘 놀았어요. 아이 안녕"
    assert mask("김선영 선생님 010-1234-5678, 2학년 3반", names) == "선생님 선생님 [전화번호], [반]"
    assert mask("민준이는 밥을 먹었어요", names) == "아이는 밥을 먹었어요"
    sample = ("안녕하세요 민준이 어머님. 오늘 민준이가 블록놀이를 했어요. 내일은 여벌옷 1벌을 보내주세요. "
              "12월 4일까지 현장체험학습 신청서를 제출해 주세요. 문의는 010-1111-2222로 주세요.\n간식은 호빵이었어요.")
    picked = pick(sample)
    assert len(picked) == 2 and "블록" not in " ".join(picked), picked
    d = digest([sample], names)
    assert d["by"] == "keyword" and len(d["notices"]) == 2 and "민준" not in json.dumps(d, ensure_ascii=False)
    print("offline ok")
    if os.environ.get("GEMINI_TEST"):  # 실제 호출 시험 (가짜 문장만 보낸다)
        print(json.dumps(digest([sample], names, api_key=os.environ.get("GEMINI_API_KEY", "x"), source="키즈노트"),
                         ensure_ascii=False, indent=1))
