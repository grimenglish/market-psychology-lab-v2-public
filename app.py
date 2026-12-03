from __future__ import annotations

import hashlib
import json
import os
from datetime import date, datetime, timedelta
from typing import Any

import streamlit as st

from market_psychology.ai import OptionalAIAnalyzer, month_key
from market_psychology.google_sheets import GoogleSheetsRepository
from market_psychology.legacy import migrate_v1_payload
from market_psychology.parser import parse_kakao_bytes
from market_psychology.storage import SQLiteRepository, sha256_bytes


st.set_page_config(
    page_title="Market Psychology Lab V2",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded",
)


def _secret(name: str, default: Any = None) -> Any:
    try:
        if name in st.secrets:
            return st.secrets[name]
    except Exception:
        pass
    return os.getenv(name, default)


def _credentials() -> dict[str, Any] | str | None:
    try:
        if "gcp_service_account" in st.secrets:
            return dict(st.secrets["gcp_service_account"])
    except Exception:
        pass
    raw = _secret("GOOGLE_SERVICE_ACCOUNT_JSON")
    if raw:
        return raw
    path = _secret("GOOGLE_SERVICE_ACCOUNT_FILE")
    return path or None


@st.cache_resource(show_spinner=False)
def get_repository(
    owner_id: str,
    spreadsheet_id: str,
    credentials_json: str,
    db_path: str,
    pseudonym_secret: str,
) -> Any:
    credentials: dict[str, Any] | str = (
        json.loads(credentials_json) if credentials_json.startswith("{") else credentials_json
    )
    if spreadsheet_id and credentials:
        try:
            return GoogleSheetsRepository(
                owner_id,
                spreadsheet_id,
                credentials,
                cache_path=db_path,
                pseudonym_secret=pseudonym_secret or None,
            )
        except Exception as exc:
            st.session_state["sheets_init_error"] = str(exc)
    return SQLiteRepository(
        db_path,
        pseudonym_secret=pseudonym_secret or None,
    )


def _get_context() -> tuple[Any, str]:
    owner_id = str(_secret("GOOGLE_OWNER_ID", _secret("LOCAL_OWNER_ID", "local-user")))
    spreadsheet_id = str(_secret("GOOGLE_SHEETS_ID", "") or "")
    credentials = _credentials()
    credentials_json = (
        json.dumps(credentials, ensure_ascii=False, sort_keys=True)
        if isinstance(credentials, dict)
        else str(credentials or "")
    )
    db_path = str(_secret("LOCAL_DB_PATH", "data/market_psychology.db"))
    pseudonym_secret = str(_secret("PSEUDONYM_SECRET", "") or "")
    repository = get_repository(
        owner_id,
        spreadsheet_id,
        credentials_json,
        db_path,
        pseudonym_secret,
    )
    return repository, owner_id


def _sources(repository: Any, owner_id: str) -> list[dict[str, Any]]:
    return repository.list_sources(owner_id)


def _source_selector(
    repository: Any,
    owner_id: str,
    *,
    source_kind: str | None = None,
    key: str,
) -> str | None:
    sources = _sources(repository, owner_id)
    if source_kind:
        sources = [source for source in sources if source["source_kind"] == source_kind]
    options = {"전체": None}
    options.update(
        {
            f"{source['name']} | {source['group_kind']}": source["id"]
            for source in sources
        }
    )
    label = st.selectbox("분석 범위", list(options), key=key)
    return options[label]


def _backend_status(repository: Any) -> None:
    if isinstance(repository, GoogleSheetsRepository):
        if repository.last_error:
            st.warning(
                f"Google Sheets 연결에 문제가 있습니다. 로컬 캐시는 계속 사용할 수 있습니다.\n\n"
                f"{repository.last_error}"
            )
        else:
            st.success("Google Sheets에 연결됨. 로컬 SQLite 캐시도 함께 사용합니다.")
    else:
        st.info(
            "현재 로컬 SQLite 모드입니다. Google Sheets를 쓰려면 GOOGLE_SHEETS_ID와 "
            "gcp_service_account Secrets를 설정하세요."
        )


