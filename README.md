# Market Psychology Lab V2

카카오톡 TXT를 누적 분석해 오픈채팅과 지인 투자심리를 분리 추적하는 Streamlit 앱입니다.

## 현재 구현 범위

- 카카오톡 표준 TXT 파싱과 UTF-8, UTF-16, CP949, EUC-KR 디코딩
- 오픈채팅과 지인 표본 분리
- 롱방, 숏방, 일반방, 종목방, 지인 표본 구분
- 전체 내보내기 재업로드 시 중복 제거
- 같은 시각과 같은 발언의 실제 반복 횟수 보존
- 가명 참여자와 개인정보 마스킹
- 원문 저장 선택 기능
- 전망, 희망, 포지션, 감정, 대상, 기간, 비꼼 의심 분리
- 봇성 메시지와 인용 표시
- 날짜별 심리 분포와 참여자 재관측률, 전환율
- 코스톨라니, 템플턴, 하워드 막스 관점의 해석 모형
- 애매한 발언만 선택하는 AI 재분석, 월별 호출 상한
- 수동 정정과 정정 이력
- JSON, CSV 백업과 복구
- 로컬 SQLite 기본 저장
- Google Sheets 자동 누적 저장과 로컬 캐시
- V1 기준 JSON의 원본 보존형 마이그레이션

실제 주가·수급 연동, 백테스트, 자동 주문은 아직 포함하지 않습니다. 먼저 심리 데이터의 재현성과 저장 경로를 안정화한 뒤 검증 가능한 시장 데이터 소스를 별도 단계로 연결합니다.

## 로컬 실행

    python -m venv .venv
    .venv\Scripts\activate
    pip install -r requirements.txt
    streamlit run app.py

현재 개발 PC에는 Python 실행기가 확인되지 않아 이 세션에서 Streamlit 실행 테스트는 아직 하지 못했습니다.

## Google Sheets 연결

Google Sheets는 데이터베이스의 행 단위 보안이나 트랜잭션을 제공하지 않습니다. 안정성과 개인정보 보호를 위해 사용자별 비공개 스프레드시트 하나를 사용하는 구성을 권장합니다.

1. Google Cloud에서 Sheets API와 Drive API를 켭니다.
2. 서비스 계정을 만들고 JSON 키를 안전한 비밀 저장소에 넣습니다.
3. 스프레드시트를 만들고 서비스 계정 이메일을 편집자로 공유합니다.
4. Streamlit Secrets에 다음 값을 설정합니다.

    GOOGLE_SHEETS_ID = "스프레드시트 ID"
    GOOGLE_OWNER_ID = "내 계정 식별자"
    PSEUDONYM_SECRET = "긴 임의 문자열"
    AI_MONTHLY_LIMIT = 100

    [gcp_service_account]
    type = "service_account"
    project_id = "..."
    private_key_id = "..."
    private_key = "-----BEGIN PRIVATE KEY-----\n...\n-----END PRIVATE KEY-----\n"
    client_email = "..."
    client_id = "..."
    token_uri = "https://oauth2.googleapis.com/token"

앱은 다음 탭을 자동으로 만들고 첫 행을 헤더로 설정합니다.

| 탭 | 용도 |
|---|---|
| README | 저장 정책과 식별 설명 |
| Sources | 채팅방, 지인 표본, 그룹 구분 |
| Messages | 가명 메시지와 중복 식별 키 |
| Analyses | 규칙 또는 AI 분석 결과 |
| Uploads | 업로드별 처리 건수 |
| Corrections | 수동 정정 이력 |
| AI_Usage | 월별 AI 사용량 |

Google Sheets를 연결하지 않아도 앱은 로컬 SQLite로 동작합니다. 연결 후에는 시작 시 원격 데이터를 로컬 캐시로 가져오고, 새 데이터와 백업 복구 결과를 시트에 추가합니다. 네트워크 오류가 나면 로컬 저장을 유지하고 설정 화면에서 동기화를 재시도할 수 있습니다.

Google Sheets를 쓰는 경우 PSEUDONYM_SECRET을 반드시 고정된 Secrets 값으로 설정하세요. 이 값이 바뀌면 앱 재시작 후 동일 닉네임의 가명과 중복 키가 달라질 수 있습니다.

## 개인정보와 AI

닉네임은 앱 전용 비밀키로 안정적인 가명으로 바뀌며, 일반 업로드에서는 원문 발언과 원래 닉네임을 저장하지 않습니다. 원문 저장은 업로드마다 따로 선택합니다. 지인 분석에서는 투자 관련 발언만 받고 동의 확인을 요구합니다.

AI 재분석은 기본 분석을 대체하지 않습니다. 확신도가 낮거나 비꼼 의심, 혼합 방향성이 있는 행을 선택한 경우에만 동의 후 실행할 수 있습니다. OPENAI_API_KEY가 없으면 무료 규칙 분석만 사용합니다.

## 테스트

    pytest -q

테스트는 날짜 파싱, 오전·오후 변환, 중복 업로드, 반복 발언 보존, 개인정보 마스킹, 희망과 전망 분리, 포지션 혼합, 비꼼 의심을 확인합니다.
