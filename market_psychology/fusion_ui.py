"""Streamlit controls and report for the market-and-chat workflow."""

from __future__ import annotations

import html
from datetime import datetime
from typing import Any

import streamlit as st

from .fusion import FusionResult
from .market_data import fetch_market_snapshot
from .parser import parse_kakao_bytes
from .storage import sha256_bytes


_GROUPS = {"general": "일반방", "long": "롱방", "short": "숏방", "stock": "종목방", "contact": "지인 표본"}
_NEW = "__new__"


def render_fusion_inputs(repository: Any, owner_id: str) -> None:
    st.subheader("카카오톡 TXT 추가")
    files = st.file_uploader(
        "여러 채팅방 TXT를 여기에 끌어다 놓으세요",
        type=["txt"],
        accept_multiple_files=True,
        key="fusion_uploads",
        help="한 번에 20개, 합계 50MB까지 처리합니다. 각 파일을 방에 지정하고 마스킹된 발언을 저장합니다.",
    )
    st.caption("일괄 처리 한도 · 최대 20개, 합계 50MB")
    too_large = len(files) > 20 or sum(file.size for file in files) > 50 * 1024 * 1024
    sources = {source["id"]: source for source in repository.list_sources(owner_id)}
    assignments = []
    if too_large:
        st.warning("한 번에 최대 20개, 합계 50MB입니다. 파일을 나눠 올려 주세요.")
    for index, file in enumerate(files if not too_large else []):
        token = f"{index}_{file.file_id}"
        options = {None: "방 선택…", **{
            key: f'{value["name"]} · {_GROUPS.get(value["group_kind"], value["group_kind"])}'
            for key, value in sources.items()
        }, _NEW: "새 방 만들기"}
        target = st.selectbox(
            f"{file.name} · 저장할 방", list(options), format_func=options.get,
            index=0 if sources else 1, key=f"fusion_room_{token}",
        )
        name, group = "", "general"
        if target == _NEW:
            name = st.text_input("새 방 이름", key=f"fusion_name_{token}").strip()
            group = st.selectbox("방 유형", list(_GROUPS), format_func=_GROUPS.get, key=f"fusion_type_{token}")
        kind = sources.get(target, {}).get("source_kind", "contact" if group == "contact" else "open_chat")
        consent = kind != "contact" or st.checkbox(
            "동의받은 지인의 투자 관련 발언만 포함했습니다.", key=f"fusion_consent_{token}",
        )
        assignments.append((file, target, name, group, kind, consent))

    if st.button(
        "시장 흐름 가져오기 + 통합 분석", type="primary", use_container_width=True,
        disabled=too_large, key="run_market_fusion",
    ):
        if any(not target or (target == _NEW and not name) or not consent
               for _, target, name, _, _, consent in assignments):
            st.warning("파일마다 방을 고르세요. 새 방 이름과 지인 표본의 동의를 확인해 주세요.")
        else:
            with st.spinner("채팅을 분류하고 국내외 가격·수급을 확인하는 중입니다…"):
                saved = _save_files(repository, owner_id, assignments, sources)
                st.session_state["fusion_saved_files"] = saved
                if any(row.get("채팅방") for row in saved):
                    st.session_state["dashboard_source"] = "전체"
                _refresh_market()

    if st.session_state.get("market_snapshot_error"):
        st.warning(st.session_state["market_snapshot_error"])
    if st.session_state.get("fusion_saved_files"):
        with st.expander("파일별 처리 결과", expanded=True):
            st.dataframe(st.session_state["fusion_saved_files"], use_container_width=True, hide_index=True)


def _save_files(repository: Any, owner_id: str, assignments: list, sources: dict) -> list[dict[str, Any]]:
    saved = []
    for file, target, name, group, kind, consent in assignments:
        row = {"파일": file.name}
        try:
            content = file.getvalue()
            messages = parse_kakao_bytes(content, source_file=file.name)
            if not messages:
                saved.append({**row, "결과": "지원되는 카카오톡 발언 없음"})
                continue
            source = (
                repository.ensure_source(owner_id, name, kind, group, consent_confirmed=consent)
                if target == _NEW else sources[target]
            )
            result = repository.ingest(
                owner_id, source, messages, file_name=file.name,
                file_hash=sha256_bytes(content), store_original=False,
            )
            row.update({
                "채팅방": source["name"], "추가": result.inserted_rows, "중복": result.skipped_rows,
                "결과": "로컬 저장 · 시트 동기화 확인" if getattr(repository, "last_error", None) else "분석 완료",
            })
        except Exception:
            row["결과"] = "처리 실패 · 파일 형식과 저장 상태를 확인하세요."
        saved.append(row)
    return saved