def _fmt_pct(value: float) -> str:
    return f"{value * 100:.1f}%"


def render_dashboard(repository: Any, owner_id: str) -> None:
    st.title("시장심리 대시보드")
    st.caption("규칙 기반 표본 분석. 수치는 투자 조언이나 시장 확정 판정이 아닙니다.")
    source_id = _source_selector(repository, owner_id, key="dashboard_source")
    overview = repository.overview(owner_id, source_id)
    cols = st.columns(6)
    cols[0].metric("메시지", f"{overview['messages']:,}")
    cols[1].metric("투자 관련 표본", f"{overview['relevant']:,}")
    cols[2].metric("투자 관련률", _fmt_pct(overview["classification_rate"]))
    cols[3].metric("방향성 확실 발언", f"{overview['directional']:,}")
    cols[4].metric("참여자", f"{overview['participants']:,}")
    cols[5].metric("비꼼 의심", f"{overview['sarcasm_suspected']:,}")

    metrics = repository.daily_metrics(owner_id, source_id)
    if not metrics:
        st.info("아직 분석 데이터가 없습니다. TXT 파일을 업로드해 주세요.")
        return

    try:
        import pandas as pd

        chart = pd.DataFrame(metrics).set_index("day")
        chart_columns = [
            column
            for column in ("bearish", "skeptical", "neutral", "bullish", "euphoric", "mixed")
            if column in chart.columns
        ]
        st.subheader("날짜별 투자 방향성")
        st.line_chart(chart[chart_columns], height=300)
        with st.expander("집계표 보기"):
            st.dataframe(chart, use_container_width=True)
    except ImportError:
        st.dataframe(metrics, use_container_width=True)

    latest = metrics[-1]
    bearish = latest.get("bearish", 0) + latest.get("skeptical", 0)
    bullish = latest.get("bullish", 0) + latest.get("euphoric", 0)
    classified = max(1, latest.get("classified", 0))
    bull_ratio = bullish / classified
    bear_ratio = bearish / classified
    risk_pendulum = round((bull_ratio - bear_ratio) * 100, 1)

    if bull_ratio >= 0.65:
        templeton = "낙관에서 도취로 기울 가능성"
    elif bear_ratio >= 0.65:
        templeton = "비관 우세"
    elif bull_ratio > bear_ratio:
        templeton = "비관에서 회의 또는 낙관으로 이동하는 혼합 구간"
    elif bear_ratio > bull_ratio:
        templeton = "회의 또는 비관 우세"
    else:
        templeton = "중립·혼재"

    if bear_ratio > 0.60 and latest.get("bullish", 0) > 0:
        kostolany = "상승 인정과 하락 불신이 공존하는 초기 반등 가설"
    elif bull_ratio > 0.60:
        kostolany = "상승 추종 또는 과열 가능성 가설"
    elif bear_ratio > 0.60:
        kostolany = "하락 과장 또는 투매 심리 가능성 가설"
    else:
        kostolany = "방향성 혼합 구간"

    st.subheader("세 관점의 교집합")
    c1, c2, c3 = st.columns(3)
    c1.metric("코스톨라니", kostolany)
    c2.metric("템플턴", templeton)
    c3.metric(
        "하워드 막스 진자",
        f"{risk_pendulum:+.1f} "
        f"({'위험선호' if risk_pendulum > 0 else '위험회피' if risk_pendulum < 0 else '중립'})",
    )
    st.caption(
        "세 이론의 단계 대응은 이 서비스가 만든 해석 모형입니다. 실제 가격 데이터가 연결되지 않은 "
        "상태에서는 채팅 표본만으로 국면을 확정하지 않습니다."
    )


