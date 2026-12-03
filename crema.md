## 크레마 사운드업 전자잉크 대시보드 (2026-12-03, 앱 방식으로 변경)

### 목표
집에 있는 크레마 사운드업(YES24 전자책 단말기)에 집과 날씨 정보를 전체화면으로 계속 띄워 둔다.

### 기기 (확인됨)
- 모델 CREMA-0660L, 안드로이드 **4.4.4**, 시스템 v1.0.45
- APK 설치 방법: USB로 연결해 내부 저장소 최상위 폴더나 `Download` 폴더에 복사한 뒤, 크레마의 "앱 설치" 메뉴에서 설치한다.
- 앱이 전체화면을 쓰면 크레마 상단 바가 가려진다 (확인됨).
- 해상도는 758×1024로 추정한다. 아직 확인하지 않았다.

### 설계
```
HA 센서 + 키즈노트 보관함(공지·알림장·식단·소식지 사진) + 나이스 공개 API(학교 급식·학사일정)
  + 하이클래스 학교 알림장 (집 PC가 하루 세 번 읽어 이름을 가린 뒤 /config/crema/hiclass.json에 둠)
  ↓ AppDaemon 애드온 (crema.py · digest.py · newsletter.py · neis.py, Pillow, 30분마다)
/config/www/crema.png, crema_kidsnote.png, crema_menu.png, crema_school.png (758×740 흑백)
  ↓ HA가 그대로 내보냄 (로그인 불필요)
http://192.168.50.243/local/crema.png   ← 포트 80
  ↓
크레마 전용 앱 "크레마 대시보드" (브라우저와 crema.html은 쓰지 않음)
```
- 코드: GitHub `hee6635/crema-up`
  - `src/`: 안드로이드 앱
  - `appdaemon/`: 렌더 스크립트
  - APK는 GitHub Actions가 push할 때마다 빌드한다. 결과물 이름은 `crema-up-apk`.
- 앱 화면:
  - 위: 큰 시계와 날짜·요일. 크레마 자체 시계로 1분마다 글자만 바뀌어 부분 갱신된다.
  - 가운데: crema.png. 30분마다 받고, 실패하면 1분 뒤 다시 받는다. 실패하는 동안에는 이전 그림이 남는다. 주소에 `?t=시각`을 붙여 캐시를 피한다.
  - 맨 아래 작은 글씨: 배터리 %(충전 중이면 "충전 중"), 와이파이 신호(매우 약함~아주 좋음, 끊김), 마지막 갱신 시각 또는 실패 이유. 1분마다 다시 읽는다.
    - 예: `배터리 85% 충전 중 · 와이파이 좋음 · 갱신 12:50`
- 앱 기능:
  - 화면 꺼짐 방지, Wi-Fi 유지, 부팅하면 자동 실행
  - 홈 화면으로 지정할 수 있다. 크레마 기본 홈 대신 이 앱이 뜬다.
  - 뒤로가기 버튼은 무시한다.
  - 화면을 **길게 누르면** 메뉴가 뜬다:
    - 이미지 주소 바꾸기
    - 설정 열기
    - 홈 화면 다시 고르기 (크레마 기본 홈으로 돌아가는 방법)
- 크롬으로 대시보드를 캡처하는 방식(Kindle 화면보호기 애드온)은 쓰지 않는다. 메모리를 많이 쓰고 글씨가 흐리다.

### 화면 전환 (앱, 2026-12-03 네 페이지)
- 페이지: 메인(`crema.png`) → 유치원 알림(`crema_kidsnote.png`) → 식단(`crema_menu.png`) → 학교(`crema_school.png`) → 다시 메인.
  - 오른쪽 버튼(또는 화면 오른쪽 1/3 탭): 다음 페이지. 왼쪽 버튼(왼쪽 1/3 탭): 이전 페이지. 3분 지나면 메인으로 돌아간다.
  - 상태줄 맨 앞에 페이지 점이 있다. 예: `○ ● ○ ○   배터리 85% · 와이파이 좋음 · 갱신 12:50`
  - 30분마다 네 장을 모두 받는다. 아직 그림이 없는 페이지는 "이 화면은 아직 준비 중이에요".
- 모르는 키가 눌리면 상태줄에 "키 코드 N"을 띄움 → 크레마 옆 버튼 코드 확인용.

