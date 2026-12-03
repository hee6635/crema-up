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
HA 센서
  ↓ AppDaemon 애드온 (crema.py, Pillow, 30분마다)
/config/www/crema.png (758×740 흑백)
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
  - 맨 아래 작은 글씨: 배터리 %, 마지막 갱신 시각 또는 실패 이유
- 앱 기능:
  - 화면 꺼짐 방지, Wi-Fi 유지, 부팅하면 자동 실행
  - 홈 화면으로 지정할 수 있다. 크레마 기본 홈 대신 이 앱이 뜬다.
  - 뒤로가기 버튼은 무시한다.
  - 화면을 **길게 누르면** 메뉴가 뜬다:
    - 이미지 주소 바꾸기
    - 설정 열기
    - 홈 화면 다시 고르기 (크레마 기본 홈으로 돌아가는 방법)
- 크롬으로 대시보드를 캡처하는 방식(Kindle 화면보호기 애드온)은 쓰지 않는다. 메모리를 많이 쓰고 글씨가 흐리다.

### 화면 전환 (앱)
- 왼쪽 버튼(또는 화면 왼쪽 1/3 탭): 키즈노트 ↔ 메인. 오른쪽 버튼(오른쪽 1/3 탭): 하이클래스 ↔ 메인. 3분 지나면 메인으로 복귀.
- 서버 파일: `crema.png`(메인), `crema_kidsnote.png`, `crema_hiclass.png`(아직 없음). 30분마다 세 장 모두 받음.
- 모르는 키가 눌리면 상태줄에 "키 코드 N"을 띄움 → 크레마 옆 버튼 코드 확인용.

### 키즈노트 (KR Kidsnote Kit 포크 `hee6635/kr_kidsnote_kit`: 사진·영상 안 받음, 공지 40일 보관)
- `sensor.kr_kidsnote_kit_unchecked_supply_requests`의 items(최대 20, posted/source/text) → `digest.py`로 이름 가리기 + Gemini 정리 → `crema_kidsnote.png`
- 내용이 바뀔 때만 Gemini 호출. AppDaemon `secrets.yaml`에 `crema_names`(이름→가림말 dict), `gemini_api_key`.
- `calendar.kr_kidsnote_kit_daycare_schedule`는 아직 미사용.

### PNG 내용 (crema.py)
위에서부터 순서대로 그린다.
1. 현재 기온(크게), 날씨 상태, 체감온도, 습도·바람·강수
2. 미세먼지 등급과 PM10·PM2.5 수치 / 실내 온도·습도
3. 3시간 간격 예보 6칸 (시각, 날씨, 기온, 강수확률)
4. 일별 예보 4일 (요일, 날씨, 최저/최고 기온, 강수확률)
5. 맨 아래: 일출·일몰 시각, 갱신 시각

글씨는 굵게, 흑백 위주로 쓰고 회색은 2단계까지만 쓴다.

### 사용하는 엔티티
- 날씨:
  - `sensor.kma_temperature`, `sensor.kma_apparent_temperature`, `sensor.kma_humidity`, `sensor.kma_wind_speed`, `sensor.kma_rain_1h`
  - `weather.pohang_hyoja` (상태 값을 날씨 상태로 쓴다)
- 예보: `sensor.kma_forecast`의 속성 `hourly`와 `daily`
- 미세먼지: `sensor.airkorea_pm10`, `sensor.airkorea_pm2_5`, `sensor.outdoor_weather_air_quality`
- 실내: `sensor.lcd_th_sensor_ondo`, `sensor.lcd_th_sensor_seubdo`
- 해: `sensor.sun_next_rising`, `sensor.sun_next_setting` (UTC 값을 한국 시간으로 바꿔 쓴다)

### HA 설치 순서 (남은 일)
1. AppDaemon 애드온을 설치한다 (설치 전에 사용자에게 확인을 받는다).
   - 애드온 구성의 `python_packages`에 `Pillow`, `tzdata`를 넣는다.
2. 폰트 `NotoSansKR.ttf`(가변 폰트, OFL 라이선스)를 Samba로 `\\192.168.50.243\config\fonts\`에 넣는다.
   - `config\www` 폴더가 없으면 만든다.
3. `crema.py`는 AppDaemon `apps/` 폴더에 복사하고, `apps.yaml` 내용은 그 폴더의 `apps.yaml`에 추가한다.
   - 경로는 `/homeassistant/...` 기준이다. 애드온 버전에 따라 `/config/...`일 수 있다.
4. 크레마 맨 아래 글씨가 "갱신 hh:mm"으로 바뀌는지 확인하고, 레이아웃을 다듬는다.

### 확인할 것
- 실제 HA 데이터에서 예보 속성 형식과 `weather` 상태 값이 맞는지
- 시계가 부분 갱신될 때 잔상이 얼마나 쌓이는지, 30분마다 화면 전체가 갱신되는지
- 크레마 절전 설정이 Wi-Fi를 끄지 않는지