def _source_form(
    repository: Any,
    owner_id: str,
    *,
    default_kind: str = "open_chat",
) -> dict[str, Any] | None:
    with st.form("source_form"):
        name = st.text_input("채팅방 또는 표본 이름", placeholder="예: 곱버스·인버스방")
        source_kind = st.selectbox(
            "분석 집단",
            ["open_chat", "contact"],
            index=0 if default_kind == "open_chat" else 1,
            format_func=lambda value: "오픈채팅" if value == "open_chat" else "지인",
        )
        group_kind = st.selectbox(
            "그룹 구분",
            ["long", "short", "general", "stock", "contact"],
            format_func=lambda value: {
                "long": "롱방",
                "short": "숏방",
                "general": "일반방",
                "stock": "종목방",
                "contact": "지인 표본",
            }[value],
        )
        consent = st.checkbox(
            "투자 관련 발언만 수집하며, 지인 분석은 당사자 동의가 확인된 표본입니다.",
            value=source_kind == "open_chat",
        )
        submitted = st.form_submit_button("표본 만들기")
    if submitted:
        if not name.strip():
            st.error("표본 이름을 입력하세요.")
            return None
        if source_kind == "contact" and not consent:
            st.error("지인 분석은 동의 확인이 필요합니다.")
            return None
        return repository.ensure_source(
            owner_id,
            name,
            source_kind,
            group_kind,
            consent_confirmed=consent,
        )
    return None


def render_upload(repository: Any, owner_id: str) -> None:
    st.title("TXT 업로드 및 누적 저장")
    st.write(
        "전체 내보내기 파일을 다시 올려도 이미 저장된 메시지는 건너뜁니다. "
        "같은 시각·같은 발언이 한 파일 안에서 여러 번 나타나면 발생 횟수를 보존합니다."
    )
    with st.expander("새 표본 만들기"):
        _source_form(repository, owner_id)

    sources = _sources(repository, owner_id)
    if not sources:
        st.warning("먼저 표본을 만들어 주세요.")
        return
    options = {
        f"{source['name']} | {source['source_kind']} | {source['group_kind']}": source
        for source in sources
    }
    selected = st.selectbox("저장할 표본", list(options), key="upload_source")
    source = options[selected]
    store_original = st.checkbox(
        "원문 저장 허용. 기본값은 원문 대신 가명과 개인정보 마스킹 문장만 저장합니다.",
        value=False,
    )
    if source["source_kind"] == "contact":
        st.warning("지인 표본은 투자 관련 발언만 포함하고, 사적인 내용은 업로드하지 마세요.")

    uploaded = st.file_uploader("카카오톡 TXT 파일", type=["txt"], key="chat_file")
    if uploaded and st.button("분석 및 누적 저장", type="primary"):
        data = uploaded.getvalue()
        messages = parse_kakao_bytes(data, source_file=uploaded.name)
        if not messages:
            st.error("지원되는 카카오톡 형식의 메시지를 찾지 못했습니다.")
            return
        result = repository.ingest(
            owner_id,
            source,
            messages,
            file_name=uploaded.name,
            file_hash=sha256_bytes(data),
            store_original=store_original,
        )
        st.success(
            f"처리 {result.total_rows:,}건. 신규 저장 {result.inserted_rows:,}건. "
            f"중복 또는 기존 범위 {result.skipped_rows:,}건."
        )
        if isinstance(repository, GoogleSheetsRepository) and repository.last_error:
            st.warning(repository.last_error)

    st.divider()
    st.subheader("지인 발언 직접 입력")
    contact_sources = [source for source in sources if source["source_kind"] == "contact"]
    if not contact_sources:
        st.info("지인 표본을 만든 뒤 직접 입력할 수 있습니다.")
        return
    contact_options = {
        f"{source['name']} | {source['group_kind']}": source for source in contact_sources
    }
    contact_source = contact_options[
        st.selectbox("지인 표본", list(contact_options), key="contact_source")
    ]
    with st.form("manual_message"):
        author = st.text_input("닉네임 또는 가명", value="지인")
        event_at = st.datetime_input(
            "발언 시각", value=datetime.now().replace(second=0, microsecond=0)
        )
        text = st.text_area("투자 관련 발언", height=120)
        consent = st.checkbox("이 발언은 투자 관련 분석에 사용해도 된다는 동의를 확인했습니다.")
        submitted = st.form_submit_button("직접 입력 저장")
    if submitted:
        if not text.strip() or not consent:
            st.error("발언 내용과 동의 확인이 모두 필요합니다.")
        else:
            from market_psychology.models import ParsedMessage

            result = repository.ingest(
                owner_id,
                contact_source,
                [ParsedMessage(event_at, author, text, 0, "manual")],
                file_name="manual",
                file_hash=None,
                store_original=False,
            )
            st.success(f"직접 입력 저장 완료. 신규 {result.inserted_rows}건.")