### 조명 / 업데이트 (앱)
- 홈 버튼(앱이 홈으로 지정돼 있을 때): 조명 켬 ↔ 끔, 켜면 1분 뒤 자동으로 꺼짐. 창 밝기(screenBrightness)로 제어 → 크레마 조명이 따라오는지 확인 필요.
- 업데이트: GitHub Actions APK를 `\\192.168.50.243\config\www\crema-up.apk`에 올리면, 앱이 30분마다 확인해 상태줄에 "업데이트 있음" 표시.
  길게 누르기 → "앱 업데이트" → 설치 화면에서 "설치" 한 번. 설치 화면이 안 열리면 크레마 "앱 설치" 메뉴에서 Download/crema-up.apk 선택.
  versionCode = GitHub Actions 실행 번호.

### 키즈노트 (KR Kidsnote Kit 포크 `hee6635/kr_kidsnote_kit`: 영상·알림장 사진 안 받음, 공지 사진은 받음, 원·반 공지 모두 받음, 공지 40일 보관)
- 보관함: `/homeassistant/.storage/kr_kidsnote_kit/archive` (공지 `centers/<원>/notices/`, 알림장 `children/<아이>/reports/`, 식단 `centers/<원>/menus/`)
- `sensor.kr_kidsnote_kit_unchecked_supply_requests`의 items(최대 20, posted/source/text) + 월 소식지 일정 + 최근 공지·알림장 문장 → 일정 합치기(아래) → `crema_kidsnote.png`
- **LLM은 OpenRouter 무료 모델을 쓴다** (2026-12-03 전환).
  - Gemini는 이 계정의 Google Cloud 프로젝트가 무료 등급 대상이 아니라 403이 난다("free tier is not available for this project"). 결제를 켜야만 풀린다.
  - 모델은 `apps.yaml`의 `openrouter_models` 순서대로 시도한다(OpenRouter는 최대 3개까지 받는다).
    - 기본: `google/gemma-4-31b-it:free` → `google/gemma-4-26b-a4b-it:free` → `nvidia/nemotron-3.5-lightning:free`
    - Gemma는 자주 붐벼서 429가 난다.
    - `openrouter/free` 자동 선택은 1.7B 소형 모델이 걸릴 때가 있어 쓰지 않는다.
  - 무료 한도: 성공한 요청 하루 50회(UTC 자정에 초기화), 분당 20회. 남은 횟수는 `GET https://openrouter.ai/api/v1/key`의 `free_model_daily_requests`로 본다.
    - 소식지 한 호는 약 6회(식단 5주 + 가정통신문), 일정 합치기는 글이 바뀔 때마다 1회.
  - 응답은 20초~3분 걸린다. 소식지 읽기와 일정 합치기는 백그라운드 스레드에서 해서 30분 그리기를 막지 않는다.
  - OpenRouter 키가 없으면 `gemini_key`를 쓴다.
- **지난 내용은 안 보인다.**
  - 게시일(posted)이 `kidsnote_days`(기본 7)일보다 오래된 항목은 빼고 정리한다.
  - 정리된 알림 중 마감일(due, '12/4')이 오늘보다 앞선 것도 뺀다. 이 판단은 매번 그릴 때마다 한다.
  - 키즈노트 키트의 "미확인 준비물" 센서는 확인 표시를 하기 전까지 오래된 항목을 계속 들고 있기 때문이다.
- 내용이 바뀔 때만 LLM을 부른다. 실패하면 키워드 결과(문장 원문)를 보여 주고, 다음 30분 차례에 다시 시도한다. 실패 이유는 AppDaemon 로그에 WARNING으로 남는다.
- AppDaemon `secrets.yaml` (GitHub에 올리지 않음):
  - `crema_names`(이름→가림말 dict. 반 이름은 `"[반]"`으로 가린다), `openrouter_api_key`, `gemini_api_key`
    - 반 이름은 키즈노트 반 공지 기록(meta.json의 `class_name`)에서도 읽어 가린다(`newsletter.class_names`). 새 학년에 반이 바뀌어도 `crema_names`를 고치지 않아도 된다.
  - `crema_kid_age`(아이 반 나이, 한국식), `crema_kid_age_year`(그 나이였던 학년도). 3월마다 저절로 한 살 올라간다.
- 이모지는 Noto Sans KR에 없어서 네모로 깨진다. 그래서 `digest.clean()`으로 지운다.
- `calendar.kr_kidsnote_kit_daycare_schedule`는 아직 미사용.

