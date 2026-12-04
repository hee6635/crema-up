"""키즈노트·하이클래스 글 → 크레마용 짧은 요약.

흐름: 키워드로 관련 문장만 고르기 → 이모지 지우기·이름·번호 가리기 → (선택) LLM으로 정리.
LLM은 Gemini(유료 키) 또는 OpenRouter(무료 모델)를 쓴다. 실패하면 키워드 결과를 그대로 쓴다.
외부 패키지 없이 표준 라이브러리만 쓴다 (AppDaemon/Windows 어디서든 실행).

사용:
    d = digest(texts, names={"박민준": "아이", "김선영": "선생님"}, api_key=..., source="키즈노트",
               provider="openrouter")  # 또는 provider="gemini"
    # → {"supplies": [...], "notices": [{"text": ..., "due": ...}], "by": "gemini" | "openrouter" | "keyword"}
"""
import json
import re
import urllib.request

KEYWORDS = ("준비물", "지참", "챙겨", "챙기", "가져오", "가져와", "보내주", "제출", "마감", "까지",
            "신청", "휴원", "휴업", "행사", "체험", "견학", "소풍", "발표", "공연", "입고", "복장", "도시락")
# 일정이 바뀌거나 취소됐다는 말 (소식지보다 나중 글이 이기게 하려고 따로 모은다)
CHANGE = ("변경", "취소", "연기", "미뤄", "미루", "앞당", "순연", "대신", "하지 않", "안 합니다", "없습니다",
          "바뀌", "바꿔", "변동", "조정", "중지", "중단", "보류", "정정", "재공지")
DATE = re.compile(r"\d{1,2}\s*월\s*\d{1,2}\s*일|\d{1,2}/\d{1,2}")
PHONE = re.compile(r"0\d{1,2}[-. ]?\d{3,4}[-. ]?\d{4}")
CLASS = re.compile(r"\d+\s*학년\s*\d+\s*반")
# 이모지·기호 (Noto Sans KR에 없어 네모로 깨짐). □(U+25A1) 같은 도형 기호는 남긴다.
EMOJI = re.compile("[" + "".join(f"{chr(a)}-{chr(b)}" for a, b in ((0x1F000, 0x1FAFF), (0x2600, 0x27BF), (0x2B00, 0x2BFF))) + chr(0xFE0F) + chr(0x200D) + chr(0x20E3) + "]")
MODEL = "gemini-flash-lite-latest"
# OpenRouter 무료 모델: 앞에서부터 시도 (OpenRouter는 최대 3개까지 받는다). 붐비면 다음 모델로 넘어간다.
OR_MODELS = ["google/gemma-4-31b-it:free", "google/gemma-4-26b-a4b-it:free", "nvidia/nemotron-3.5-lightning:free"]
# 합치기 프롬프트·출력 형식 판. 바꾸면 올린다(crema.py가 저장된 합친 결과를 버리고 다시 합친다). 2: banner 추가
MERGE_V = 2


def clean(text):
    """이모지를 지우고 공백을 정리한다."""
    return re.sub(r"\s{2,}", " ", EMOJI.sub("", str(text))).strip()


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


def prompt(lines, source):
    return (f"다음은 {source} 알림장/공지에서 뽑은 문장이다. 전자잉크 화면에 띄울 수 있게 정리해라.\n"
            "- supplies: 아이가 챙겨갈 물건, 각 12자 이내 명사형 (예: '실내화', '리코더·음악책')\n"
            "- notices: 부모가 할 일이나 일정, 각 22자 이내. due는 '12/4' 같은 날짜, 없으면 빈 문자열\n"
            "- 중복은 합치고, 없는 내용은 지어내지 마라.\n\n" + "\n".join(f"- {l}" for l in lines))


def parse(text):
    """LLM 답에서 JSON 객체를 꺼내 형식을 맞춘다 (```json 울타리나 앞뒤 말이 붙어도 됨)."""
    m = re.search(r"\{.*\}", text, re.S)
    d = json.loads(m.group(0) if m else text)
    return {"supplies": [str(s) for s in d.get("supplies") or [] if str(s).strip()],
            "notices": [{"text": str(n.get("text") or ""), "due": str(n.get("due") or "")}
                        for n in d.get("notices") or [] if isinstance(n, dict) and n.get("text")]}


def openrouter(lines, source, api_key, models=None):
    body = {"models": list(models or OR_MODELS)[:3], "temperature": 0,
            "messages": [{"role": "user", "content": prompt(lines, source) +
                          '\n\n다른 말 없이 JSON 객체 하나만 출력: {"supplies": ["..."], "notices": [{"text": "...", "due": "..."}]}'}]}
    req = urllib.request.Request(
        "https://openrouter.ai/api/v1/chat/completions", data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}", "X-Title": "crema-up"})
    with urllib.request.urlopen(req, timeout=120) as r:  # 무료 모델은 20~40초 걸리기도 한다
        out = json.load(r)
    return parse(out["choices"][0]["message"]["content"])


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
    body = {"contents": [{"parts": [{"text": prompt(lines, source)}]}],
            "generationConfig": {"responseMimeType": "application/json", "responseSchema": schema, "temperature": 0}}
    req = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        data=json.dumps(body).encode(), headers={"Content-Type": "application/json", "x-goog-api-key": api_key})
    with urllib.request.urlopen(req, timeout=60) as r:
        out = json.load(r)
    return parse(out["candidates"][0]["content"]["parts"][0]["text"])