def render_analysis(repository: Any, owner_id: str) -> None:
    st.title("발언 검토 및 AI 정밀 분석")
    st.caption(
        "기본 규칙으로 먼저 분석하고, 확신도가 낮거나 비꼼 의심이 있는 발언만 선택적으로 재분석합니다."
    )
    source_id = _source_selector(repository, owner_id, key="analysis_source")
    rows = repository.recent_analyses(
        owner_id, source_id, limit=300, only_ambiguous=True
    )
    if not rows:
        st.info("현재 검토가 필요한 애매한 발언이 없습니다.")
        return
    st.write(f"검토 후보 {len(rows):,}건")
    labels = {
        f"{row['event_at']} | {row['author_alias']} | {row['text_redacted'][:80]}": row
        for row in rows
    }
    choice = st.selectbox("검토할 발언", list(labels), key="review_message")
    row = labels[choice]
    st.write(f"발언: {row['text_redacted']}")
    st.write(
        f"현재 판정: {row['stance']} / 전망 {row['forecast']} / 포지션 {row['position']} / "
        f"확신도 {row['confidence']:.2f}"
    )
    st.caption(row["rationale"])

    ai_key = _secret("OPENAI_API_KEY")
    model = str(_secret("OPENAI_MODEL", "gpt-4o-mini"))
    limit = int(_secret("AI_MONTHLY_LIMIT", 100))
    usage = repository.get_ai_usage(owner_id, month_key())
    consent = st.checkbox(
        "선택한 발언을 외부 AI API로 전송해 재분석하는 데 동의합니다. "
        "전송 시 개인정보 마스킹 문장만 사용하세요.",
        value=False,
    )
    if st.button("선택 발언 AI 재분석", disabled=not consent):
        if not ai_key:
            st.error("OPENAI_API_KEY가 설정되지 않아 규칙 분석만 사용할 수 있습니다.")
        elif usage["calls"] >= limit:
            st.error(f"이번 달 AI 호출 상한 {limit}건에 도달했습니다.")
        else:
            analyzer = OptionalAIAnalyzer(ai_key, model=model, monthly_limit=limit)
            try:
                ai_result = analyzer.analyze(row["text_redacted"])
                repository.update_analysis(
                    owner_id,
                    row["message_id"],
                    {
                        **ai_result.to_dict(),
                        "expression_types": ai_result.expression_types,
                        "ai_reviewed": True,
                        "analyzer_version": ai_result.analyzer_version,
                    },
                    reason="선택적 AI 재분석",
                    reviewed_by=owner_id,
                )
                repository.increment_ai_usage(
                    owner_id, month_key(), estimated_cost_usd=0.001
                )
                st.success("AI 재분석 결과를 저장했습니다.")
                st.rerun()
            except Exception as exc:
                st.error(f"AI 재분석 실패: {exc}")

    st.subheader("수동 정정")
    with st.form("manual_correction"):
        stance_options = [
            "unknown",
            "bearish",
            "skeptical",
            "neutral",
            "bullish",
            "euphoric",
            "mixed",
            "hope",
        ]
        forecast_options = [
            "unknown",
            "bearish",
            "skeptical",
            "neutral",
            "bullish",
            "euphoric",
            "mixed",
        ]
        stance = st.selectbox(
            "최종 태도",
            stance_options,
            index=stance_options.index(row["stance"]) if row["stance"] in stance_options else 0,
        )
        forecast = st.selectbox(
            "전망",
            forecast_options,
            index=forecast_options.index(row["forecast"])
            if row["forecast"] in forecast_options
            else 0,
        )
        reason = st.text_input("정정 사유")
        submitted = st.form_submit_button("정정 저장")
    if submitted:
        repository.update_analysis(
            owner_id,
            row["message_id"],
            {"stance": stance, "forecast": forecast, "confidence": 1.0},
            reason=reason,
            reviewed_by=owner_id,
        )
        st.success("수동 정정을 저장했습니다.")
        st.rerun()