### 월 소식지 (newsletter.py, 2026-12-03)
반 공지로 매달 말 올라오는 "N월 ○○소식지" 사진 묶음(계획안·식단표·가정통신문 등)에서 식단과 일정을 읽는다.
- 사진은 원래 파일 이름으로 고른다: `식단`이 들어간 것 = 식단표, `통신문`이 들어간 것 = 가정통신문.
  - 이름으로 식단표를 못 찾으면 주황색 '일 자' 줄 모양으로 찾는다(집에서만 본다).
- **밖으로 보내는 것은 두 가지뿐이다.**
  - 식단표: 주황색 '일 자' 줄 사이를 한 주씩 잘라 2배로 키운다. 표 위 머리글과 아래 원산지 표는 빠진다. 그 주의 날짜도 함께 알려 준다.
  - 가정통신문: 맨 위 11.5%(원 이름·담당자·전화번호 머리글)를 잘라내고 보낸다.
  - 계획안은 보내지 않는다(반 이름이 있다). 나이·반 거르기는 결과를 받은 뒤 집에서 한다.
- 모델(`apps.yaml`):
  - `vision_models`: Gemma 4 31B → 26B. 붐비면(429) 45초씩 기다리며 4번 시도한다.
  - 그래도 안 되면 `vision_fallback`(Nemotron 3.5 Super VL)에 한 번 묻는다. Nemotron은 글자를 자주 틀리고(우유→무유, 흑미밥→촉미밥) 가정통신문의 준비물을 빠뜨린다.
  - Nemotron으로 읽은 부분은 그 뒤 30분마다 Gemma로 한 번씩 다시 읽어 본다(최대 `upgrade_tries` 48번). 붐벼서 실패한 요청(429)은 무료 한도에 들어가지 않는다(2026-12-03 확인).
  - 읽은 메뉴 이름은 키즈노트 식단 기록(2024년부터, 예전 글은 '.'으로 나뉨)과 자모 단위로 맞춰 고친다.
    - Nemotron이 읽은 것은 넓게(4글자 이름이면 자모 2개까지), Gemma가 읽은 것은 자모 1개 차이만 고친다. Gemma는 틀릴 때 글자를 통째로 바꿔 읽어서(우엉→우무) 넓게 고치면 엉뚱한 이름이 된다.
    - 후보가 둘이면 고치지 않는다. 끝 글자만 죽·국·탕·밥처럼 다르면 다른 음식이라 고치지 않는다(두부된장죽 ≠ 두부된장국).
  - 정리 규칙을 바꾸면 `newsletter.ASSEMBLE_V`를 올린다. 사진을 다시 보내지 않고 저장된 모델 답(parts)으로 다시 정리한다.
- 결과: `/homeassistant/crema/newsletter-<공지id>.json` (www 밖이라 밖에서 못 봄).
  - 한 번만 읽는다. 백그라운드 스레드에서 읽고, 주마다 저장하므로 중간에 끊겨도 이어 읽는다.
  - 실패하면 30분마다 다시, 최대 `newsletter_tries`(6)번. 지난달 호는 읽지 않는다.
  - 끝나면 바로 다시 그린다.
- 나이 거르기: 아이 나이와 다른 나이만 적힌 행사('7세만' 등)는 뺀다. '만N세'는 한국식 N+2세로 본다. 반 이름이 적힌 행사는 우리 반 이름이 있을 때만 남긴다.
  - 우리 반 이름은 키즈노트 반 이름 안에 들어 있는 소식지 반 이름으로 고른다(`Crema.class_name`). 소식지에 반 목록이 없으면 `crema_names`의 반 이름을 쓴다. 그것도 키즈노트 반 이름과 안 맞으면 반별 행사를 거르지 않고 다 보여 준다.
- 반 이름·원 이름·아이 나이는 코드와 이 문서에 쓰지 않는다(저장소가 공개). 집 HA의 `secrets.yaml`에만 둔다.

### 일정 합치기 (최신 글 기준, 중복 없이)
- `merge_lines()`가 줄마다 `[올린 날 출처]`를 붙여 모은다:
  - 소식지 일정: 우리 아이 것만, 앞으로 `notice_days`(14)일 안. 준비물·복장 포함.
  - 키즈노트 준비물 센서: 최근 `kidsnote_days`(7)일.
  - 최근 14일 공지·알림장 문장 중:
    - 소식지 일정 이름(예: '깍두기')이 나오는 문장
    - '변경·취소·연기·바뀌…' 같은 말이 있는 문장
    - 공지에서 날짜와 행사 말이 함께 있는 문장
  - 다른 나이만 적힌 문장은 집에서 뺀다. 이름·전화번호는 가린다.