def merge_prompt(lines, today):
    wd = "월화수목금토일"[today.weekday()]
    return (f"오늘은 {today.year}년 {today.month}월 {today.day}일({wd})이다. 아래는 유치원 소식지·공지·알림장에서 뽑은 글이다. "
            "줄 앞 [날짜 출처]는 그 글이 올라온 날과 출처다. [반]은 우리 아이 반이다.\n"
            "오늘부터 앞으로의 일정과 아이 편에 보낼 준비물을 정리해라.\n"
            "- 같은 일정이 여러 글에 나오면 하나로 합쳐라. 준비물·복장은 모아서 한 항목에 넣어라.\n"
            "- 나중에 올라온 글이 날짜를 바꾸거나 취소했으면 가장 최근 글을 따르라. "
            "취소된 일정은 note에 '취소'라고 쓰고 bring은 비워라. 날짜가 바뀐 일정은 새 날짜로 하나만 쓰고 "
            "note 맨 앞에 '날짜 변경'이라고 써라(복장 안내가 있으면 ' · '로 이어 써라). 옛 날짜 항목은 따로 남기지 마라.\n"
            "- 다른 반 이름만 적힌 일정은 빼라.\n"
            "- text와 bring은 글에 적힌 말을 그대로 써라. 맞춤법을 고치거나 다른 말로 바꾸지 마라.\n"
            "- date는 '12/4' 형식, 기간이면 end에 끝날. 날짜가 없는 당부나 준비물은 date를 빈 문자열로.\n"
            "- text는 16자 이내, bring은 물건마다 10자 이내, note는 14자 이내(복장 안내 등).\n"
            "- note는 복장·취소·날짜 변경 같은 짧은 메모다. 한 문장을 text와 note로 나눠 넣지 마라"
            "('입혀주세요' 같은 끝말도 text에 둔다).\n"
            "- banner는 메인 화면 한 줄 요약이다: 공백 포함 22자 이내, 괄호 없이, 준비물이 있으면 준비물 위주로 "
            "(예: '깍두기 체험 · 앞치마·머릿수건'). 그 항목의 text·note·bring에 있는 낱말만 글자 그대로 써라.\n"
            "- 지난 일정은 빼라. 없는 내용은 지어내지 마라.\n\n" + "\n".join(lines))


def parse_items(text):
    m = re.search(r"\{.*\}", text, re.S)
    d = json.loads(m.group(0) if m else text)
    out = []
    for it in d.get("items") or []:
        if isinstance(it, dict) and clean(it.get("text") or ""):
            out.append({"date": str(it.get("date") or ""), "end": str(it.get("end") or ""),
                        "text": clean(it.get("text")), "note": clean(it.get("note") or ""),
                        "bring": [clean(b) for b in it.get("bring") or [] if clean(b)],
                        "banner": clean(it.get("banner") or "")})  # 메인 한 줄(쓸지는 crema.banner_ok가 본다)
    return out


def merge(lines, today, api_key, models=None):
    """소식지 일정 + 공지·알림장 문장 → 겹치지 않는 최신 일정 목록. 실패하면 예외."""
    body = {"models": list(models or OR_MODELS)[:3], "temperature": 0,
            "messages": [{"role": "user", "content": merge_prompt(lines, today) +
                          '\n\n다른 말 없이 JSON 객체 하나만 출력: {"items": [{"date": "12/4", "end": "", '
                          '"text": "...", "bring": ["..."], "note": "...", "banner": "..."}]}'}]}
    req = urllib.request.Request(
        "https://openrouter.ai/api/v1/chat/completions", data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}", "X-Title": "crema-up"})
    with urllib.request.urlopen(req, timeout=240) as r:  # 백그라운드에서 부른다. 대신 모델은 2~3분 걸리기도 한다
        out = json.load(r)
    return parse_items(out["choices"][0]["message"]["content"])


def digest(texts, names, api_key=None, source="알림장", filter_lines=True,
           provider="gemini", models=None, on_error=None):
    """filter_lines=False: 이미 준비물로 뽑힌 문장(키즈노트 키트 센서)이라 키워드 거르기를 건너뜀.
    provider: "gemini" 또는 "openrouter". on_error: 실패 이유를 받을 함수 (예: AppDaemon self.log)."""
    lines = [mask(clean(s), names) for t in texts for s in (pick(t) if filter_lines else sentences(t))]
    lines = list(dict.fromkeys(l for l in lines if l))  # 순서 유지 중복 제거
    if not lines:
        return {"supplies": [], "notices": [], "by": "keyword"}
    if api_key:
        try:
            d = openrouter(lines, source, api_key, models) if provider == "openrouter" else gemini(lines, source, api_key)
            d = {"supplies": [clean(s) for s in d["supplies"]],
                 "notices": [{"text": clean(n["text"]), "due": n["due"]} for n in d["notices"]]}
            d["by"] = provider
            return d
        except Exception as e:  # LLM이 실패해도 화면은 비우지 않는다
            if on_error:
                on_error(f"{provider} 실패, 키워드로 대체: {e}")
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