def render_participants(repository: Any, owner_id: str) -> None:
    st.title("참여자 심리 변화")
    st.caption("가명 참여자 기준. 미관측률과 재관측 기준 전환율을 분리합니다.")
    source_id = _source_selector(repository, owner_id, key="participant_source")
    today = date.today()
    baseline_start = st.date_input(
        "기준 시작일", today - timedelta(days=14), key="baseline_start"
    )
    baseline_end = st.date_input(
        "기준 종료일", today - timedelta(days=7), key="baseline_end"
    )
    current_start = st.date_input(
        "현재 시작일", today - timedelta(days=6), key="current_start"
    )
    current_end = st.date_input("현재 종료일", today, key="current_end")
    if st.button("전환율 계산"):
        result = repository.participant_transitions(
            owner_id,
            source_id,
            baseline_start.isoformat(),
            baseline_end.isoformat(),
            current_start.isoformat(),
            current_end.isoformat(),
        )
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("기준 비관·회의론자", result["baseline_count"])
        c2.metric("재관측", result["reobserved_count"])
        c3.metric("미관측", result["unobserved_count"])
        c4.metric("낙관 전환", result["converted_count"])
        st.write(
            f"전체 기준 전환율 {_fmt_pct(result['conversion_rate_all'])}. "
            f"재관측 기준 전환율 {_fmt_pct(result['conversion_rate_reobserved'])}."
        )
        if result["rows"]:
            st.dataframe(result["rows"], use_container_width=True)


def render_data(repository: Any, owner_id: str) -> None:
    st.title("데이터 관리")
    _backend_status(repository)
    overview = repository.overview(owner_id)
    st.write(
        f"현재 {overview['messages']:,}건의 메시지와 {overview['participants']:,}명의 "
        "가명 참여자를 보관하고 있습니다."
    )
    st.download_button(
        "JSON 백업 다운로드",
        repository.export_json(owner_id),
        file_name=f"market_psychology_{date.today().isoformat()}.json",
        mime="application/json",
    )
    st.download_button(
        "CSV 분석 결과 다운로드",
        repository.export_csv(owner_id),
        file_name=f"market_psychology_{date.today().isoformat()}.csv",
        mime="text/csv",
    )
    restore = st.file_uploader("JSON 백업 복구", type=["json"], key="restore_json")
    if restore and st.button("백업 복구 실행"):
        try:
            payload = json.loads(restore.getvalue().decode("utf-8"))
            result = repository.restore_json(payload, owner_id)
            st.success(f"복구 완료: {result}")
            if isinstance(repository, GoogleSheetsRepository):
                repository.push_missing_local()
        except Exception as exc:
            st.error(f"복구 실패: {exc}")
    legacy = st.file_uploader("V1 기준 JSON 가져오기", type=["json"], key="legacy_json")
    if legacy and st.button("V1 기준 데이터 보존"):
        try:
            payload = json.loads(legacy.getvalue().decode("utf-8"))
            result = migrate_v1_payload(
                repository,
                owner_id,
                payload,
                source_file=legacy.name,
            )
            st.success(f"V1 가져오기 완료: {result}")
            if isinstance(repository, GoogleSheetsRepository):
                repository.push_missing_local()
        except Exception as exc:
            st.error(f"V1 가져오기 실패: {exc}")
    if isinstance(repository, GoogleSheetsRepository) and st.button(
        "Google Sheets 동기화 재시도"
    ):
        repository.sync()
        st.success("동기화를 재시도했습니다.")
        if repository.last_error:
            st.warning(repository.last_error)