- `digest.merge()`(OpenRouter `openrouter_models`)가 합친다:
  - 같은 일정은 하나로 합치고, 나중에 올라온 글을 따른다.
  - 취소되면 note '취소'. 날짜가 바뀌면 새 날짜로 하나만 남기고 note '날짜 변경'.
  - 다른 반만 해당하는 일정은 뺀다.
- 합치기는 백그라운드 스레드에서 한다(대신 모델은 2~3분 걸린다). 끝나면 바로 다시 그리고, 그동안은 지난번 결과를 보여 준다.
- 결과는 `/homeassistant/crema/merged.json`에 둔다. 모은 글(과 날짜)이 그대로면 앱을 다시 시작해도 LLM을 다시 부르지 않는다.
- 실패하면 지난번 결과(처음이면 합치지 않은 목록)를 보여 주고 30분 뒤 다시 한다.
- LLM이 일정·준비물 이름 글자를 바꿔 쓰면(담그기→담치기) 소식지에 적힌 이름으로 되돌린다.
- 반마다 날짜가 다른 행사는 우리 반 날짜만 남기고 전체 안내는 뺀다. 반 이름은 지우고 보낸다.

### 학교 급식·학사일정 (neis.py, 2026-12-03)
학교 급식과 학사일정은 나이스 교육정보 개방 포털(https://open.neis.go.kr)의 공개 API로 받는다. 로그인도 LLM도 쓰지 않는다.
- 유치원은 나이스에 없다(학교 정보에서 유치원 조회 0건). 그래서 유치원 식단은 지금처럼 키즈노트·소식지에서 읽는다.
- API: `mealServiceDietInfo`(급식, 점심 `MMEAL_SC_CODE=2`), `SchoolSchedule`(학사일정). 학교는 `ATPT_OFCDC_SC_CODE`(시도교육청)와 `SD_SCHUL_CODE`(학교)로 정한다.
- 인증키(`neis_key`)가 없으면 한 번에 5줄까지만 준다(`pSize`를 키워도 5줄).
  - 급식: 오늘부터 열흘을 한 번에 받는다. 학교 가는 날 5일치라 충분하다.
  - 학사일정: 토요일마다 '토요휴업일' 줄이 있어서 평일(월~금)만 한 주씩 6주를 나눠 받는다(하루 요청 7번).
  - 한 주에 5줄이 넘으면(매일 적힌 '상담주간'에 다른 행사가 겹칠 때) 뒤가 빠진다. 그러면 로그 WARNING과 페이지 아래 "인증키가 없어 일정 N줄 빠짐"이 나온다.
  - 무료 인증키를 `neis_key`에 넣으면 한 번에 다 받는다(요청 2번). 공개 코드(neispy, 학사일정 웹앱 등)도 키와 `pSize=1000`을 쓴다.
- 하루 한 번 백그라운드 스레드에서 받아 `/homeassistant/crema/school.json`에 둔다. 실패하면 30분 뒤 다시 받고, 그동안은 받아 둔 것을 보여 준다.
- 학사일정 정리(`neis.upcoming`):
  - 토요휴업일과 주말 줄은 뺀다.
  - 학년 표시(`ONE_GRADE_EVENT_YN`~`SIX_GRADE_EVENT_YN`)가 있으면 우리 학년 것만 남긴다. 학년은 3월마다 하나 오른다.
  - 같은 이름이 며칠 이어지면(방학, 주간 행사) 한 줄로 묶는다. 받은 범위 끝까지 이어지는 기간은 끝나는 날을 모르므로 "1/7~"처럼 쓴다.
  - `SBTR_DD_SC_NM`(수업공제일명)이 휴업일·공휴일이면 쉬는 날이다. 개교기념일처럼 이름만으로는 모르는 것에는 "(휴업)"을 붙인다.
- 급식 이름에서는 괄호 속 알레르기 번호와 안내((자율) 등)를 뺀다. `돈가스*소스`는 `돈가스+소스`로 쓴다.
- AppDaemon `secrets.yaml` (GitHub에 올리지 않음):
  - `crema_school`: `{"office": 시도교육청코드, "code": 학교코드, "grade": 학년, "school_year": 그 학년의 학년도}`. 학교 이름·코드·학년은 저장소에 쓰지 않는다.
  - `neis_key`: 나이스 인증키. 없으면 `""`.
  - AppDaemon은 `secrets.yaml`을 시작할 때만 읽는다. 새 비밀값을 넣었으면 애드온을 다시 시작한 뒤에 `apps.yaml`에서 써야 한다. 그러지 않으면 "not found in secrets file"로 앱 설정 전체를 못 읽어 모든 앱이 멈춘다.

### 하이클래스 알림장 (2026-12-03, 학교 페이지 맨 위)
학교 알림장은 하이클래스(www.hiclass.net)에만 있고 나이스에는 없다.
- 소셜 로그인만 되는 웹앱이다. 웹은 `https://api.hiclass.net`을 `Authorization: Bearer <idToken>`으로 부른다. 읽기만 한다.
  - 반 목록 `POST /clazzSubscribeViews/!q?userId=<uuid>&masking=status&size=1000`, 게시판 `GET /clazzes/<classId>/board`(알림장은 `postType=NOTE`), 글 `GET /v2/clazzes/<classId>/post?...&postType=NOTE...`. 학부모 계정으로 모두 200이다.
- 로그인은 집 Win VM의 전용 크롬 프로필에 남는다. localStorage에 idToken(48시간)과 refreshToken(7일, 쓸 때마다 새로 받음)이 있다.
  - 웹앱과 같은 방식으로 `POST https://oauth2client.hiclass.net/oauth/token`(Bearer refreshToken)을 부르면 새 idToken과 refreshToken을 받는다.
  - Win VM 예약 작업이 매일 06:10·15:10·19:10에 그 프로필로 화면 없는 크롬을 열고, idToken이 24시간 안 남았으면 갱신한다. 결과는 HA `sensor.hiclass_login`(ok / needs_login / error, 속성 `notes`)에 남는다.
  - VM이 7일 넘게 꺼져 있었으면 다시 로그인해야 한다. 그 프로필의 크롬 창이 열려 있으면 그 회차는 건너뛴다.
- 알림장 읽기: 같은 크롬 페이지 안에서 반 목록 → 게시판 → 알림장 최근 10개를 3초 간격으로 부른다(요청은 반 목록 1번 + 반마다 2번). 교사는 보통 12~15시에 올린다.
  - 그해 학년도(3월~이듬해 2월) 반을 고른다. 글은 HTML을 줄 단위 글로 바꾼다.
  - 이름을 가린 뒤 날짜·글·첨부 수만 `/config/crema/hiclass.json`(웹으로 안 나가는 AppDaemon data_dir)에 쓴다. 실패하면 이전 글을 두고 `status`만 바꾼다.
  - 가리는 이름: 하이클래스 응답의 이름 필드(반·담임·아이·학교·작성자), 집에 둔 이름(키즈노트 프로필, `crema_names`), "○○ 선생님", "담임 ○○", "N학년 N반", 전화번호.
- 토큰과 쿠키는 크롬 프로필 밖으로 꺼내지 않는다(화면·파일·로그 어디에도). 스크립트는 이 저장소가 아니라 집 PC(`homelab\scripts\hiclass-*.ps1`)에 있다.

### PNG 내용 (crema.py)
`crema.png` (메인). 위에서부터 순서대로 그린다.
1. 현재 기온(크게), 날씨 상태, 체감온도, 습도·바람·강수
2. 미세먼지 등급과 PM10·PM2.5 수치 / 실내 온도·습도
3. 3시간 간격 예보 6칸 (시각, 날씨, 기온, 강수확률)
4. 일별 예보 4일 (요일, 날씨, 최저/최고 기온, 강수확률)
5. 유치원 한 줄: 오전 10시 전에는 오늘, 그 뒤에는 다음 등원일의 일정·준비물. 없으면 가장 가까운 일정.
6. 맨 아래: 일출·일몰 시각, 갱신 시각

`crema_kidsnote.png` (유치원 알림): 날짜 칸 + 일정(괄호 안에 note), 그 아래 `□ 준비물`. 날짜 없는 것은 "요즘 챙길 것"에 모은다.

`crema_menu.png` (식단): 오늘(평일이면)과 다음 등원일. 오전·점심·오후.
- 키즈노트에 그날 식단이 올라오면(보통 12~13시) 그것을 쓴다(오른쪽 위 "키즈노트"). 그 전에는 소식지 식단표("식단표").
- 방학·휴일처럼 식단이 없는 날은 그 사유를 크게 쓴다.

`crema_school.png` (학교, `school` 설정이 있을 때만): 위에 오늘(평일이면)과 다음 평일 급식(오른쪽 위 "학교 급식 · kcal"), 아래에 앞으로 35일 학사일정.
- 최근 7일 안의 알림장이 있으면 맨 위에 "알림장"을 그리고, 급식은 한 날만 쓴다(평일 14시 전에는 오늘, 그 뒤와 주말에는 다음 평일).
  - 날짜 칸: 오늘 / 어제 / M/D 요일, 첨부가 있으면 그 아래 "첨부 N". 가장 새 글은 굵게, 그 전 글은 남는 줄만큼 흐리게. 모두 합쳐 7줄까지, 넘치면 끝을 …로.
  - `<안내>`처럼 머리말만 있는 줄은 다음 줄 앞에 붙인다. 문장이라 띄어쓰기에서 줄을 바꾼다.
- 급식이 없는 날은 그날의 쉬는 일정(방학·휴업일·공휴일)을 크게 쓴다.
- 맨 아래 왼쪽: "나이스". 받은 날이 오늘이 아니면 "M/D에 받음", 키가 없어 빠진 줄이 있으면 그 수를 붙인다.
  - 알림장을 오늘 못 받았으면 "알림장 M/D에 받음", 하이클래스 로그인이 풀렸으면 "하이클래스 로그인 필요"를 붙인다.

글씨는 굵게, 흑백 위주로 쓰고 회색은 2단계까지만 쓴다.

### 사용하는 엔티티
- 날씨:
  - `sensor.kma_temperature`, `sensor.kma_apparent_temperature`, `sensor.kma_humidity`, `sensor.kma_wind_speed`, `sensor.kma_rain_1h`
  - `weather.pohang_hyoja` (상태 값을 날씨 상태로 쓴다)
- 예보: `sensor.kma_forecast`의 속성 `hourly`와 `daily`
- 미세먼지: `sensor.airkorea_pm10`, `sensor.airkorea_pm2_5`, `sensor.outdoor_weather_air_quality`
- 실내: `sensor.lcd_th_sensor_ondo`, `sensor.lcd_th_sensor_seubdo`
- 해: `sensor.sun_next_rising`, `sensor.sun_next_setting` (UTC 값을 한국 시간으로 바꿔 쓴다)

### HA 설치 (2026-12-03 완료)
1. AppDaemon 애드온 `a0d7b954_appdaemon`을 설치했다. 애드온 0.19.3, AppDaemon 4.5.13, Python 3.13.
   - `python_packages`: `Pillow`, `tzdata`
   - 설정 폴더는 `/addon_configs/a0d7b954_appdaemon`이다. Samba 공유 `addon_configs`로 연다.
   - `appdaemon.yaml`의 위치와 시간대를 집으로 맞췄다(Asia/Seoul).
2. 폰트 `NotoSansKR.ttf`(google/fonts의 가변 폰트, OFL)를 `\\192.168.50.243\config\fonts\`에 넣었다.
3. `crema.py`, `digest.py`, `newsletter.py`, `neis.py`를 AppDaemon `apps/`에 넣고, `apps.yaml` 내용을 그 폴더의 `apps.yaml`에 추가했다.
   - 경로는 `/homeassistant/...` 그대로 맞다. 애드온이 HA 설정 폴더를 `/homeassistant`로 연결한다.
4. **AppDaemon 4.5 주의**: `run_every(cb, "now", interval)`은 첫 실행이 now+interval이다(즉 30분 뒤).
   - 4.5 문서: "now"면 첫 실행이 now + interval이고, "immediate"면 바로 실행된다.
   - 그래서 `"immediate"`로 바꿔, AppDaemon을 시작하거나 앱 파일을 고치자마자 그림을 한 번 만든다.
5. 남은 일: 크레마 맨 아래 글씨가 "갱신 hh:mm"으로 바뀌는지 확인하고, 레이아웃을 다듬는다.

### 확인할 것
- ~~실제 HA 데이터에서 예보 속성 형식과 `weather` 상태 값이 맞는지~~ → 2026-12-03 확인함: 메인 그림의 모든 값이 정상으로 나온다.
- 시계가 부분 갱신될 때 잔상이 얼마나 쌓이는지, 30분마다 화면 전체가 갱신되는지
- 크레마 절전 설정이 Wi-Fi를 끄지 않는지
