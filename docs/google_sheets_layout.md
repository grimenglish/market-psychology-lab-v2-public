# Google Sheets 저장 레이아웃

이 문서는 앱이 자동으로 생성하는 스프레드시트의 고정 계약입니다. 열 이름을 바꾸면 동기화가 깨질 수 있습니다.

## 보안 경계

Google Sheets에는 Supabase RLS와 같은 행 단위 보안이 없습니다. 앱은 모든 행에 owner_id를 기록하고 조회할 때 현재 owner_id를 필터링하지만, 시트가 여러 사용자에게 공유되면 시트 편집 권한이 있는 사용자는 다른 행을 볼 수 있습니다. 따라서 사용자별 비공개 시트를 사용합니다.

## 중복 식별

Messages.content_key는 다음 값의 SHA-256입니다.

    event_at + participant_key + normalized_text

같은 파일 안에서 동일한 키가 여러 번 나오면 occurrence_index를 1, 2, 3으로 늘려 모두 저장합니다. 나중에 겹치는 파일을 다시 올리면 이미 저장된 발생 횟수까지는 건너뛰고 초과 발생분만 저장합니다. 카카오톡 TXT에 메시지 ID가 없기 때문에, 서로 다른 두 메시지가 같은 시각과 같은 닉네임과 같은 문장을 가진 경우에는 발생 횟수 방식이 가능한 가장 보수적인 구분입니다.

## 원문 정책

text_redacted는 URL, 이메일, 전화번호, 장번호를 마스킹한 문자열입니다. raw_text와 raw_author는 업로드 시 원문 저장을 선택했을 때만 채웁니다.

## 복구

JSON 백업은 schema_version 2와 tables 객체를 포함합니다. V1 JSON이 이 구조가 아니면 버리지 않고 legacy_baselines에 원본 JSON을 저장해 후속 매핑이 가능하도록 합니다.