def render_settings(repository: Any, owner_id: str) -> None:
    st.title("환경설정 및 개인정보")
    _backend_status(repository)
    st.write(f"현재 작업자 식별자: {owner_id}")
    st.markdown(
        """
        Google Sheets 운영 권장 설정

        1. 개인용 비공개 스프레드시트를 하나 만듭니다.
        2. 서비스 계정의 이메일을 해당 시트 편집자로 공유합니다.
        3. Streamlit Secrets에 GOOGLE_SHEETS_ID와 gcp_service_account를 설정합니다.
        4. 여러 사용자가 사용할 경우 사용자별로 별도 스프레드시트를 사용하세요. Google Sheets는
           데이터베이스 RLS와 같은 행 단위 보안을 제공하지 않습니다.

        저장 정책

        - 닉네임은 안정적인 가명으로 저장합니다.
        - 원문 저장은 업로드 때 명시적으로 선택합니다.
        - 연락처 표본은 투자 관련 발언과 동의가 확인된 경우에만 기록합니다.
        - 실제 계좌 주문이나 자동 매매 기능은 없습니다.
        """
    )
    st.subheader("시스템 상태")
    st.json(
        {
            "rules_engine": "rules-2.0.0",
            "ai_configured": bool(_secret("OPENAI_API_KEY")),
            "ai_monthly_limit": int(_secret("AI_MONTHLY_LIMIT", 100)),
            "google_sheets_configured": isinstance(repository, GoogleSheetsRepository),
            "local_db": str(_secret("LOCAL_DB_PATH", "data/market_psychology.db")),
        }
    )


def main() -> None:
    repository, owner_id = _get_context()
    st.sidebar.title("Market Psychology Lab")
    page = st.sidebar.radio(
        "메뉴",
        [
            "종합 대시보드",
            "오픈채팅 분석",
            "지인 투자심리",
            "TXT 업로드",
            "발언 검토",
            "참여자 추적",
            "데이터 관리",
            "환경설정",
        ],
    )
    if page == "종합 대시보드":
        render_dashboard(repository, owner_id)
    elif page == "오픈채팅 분석":
        st.title("오픈채팅 분석")
        source_id = _source_selector(
            repository, owner_id, source_kind="open_chat", key="open_source"
        )
        overview = repository.overview(owner_id, source_id)
        st.metric("오픈채팅 메시지", overview["messages"])
        st.dataframe(
            repository.recent_analyses(owner_id, source_id, limit=100),
            use_container_width=True,
        )
    elif page == "지인 투자심리":
        st.title("지인 투자심리")
        st.caption("동의한 투자 관련 발언만 가명으로 분석합니다.")
        source_id = _source_selector(
            repository, owner_id, source_kind="contact", key="contact_analysis_source"
        )
        overview = repository.overview(owner_id, source_id)
        st.metric("지인 표본 메시지", overview["messages"])
        st.dataframe(
            repository.recent_analyses(owner_id, source_id, limit=100),
            use_container_width=True,
        )
    elif page == "TXT 업로드":
        render_upload(repository, owner_id)
    elif page == "발언 검토":
        render_analysis(repository, owner_id)
    elif page == "참여자 추적":
        render_participants(repository, owner_id)
    elif page == "데이터 관리":
        render_data(repository, owner_id)
    else:
        render_settings(repository, owner_id)


if __name__ == "__main__":
    main()