def _refresh_market() -> None:
    old_snapshot = st.session_state.get("market_snapshot")
    try:
        snapshot = fetch_market_snapshot(limit=30, timeout=8)
        if snapshot.get("status") == "error" and old_snapshot:
            raise RuntimeError("market sources unavailable")
        st.session_state["market_snapshot"] = snapshot
        st.session_state.pop("market_snapshot_error", None)
    except Exception:
        st.session_state["market_snapshot_error"] = (
            "시장 자료를 갱신하지 못했습니다. 이전 수집본의 시각을 확인하세요."
            if old_snapshot else "시장 자료를 가져오지 못했습니다. TXT 분석 결과는 확인할 수 있습니다."
        )


def _score_bar(label: str, score: float | None) -> str:
    value = "미관측" if score is None else f"{score * 100:+.0f}"
    width = abs(score or 0) * 50
    start = 50 - width if (score or 0) < 0 else 50
    color = "#3a6da2" if (score or 0) < 0 else "#c36a20"
    return (
        f'<div class="fusion-score"><span>{label}</span><div class="fusion-track" aria-hidden="true">'
        f'<i style="left:{start:.2f}%;width:{width:.2f}%;background:{color}"></i></div><strong>{value}</strong></div>'
    )


def render_fusion_result(result: FusionResult, history: list[FusionResult], fetched: datetime | None) -> None:
    bars = "".join(_score_bar(label, score) for label, score in (
        ("채팅 심리", result.chat), ("시장 흐름", result.market), ("통합 점수", result.combined),
    ))
    source_time = fetched.strftime("%m/%d %H:%M") if fetched else "미수집"
    st.markdown(
        f"""
        <div class="fusion-card">
          <div class="state-kicker">코스피 시장 통합 판정 · {result.as_of:%m/%d %H:%M} KST</div>
          <h3>{html.escape(result.label)}</h3>
          <p>{html.escape(result.reason)}</p>
          <div class="fusion-scale"><span>−100 약세</span><span>0 중립</span><span>+100 강세</span></div>
          {bars}
          <div class="fusion-actions">
            <article><small>신규 진입</small><strong>{html.escape(result.no_position)}</strong></article>
            <article><small>코스피 방향 노출 보유</small><strong>{html.escape(result.holding)}</strong></article>
          </div>
          <p><strong>확인할 근거</strong> · {html.escape(result.confirm)}</p>
          <p><strong>판단을 바꿀 조건</strong> · {html.escape(result.invalidation)}</p>
          <small>시장 수집 {source_time} KST · 방향 점수를 표시합니다.</small>
        </div>
        """,
        unsafe_allow_html=True,
    )
    if result.risks:
        st.warning(" ".join(result.risks))
    if result.evidence:
        with st.expander("판정에 사용한 시장 자료"):
            st.dataframe(
                [{"항목": item.label, "관측값": item.reading, "방향 점수": round(item.score * 100),
                  "확인 가능 시각(KST)": item.observed.strftime("%m/%d %H:%M")}
                 for item in result.evidence],
                use_container_width=True, hide_index=True,
            )
    if history:
        import pandas as pd

        frame = pd.DataFrame([
            {
                "시각": point.as_of.replace(tzinfo=None),
                "채팅": point.chat * 100 if point.chat is not None else None,
                "시장": point.market * 100 if point.market is not None else None,
                "통합": point.combined * 100 if point.combined is not None else None,
                "판정": point.label,
            }
            for point in [*history, result]
        ]).drop_duplicates(subset=["시각"], keep="last")
        if len(frame) > 1:
            st.markdown("**시점별 통합 흐름**")
            st.line_chart(frame, x="시각", y=["채팅", "시장", "통합"], height=230)
            st.caption("한국 시각 기준. 각 시점까지 확인할 수 있었던 채팅과 시장 자료를 사용합니다. 빈 값은 자료 부족입니다.")
            with st.expander("시점별 점수와 판정 보기"):
                st.dataframe(frame.sort_values("시각", ascending=False), use_container_width=True, hide_index=True)
