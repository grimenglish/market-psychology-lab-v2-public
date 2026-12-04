from __future__ import annotations

import hashlib
import html
import json
import math
import os
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import streamlit as st

from market_psychology.ai import DEFAULT_MODEL, OptionalAIAnalyzer, month_key
from market_psychology.analysis import ANALYZER_VERSION
from market_psychology.briefing import (
    build_theory_history,
    build_participant_profiles,
    infer_intersection_state,
    infer_kostolany_stage,
    theory_history_point,
)
from market_psychology.fusion import KST, assess_market_chat, observed_at
from market_psychology.fusion_ui import render_fusion_inputs, render_fusion_result
from market_psychology.google_sheets import GoogleSheetsRepository
from market_psychology.legacy import migrate_v1_payload
from market_psychology.parser import parse_kakao_bytes
from market_psychology.storage import SQLiteRepository, sha256_bytes

REPOSITORY_VERSION = f"{ANALYZER_VERSION}:market-fusion-2"


st.set_page_config(
    page_title="Market Psychology Lab V2",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded",
)


PAGE_LABELS = {
    "dashboard": "종합 대시보드",
    "open_chat": "오픈채팅 분석",
    "contacts": "지인 투자심리",
    "upload": "TXT 업로드",
    "review": "발언 검토",
    "participants": "참여자 추적",
    "data": "데이터 관리",
    "guide": "사용법·투자 활용",
    "settings": "환경설정",
}


def _inject_styles() -> None:
    st.markdown(
        """
        <style>
        :root {
            --ink: #172b4d;
            --muted: #6b7a90;
            --line: #e6ebf2;
            --canvas: #f5f7fb;
            --card: #ffffff;
            --navy: #102a43;
            --blue: #2f6fed;
            --mint: #dff7ef;
        }
        [data-testid="stAppViewContainer"] {
            background: radial-gradient(circle at 85% 0%, #eaf2ff 0, #f5f7fb 36%, #f5f7fb 100%);
        }
        [data-testid="stHeader"] { background: transparent; }
        [data-testid="stSidebar"] {
            background: linear-gradient(180deg, #102a43 0%, #173b5c 100%);
            border-right: 0;
        }
        [data-testid="stSidebar"] * { color: #eef6ff; }
        [data-testid="stSidebar"] [data-testid="stRadio"] label {
            border-radius: 12px;
            padding: 8px 10px;
            transition: background .2s ease;
        }
        [data-testid="stSidebar"] [data-testid="stRadio"] label:hover {
            background: rgba(255,255,255,.12);
        }
        [data-testid="stSidebar"] [data-testid="stRadio"] [aria-checked="true"] + div {
            color: #ffffff;
        }
        .block-container { max-width: 1440px; padding-top: 2rem; padding-bottom: 4rem; }
        .brand-lockup { padding: 1.25rem .25rem 1.5rem; }
        .brand-mark {
            display: inline-flex; width: 42px; height: 42px; align-items: center; justify-content: center;
            border-radius: 14px; background: #dff7ef; color: #102a43; font-size: 1.25rem; margin-bottom: .7rem;
        }
        .brand-name { font-size: 1.08rem; font-weight: 800; letter-spacing: -.02em; }
        .brand-sub { color: #a9c1d8 !important; font-size: .78rem; margin-top: .2rem; }
        .side-note {
            margin-top: 1.5rem; padding: .85rem .9rem; border: 1px solid rgba(255,255,255,.14);
            border-radius: 14px; background: rgba(255,255,255,.08); color: #d7e5f3 !important; font-size: .78rem;
        }
        .eyebrow { color: var(--blue); font-size: .74rem; font-weight: 800; letter-spacing: .12em; text-transform: uppercase; }
        .page-title { color: var(--ink); font-size: clamp(2rem, 4vw, 3.35rem); font-weight: 850; letter-spacing: -.055em; line-height: 1.05; margin: .35rem 0 .6rem; }
        .page-subtitle { color: var(--muted); font-size: 1rem; margin-bottom: 1.5rem; }
        .status-pill { display: inline-flex; align-items: center; gap: .35rem; padding: .38rem .7rem; border-radius: 999px; background: #e7f8ef; color: #16724a; font-size: .76rem; font-weight: 750; }
        .status-dot { width: 7px; height: 7px; border-radius: 99px; background: #23b26d; }
        .hero-card, .panel-card {
            border: 1px solid var(--line); border-radius: 24px; background: rgba(255,255,255,.92);
            box-shadow: 0 14px 34px rgba(16,42,67,.07); padding: 1.2rem 1.25rem;
        }
        .hero-card { background: linear-gradient(135deg, #102a43 0%, #1e4c70 70%, #2f6fed 140%); color: white; padding: 1.5rem 1.6rem; }
        .hero-card h3 { color: white; margin: 0 0 .35rem; font-size: 1.25rem; }
        .hero-card p { color: #d8e8f5; margin: 0; font-size: .9rem; }
        .hero-badge { float: right; border: 1px solid rgba(255,255,255,.25); color: #dff7ef; border-radius: 99px; padding: .35rem .65rem; font-size: .72rem; font-weight: 750; }
        .upload-card { border: 1px solid #cfe0f5; border-radius: 24px; background: linear-gradient(135deg, #ffffff 0%, #f1f7ff 100%); padding: 1.35rem 1.4rem .9rem; margin: 1.2rem 0 1.5rem; }
        .upload-card h3 { color: var(--ink); margin: 0 0 .25rem; font-size: 1.2rem; }
        .upload-card p { color: var(--muted); margin: 0 0 .85rem; font-size: .88rem; }
        .upload-hint { display: flex; gap: .6rem; align-items: center; color: #3d5873; font-size: .8rem; margin: .5rem 0 .1rem; }
        [data-testid="stFileUploader"] {
            border: 2px dashed #9fc0e8; border-radius: 18px; background: rgba(255,255,255,.72); padding: .35rem;
        }
        [data-testid="stFileUploader"] section { border: 0; background: transparent; }
        [data-testid="stMetric"] { background: var(--card); border: 1px solid var(--line); border-radius: 18px; padding: .85rem .65rem .72rem; box-shadow: 0 8px 22px rgba(16,42,67,.045); min-width: 0; }
        [data-testid="stMetricLabel"] { color: var(--muted); font-size: .78rem; white-space: nowrap; }
        [data-testid="stMetricValue"] { color: var(--ink); font-weight: 800; font-size: clamp(1.35rem, 2.5vw, 2.2rem); line-height: 1.12; white-space: nowrap; overflow: visible; text-overflow: clip; }
        .section-label { color: var(--ink); font-size: 1.05rem; font-weight: 800; margin: 1.5rem 0 .7rem; }
        .small-muted { color: var(--muted); font-size: .82rem; }
        .briefing-intro { color: var(--muted); margin: -.2rem 0 1rem; font-size: .92rem; }
        .investor-card {
            min-height: 330px; border: 1px solid var(--line); border-radius: 22px; background: #fff;
            box-shadow: 0 12px 28px rgba(16,42,67,.06); padding: 1.15rem 1.15rem 1rem;
            border-top: 4px solid #2f6fed;
        }
        .investor-card.cautious { border-top-color: #f97316; }
        .investor-card.balanced { border-top-color: #14b8a6; }
        .investor-card .card-top { display: flex; justify-content: space-between; gap: .6rem; align-items: center; margin-bottom: .75rem; }
        .investor-card .chip { display: inline-flex; padding: .3rem .55rem; border-radius: 99px; background: #eaf2ff; color: #245cc7; font-size: .72rem; font-weight: 800; }
        .investor-card.cautious .chip { background: #fff1e8; color: #c35a14; }
        .investor-card.balanced .chip { background: #e4faf5; color: #087f6f; }
        .investor-card .sample { color: var(--muted); font-size: .72rem; white-space: nowrap; }
        .investor-card h4 { color: var(--ink); font-size: 1.12rem; margin: 0 0 .28rem; }
        .investor-card .headline { color: #2d4560; font-size: .86rem; line-height: 1.45; min-height: 2.55rem; margin-bottom: .8rem; }
        .investor-facts { display: grid; grid-template-columns: 1fr 1fr; gap: .45rem; margin-bottom: .75rem; }
        .investor-fact { border-radius: 12px; background: #f6f8fb; padding: .5rem .55rem; }
        .investor-fact .label { color: var(--muted); display: block; font-size: .68rem; margin-bottom: .12rem; }
        .investor-fact .value { color: var(--ink); display: block; font-size: .78rem; font-weight: 750; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        .investor-card .quote { border-left: 3px solid #cbd9ec; padding: .45rem .6rem; color: #53677e; font-size: .76rem; line-height: 1.45; margin: .35rem 0 0; background: #fbfcfe; }
        .investor-card .meta { color: var(--muted); font-size: .72rem; margin-top: .65rem; }
        .egg-card { border: 1px solid var(--line); border-radius: 24px; background: #fff; box-shadow: 0 12px 28px rgba(16,42,67,.06); padding: .8rem; }
        .egg-card svg { display: block; width: 100%; height: auto; }
        .egg-copy { border: 1px solid var(--line); border-radius: 20px; background: linear-gradient(145deg, #fff, #f4f8ff); padding: 1.1rem 1.15rem; }
        .egg-copy .stage-kicker { color: var(--blue); font-size: .72rem; font-weight: 850; letter-spacing: .08em; text-transform: uppercase; }
        .egg-copy h3 { color: var(--ink); font-size: 1.45rem; margin: .25rem 0 .35rem; }
        .egg-copy p { color: #53677e; font-size: .86rem; line-height: 1.55; margin: .35rem 0 .8rem; }
        .egg-stats { display: grid; grid-template-columns: 1fr 1fr; gap: .5rem; }
        .egg-stat { background: #fff; border: 1px solid var(--line); border-radius: 12px; padding: .55rem .6rem; }
        .egg-stat span { display: block; color: var(--muted); font-size: .68rem; }
        .egg-stat strong { display: block; color: var(--ink); font-size: .9rem; margin-top: .12rem; }
        .state-panel { border: 1px solid #c9ddf5; border-radius: 26px; background: linear-gradient(135deg, #f5f9ff 0%, #ffffff 58%, #f0fbf8 100%); box-shadow: 0 16px 34px rgba(16,42,67,.08); padding: 1.2rem 1.25rem; margin: .25rem 0 1.1rem; }
        .state-copy { border: 1px solid #c9ddf5; border-radius: 22px; background: linear-gradient(145deg, #f5f9ff, #ffffff); box-shadow: 0 12px 28px rgba(16,42,67,.06); padding: 1.1rem 1.15rem; min-height: 240px; }
        .state-kicker { color: var(--blue); font-size: .75rem; font-weight: 850; letter-spacing: .08em; }
        .state-layout { display: grid; grid-template-columns: minmax(190px, .75fr) minmax(280px, 1.25fr); gap: 1.1rem; align-items: center; }
        .state-code { color: var(--ink); font-size: clamp(3rem, 7vw, 5rem); font-weight: 900; line-height: .95; letter-spacing: -.06em; margin: .25rem 0 .35rem; }
        .state-title { color: var(--ink); font-size: 1.35rem; font-weight: 850; margin-bottom: .45rem; }
        .state-summary { color: #53677e; font-size: .88rem; line-height: 1.55; margin: 0; }
        .state-meta { display: flex; flex-wrap: wrap; gap: .45rem; margin-top: .8rem; }
        .state-pill { display: inline-flex; align-items: center; border-radius: 99px; background: #fff; border: 1px solid #d9e5f2; color: #40556d; padding: .35rem .6rem; font-size: .72rem; font-weight: 750; }
        .state-pill strong { color: var(--ink); margin-left: .25rem; }
        .intersection-card { border: 1px solid #dce8f4; border-radius: 21px; background: rgba(255,255,255,.82); padding: .55rem .7rem .7rem; }
        .intersection-card svg { display: block; width: 100%; height: auto; }
        .intersection-svg { display: block; width: 100%; height: auto; border: 1px solid #dce8f4; border-radius: 21px; background: rgba(255,255,255,.82); padding: .55rem; box-sizing: border-box; }
        .intersection-label { fill: #3b516a; font-size: 14px; font-weight: 850; }
        .intersection-code { fill: #102a43; font-size: 27px; font-weight: 900; }
        .intersection-note { fill: #6b7a90; font-size: 11px; font-weight: 750; }
        .axis-row { display: grid; grid-template-columns: repeat(3, 1fr); gap: .45rem; margin-top: .55rem; }
        .axis-pill { border-radius: 12px; padding: .45rem .5rem; background: #f7faff; border: 1px solid #e0eaf5; color: #53677e; font-size: .7rem; line-height: 1.35; }
        .axis-pill strong { display: block; color: var(--ink); font-size: .76rem; }
        .state-panel + .section-label { margin-top: 1.3rem; }
        .theory-card { min-height: 260px; border: 1px solid var(--line); border-radius: 20px; background: #fff; box-shadow: 0 10px 24px rgba(16,42,67,.05); padding: 1rem 1.05rem; }
        .theory-card .theory-icon { width: 34px; height: 34px; display: inline-flex; align-items: center; justify-content: center; border-radius: 11px; background: #eaf2ff; color: #245cc7; font-weight: 850; margin-bottom: .65rem; }
        .theory-card.templeton .theory-icon { background: #fff1e8; color: #c35a14; }
        .theory-card.marks .theory-icon { background: #e4faf5; color: #087f6f; }
        .theory-card h4 { color: var(--ink); font-size: 1.05rem; margin: 0 0 .15rem; }
        .theory-card .theory-stage { color: var(--blue); font-weight: 850; font-size: .82rem; margin-bottom: .55rem; }
        .theory-card.templeton .theory-stage { color: #c35a14; }
        .theory-card.marks .theory-stage { color: #087f6f; }
        .theory-card p { color: #53677e; font-size: .82rem; line-height: 1.52; min-height: 5.2rem; margin: .35rem 0 .7rem; }
        .theory-meter { height: 9px; border-radius: 99px; background: linear-gradient(90deg, #d9e8ff, #eaf8f3, #ffe4cd); overflow: hidden; }
        .theory-meter span { display: block; height: 100%; border-radius: inherit; background: #2f6fed; }
        .theory-card.templeton .theory-meter span { background: #f97316; }
        .theory-card.marks .theory-meter span { background: #14b8a6; }
        .theory-meter-label { display: flex; justify-content: space-between; color: var(--muted); font-size: .68rem; margin-top: .3rem; }
        .theory-foot { color: var(--muted); font-size: .72rem; margin-top: .65rem; }
        .disclaimer-card { border-radius: 14px; background: #fff8e7; border: 1px solid #f6d58a; color: #75510d; padding: .75rem .9rem; font-size: .78rem; line-height: 1.5; margin-top: .8rem; }
        .theory-history-card { border: 1px solid #e6e8ed; border-radius: 22px; background: #ffffff; padding: 1.25rem 1.3rem 1rem; margin: .7rem 0 1rem; box-shadow: 0 12px 28px rgba(29,35,45,.045); overflow: hidden; }
        .theory-history-card h3 { color: #20242a; font-size: clamp(1.15rem, 2.2vw, 1.7rem); letter-spacing: -.035em; margin: 0 0 .25rem; }
        .theory-history-card .history-subtitle { color: #737980; font-size: .82rem; margin: 0 0 .65rem; }
        .theory-history-card svg { display: block; width: 100%; height: auto; }
        .theory-history-card { max-width: 930px; margin-inline: auto; }
        .theory-history-card .history-title { fill: #20242a; font-size: 24px; font-weight: 850; }
        .theory-history-card .history-label { fill: #20242a; font-size: 18px; font-weight: 650; }
        .theory-history-card .history-label-red { fill: #e43643; font-size: 18px; font-weight: 700; }
        .theory-history-card .history-label-blue { fill: #3478d4; font-size: 18px; font-weight: 700; }
        .theory-history-card .history-label-orange { fill: #d97a00; font-size: 18px; font-weight: 800; }
        .theory-history-card .history-date { fill: #20242a; font-size: 16px; font-weight: 560; }
        .theory-history-card .history-date-current { fill: #d97a00; font-size: 17px; font-weight: 850; }
        .theory-history-card .history-note { fill: #757b83; font-size: 13px; }
        .theory-history-card .history-current { fill: #d97a00; font-size: 26px; font-weight: 900; }
        .theory-history-card .history-current-small { fill: #20242a; font-size: 19px; font-weight: 800; }
        .theory-history-card .history-guide { fill: none; stroke: #c8cbd0; stroke-width: 4; stroke-dasharray: 10 10; }
        .theory-history-card .history-red-curve { fill: none; stroke: #e33f4e; stroke-width: 8; stroke-linecap: round; }
        .theory-history-card .history-blue-curve { fill: none; stroke: #3979ce; stroke-width: 8; stroke-linecap: round; }
        .theory-history-card .history-orange-path { fill: none; stroke: #df7b00; stroke-width: 4; stroke-dasharray: 8 8; opacity: .9; }
        .theory-history-card .history-foot { color: #858a90; font-size: .76rem; margin: .2rem 0 0; }
        .history-current-card {
            display: grid; grid-template-columns: auto minmax(0, 1fr) auto; gap: .7rem;
            align-items: center; border: 1px solid #f1d4a8; border-radius: 16px;
            background: linear-gradient(135deg, #fff9ef 0%, #fff 72%); padding: .72rem .85rem;
            margin: .2rem 0 .65rem;
        }
        .history-current-badge {
            display: inline-flex; align-items: center; justify-content: center; min-width: 4.2rem;
            border-radius: 999px; background: #df7b00; color: #fff; font-size: .76rem; font-weight: 850;
            padding: .36rem .55rem;
        }
        .history-current-main { min-width: 0; }
        .history-current-main strong { color: #b76200; font-size: 1.02rem; margin-right: .4rem; }
        .history-current-main span { color: #263b53; font-size: .88rem; font-weight: 800; }
        .history-current-main p { color: #66768a; font-size: .76rem; line-height: 1.4; margin: .15rem 0 0; }
        .history-current-date { color: #b76200; font-size: .76rem; font-weight: 850; white-space: nowrap; }
        .egg-current-title { fill: #192939; font-size: 27px; font-weight: 800; }
        .egg-current-stage { fill: #a95500; font-size: 42px; font-weight: 900; }
        .egg-current-detail { fill: #33495e; font-size: 25px; font-weight: 700; }
        .egg-stage-caption { fill: #526477; font-size: 18px; }
        .phase-evidence { display: grid; gap: .5rem; padding: .85rem 1rem; border: 1px solid #eed6b4; border-radius: 14px; background: #fffaf2; color: #24384c; }
        .phase-evidence p { margin: 0; font-size: .92rem; line-height: 1.5; }
        .phase-figures { display: flex; gap: .55rem; flex-wrap: wrap; }
        .phase-figures span { padding: .28rem .5rem; background: #fff; border: 1px solid #e4d8c6; border-radius: 6px; font-size: .83rem; }
        .phase-comparison { display: grid; grid-template-columns: repeat(4,minmax(0,1fr)); gap: .6rem; margin: .6rem 0 1rem; }
        .phase-change { border: 1px solid #dce5ee; border-radius: 12px; background: #fff; padding: .65rem .75rem; min-width: 0; }
        .phase-change small, .phase-change .phase-before { display: block; color: #536477; font-size: .8rem; }
        .phase-change strong { display: block; color: #944c0c; font-size: 1.02rem; overflow-wrap: anywhere; }
        .phase-change .phase-delta { display: inline-block; margin-top: .35rem; font-size: .76rem; color: #385374; }
        .fusion-card { border: 1px solid #c9dae8; border-radius: 20px; background: linear-gradient(150deg,#f7fbff,#fff); padding: 1rem 1.2rem; margin: .7rem 0; }
        .fusion-card h3 { color: #182d43; font-size: clamp(1.35rem,3vw,2.1rem); margin: 0 0 .25rem; }
        .fusion-card p { color: #344f68; margin: .35rem 0 .5rem; }
        .fusion-score { display: grid; grid-template-columns: minmax(5.2rem, 8rem) 1fr 3.8rem; gap: .6rem; align-items: center; padding: .36rem 0; font-size: .86rem; }
        .fusion-track { height: .64rem; position: relative; background: linear-gradient(90deg,#eef4fa 0 49.7%,#6f8295 49.7% 50.3%,#fff0e2 50.3% 100%); border-radius: .4rem; }
        .fusion-track i { position: absolute; top: 0; bottom: 0; border-radius: 4px; }
        .fusion-scale { display: flex; justify-content: space-between; color: #516779; font-size: .78rem; }
        .fusion-actions { display: grid; grid-template-columns: repeat(2,minmax(0,1fr)); gap: .6rem; margin: .45rem 0; }
        .fusion-actions article { border: 1px solid #d6e4ef; border-radius: 12px; padding: .72rem .85rem; background: #fff; }
        .fusion-actions small { display: block; color: #53677e; }
        .fusion-actions strong { color: #193c5d; font-size: 1rem; word-break: keep-all; overflow-wrap: anywhere; }
        .history-legend { display: flex; flex-wrap: wrap; gap: .35rem; margin: .55rem 0 .1rem; }
        .history-legend-item {
            display: inline-flex; align-items: center; gap: .28rem; border-radius: 999px;
            background: #f6f8fb; border: 1px solid #e5e9ef; color: #53677e; font-size: .7rem; padding: .28rem .48rem;
        }
        .history-legend-item.current { background: #fff4e7; border-color: #f1d4a8; color: #b76200; font-weight: 800; }
        .history-legend-dot { width: .45rem; height: .45rem; border-radius: 50%; background: #9b9da0; }
        .history-legend-item.current .history-legend-dot { background: #df7b00; }
        .usage-strip {
            display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: .55rem;
            border: 1px solid #d9e5f2; border-radius: 18px; background: #f8fbff;
            padding: .75rem; margin: .85rem 0 1.25rem;
        }
        .usage-step { display: flex; gap: .48rem; align-items: flex-start; min-width: 0; }
        .usage-step .number {
            display: inline-flex; flex: 0 0 auto; width: 1.55rem; height: 1.55rem; align-items: center; justify-content: center;
            border-radius: 50%; background: #2f6fed; color: #fff; font-size: .72rem; font-weight: 850;
        }
        .usage-step strong { display: block; color: var(--ink); font-size: .78rem; }
        .usage-step span { display: block; color: var(--muted); font-size: .7rem; line-height: 1.35; margin-top: .12rem; }
        .guide-hero { border: 1px solid #cfe0f5; border-radius: 24px; background: linear-gradient(135deg, #102a43 0%, #1e4c70 65%, #2f6fed 140%); color: #fff; padding: 1.35rem 1.45rem; margin-bottom: 1.15rem; }
        .guide-hero h3 { color: #fff; font-size: 1.35rem; margin: 0 0 .4rem; }
        .guide-hero p { color: #d8e8f5; font-size: .9rem; line-height: 1.55; margin: 0; max-width: 62rem; }
        .guide-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .8rem; margin: .65rem 0 1.2rem; }
        .guide-card { border: 1px solid var(--line); border-radius: 18px; background: #fff; padding: 1rem 1.05rem; box-shadow: 0 9px 22px rgba(16,42,67,.045); }
        .guide-card .guide-number { color: #2f6fed; font-size: .72rem; font-weight: 850; letter-spacing: .08em; text-transform: uppercase; }
        .guide-card h4 { color: var(--ink); font-size: 1rem; margin: .2rem 0 .35rem; }
        .guide-card p, .guide-card li { color: #53677e; font-size: .82rem; line-height: 1.55; }
        .guide-card p { margin: 0; }
        .guide-card ul { margin: .45rem 0 0 1.1rem; padding: 0; }
        .routine-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: .55rem; margin: .65rem 0 1.15rem; }
        .routine-step { border: 1px solid #dfe8f2; border-radius: 15px; background: #fbfdff; padding: .75rem .8rem; }
        .routine-step strong { display: block; color: var(--ink); font-size: .8rem; margin-bottom: .25rem; }
        .routine-step span { display: block; color: #64758a; font-size: .74rem; line-height: 1.45; }
        .guide-table { width: 100%; border-collapse: separate; border-spacing: 0; overflow: hidden; border: 1px solid #e2e8f0; border-radius: 14px; font-size: .78rem; }
        .guide-table th, .guide-table td { padding: .62rem .7rem; border-bottom: 1px solid #edf1f5; text-align: left; vertical-align: top; }
        .guide-table th { background: #f7faff; color: var(--ink); font-weight: 850; }
        .guide-table td { color: #53677e; background: #fff; line-height: 1.45; }
        .guide-table tr:last-child td { border-bottom: 0; }
        .guide-warning { border: 1px solid #f2d39d; border-radius: 16px; background: #fff8e9; color: #72500d; padding: .85rem .95rem; font-size: .8rem; line-height: 1.55; margin: .7rem 0 1.1rem; }
        .history-table-note { color: #737980; font-size: .8rem; margin: .1rem 0 .5rem; }
        .flow-panel, .ai-brief-panel { border: 1px solid var(--line); border-radius: 22px; background: rgba(255,255,255,.9); box-shadow: 0 10px 26px rgba(16,42,67,.05); padding: 1rem 1.1rem; margin: .6rem 0 1.2rem; }
        .flow-source { color: var(--muted); font-size: .78rem; line-height: 1.45; }
        .flow-source a { color: var(--blue); }
        .flow-latest { color: var(--ink); font-size: .92rem; font-weight: 800; }
        .ai-note { color: var(--muted); font-size: .8rem; line-height: 1.5; }
        .ai-output { border-left: 4px solid var(--blue); background: #f7faff; border-radius: 14px; padding: .9rem 1rem; margin-top: .8rem; }
        .observation-strip { display: flex; flex-wrap: wrap; gap: .55rem; margin: .75rem 0 1rem; }
        .observation-strip span { background: #f0f5fa; border: 1px solid #dbe6f0; border-radius: 9px; padding: .42rem .65rem; color: #23405b; font-size: .88rem; }
        .observation-strip strong { color: #102a43; }
        .stButton > button, .stDownloadButton > button { border-radius: 12px; font-weight: 750; min-height: 2.65rem; }
        .stButton > button[kind="primary"] { background: var(--blue); border-color: var(--blue); }
        div[data-testid="stExpander"] { border: 1px solid var(--line); border-radius: 16px; background: rgba(255,255,255,.7); }
        @media (max-width: 800px) {
            .block-container { padding: 1rem .8rem 3rem; }
            .page-title { font-size: 2.1rem; }
            .hero-badge { float: none; display: inline-flex; margin-top: .8rem; }
            .upload-card, .hero-card, .panel-card { border-radius: 18px; padding: 1rem; }
            .investor-card { min-height: 0; margin-bottom: .75rem; }
            .state-layout { grid-template-columns: 1fr; gap: .55rem; }
            .state-panel { padding: 1rem; }
            .axis-row { grid-template-columns: 1fr; }
            .history-current-card { grid-template-columns: 1fr auto; gap: .45rem; }
            .history-current-badge { justify-self: start; min-width: 0; }
            .history-current-main { grid-row: 2; grid-column: 1 / -1; }
            .history-current-date { grid-row: 1; grid-column: 2; }
            .theory-history-card .history-title { font-size: 31px; }
            .theory-history-card .history-label, .theory-history-card .history-label-red, .theory-history-card .history-label-blue { font-size: 28px; }
            .theory-history-card .history-note { font-size: 25px; }
            .theory-history-card .history-date, .theory-history-card .history-date-current { font-size: 24px; }
            .egg-current-title { font-size: 32px; }
            .egg-current-stage { font-size: 49px; }
            .egg-current-detail { font-size: 29px; }
            .egg-stage-caption { font-size: 22px; }
            .phase-comparison { grid-template-columns: repeat(2,minmax(0,1fr)); }
            .usage-strip, .routine-grid, .guide-grid { grid-template-columns: 1fr; }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


_inject_styles()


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


def _ai_model() -> str:
    configured = str(_secret("OPENAI_MODEL", "") or "").strip()
    return DEFAULT_MODEL if configured in ("", "gpt-4o-mini") else configured


@st.cache_resource(show_spinner=False)
def get_repository(
    owner_id: str,
    spreadsheet_id: str,
    credentials_json: str,
    db_path: str,
    pseudonym_secret: str,
    repository_version: str = "retention-delete-1",
) -> Any:
    credentials: dict[str, Any] | str = credentials_json
    sheets_error = ""
    if spreadsheet_id and credentials:
        try:
            if credentials_json.lstrip().startswith("{"):
                credentials = json.loads(credentials_json)
            repository = GoogleSheetsRepository(
                owner_id,
                spreadsheet_id,
                credentials,
                cache_path=db_path,
                pseudonym_secret=pseudonym_secret or None,
            )
        except Exception as exc:
            response = getattr(exc, "response", None)
            status_code = getattr(response, "status_code", None)
            sheets_error = type(exc).__name__
            if isinstance(status_code, int):
                sheets_error = f"{sheets_error} · HTTP {status_code}"
        else:
            repository.local.refresh_rules(owner_id)
            return repository
    repository = SQLiteRepository(
        db_path,
        pseudonym_secret=pseudonym_secret or None,
    )
    repository.sheets_init_error = sheets_error
    repository.refresh_rules(owner_id)
    return repository


def _repository_connection_alive(repository: Any) -> bool:
    try:
        connection = getattr(repository, "connection", None)
        if connection is None and hasattr(repository, "local"):
            connection = getattr(repository.local, "connection", None)
        if connection is None:
            return False
        connection.execute("SELECT 1").fetchone()
        return True
    except Exception:
        return False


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
        repository_version=REPOSITORY_VERSION,
    )
    retry_sheets = st.session_state.pop("retry_sheets_connection", False)
    if retry_sheets or not _repository_connection_alive(repository):
        # Streamlit may retain a resource whose sqlite connection was closed
        # while the app process was hot-reloading. Clear only that resource;
        # the database file and remote data remain untouched.
        get_repository.clear()
        repository = get_repository(
            owner_id,
            spreadsheet_id,
            credentials_json,
            db_path,
            pseudonym_secret,
            repository_version=f"{REPOSITORY_VERSION}-reconnected",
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
        init_error = getattr(repository, "sheets_init_error", "")
        if init_error:
            st.warning(
                "Google Sheets 연결에 실패해 임시 로컬 SQLite 모드로 동작 중입니다.\n\n"
                f"연결 오류: {init_error}"
            )
        st.info(
            "현재 로컬 SQLite 모드입니다. Google Sheets를 쓰려면 GOOGLE_SHEETS_ID와 "
            "gcp_service_account Secrets를 설정하세요."
        )


def _fmt_pct(value: float) -> str:
    return f"{value * 100:.1f}%"


def _fmt_saved_at(value: Any) -> str:
    if not value:
        return "-"
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(ZoneInfo("Asia/Seoul")).strftime(
            "%Y-%m-%d %H:%M"
        )
    except (TypeError, ValueError):
        return str(value)


def _fmt_chat_range(row: dict[str, Any]) -> str:
    start = str(row.get("chat_start") or "")[:10]
    end = str(row.get("chat_end") or "")[:10]
    if not start and not end:
        return "-"
    if start == end or not end:
        return start or end
    return f"{start} ~ {end}"


def _top_label(
    counts: dict[str, int],
    labels: dict[str, str],
    *,
    default: str = "뚜렷한 단서 없음",
) -> str:
    if not counts:
        return default
    key = max(counts, key=lambda item: (int(counts[item]), item))
    return labels.get(key, key)


def _investor_profile_html(profile: dict[str, Any]) -> str:
    role = str(profile.get("role", "observer"))
    role_labels = {
        "optimistic_anchor": "상승 관점",
        "cautious_anchor": "하락 경계 관점",
        "balanced_observer": "관망·혼합 관점",
        "observer": "참여자 관점",
    }
    role_class = {
        "optimistic_anchor": "optimistic",
        "cautious_anchor": "cautious",
        "balanced_observer": "balanced",
    }.get(role, "balanced")
    score = float(profile.get("direction_score", 0.0) or 0.0)
    if score >= 0.35:
        type_label = "낙관·추종형"
    elif score >= 0.15:
        type_label = "반등 기대형"
    elif score <= -0.35:
        type_label = "하락·방어형"
    elif score <= -0.15:
        type_label = "약세 경계형"
    else:
        type_label = "관망·혼합형"

    position = _top_label(
        profile.get("position_counts", {}),
        {"long": "롱·매수", "short": "숏·매도", "mixed": "양방향", "flat": "관망"},
    )
    target = _top_label(
        profile.get("target_counts", {}),
        {},
        default="시장 전반",
    )
    horizon = _top_label(
        profile.get("horizon_counts", {}),
        {"short": "단기", "medium": "중기", "long": "장기"},
        default="기간 불명확",
    )
    emotion = _top_label(
        profile.get("emotion_counts", {}),
        {"fear": "불안", "greed": "탐욕·도취", "frustration": "답답함", "hope": "희망", "mixed": "복합 감정"},
        default="감정 단서 없음",
    )
    latest = profile.get("latest", {}) or {}
    stance_label = {
        "bullish": "상승",
        "euphoric": "도취",
        "bearish": "하락",
        "skeptical": "회의",
        "mixed": "혼합",
        "neutral": "중립",
        "hope": "희망",
    }.get(str(latest.get("stance", "")), "미관측")
    if role == "optimistic_anchor":
        headline = "상승 가능성을 가장 강하게 보는 목소리입니다."
    elif role == "cautious_anchor":
        headline = "하락 위험과 실패 가능성을 가장 크게 경계하는 목소리입니다."
    else:
        headline = "상승과 하락을 함께 열어 두고 확인하려는 목소리입니다."
    evidence = profile.get("evidence", []) or []
    quote = str(evidence[0].get("text", "")) if evidence else "대표 근거 발언이 없습니다."
    quote = quote.replace("\n", " ").strip()
    if len(quote) > 150:
        quote = quote[:147] + "…"
    rationale = str(evidence[0].get("rationale", "")) if evidence else ""
    message_count = int(profile.get("message_count", 0) or 0)
    confidence = _fmt_pct(float(profile.get("avg_confidence", 0.0) or 0.0))
    sample_share = _fmt_pct(float(profile.get("sample_share", 0.0) or 0.0))
    sample_quality = str(profile.get("sample_quality", "참고용 표본"))
    alias = html.escape(str(profile.get("author_alias", "가명 참여자")))
    return f"""
    <article class="investor-card {role_class}">
      <div class="card-top">
        <span class="chip">{html.escape(role_labels.get(role, "참여자 관점"))}</span>
        <span class="sample">{message_count:,}건 · {html.escape(sample_quality)} · 표본 {sample_share}</span>
      </div>
      <h4>{alias} · {html.escape(type_label)}</h4>
      <div class="headline">{html.escape(headline)} 최근 발언 태도는 <b>{html.escape(stance_label)}</b>입니다.</div>
      <div class="investor-facts">
        <div class="investor-fact"><span class="label">현재 포지션</span><span class="value">{html.escape(position)}</span></div>
        <div class="investor-fact"><span class="label">주요 대상</span><span class="value">{html.escape(target)}</span></div>
        <div class="investor-fact"><span class="label">시간축</span><span class="value">{html.escape(horizon)}</span></div>
        <div class="investor-fact"><span class="label">감정 신호</span><span class="value">{html.escape(emotion)}</span></div>
      </div>
      <div class="quote">“{html.escape(quote)}”</div>
      <div class="meta">평균 분류 확실성 {html.escape(confidence)} · {html.escape(rationale[:100])}</div>
    </article>
    """


def _kostolany_egg_svg(stage: dict[str, Any]) -> str:
    points = (
        (112, 230, "바닥·축적"),
        (245, 88, "초기 상승"),
        (450, 48, "낙관·추세"),
        (655, 88, "분배·과열"),
        (788, 230, "하락·공포"),
        (450, 304, "투매·절망"),
    )
    active_index = int(stage.get("index", 1))
    active_index = min(max(active_index, 0), len(points) - 1)
    active_x, active_y, _ = points[active_index]
    color = html.escape(str(stage.get("color", "#2f6fed")))
    active_name = html.escape(str(stage.get("name", "초기 상승")))
    circles: list[str] = []
    for index, (x, y, label) in enumerate(points):
        is_active = index == active_index
        node_color = color if is_active else "#b9c7d8"
        radius = 12 if is_active else 8
        label_y = y - 19 if y < 160 else y + 31
        circles.append(
            f'<circle cx="{x}" cy="{y}" r="{radius}" fill="{node_color}" '
            f'opacity="{1 if is_active else .9}" stroke="#ffffff" stroke-width="4"/>'
            f'<text x="{x}" y="{label_y}" text-anchor="middle" class="egg-label">{html.escape(label)}</text>'
        )
        if is_active:
            circles.append(
                f'<circle cx="{x}" cy="{y}" r="23" fill="none" stroke="{color}" '
                'stroke-width="3" stroke-dasharray="4 5" opacity=".75"/>'
                f'<text x="{x}" y="{y + 5}" text-anchor="middle" class="egg-now">현재</text>'
            )
    return f"""
    <div class="egg-card">
      <svg viewBox="0 0 900 360" role="img" aria-label="앙드레 코스톨라니 달걀 위치: {active_name}">
        <defs>
          <linearGradient id="eggFill" x1="0" x2="1" y1="0" y2="1">
            <stop offset="0%" stop-color="#eff6ff"/>
            <stop offset="52%" stop-color="#f9fbff"/>
            <stop offset="100%" stop-color="#fff4eb"/>
          </linearGradient>
          <filter id="eggShadow" x="-20%" y="-20%" width="140%" height="140%">
            <feDropShadow dx="0" dy="8" stdDeviation="8" flood-color="#173b5c" flood-opacity=".12"/>
          </filter>
        </defs>
        <path d="M112 230 C125 112 245 42 450 48 C655 42 775 112 788 230 C785 306 650 335 450 304 C250 335 115 306 112 230Z" fill="url(#eggFill)" filter="url(#eggShadow)" stroke="#d9e5f2" stroke-width="2"/>
        <path d="M112 230 C180 98 305 50 450 48 C595 50 720 98 788 230 C695 170 590 145 450 145 C310 145 205 170 112 230Z" fill="#ffffff" opacity=".48"/>
        <path d="M112 230 C155 105 300 48 450 48 C600 48 745 105 788 230 C735 285 610 304 450 304 C290 304 165 285 112 230Z" fill="none" stroke="#9db4cf" stroke-width="2.5" stroke-dasharray="7 8" opacity=".75"/>
        <text x="450" y="18" text-anchor="middle" class="egg-title">KOSTOLANY EGG · chat-based estimate</text>
        {''.join(circles)}
        <line x1="{active_x}" y1="{active_y + 29}" x2="{active_x}" y2="{active_y + 48}" stroke="{color}" stroke-width="2"/>
      </svg>
    </div>
    <style>
      .egg-title {{ fill: #6b7a90; font-size: 13px; font-weight: 800; letter-spacing: 1.2px; }}
      .egg-label {{ fill: #40556d; font-size: 14px; font-weight: 750; }}
      .egg-now {{ fill: #ffffff; font-size: 9px; font-weight: 850; }}
    </style>
    """


def _participant_profiles(
    repository: Any,
    owner_id: str,
    source_id: str | None,
    *,
    limit: int = 3,
) -> list[dict[str, Any]]:
    try:
        return repository.participant_profiles(owner_id, source_id, limit=limit)
    except Exception:
        # A cached repository or an older Google Sheets row can survive one
        # Streamlit deployment cycle. Rebuild from the public query shape so a
        # single partial detail row cannot replace the whole dashboard with a
        # traceback.
        try:
            rows = repository.recent_analyses(
                owner_id,
                source_id,
                limit=250_000,
                only_ambiguous=False,
            )
            return build_participant_profiles(rows, limit=limit)
        except Exception:
            return []


def _apply_ai_overlay(
    stage: dict[str, Any],
    analysis: dict[str, Any] | None,
) -> dict[str, Any]:
    """Apply a structured ChatGPT conclusion to the current graph point."""

    if not isinstance(analysis, dict):
        return stage
    lenses = analysis.get("lenses") or {}
    kostolany = lenses.get("kostolany") or {}
    templeton = lenses.get("templeton") or {}
    marks = lenses.get("marks") or {}
    code = str(kostolany.get("code", ""))
    code_map = {
        "A1 초기": (0, "바닥·축적", "비관 속 매집"),
        "A1 후기": (1, "초기 상승", "의심 속 상승"),
        "A1 재검증": (1, "초기 상승", "기존 상승 신뢰 재검증"),
        "A2 동행": (2, "낙관·추세", "상승 확산"),
        "A3 과장": (3, "분배·과열", "도취 경계"),
        "B1 조정": (4, "하락·공포", "약세 확산"),
        "B2 동행": (4, "하락·공포", "약세 확산"),
        "B3 과장": (5, "투매·절망", "비관의 끝"),
        "B3 회귀 위험": (1, "초기 상승", "기존 상승 신뢰 재검증"),
    }
    mapped = code_map.get(code)
    overlay = dict(stage)
    if mapped:
        index, name, short = mapped
        overlay.update({"index": index, "name": name, "short": short, "stage_unclear": False, "lens_code": code})
    elif code == "미관측":
        overlay.update({"stage_unclear": True, "name": "미관측", "short": "근거 부족"})
    overlay["transition_code"] = ""
    overlay["risk_code"] = ""
    if code in {"A1 재검증", "B3 회귀 위험"}:
        overlay["transition_code"] = "A1 재검증"
        overlay["risk_code"] = "B3 회귀 위험"
    elif code == "B3 회복 시도":
        overlay["transition_code"] = "B3 회복 시도"
    reason = str(kostolany.get("reason", "") or "").strip()
    if reason:
        overlay["reason"] = reason
    try:
        ai_confidence = float((analysis.get("intersection") or {}).get("confidence", 0) or 0)
        if ai_confidence > 0:
            overlay["confidence"] = min(float(overlay.get("confidence", 0.0) or 0.0), ai_confidence)
    except (TypeError, ValueError):
        pass
    intersection = analysis.get("intersection")
    if isinstance(intersection, dict):
        overlay["ai_intersection"] = {
            "code": str(intersection.get("code", "") or ""),
            "label": str(intersection.get("label", "") or ""),
            "summary": str(intersection.get("summary", "") or ""),
        }
        overlay["ai_checks"] = {
            "psychology": str(intersection.get("psychological_opportunity") or "미관측"),
            "market": str(intersection.get("technical_confirmation") or "미관측"),
        }
    templeton_stage = str(templeton.get("stage", "") or "")
    if templeton_stage in {"비관", "회의", "낙관", "도취"}:
        overlay["ai_templeton_stage"] = templeton_stage
    try:
        if marks.get("axis") is not None and marks.get("stage") != "미관측":
            overlay["ai_marks_axis"] = float(marks.get("axis")) * 100
    except (TypeError, ValueError):
        pass
    overlay["ai_override"] = True
    return overlay


def _intersection_svg(state: dict[str, Any]) -> str:
    code = html.escape(str(state.get("code", "M0")))
    label = html.escape(str(state.get("label", "혼합·관망")))
    axes = state.get("axes", {})
    kostolany = html.escape(str(axes.get("kostolany", "K · 미관측")))
    templeton = html.escape(str(axes.get("templeton", "T · 미관측")))
    marks = html.escape(str(axes.get("marks", "H · 미관측")))
    return f"""
    <svg class="intersection-svg" viewBox="0 0 520 310" role="img" aria-label="세 투자철학 교집합 {code} {label}">
      <circle cx="205" cy="108" r="91" fill="#5b8def" fill-opacity=".25" stroke="#5b8def" stroke-opacity=".45" stroke-width="2"/>
      <circle cx="315" cy="108" r="91" fill="#f58a45" fill-opacity=".25" stroke="#f58a45" stroke-opacity=".45" stroke-width="2"/>
      <circle cx="260" cy="164" r="91" fill="#26b7a2" fill-opacity=".25" stroke="#26b7a2" stroke-opacity=".45" stroke-width="2"/>
      <text x="172" y="72" text-anchor="middle" class="intersection-label">K · 코스톨라니</text>
      <text x="348" y="72" text-anchor="middle" class="intersection-label">T · 템플턴</text>
      <text x="260" y="235" text-anchor="middle" class="intersection-label">H · 하워드 막스</text>
      <circle cx="260" cy="132" r="42" fill="#ffffff" fill-opacity=".94" stroke="#ffffff" stroke-width="4"/>
      <text x="260" y="129" text-anchor="middle" class="intersection-code">{code}</text>
      <text x="260" y="148" text-anchor="middle" class="intersection-note">공통 신호</text>
      <rect x="12" y="265" width="156" height="34" rx="10" fill="#f7faff" stroke="#e0eaf5"/>
      <rect x="182" y="265" width="156" height="34" rx="10" fill="#fffaf5" stroke="#f4e1d0"/>
      <rect x="352" y="265" width="156" height="34" rx="10" fill="#f2fcfa" stroke="#d2eee8"/>
      <text x="90" y="286" text-anchor="middle" class="intersection-note">{kostolany}</text>
      <text x="260" y="286" text-anchor="middle" class="intersection-note">{templeton}</text>
      <text x="430" y="286" text-anchor="middle" class="intersection-note">{marks}</text>
    </svg>
    """


def _render_theory_briefing(stage: dict[str, Any]) -> None:
    state = infer_intersection_state(stage)
    if state["sample_size"] and not stage.get("stage_unclear"):
        state["axes"]["kostolany"] = _egg_label({**stage, "kostolany_index": stage["index"]})
    st.markdown('<div class="section-label">현재 시장심리 한눈에</div>', unsafe_allow_html=True)
    state_copy, intersection = st.columns([0.78, 1.22])
    with state_copy:
        st.markdown(
            f"""
            <div class="state-copy">
              <div class="state-kicker">{'GPT 정밀 판정' if stage.get('ai_override') else '채팅 기반 판정'} · {html.escape(str(stage.get('latest_day') or '기준일 미관측'))}</div>
              <div class="state-code">{html.escape(str(state['code']))}</div>
              <div class="state-title">{html.escape(str(state['label']))}</div>
              <p class="state-summary">{html.escape(str(state['summary']))}</p>
              <div class="state-meta">
                <span class="state-pill">판정 근거 점수 <strong>{_fmt_pct(float(state['confidence']))}</strong></span>
                <span class="state-pill">분류 표본 <strong>{int(state['sample_size']):,}건</strong></span>
                <span class="state-pill">관측일 <strong>{int(stage.get('observed_days', 0))}일</strong></span>
              </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with intersection:
        st.markdown(_intersection_svg(state), unsafe_allow_html=True)
    if stage.get("ai_override"):
        checks = stage.get("ai_checks") or {}
        if checks:
            st.markdown(
                f'<div class="observation-strip"><span>심리적 기회 <strong>{html.escape(checks["psychology"])}</strong></span>'
                f'<span>가격·수급 확인 <strong>{html.escape(checks["market"])}</strong></span></div>',
                unsafe_allow_html=True,
            )


def _history_day_label(day: str) -> str:
    if len(day) >= 16 and day[10] in {" ", "T"}:
        return day[11:16]
    try:
        return f"{int(day[5:7])}/{int(day[8:10])}"
    except (TypeError, ValueError, IndexError):
        return str(day)[:10]


def _kostolany_display_code(index: int) -> str:
    return {
        0: "A1 초기",
        1: "A1 후기",
        2: "A2 동행",
        3: "A3 과장",
        4: "B2 동행",
        5: "B3 과장",
    }.get(max(0, min(5, int(index))), "A1 후기")


def _egg_label(row: dict[str, Any]) -> str:
    if row.get("stage_unclear"):
        return "혼합·관망"
    return str(row.get("transition_code") or row.get("lens_code") or _kostolany_display_code(row["kostolany_index"]))


def _egg_point(row: dict[str, Any]) -> tuple[float, float]:
    if row.get("stage_unclear"):
        signal = max(-12.0, min(12.0, float(row.get("recent_signal", 0)) * 100))
        return 500 + signal * 4, 423
    if row.get("lens_code") == "B1 조정":
        return 672, 220
    return ((390, 560), (290, 524), (250, 378), (328, 220), (750, 378), (710, 524))[row["kostolany_index"]]


def _egg_movement(start: tuple[float, float], end: tuple[float, float]) -> str:
    x1, y1 = start
    x2, y2 = end
    if (x1 < 400 and x2 < 400) or (x1 > 600 and x2 > 600):
        # A change on the same side follows the rounded egg flank.
        control = min(x1, x2) - 25 if x1 < 400 else max(x1, x2) + 25
        return f"M{x1:.1f} {y1:.1f} Q{control:.1f} {(y1 + y2) / 2:.1f} {x2:.1f} {y2:.1f}"
    return f"M{x1:.1f} {y1:.1f} L{x2:.1f} {y2:.1f}"


def _phase_evidence(row: dict[str, Any]) -> str:
    previous = row.get("prior_signal")
    direction = f'{float(row["recent_signal"]) * 100:+.1f}'
    reading = direction if previous is None else f'{previous * 100:+.1f} → {direction}'
    reason = row["reason"]
    if row.get("stage_unclear"):
        if row["negative"] > row["positive"]:
            reason = f"하락·회의 발언이 더 많았습니다. 참여자별 방향 점수는 {direction}로 약세 신호가 약해 혼합·관망으로 읽었습니다."
        elif row["positive"] > row["negative"]:
            reason = f"상승·도취 발언이 더 많았지만 참여자별 방향 점수는 {direction}로, 상승 쪽으로 분류할 근거가 부족했습니다."
        else:
            reason = "상승·도취와 하락·회의 발언 수가 같고, 참여자별 방향도 약해 혼합·관망으로 읽었습니다."
    return f"""
    <div class="phase-evidence">
      <p><strong>판단 근거</strong> · {html.escape(reason)}</p>
      <div class="phase-figures">
        <span>상승·도취 <strong>{row['positive']:,}건</strong></span>
        <span>하락·회의 <strong>{row['negative']:,}건</strong></span>
        <span>최근 분석 구간 <strong>{row['recent_sample_size']:,}건</strong></span>
        <span>참여자 방향 점수 <strong>{reading}</strong></span>
      </div>
    </div>
    """


def _history_current_card(
    code: str,
    name: str,
    detail: str,
    date_label: str,
) -> str:
    safe_code = html.escape(str(code))
    safe_name = html.escape(str(name))
    safe_detail = html.escape(" ".join(str(detail).split()))
    safe_date = html.escape(str(date_label))
    return f"""
    <div class="history-current-card">
      <span class="history-current-badge">현재 위치</span>
      <div class="history-current-main">
        <div><strong>{safe_code}</strong><span>{safe_name}</span></div>
        <p>{safe_detail}</p>
      </div>
      <span class="history-current-date">{safe_date} 기준</span>
    </div>
    """


def _history_date_badge(
    x: float,
    y: float,
    day: str,
    *,
    current: bool = False,
    dx: float = 0,
    dy: float = -28,
) -> str:
    label = _history_day_label(str(day))
    width = max(62, len(label) * 13 + 18)
    box_x = x + dx - width / 2
    box_y = y + dy - 17
    fill = "#fff4e7" if current else "#f7f8fa"
    stroke = "#f0c98e" if current else "#e4e7eb"
    text_class = "history-date-current" if current else "history-date"
    return (
        f'<g pointer-events="none"><rect x="{box_x:.1f}" y="{box_y:.1f}" '
        f'width="{width:.1f}" height="33" rx="13" fill="{fill}" stroke="{stroke}"/>'
        f'<text x="{x + dx:.1f}" y="{box_y + 23:.1f}" text-anchor="middle" '
        f'class="{text_class}">{html.escape(label)}</text></g>'
    )


def _kostolany_history_svg(
    history: list[dict[str, Any]],
) -> str:
    row = history[-1]
    start = history[-2] if len(history) > 1 else None
    current_position = _egg_point(row)
    previous_position = _egg_point(start) if start else None
    stage_label = _egg_label(row)
    detail = row.get("risk_code") or ("A·B 세부 단계 미확정" if row.get("stage_unclear") else row["kostolany_name"])
    movement = ""
    if previous_position and math.dist(previous_position, current_position) >= 44:
        path = _egg_movement(previous_position, current_position)
        movement = f'<path d="{path}" class="history-orange-path" marker-end="url(#egg-direction)"/>'
    points: list[str] = []
    for observed in history[-2:]:
        current = observed is row
        x, y = _egg_point(observed)
        if not current and not movement:
            continue
        color = "#d87500" if current else "#7c8793"
        radius = 19 if current else 12
        dx = (63 if x < 500 else -63) if not observed.get("stage_unclear") else (62 if current else -62)
        dy = 32 if observed.get("stage_unclear") and not current else 0
        date_badge = _history_date_badge(x, y, observed["day"], current=current, dx=dx, dy=dy)
        points.append(
            f'<circle class="{"egg-current-point" if current else "egg-previous-point"}" cx="{x:.1f}" cy="{y:.1f}" r="{radius}" fill="{color}" '
            f'stroke="#ffffff" stroke-width="4"><title>{html.escape(observed["day"])} · '
            f'{html.escape(_egg_label(observed))}</title></circle>'
            f'{date_badge}'
        )
    left_curve = "M500 86 C445 103 373 157 328 220 C289 274 255 330 250 378 C233 446 253 494 290 524 C321 548 356 555 390 560 C428 566 465 570 500 570"
    right_curve = "M500 86 C555 103 627 157 672 220 C711 274 745 330 750 378 C767 446 747 494 710 524 C679 548 644 555 610 560 C572 566 535 570 500 570"
    current_label = html.escape(stage_label)
    path_content = movement or "<!-- 위치 유지 또는 단일 관측 -->"
    comparison_caption = ""
    if start and not movement:
        left = html.escape(_history_day_label(start["day"]))
        right = html.escape(_history_day_label(row["day"]))
        caption = "단계 유지" if _egg_label(start) == stage_label else "판정 변화"
        comparison_caption = f'<text x="500" y="478" text-anchor="middle" class="egg-stage-caption">{left} → {right} · {caption}</text>'
    return f"""
    <div class="theory-history-card">
      <h3>코스톨라니 달걀</h3>
      <svg viewBox="65 20 870 598" role="img" aria-label="코스톨라니 현재 위치 {current_label}">
        <defs><marker id="egg-direction" markerWidth="14" markerHeight="14" refX="34" refY="7" orient="auto" markerUnits="userSpaceOnUse" overflow="visible"><path d="M0 0 L14 7 L0 14Z" fill="#d87500"/></marker></defs>
        <path d="{left_curve}" class="history-red-curve"/>
        <path d="{right_curve}" class="history-blue-curve"/>
        <text x="500" y="53" text-anchor="middle" class="history-title">도취·탐욕</text>
        <text x="500" y="255" text-anchor="middle" class="egg-current-title">현재 위치</text>
        <text x="500" y="312" text-anchor="middle" class="egg-current-stage">{current_label}</text>
        <text x="500" y="354" text-anchor="middle" class="egg-current-detail">{html.escape(detail)}</text>
        <text x="500" y="607" text-anchor="middle" class="history-title">절망·투매</text>
        <text x="156" y="216" text-anchor="middle" class="history-label-red">A3 과장</text><text x="156" y="245" text-anchor="middle" class="egg-stage-caption">과열 점검</text>
        <text x="143" y="374" text-anchor="middle" class="history-label-red">A2 동행</text><text x="143" y="403" text-anchor="middle" class="egg-stage-caption">추세 확인</text>
        <text x="154" y="510" text-anchor="middle" class="history-label-red">A1 조정</text><text x="154" y="539" text-anchor="middle" class="egg-stage-caption">축적 관찰</text>
        <text x="844" y="216" text-anchor="middle" class="history-label-blue">B1 조정</text><text x="844" y="245" text-anchor="middle" class="egg-stage-caption">둔화 점검</text>
        <text x="857" y="374" text-anchor="middle" class="history-label-blue">B2 동행</text><text x="857" y="403" text-anchor="middle" class="egg-stage-caption">약세 확인</text>
        <text x="846" y="510" text-anchor="middle" class="history-label-blue">B3 과장</text><text x="846" y="539" text-anchor="middle" class="egg-stage-caption">투매 관찰</text>
        {path_content}{''.join(points)}{comparison_caption}
      </svg>
      {_phase_evidence(row)}
    </div>
    """


def _templeton_history_svg(history: list[dict[str, Any]]) -> str:
    rows = history[-2:]
    positions = {
        "비관": (155, 380),
        "회의": (385, 316),
        "낙관": (615, 190),
        "도취": (835, 110),
    }
    coords: list[tuple[float, float, dict[str, Any]]] = []
    for position, row in enumerate(rows):
        x, y = positions.get(str(row.get("templeton_stage", "회의")), positions["회의"])
        coords.append((x, y, row))
    path = " ".join(f"{x:.1f},{y:.1f}" for x, y, _ in coords)
    points: list[str] = []
    for position, (x, y, row) in enumerate(coords):
        current = position == len(coords) - 1
        color = "#df7b00" if current else "#9b9da0" if position > 0 else "#3979ce"
        radius = 18 if current else 10
        date_badge = ""
        if not current and (x, y) == coords[-1][:2]:
            continue
        if current or len(coords) > 1:
            dy = -30 if position % 2 == 0 else 30
            if y + dy < 92:
                dy = 30
            if y + dy > 422:
                dy = -30
            date_badge = _history_date_badge(x, y, str(row.get("day", "")), current=current, dy=dy)
        points.append(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{radius}" fill="{color}" '
            f'stroke="#ffffff" stroke-width="4"><title>{html.escape(str(row.get("day", "")))} · '
            f'{html.escape(str(row.get("templeton_stage", "회의")))}</title></circle>'
            f'{date_badge}'
        )
    current = rows[-1] if rows else {}
    current_stage = html.escape(str(current.get("templeton_stage", "회의")))
    current_date = _history_day_label(str(current.get("day", "")))
    current_x, _ = positions.get(str(current.get("templeton_stage", "회의")), positions["회의"])
    previous_stage = str(rows[-2].get("templeton_stage", "")) if len(rows) > 1 else ""
    templeton_heading = (
        f"{html.escape(previous_stage)} → {current_stage}"
        if previous_stage and previous_stage != str(current.get("templeton_stage", "회의"))
        else current_stage
    )
    return f"""
    <div class="theory-history-card">
      <h3>존 템플턴 · {templeton_heading}</h3>
      <p class="history-subtitle">비관·회의·낙관·도취의 네 구간을 날짜별로 추적합니다. 주황색 큰 점과 위의 현재 카드가 최신 판정입니다.</p>
      {_history_current_card(current["templeton_code"], current_stage, f'참여자 방향 점수 {current["recent_signal"] * 100:+.1f} · 상승·도취 {current["positive"]:,}건 · 하락·회의 {current["negative"]:,}건', current_date)}
      <svg viewBox="0 0 1000 520" role="img" aria-label="템플턴 관점 날짜별 심리 이동">
        <rect x="{max(55, min(750, current_x - 95))}" y="55" width="190" height="350" rx="18" fill="#fff4e7"/>
        <path d="M100 365 C195 475 265 445 355 350 S620 95 885 140" class="history-red-curve"/>
        <line x1="{current_x}" y1="85" x2="{current_x}" y2="390" stroke="#df7b00" stroke-width="3" stroke-dasharray="9 8"/>
        <text x="155" y="458" text-anchor="middle" class="history-label">비관</text>
        <text x="385" y="458" text-anchor="middle" class="history-label">회의</text>
        <text x="615" y="458" text-anchor="middle" class="history-label">낙관</text>
        <text x="835" y="458" text-anchor="middle" class="history-label">도취</text>
        <polyline points="{path}" class="history-orange-path"/>
        {''.join(points)}
      </svg>
      <p class="history-foot">대화 심리 변화에 근거한 개념도입니다. 가격·수급 데이터를 사용한 추세선이 아닙니다.</p>
    </div>
    """


def _marks_history_svg(history: list[dict[str, Any]]) -> str:
    rows = history[-2:]

    def point(value: float) -> tuple[float, float]:
        bounded = max(-100.0, min(100.0, float(value)))
        x = 500 + bounded * 3.8
        y = 435 - 285 * (bounded / 100) ** 2
        return x, y

    coords: list[tuple[float, float, dict[str, Any]]] = [
        (*point(float(row.get("marks_pendulum", 0.0) or 0.0)), row)
        for row in rows
    ]
    lines: list[str] = []
    points: list[str] = []
    for position, (x, y, row) in enumerate(coords):
        current = position == len(coords) - 1
        color = "#df7b00" if current else "#9b9da0" if position > 0 else "#3979ce"
        line_color = "#df7b00" if current else "#a8a8a8" if position > 0 else "#b8d0ef"
        lines.append(
            f'<line x1="500" y1="74" x2="{x:.1f}" y2="{y:.1f}" '
            f'stroke="{line_color}" stroke-width="{4 if current else 3}" opacity=".95"/>'
        )
        radius = 20 if current else 11
        date_badge = ""
        if not current and (x, y) == coords[-1][:2]:
            continue
        if current or len(coords) > 1:
            dy = -30 if y > 300 else 30
            if y + dy < 95:
                dy = 30
            if y + dy > 450:
                dy = -30
            dx = 65 if current else -65
            date_badge = _history_date_badge(x, y, str(row.get("day", "")), current=current, dx=dx, dy=dy)
        points.append(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{radius}" fill="{color}" '
            f'stroke="#ffffff" stroke-width="4"><title>{html.escape(str(row.get("day", "")))} · '
            f'{html.escape(str(row.get("marks_stage", "중립·균형")))}</title></circle>'
            f'{date_badge}'
        )
    current = rows[-1] if rows else {}
    current_value = float(current.get("marks_pendulum", 0.0) or 0.0)
    current_stage = html.escape(str(current.get("marks_stage", "중립·균형")))
    current_date = _history_day_label(str(current.get("day", "")))
    return f"""
    <div class="theory-history-card">
      <h3>하워드 막스 · 위험 선호 진자</h3>
      <p class="history-subtitle">극단적 공포와 탐욕 사이에서 진자가 날짜별로 어느 쪽으로 움직였는지 보여줍니다. 현재 판정은 위 카드에서 읽습니다.</p>
      {_history_current_card(current["marks_code"], current_stage, f'진자 {current_value:+.1f} · −12보다 크고 +12보다 작으면 중립 구간입니다.', current_date)}
      <svg viewBox="0 0 1000 520" role="img" aria-label="하워드 막스 관점 날짜별 위험 선호 진자 이동">
        <path d="M120 150 Q500 720 880 150" class="history-guide"/>
        <line x1="500" y1="70" x2="500" y2="445" stroke="#d4d5d8" stroke-width="2" stroke-dasharray="8 8"/>
        <circle cx="500" cy="70" r="17" fill="#20242a"/>
        <text x="145" y="105" text-anchor="start" class="history-label-blue">극단적 공포</text>
        <text x="855" y="105" text-anchor="end" class="history-label-red">극단적 탐욕</text>
        <text x="145" y="482" text-anchor="middle" class="history-label">위험회피</text>
        <text x="500" y="482" text-anchor="middle" class="history-label">중립</text>
        <text x="855" y="482" text-anchor="middle" class="history-label">위험선호</text>
        {''.join(lines)}
        {''.join(points)}
      </svg>
      <p class="history-foot">채팅 표본의 위험 선호 진자입니다. 실제 가격 상승·하락을 단정하지 않으며, 가격·수급 연동 시 별도 검증이 필요합니다.</p>
    </div>
    """


def _phase_comparison_html(history: list[dict[str, Any]]) -> str:
    current = history[-1]
    prior = history[-2] if len(history) >= 2 else None
    specs = (
        ("통합 판정", lambda point: f'{point["intersection_code"]} · {point["intersection_label"]}' if not point["intersection_label"].startswith(point["intersection_code"]) else point["intersection_label"]),
        ("코스톨라니", _egg_label),
        ("존 템플턴", lambda point: point["templeton_stage"]),
        ("하워드 막스", lambda point: point["marks_stage"]),
    )
    cards = []
    for label, get_reading in specs:
        now = get_reading(current)
        earlier_day = _history_day_label(prior["day"]) if prior else ""
        latest_day = _history_day_label(current["day"])
        earlier = f'{earlier_day} · {get_reading(prior)}' if prior else "첫 관측"
        change = ("단계 유지" if get_reading(prior) == now else "판정 변화") if prior else "이전 비교 시점 없음"
        if prior and label == "하워드 막스":
            change = f'{prior["marks_pendulum"]:+.1f} → {current["marks_pendulum"]:+.1f}'
        cards.append(
            f'<article class="phase-change"><small>{label}</small><span class="phase-before">{html.escape(earlier)}</span>'
            f'<strong>{html.escape(latest_day)} · {html.escape(now)}</strong>'
            f'<span class="phase-delta">{html.escape(change)}</span></article>'
        )
    return f'<div class="phase-comparison">{"".join(cards)}</div>'


def _render_theory_history_charts(
    repository: Any, owner_id: str, source_id: str | None,
    metrics: list[dict[str, Any]], stage: dict[str, Any],
) -> None:
    history, intraday = _dashboard_theory_history(repository, owner_id, source_id, metrics, stage)
    if not history:
        return
    latest_day = history[-1]["day"]
    st.subheader("채팅 심리의 변화")
    if intraday:
        st.caption(
            f"{_history_day_label(latest_day[:10])} 장중 · 각 시각까지 누적된 발언으로 다시 계산했습니다. "
            "시각은 카카오톡 내보내기 기준입니다."
        )
    elif len(history) > 1:
        st.caption("각 날짜까지 관측한 채팅을 기준으로 직전 판정과 현재 판정을 비교합니다.")
    else:
        st.caption("현재 관측점 1개입니다. 시간대나 날짜가 추가되면 여기에서 이전 판정과 비교할 수 있습니다.")
    comparison = history[-2:]
    if len(history) > 2:
        points_by_time = {row["day"]: row for row in history[:-1]}
        compare_time = st.selectbox(
            "현재와 비교할 시점",
            list(reversed(points_by_time)),
            format_func=lambda value: f"{_history_day_label(value)} · {_egg_label(points_by_time[value])}",
        )
        comparison = [points_by_time[compare_time], history[-1]]
    st.markdown(_phase_comparison_html(comparison), unsafe_allow_html=True)
    st.caption("회색 점은 비교 시점, 주황색 점은 현재입니다. 단계가 같은 경우에도 진자 수치의 변화를 볼 수 있습니다.")
    egg, templeton, marks = st.tabs(["코스톨라니 달걀", "템플턴 곡선", "하워드 막스 진자"])
    with egg:
        st.markdown(_kostolany_history_svg(comparison), unsafe_allow_html=True)
    with templeton:
        st.markdown(_templeton_history_svg(comparison), unsafe_allow_html=True)
    with marks:
        st.markdown(_marks_history_svg(comparison), unsafe_allow_html=True)
    with st.expander("판정 기록 · 시점별 근거"):
        st.dataframe(
            [
                {
                    "날짜": row["day"],
                    "채팅 종합": row["intersection_label"],
                    "코스톨라니": _egg_label(row),
                    "템플턴": f'{row["templeton_code"]} · {row["templeton_stage"]}',
                    "하워드 막스": f'{row["marks_code"]} · {row["marks_stage"]}',
                    "진자": f'{float(row["marks_pendulum"]):+.1f}',
                    "최근 근거 발언": row["recent_sample_size"],
                    "상승·도취": row["positive"],
                    "하락·회의": row["negative"],
                    "이유": row["reason"],
                }
                for row in reversed(history)
            ],
            use_container_width=True,
            hide_index=True,
        )


def _dashboard_theory_history(
    repository: Any, owner_id: str, source_id: str | None,
    metrics: list[dict[str, Any]], stage: dict[str, Any],
) -> tuple[list[dict[str, Any]], bool]:
    history = build_theory_history(metrics, limit=45)
    if not history:
        return [], False
    latest_day = history[-1]["day"]
    latest_row = next(row for row in metrics if row["day"] == latest_day)
    intraday = False
    find_checkpoints = getattr(repository, "intraday_checkpoints", None)
    if len(history) == 1 and callable(find_checkpoints):
        checkpoints = find_checkpoints(owner_id, source_id, latest_day)
        if len(checkpoints) >= 2:
            observations = []
            for cutoff in checkpoints[:-1]:
                prefix = repository.daily_metrics(owner_id, source_id, through=cutoff)
                if prefix:
                    observations.append(theory_history_point(cutoff, prefix[-1], infer_kostolany_stage(prefix)))
            if observations:
                latest_day = checkpoints[-1]
                history = [*observations, theory_history_point(latest_day, latest_row, stage)]
                intraday = True
    history[-1] = theory_history_point(latest_day, latest_row, stage)
    return history, intraday


def _render_investor_briefing(
    repository: Any,
    owner_id: str,
    source_id: str | None,
    metrics: list[dict[str, Any]],
    profiles: list[dict[str, Any]] | None = None,
    ai_analysis: dict[str, Any] | None = None,
    summary_slot: Any = None,
    chart_slot: Any = None,
) -> list[dict[str, Any]]:
    stage = infer_kostolany_stage(metrics)
    stage = _apply_ai_overlay(stage, ai_analysis)
    if ai_analysis:
        st.markdown(
            '<div class="ai-brief-panel"><div class="ai-note">ChatGPT 구조화 분석을 현재 그래프 위치에 반영했습니다. 주황색 현재 점은 AI가 읽은 전환을 표시하고, 날짜별 과거 점은 미래정보 누출을 막기 위해 규칙엔진 누적 이력으로 유지합니다.</div></div>',
            unsafe_allow_html=True,
        )
    with (summary_slot if summary_slot is not None else st.container()):
        _render_theory_briefing(stage)
    with (chart_slot if chart_slot is not None else st.container()):
        _render_theory_history_charts(repository, owner_id, source_id, metrics, stage)
    st.markdown('<div class="section-label">대화 속 대표 참여자 3명</div>', unsafe_allow_html=True)
    st.markdown(
        '<div class="briefing-intro">아래 카드는 이 TXT에서 실제로 관측된 참여자 중 상승·하락·혼합 방향성이 가장 대비되는 3명을 골라, 근거 발언과 함께 설명한 결과입니다. 익명 가명과 표본 수를 함께 표시합니다.</div>',
        unsafe_allow_html=True,
    )
    profiles = profiles if profiles is not None else _participant_profiles(repository, owner_id, source_id, limit=3)
    if not profiles:
        st.info("투자 관련 발언이 있는 참여자가 아직 없습니다. TXT를 업로드하면 이곳에 3인의 관점이 생성됩니다.")
    else:
        columns = st.columns(len(profiles))
        for column, profile in zip(columns, profiles):
            with column:
                st.markdown(_investor_profile_html(profile), unsafe_allow_html=True)
        if len(profiles) < 3:
            st.caption(f"현재 유효한 투자 참여자는 {len(profiles)}명입니다. 서로 다른 3인의 비교는 3명 이상 관측될 때 완성됩니다.")

    st.markdown(
        '<div class="disclaimer-card">이 위치와 철학 카드는 TXT의 투자 관련 발언 비중·최근 방향성 변화·도취/회의 단서를 합친 설명 가능한 심리 추정입니다. 실제 가격·거래량을 넣은 시장 국면 판정이나 매매 신호가 아닙니다.</div>',
        unsafe_allow_html=True,
    )
    return profiles


def _format_market_price(item: dict[str, Any]) -> str:
    latest = item.get("latest") or {}
    price = latest.get("price")
    if price is None:
        return "미관측"
    unit = str(item.get("unit", "pt"))
    try:
        number = float(price)
    except (TypeError, ValueError):
        return str(price)
    if unit == "원":
        return f"{number:,.1f}원"
    if unit == "%":
        return f"{number:,.2f}%"
    if unit == "지수":
        return f"{number:,.2f}"
    return f"{number:,.2f}pt"


def _format_market_delta(item: dict[str, Any]) -> str | None:
    latest = item.get("latest") or {}
    change_pct = latest.get("change_pct")
    if change_pct is None:
        return None
    try:
        return f"{float(change_pct):+.2f}%"
    except (TypeError, ValueError):
        return None


def _format_flow_amount(value: Any, unit: str) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "미관측"
    if "조원" in unit:
        return f"{number:+.3f}조"
    if "억원" in unit:
        return f"{number:+,.0f}억"
    return f"{number:+,.2f}"


def _render_intraday_flow(flow: dict[str, Any]) -> None:
    intraday_rows = list(flow.get("intraday_rows") or [])
    if not intraday_rows:
        return
    try:
        import pandas as pd

        frame = pd.DataFrame(intraday_rows)
        if "time" in frame.columns:
            frame["time"] = pd.to_datetime(frame["time"], errors="coerce")
            frame = frame.dropna(subset=["time"]).set_index("time").sort_index()
        chart_columns = [
            key
            for key in ("foreign", "institutions", "individuals")
            if key in frame.columns
        ]
        if chart_columns:
            st.markdown("**당일 시간별 순매수 흐름**")
            st.line_chart(frame[chart_columns], height=260)
        with st.expander("다음 금융 시간별 원자료 보기"):
            st.dataframe(frame.iloc[::-1], use_container_width=True)
    except ImportError:
        st.dataframe(intraday_rows, use_container_width=True)


def _render_market_snapshot() -> dict[str, Any] | None:
    """Render one-click Korean/US market context with per-source status."""

    st.markdown('<div class="section-label">국내·미국 시장 흐름 한 번에</div>', unsafe_allow_html=True)
    st.markdown(
        '<div class="flow-panel"><div class="flow-latest">코스피 수급 + 야간선물 참고 + 나스닥 선물·흐름 + 환율·변동성·금리</div><div class="flow-source">버튼을 눌렀을 때만 공개 읽기 전용 원자료를 요청합니다. 다음 금융은 시간별·일별·기관 세부·선물 수급을 우선 읽고, 미국·매크로 지표는 공개 차트 데이터를 함께 표시합니다. 데이터가 일부 중단되면 해당 항목만 실패로 표시합니다.</div></div>',
        unsafe_allow_html=True,
    )
    snapshot = st.session_state.get("market_snapshot")
    if not snapshot:
        if st.session_state.get("market_snapshot_error"):
            st.error(st.session_state["market_snapshot_error"])
        else:
            st.info("버튼 하나로 다음 금융 수급과 미국·매크로 흐름을 함께 가져옵니다.")
        return None

    summary = snapshot.get("summary") or {}
    st.caption(
        f"수집 완료 · 성공 {int(summary.get('ok', 0) or 0)}개 / 전체 {int(summary.get('total', 0) or 0)}개 · "
        f"실패 {int(summary.get('failed', 0) or 0)}개 · {snapshot.get('fetched_at_utc', '')} UTC"
    )
    for warning in summary.get("warnings") or []:
        st.warning(str(warning))

    items = snapshot.get("items") or {}
    flow = items.get("kospi_flow") or {}
    if flow.get("status") != "ok":
        st.error(f"코스피 수급: {flow.get('error', '원자료 미관측')}")
    else:
        rows = list(flow.get("rows") or [])
        latest = rows[-1] if rows else {}
        flow_unit = str(flow.get("unit", "원자료 단위"))
        source_url = html.escape(str(flow.get("source_url", "")))
        st.markdown(
            f'<div class="flow-panel"><div class="flow-latest">다음 금융 코스피 수급 · 최근 관측 {html.escape(str(latest.get("date", "미관측")))}</div><div class="flow-source">{html.escape(str(flow.get("source", "공개 데이터")))} · <a href="{source_url}" target="_blank">원본 열기</a><br>단위: {html.escape(flow_unit)} · 가져온 시각(UTC) {html.escape(str(flow.get("fetched_at_utc", "")))} · 당일 값은 잠정치일 수 있습니다.</div></div>',
            unsafe_allow_html=True,
        )
        latest_columns = st.columns(4)
        latest_labels = (
            ("외국인", "foreign"),
            ("기관", "institutions"),
            ("개인", "individuals"),
            ("연기금", "pension"),
        )
        for column, (label, key) in zip(latest_columns, latest_labels):
            if key in latest:
                column.metric(label, _format_flow_amount(latest.get(key), flow_unit))
            else:
                column.metric(label, "미관측")
        _render_intraday_flow(flow)
        detail_rows = list(flow.get("detail_rows") or [])
        if detail_rows:
            with st.expander("기관 세부 수급 · 금융투자·투신·연기금·사모 등"):
                try:
                    import pandas as pd

                    detail_frame = pd.DataFrame(detail_rows).set_index("date")
                    detail_frame = detail_frame.rename(
                        columns={
                            "financial_investment": "금융투자",
                            "investment_trust": "투신",
                            "private_fund": "사모",
                            "pension": "연기금",
                            "insurance": "보험",
                            "bank": "은행",
                            "national": "국가",
                        }
                    )
                    st.dataframe(detail_frame.iloc[::-1], use_container_width=True)
                except ImportError:
                    st.dataframe(detail_rows, use_container_width=True)
        else:
            st.caption("현재 다음 금융 응답에는 기관 세부 분류가 포함되지 않아 미관측으로 남겼습니다.")
        if flow.get("daily_error"):
            st.caption(f"일별 세부 수급 요청은 실패해 시간별 자료를 표시했습니다: {flow['daily_error']}")
        futures = flow.get("futures") or {}
        if futures.get("status") == "ok" and futures.get("rows"):
            with st.expander("코스피200 선물 수급"):
                try:
                    import pandas as pd

                    futures_frame = pd.DataFrame(futures.get("rows"))
                    futures_frame = futures_frame.rename(
                        columns={
                            "foreign": "외국인",
                            "institutions": "기관",
                            "individuals": "개인",
                            "financial_investment": "금융투자",
                            "investment_trust": "투신",
                            "insurance": "보험",
                            "bank": "은행",
                            "pension": "연기금",
                            "etc_investment": "기타금융",
                        }
                    )
                    st.dataframe(futures_frame.iloc[::-1], use_container_width=True)
                except ImportError:
                    st.dataframe(futures.get("rows"), use_container_width=True)
        else:
            st.caption("코스피 선물 수급은 다음 금융 원자료 응답에서 현재 미관측입니다.")
        if flow.get("fallback_warning"):
            st.warning(str(flow["fallback_warning"]))

    quote_keys = [key for key in items if key != "kospi_flow"]
    for category, title in (("국내", "국내·야간 참고"), ("미국", "미국 시장"), ("매크로", "추가로 넣은 흐름 참고 지표")):
        category_items = [
            items[key]
            for key in quote_keys
            if items[key].get("category") == category
        ]
        if not category_items:
            continue
        st.markdown(f"**{title}**")
        columns = st.columns(min(4, len(category_items)))
        for index, item in enumerate(category_items):
            column = columns[index % len(columns)]
            if item.get("status") != "ok":
                column.warning(f"{item.get('label', '지표')}: {item.get('error', '미관측')}")
                continue
            with column:
                label = str(item.get("label", "시장 지표"))
                column.metric(label, _format_market_price(item), _format_market_delta(item))
                if item.get("proxy"):
                    st.caption("※ 실제 야간선물 직접값이 아닌 KOSPI200 기준지수 대체 참고")
                elif item.get("reason"):
                    st.caption(str(item["reason"]))

    quote_items = [
        item
        for key, item in items.items()
        if key != "kospi_flow" and item.get("status") == "ok" and item.get("rows")
    ]
    if quote_items:
        try:
            import pandas as pd

            series: dict[str, Any] = {}
            for item in quote_items:
                rows = item.get("rows") or []
                values = [row for row in rows if row.get("price") is not None]
                if len(values) < 2:
                    continue
                first = float(values[0]["price"])
                if first == 0:
                    continue
                series[str(item.get("label", item.get("symbol", "지표")))] = {
                    str(row.get("timestamp")): (float(row["price"]) / first - 1) * 100
                    for row in values
                }
            if series:
                trend_frame = pd.DataFrame(series).sort_index().ffill()
                st.markdown("**최근 관측값 기준 상대 흐름 비교 · 첫 관측값 = 0%**")
                st.line_chart(trend_frame, height=300)
        except ImportError:
            pass

    status_rows = []
    for key, item in items.items():
        status_rows.append(
            {
                "항목": item.get("label", key),
                "상태": "정상" if item.get("status") == "ok" else "실패",
                "출처": item.get("source", "-"),
                "비고": item.get("warning") or item.get("error") or item.get("reason", ""),
            }
        )
    with st.expander("수집 항목·출처·실패 상태 확인"):
        st.dataframe(status_rows, use_container_width=True, hide_index=True)
    return snapshot


def _conversation_samples(
    repository: Any,
    owner_id: str,
    source_id: str | None,
) -> list[dict[str, Any]]:
    try:
        rows = repository.recent_analyses(
            owner_id,
            source_id,
            limit=5000,
            only_ambiguous=False,
        )
    except Exception:
        return []
    buckets: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        if not int(row.get("is_relevant", 0) or 0):
            continue
        stance = str(row.get("stance", "unknown"))
        bucket = buckets.setdefault(stance, [])
        if len(bucket) < 10:
            bucket.append(
                {
                    "date": str(row.get("event_at", ""))[:10],
                    "stance": stance,
                    "forecast": str(row.get("forecast", "unknown")),
                    "position": str(row.get("position", "unknown")),
                    "emotion": str(row.get("emotion", "unknown")),
                    "target": str(row.get("target", "general")),
                    "horizon": str(row.get("horizon", "unknown")),
                    "confidence": round(float(row.get("confidence", 0) or 0), 3),
                    "sarcasm_flag": bool(row.get("sarcasm_flag", 0)),
                    "text": str(row.get("text_redacted", ""))[:260],
                }
            )
    samples: list[dict[str, Any]] = []
    for stance in ("bullish", "euphoric", "bearish", "skeptical", "mixed", "neutral", "hope"):
        samples.extend(buckets.get(stance, []))
    return samples[:60]


def _conversation_timeline(
    repository: Any,
    owner_id: str,
    source_id: str | None,
    *,
    max_rows: int = 1600,
) -> list[dict[str, Any]]:
    """Build a chronological, redacted context sample for the AI pass.

    Newest-only samples were the largest accuracy gap with the reference
    ChatGPT analysis.  This keeps coverage across the whole period while
    reserving space for rows that contain a position/trade action or a
    directional change.
    """

    try:
        rows = list(
            repository.conversation_rows(
                owner_id,
                source_id,
                limit=None,
                relevant_only=True,
            )
        )
    except Exception:
        return []
    if not rows:
        return []

    selected: set[int] = set()
    if len(rows) <= max_rows:
        selected.update(range(len(rows)))
    else:
        # Uniform coverage prevents a large early upload from hiding the most
        # recent turn, while priority rows preserve actual position changes.
        uniform_budget = max(1, max_rows - min(250, max_rows // 4))
        for index in range(uniform_budget):
            selected.add(round(index * (len(rows) - 1) / max(1, uniform_budget - 1)))
        priority = [
            index
            for index, row in enumerate(rows)
            if str(row.get("position", "unknown")) != "unknown"
            or "trade_action" in str(row.get("expression_types", ""))
            or str(row.get("stance", "unknown")) in {"bullish", "bearish", "skeptical", "euphoric"}
        ]
        # Priority rows can still be numerous. Sample them across the whole
        # period instead of filling the remaining budget with the oldest rows.
        priority_budget = max_rows - len(selected)
        if len(priority) > priority_budget:
            priority = [
                priority[round(i * (len(priority) - 1) / max(1, priority_budget - 1))]
                for i in range(priority_budget)
            ]
        for index in priority:
            if len(selected) >= max_rows:
                break
            selected.add(index)
        if len(selected) > max_rows:
            selected = set(sorted(selected)[:max_rows])

    compact: list[dict[str, Any]] = []
    for index in sorted(selected):
        row = rows[index]
        compact.append(
            {
                "date_time": str(row.get("event_at", "")),
                "author": str(row.get("author_alias", "가명 참여자")),
                "text": str(row.get("text_redacted", ""))[:320],
                "forecast": str(row.get("forecast", "unknown")),
                "position": str(row.get("position", "unknown")),
                "stance": str(row.get("stance", "unknown")),
                "emotion": str(row.get("emotion", "unknown")),
                "confidence": round(float(row.get("confidence", 0) or 0), 3),
                "sarcasm_flag": bool(row.get("sarcasm_flag", 0)),
                "quote_flag": bool(row.get("is_quote", 0)),
            }
        )
    return compact


def _participant_transition_payload(
    timeline: list[dict[str, Any]],
    *,
    limit: int = 40,
) -> list[dict[str, Any]]:
    """Summarise same-participant directional changes from the timeline."""

    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in timeline:
        grouped[str(row.get("author", "가명 참여자"))].append(row)
    if len(timeline) < 2:
        return []
    observed_days = sorted({str(row.get("date_time", ""))[:10] for row in timeline})
    if len(observed_days) < 2:
        return []
    split_at = observed_days[len(observed_days) // 2]

    def direction(row: dict[str, Any]) -> str:
        position = str(row.get("position", "unknown"))
        stance = str(row.get("stance", "unknown"))
        if row.get("quote_flag") or row.get("sarcasm_flag") or stance == "mixed":
            return "미관측"
        if stance in {"bullish", "euphoric"} or (position == "long" and stance == "neutral"):
            return "상승·롱"
        if stance in {"bearish", "skeptical"} or (position == "short" and stance == "neutral"):
            return "하락·숏"
        if position == "flat" or stance == "hope":
            return "관망·희망"
        if stance == "mixed":
            return "혼합"
        return "미관측"

    output: list[dict[str, Any]] = []
    for alias, rows in grouped.items():
        before = [row for row in rows if str(row.get("date_time", ""))[:10] < split_at]
        after = [row for row in rows if str(row.get("date_time", ""))[:10] >= split_at]
        before_directional = [row for row in before if direction(row) not in {"미관측", "혼합"}]
        after_directional = [row for row in after if direction(row) not in {"미관측", "혼합"}]
        if not before_directional or not after_directional:
            continue
        first = before_directional[-1]
        latest = after_directional[-1]
        before_label = direction(first)
        after_label = direction(latest)
        if before_label == after_label:
            continue
        output.append(
            {
                "alias": alias,
                "before": before_label,
                "after": after_label,
                "change": f"{before_label} → {after_label}",
                "dates": [str(first.get("date_time", ""))[:10], str(latest.get("date_time", ""))[:10]],
                "evidence": [str(first.get("text", ""))[:180], str(latest.get("text", ""))[:180]],
                "confidence": round(
                    (float(first.get("confidence", 0) or 0) + float(latest.get("confidence", 0) or 0)) / 2,
                    3,
                ),
            }
        )
    return sorted(output, key=lambda row: (row["dates"][-1], row["alias"]), reverse=True)[:limit]


def _chatgpt_payload(
    overview: dict[str, Any],
    metrics: list[dict[str, Any]],
    profiles: list[dict[str, Any]],
    flow: dict[str, Any] | None,
    samples: list[dict[str, Any]],
    market_snapshot: dict[str, Any] | None = None,
    timeline: list[dict[str, Any]] | None = None,
    participant_transitions: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    profile_payload = []
    for profile in profiles:
        profile_payload.append(
            {
                "alias": str(profile.get("author_alias", "가명 참여자")),
                "role": str(profile.get("role", "observer")),
                "message_count": int(profile.get("message_count", 0) or 0),
                "direction_score": float(profile.get("direction_score", 0) or 0),
                "avg_confidence": float(profile.get("avg_confidence", 0) or 0),
                "stance_counts": profile.get("stance_counts", {}),
                "position_counts": profile.get("position_counts", {}),
                "emotion_counts": profile.get("emotion_counts", {}),
                "evidence": [
                    {
                        "date": str(item.get("event_at", ""))[:10],
                        "stance": str(item.get("stance", "unknown")),
                        "text": str(item.get("text", ""))[:260],
                    }
                    for item in (profile.get("evidence", []) or [])[:3]
                ],
            }
        )
    flow_payload = None
    if flow:
        flow_payload = {
            "source": flow.get("source"),
            "unit": flow.get("unit"),
            "latest": (flow.get("rows") or [])[-1:],
            "rows": (flow.get("rows") or [])[-20:],
            "provisional": bool(flow.get("provisional", True)),
        }
    market_payload = None
    if market_snapshot:
        market_items = {}
        for key, item in (market_snapshot.get("items") or {}).items():
            market_items[key] = {
                "label": item.get("label"),
                "status": item.get("status"),
                "source": item.get("source"),
                "latest": item.get("latest"),
                "warning": item.get("warning") or item.get("fallback_warning"),
                "error": item.get("error"),
                "rows": (item.get("rows") or [])[-20:],
                "intraday_rows": (item.get("intraday_rows") or [])[-60:],
                "detail_rows": (item.get("detail_rows") or [])[-30:],
                "unit": item.get("unit"),
                "futures": {
                    "unit": item["futures"].get("unit"),
                    "source": item["futures"].get("source"),
                    "rows": (item["futures"].get("rows") or [])[-20:],
                } if item.get("futures") else None,
            }
        market_payload = {
            "fetched_at_utc": market_snapshot.get("fetched_at_utc"),
            "summary": market_snapshot.get("summary"),
            "items": market_items,
        }
    return {
        "scope": "선택한 표본의 전체 대화 집계와 시간순 가명화 맥락",
        "analysis_contract": {
            "primary_question": "최근 심리가 이전 심리에서 어떻게 바뀌었는가",
            "separate_forecast_from_position": True,
            "separate_psychological_opportunity_from_technical_confirmation": True,
            "timeline_is_redacted": True,
        },
        "overview": overview,
        "daily_metrics": metrics,
        "three_perspectives": profile_payload,
        "participant_transitions": participant_transitions or [],
        "chronological_timeline": timeline or [],
        "redacted_representative_samples": samples,
        "kospi_flow": flow_payload,
        "market_snapshot": market_payload,
    }


def _rules_conversation_brief(
    overview: dict[str, Any],
    metrics: list[dict[str, Any]],
    profiles: list[dict[str, Any]],
    flow: dict[str, Any] | None,
    market_snapshot: dict[str, Any] | None = None,
) -> str:
    stage = infer_kostolany_stage(metrics)
    state = infer_intersection_state(stage)
    stance_totals: dict[str, int] = {}
    for row in metrics:
        for stance in ("bearish", "skeptical", "neutral", "bullish", "euphoric", "mixed", "hope"):
            stance_totals[stance] = stance_totals.get(stance, 0) + int(row.get(stance, 0) or 0)
    labels = {"bullish": "상승", "euphoric": "도취", "bearish": "하락", "skeptical": "회의", "mixed": "혼합", "neutral": "중립", "hope": "희망"}
    top_stances = sorted(stance_totals.items(), key=lambda item: item[1], reverse=True)[:3]
    lines = [
        f"전체 {int(overview.get('messages', 0)):,}건 중 투자 관련 표본은 {int(overview.get('relevant', 0)):,}건이며, 현재 통합 코드는 **{state['code']} · {state['label']}**입니다.",
    ]
    if any(value for _, value in top_stances):
        trend_text = ", ".join(f"{labels[key]} {value:,}건" for key, value in top_stances if value)
        lines.append(f"주요 분류는 {trend_text}입니다.")
    if profiles:
        lines.append("대표 관점은 " + " / ".join(
            f"{str(profile.get('author_alias', '가명'))}({str(profile.get('role', 'observer'))}, {int(profile.get('message_count', 0) or 0):,}건)"
            for profile in profiles
        ) + "입니다.")
    if flow and flow.get("rows"):
        latest = flow["rows"][-1]
        unit = str(flow.get("unit") or "")
        foreign, institutions, individuals = (
            _format_flow_amount(latest.get(key), unit)
            for key in ("foreign", "institutions", "individuals")
        )
        lines.append(
            f"코스피 순매수({str(latest.get('date', ''))[:10]})는 외국인 {foreign}, 기관 {institutions}, 개인 {individuals}입니다."
        )
    else:
        lines.append("코스피 수급은 아직 가져오지 않았으므로 대화 심리와의 일치 여부는 판단하지 않았습니다.")
    if market_snapshot:
        market_items = market_snapshot.get("items") or {}
        market_lines = []
        for key in ("kospi_night", "nasdaq_futures", "nasdaq_flow", "usd_krw", "vix", "us10y"):
            item = market_items.get(key) or {}
            latest = item.get("latest") or {}
            if item.get("status") != "ok" or latest.get("price") is None:
                continue
            change_pct = latest.get("change_pct")
            change_text = f" ({float(change_pct):+.2f}%)" if change_pct is not None else ""
            market_lines.append(f"{item.get('label', key)} {_format_market_price(item)}{change_text}")
        if market_lines:
            lines.append("함께 가져온 시장 참고값은 " + ", ".join(market_lines) + "입니다. 대화 심리와의 동시 움직임을 확인하되, 인과관계나 매매 신호로 해석하지 않습니다.")
    lines.append("확인할 핵심은 방향성 발언이 실제 수급과 며칠 연속 일치하는지, 그리고 비꼼·혼합 발언을 제외해도 같은 결론이 유지되는지입니다.")
    return "\n\n".join(lines)


def _render_chatgpt_briefing(
    repository: Any,
    owner_id: str,
    source_id: str | None,
    overview: dict[str, Any],
    metrics: list[dict[str, Any]],
    profiles: list[dict[str, Any]],
    flow: dict[str, Any] | None,
    market_snapshot: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    st.subheader("대화 브리핑")
    with st.expander("무료 규칙 분석 요약"):
        st.markdown(_rules_conversation_brief(overview, metrics, profiles, flow, market_snapshot))
    model = _ai_model()
    api_key = str(_secret("OPENAI_API_KEY", "") or "")
    st.caption(f"정밀 모델 {model} · 시간순 발언 표본과 참여자 전환을 공개 시장 자료와 대조합니다.")
    if not metrics or not api_key:
        st.caption("규칙 분석 사용 중 · 정밀 분석은 분류 표본과 서버 API 연결이 필요합니다.")
        return None
    consent = st.checkbox(
        "마스킹한 발언 표본과 집계를 OpenAI API로 보내는 데 동의합니다. API 사용료가 발생할 수 있습니다.",
        key="chatgpt_summary_consent",
    )
    monthly_limit = int(_secret("AI_MONTHLY_LIMIT", 100) or 100)
    usage = repository.get_ai_usage(owner_id, month_key())
    st.caption(f"이번 달 AI 요청 {int(usage.get('calls', 0) or 0)} / {monthly_limit}회")
    context_key = hashlib.sha256(
        json.dumps(
            [owner_id, source_id, model, overview, metrics, (market_snapshot or {}).get("fetched_at_utc")],
            sort_keys=True,
            default=str,
        ).encode()
    ).hexdigest()
    if st.button(
        "GPT 정밀 분석 실행",
        key="generate_chatgpt_summary",
        type="primary",
        use_container_width=True,
    ):
        if not consent:
            st.warning("먼저 외부 전송 동의를 선택해 주세요.")
        elif int(usage.get("calls", 0) or 0) >= monthly_limit:
            st.error("이번 달 AI 호출 상한에 도달했습니다.")
        else:
            analyzer = OptionalAIAnalyzer(
                api_key,
                model=model,
                monthly_limit=monthly_limit,
            )
            if not analyzer.available:
                st.warning("AI 연결을 시작할 수 없습니다. 규칙 분석 요약을 이용할 수 있습니다.")
            else:
                timeline = _conversation_timeline(repository, owner_id, source_id)
                transitions = _participant_transition_payload(timeline)
                payload = _chatgpt_payload(
                    overview,
                    metrics,
                    profiles,
                    flow,
                    _conversation_samples(repository, owner_id, source_id),
                    market_snapshot,
                    timeline=timeline,
                    participant_transitions=transitions,
                )
                try:
                    with st.spinner("시간순 대화·참여자 전환·시장 흐름을 ChatGPT가 대조하는 중입니다..."):
                        analysis = analyzer.analyze_conversation(payload)
                    repository.increment_ai_usage(owner_id, month_key())
                    st.session_state["chatgpt_analysis"] = analysis
                    st.session_state["chatgpt_analysis_context"] = context_key
                except RuntimeError as exc:
                    st.error(str(exc))
                except Exception as exc:
                    status = getattr(exc, "status_code", None)
                    suffix = f" (HTTP {status})" if isinstance(status, int) else ""
                    st.error(f"정밀 분석 요청을 완료하지 못했습니다{suffix}. 규칙 분석을 표시합니다.")
    analysis = st.session_state.get("chatgpt_analysis")
    if not consent or st.session_state.get("chatgpt_analysis_context") != context_key:
        analysis = None
    if isinstance(analysis, dict) and analysis.get("markdown"):
        st.markdown("### ChatGPT 생성 글")
        st.markdown(str(analysis["markdown"]))
        transitions = analysis.get("participant_transitions") or []
        if transitions:
            with st.expander("ChatGPT가 확인한 동일 참여자 전환", expanded=False):
                st.dataframe(transitions, use_container_width=True, hide_index=True)
    return analysis if isinstance(analysis, dict) else None


def _page_header(eyebrow: str, title: str, subtitle: str) -> None:
    st.markdown(
        f"""
        <div class="eyebrow">{eyebrow}</div>
        <div class="page-title">{title}</div>
        <div class="page-subtitle">{subtitle}</div>
        """,
        unsafe_allow_html=True,
    )


def _ingest_uploaded(
    repository: Any,
    owner_id: str,
    source: dict[str, Any],
    uploaded: Any,
    *,
    store_original: bool,
) -> None:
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
        f"처리 {result.total_rows:,}건 · 신규 저장 {result.inserted_rows:,}건 · "
        f"중복 또는 기존 범위 {result.skipped_rows:,}건"
    )
    if isinstance(repository, GoogleSheetsRepository) and repository.last_error:
        st.warning(repository.last_error)


def _quick_source_form(repository: Any, owner_id: str, *, key_prefix: str) -> None:
    with st.form(f"{key_prefix}_source_form"):
        name = st.text_input(
            "표본 이름",
            placeholder="예: 곱버스·인버스방",
            key=f"{key_prefix}_source_name",
        )
        left, right = st.columns(2)
        with left:
            source_kind = st.selectbox(
                "분석 집단",
                ["open_chat", "contact"],
                format_func=lambda value: "오픈채팅" if value == "open_chat" else "지인",
                key=f"{key_prefix}_source_kind",
            )
        with right:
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
                key=f"{key_prefix}_group_kind",
            )
        consent = st.checkbox(
            "투자 관련 발언만 분석하며, 지인 표본은 당사자 동의를 확인했습니다.",
            value=source_kind == "open_chat",
            key=f"{key_prefix}_consent",
        )
        submitted = st.form_submit_button("표본 만들고 계속하기", type="primary")
    if submitted:
        if not name.strip():
            st.error("표본 이름을 입력하세요.")
            return
        if source_kind == "contact" and not consent:
            st.error("지인 분석은 동의 확인이 필요합니다.")
            return
        repository.ensure_source(
            owner_id,
            name.strip(),
            source_kind,
            group_kind,
            consent_confirmed=consent,
        )
        st.success("표본을 만들었습니다. 이제 TXT 파일을 올려 주세요.")
        st.rerun()


def _render_upload_dropzone(
    repository: Any,
    owner_id: str,
    *,
    key_prefix: str,
    compact: bool = False,
) -> None:
    sources = _sources(repository, owner_id)
    st.markdown(
        """
        <div class="upload-card">
            <h3>대화 파일을 끌어다 놓으세요</h3>
            <p>카카오톡 TXT 내보내기 파일을 올리면 새 메시지만 누적하고 심리를 자동 분류합니다.</p>
            <div class="upload-hint">↳ 같은 파일을 다시 올려도 중복 저장하지 않습니다 · 원문은 기본 저장하지 않습니다</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    uploaded = st.file_uploader(
        "카카오톡 TXT 파일을 여기로 드래그하거나 클릭해 선택",
        type=["txt"],
        key=f"{key_prefix}_file",
        help="카카오톡 대화방에서 내보낸 .txt 파일을 사용하세요.",
        disabled=not sources,
    )
    if not sources:
        st.info("먼저 분석할 표본을 하나 만들면 바로 업로드할 수 있습니다.")
        with st.expander("첫 표본 만들기", expanded=True):
            _quick_source_form(repository, owner_id, key_prefix=key_prefix)
        return

    options = {
        f"{source['name']} · {source['source_kind']} · {source['group_kind']}": source
        for source in sources
    }
    selector_col, privacy_col = st.columns([1.4, 1])
    with selector_col:
        selected = st.selectbox(
            "저장할 표본",
            list(options),
            key=f"{key_prefix}_source",
            label_visibility="collapsed" if compact else "visible",
        )
    with privacy_col:
        store_original = st.checkbox(
            "원문 저장 허용",
            value=False,
            key=f"{key_prefix}_raw",
            help="기본값은 원문 대신 가명과 개인정보 마스킹 문장만 저장합니다.",
        )
    if uploaded:
        st.caption(f"선택됨: {uploaded.name} · {uploaded.size / 1024:.1f} KB")
        if st.button(
            "분석 시작 · 누적 저장",
            key=f"{key_prefix}_process",
            type="primary",
            use_container_width=True,
        ):
            _ingest_uploaded(
                repository,
                owner_id,
                options[selected],
                uploaded,
                store_original=store_original,
            )


def render_dashboard(repository: Any, owner_id: str) -> None:
    _page_header(
        "MARKET PSYCHOLOGY LAB",
        "시장심리 대시보드",
        "채팅방 심리와 코스피 가격·수급을 함께 확인하세요.",
    )
    render_fusion_inputs(repository, owner_id)
    source_id = _source_selector(repository, owner_id, key="dashboard_source")
    fusion_slot = st.container()
    summary_slot = st.container()
    chart_slot = st.container()
    st.markdown('<div class="section-label">표본 구성</div>', unsafe_allow_html=True)
    overview = repository.overview(owner_id, source_id)
    metric_cards = (
        ("메시지", f"{overview['messages']:,}"),
        ("투자 관련 표본", f"{overview['relevant']:,}"),
        ("투자 관련률", _fmt_pct(overview["classification_rate"])),
        ("방향성 확실 발언", f"{overview['directional']:,}"),
        ("참여자", f"{overview['participants']:,}"),
        ("비꼼 의심", f"{overview['sarcasm_suspected']:,}"),
    )
    for start in (0, 3):
        cols = st.columns(3)
        for column, (label, value) in zip(cols, metric_cards[start : start + 3]):
            column.metric(label, value)

    metrics = repository.daily_metrics(owner_id, source_id)
    profiles = _participant_profiles(repository, owner_id, source_id, limit=3)
    with st.expander("시장 흐름 · 코스피 수급 · 나스닥"):
        market_snapshot = _render_market_snapshot()
    with fusion_slot:
        if market_snapshot:
            chat_history, _ = _dashboard_theory_history(
                repository, owner_id, source_id, metrics, infer_kostolany_stage(metrics),
            )
            now = datetime.now(KST)
            trail = []
            for point in chat_history[-12:]:
                when = observed_at(point["day"])
                if when and len(point["day"]) == 10:
                    when = when.replace(hour=23, minute=59, second=59)
                if when and when < now:
                    trail.append(assess_market_chat(point, market_snapshot, when))
            current = assess_market_chat(chat_history[-1] if chat_history else {}, market_snapshot, now, live=True)
            render_fusion_result(current, trail, observed_at(market_snapshot.get("fetched_at_utc")))
        else:
            st.info("위 버튼을 누르면 채팅 표본과 시장 자료의 통합 점수, 대응 기준이 여기에 표시됩니다.")
    flow = ((market_snapshot or {}).get("items") or {}).get("kospi_flow") if market_snapshot else None
    ai_analysis = _render_chatgpt_briefing(
        repository,
        owner_id,
        source_id,
        overview,
        metrics,
        profiles,
        flow,
        market_snapshot,
    )
    _render_investor_briefing(
        repository,
        owner_id,
        source_id,
        metrics,
        profiles=profiles,
        ai_analysis=ai_analysis,
        summary_slot=summary_slot,
        chart_slot=chart_slot,
    )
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
        if len(chart) == 1:
            st.bar_chart(chart[chart_columns].iloc[0].rename("발언 수"), height=230)
        else:
            st.line_chart(chart[chart_columns], height=300)
        with st.expander("집계표 보기"):
            st.dataframe(chart, use_container_width=True)
    except ImportError:
        st.dataframe(metrics, use_container_width=True)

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
    _page_header(
        "INGEST & ANALYZE",
        "TXT 업로드",
        "파일 하나를 끌어다 놓으면 중복을 정리하고 누적 분석을 시작합니다.",
    )
    _render_upload_dropzone(repository, owner_id, key_prefix="upload_page")

    st.divider()
    st.markdown('<div class="section-label">지인 발언 직접 입력</div>', unsafe_allow_html=True)
    sources = _sources(repository, owner_id)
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
    _page_header(
        "REVIEW & REFINE",
        "발언 검토",
        "애매한 표현과 비꼼 의심 발언만 골라 AI 재분석 또는 수동 정정합니다.",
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
    model = _ai_model()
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
    _page_header(
        "PARTICIPANT TRACKING",
        "참여자 심리 변화",
        "가명 참여자의 재관측률과 양방향 전환율을 기간별로 비교합니다.",
    )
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


def _list_uploads_compat(repository: Any, owner_id: str) -> list[dict[str, Any]]:
    """Return upload history even when a hot-reloaded repository is stale."""
    try:
        return list(repository.list_uploads(owner_id))
    except AttributeError:
        tables = repository.all_rows(owner_id)
        sources = {
            str(row.get("id")): row for row in tables.get("sources", [])
        }
        linked_counts: dict[str, int] = {}
        for row in tables.get("messages", []):
            upload_id = str(row.get("upload_id") or "")
            if upload_id:
                linked_counts[upload_id] = linked_counts.get(upload_id, 0) + 1
        result: list[dict[str, Any]] = []
        for row in tables.get("uploads", []):
            item = dict(row)
            source = sources.get(str(item.get("source_id")), {})
            item["source_name"] = source.get("name")
            item["source_kind"] = source.get("source_kind")
            item["group_kind"] = source.get("group_kind")
            item["linked_message_count"] = linked_counts.get(
                str(item.get("id")), 0
            )
            result.append(item)
        return sorted(
            result,
            key=lambda row: str(row.get("created_at") or ""),
            reverse=True,
        )


def _list_deletion_logs_compat(
    repository: Any, owner_id: str, limit: int = 50
) -> list[dict[str, Any]]:
    """Read deletion history from older cached repository objects safely."""
    try:
        return list(repository.list_deletion_logs(owner_id, limit=limit))
    except AttributeError:
        tables = repository.all_rows(owner_id)
        rows = list(tables.get("deletion_log", []))
        rows.sort(
            key=lambda row: str(row.get("requested_at") or ""),
            reverse=True,
        )
        return rows[:limit]


def _render_storage_management(repository: Any, owner_id: str) -> None:
    st.subheader("저장 목록")
    st.caption(
        "저장일은 앱에 처음 기록된 날짜이고, 대화 기간은 TXT 안의 발언 날짜입니다. "
        "삭제 전 대상과 건수를 먼저 확인합니다."
    )
    uploads = _list_uploads_compat(repository, owner_id)
    if uploads:
        upload_view = [
            {
                "저장일": _fmt_saved_at(row.get("created_at")),
                "대화 기간": _fmt_chat_range(row),
                "채팅방": row.get("source_name") or row.get("source_id", "-"),
                "파일": row.get("file_name", "-"),
                "신규": int(row.get("inserted_rows") or 0),
                "중복": int(row.get("skipped_rows") or 0),
                "현재 연결": int(row.get("linked_message_count") or 0),
                "원문": "저장" if int(row.get("store_original") or 0) else "미저장",
            }
            for row in uploads
        ]
        st.dataframe(upload_view, use_container_width=True, hide_index=True)
        if any(
            int(row.get("inserted_rows") or 0)
            > int(row.get("linked_message_count") or 0)
            for row in uploads
        ):
            st.info(
                "이전에 저장된 일부 데이터는 업로드 ID 연결 전 데이터입니다. "
                "그 데이터는 저장일 또는 대화일 기준 삭제를 사용하세요."
            )
    else:
        st.info("아직 저장된 업로드 기록이 없습니다.")

    with st.expander("기간별 데이터 삭제", expanded=False):
        sources = repository.list_sources(owner_id)
        source_options = {"전체 채팅방": None}
        source_options.update(
            {
                f"{source['name']} | {source['group_kind']}": source["id"]
                for source in sources
            }
        )
        source_label = st.selectbox(
            "대상 채팅방",
            list(source_options),
            key="retention_source",
        )
        criterion_label = st.radio(
            "삭제 기준",
            ["업로드 하나", "저장일", "대화 발생일"],
            horizontal=True,
            key="retention_criterion",
        )
        criterion = {
            "업로드 하나": "upload",
            "저장일": "stored",
            "대화 발생일": "event",
        }[criterion_label]
        selected_upload_id: str | None = None
        start_date: date | None = None
        end_date: date | None = None
        if criterion == "upload":
            upload_options = {
                f"{_fmt_saved_at(row.get('created_at'))} · "
                f"{row.get('source_name') or row.get('source_id', '-')} · "
                f"신규 {int(row.get('inserted_rows') or 0):,}건": row["id"]
                for row in uploads
            }
            if upload_options:
                upload_label = st.selectbox(
                    "삭제할 업로드",
                    list(upload_options),
                    key="retention_upload",
                )
                selected_upload_id = upload_options[upload_label]
            else:
                st.info("삭제할 업로드가 없습니다.")
        else:
            selected_dates = st.date_input(
                "날짜 범위",
                value=(date.today() - timedelta(days=30), date.today()),
                key="retention_dates",
            )
            if isinstance(selected_dates, (tuple, list)) and len(selected_dates) == 2:
                start_date, end_date = selected_dates
            elif selected_dates:
                start_date = end_date = selected_dates

        if st.button("삭제 대상 미리보기", key="retention_preview"):
            try:
                plan = repository.preview_delete(
                    owner_id,
                    criterion=criterion,
                    start_date=start_date.isoformat() if start_date else None,
                    end_date=end_date.isoformat() if end_date else None,
                    source_id=source_options[source_label],
                    upload_id=selected_upload_id,
                )
                st.session_state["retention_delete_plan"] = plan
            except Exception as exc:
                st.error(f"삭제 대상 계산 실패: {exc}")

        plan = st.session_state.get("retention_delete_plan")
        if plan:
            st.warning(
                f"삭제 대상: 메시지 {int(plan['message_count']):,}건 · "
                f"분석 {int(plan['analysis_count']):,}건 · "
                f"정정 이력 {int(plan['correction_count']):,}건 · "
                f"업로드 기록 {int(plan['upload_count']):,}건"
            )
            remove_upload_logs = st.checkbox(
                "업로드 이력도 Google Sheets에서 완전히 삭제",
                value=False,
                key="retention_remove_upload_logs",
            )
            confirm = st.checkbox(
                "위 데이터를 영구 삭제하는 것을 이해했습니다.",
                key="retention_confirm",
            )
            confirm_text = st.text_input(
                "확인을 위해 '영구 삭제'를 입력하세요",
                key="retention_confirm_text",
            )
            if st.button(
                "선택 데이터 영구 삭제",
                type="primary",
                disabled=not (confirm and confirm_text.strip() == "영구 삭제"),
                key="retention_delete",
            ):
                try:
                    result = repository.delete_by_plan(
                        owner_id,
                        plan,
                        remove_upload_logs=remove_upload_logs,
                    )
                    st.session_state.pop("retention_delete_plan", None)
                    st.success(
                        f"삭제 완료: 메시지 {int(result['message_count']):,}건, "
                        f"분석 {int(result['analysis_count']):,}건"
                    )
                    st.rerun()
                except Exception as exc:
                    st.error(f"삭제 실패: {exc}")

    logs = _list_deletion_logs_compat(repository, owner_id, limit=20)
    if logs:
        with st.expander("최근 삭제 이력"):
            st.dataframe(
                [
                    {
                        "삭제 시각": _fmt_saved_at(row.get("requested_at")),
                        "기준": row.get("criterion", "-"),
                        "메시지": int(row.get("message_count") or 0),
                        "분석": int(row.get("analysis_count") or 0),
                        "상태": row.get("status", "-"),
                    }
                    for row in logs
                ],
                use_container_width=True,
                hide_index=True,
            )


def render_data(repository: Any, owner_id: str) -> None:
    _page_header(
        "BACKUP & RESTORE",
        "데이터 관리",
        "원격 저장 상태를 확인하고 JSON·CSV 백업 또는 복구를 실행합니다.",
    )
    _backend_status(repository)
    overview = repository.overview(owner_id)
    st.write(
        f"현재 {overview['messages']:,}건의 메시지와 {overview['participants']:,}명의 "
        "가명 참여자를 보관하고 있습니다."
    )
    _render_storage_management(repository, owner_id)
    st.divider()
    st.subheader("백업·복구")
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
            repository.refresh_rules(owner_id)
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
        repository.refresh_rules(owner_id)
        st.success("동기화를 재시도했습니다.")
        if repository.last_error:
            st.warning(repository.last_error)


def render_guide(repository: Any, owner_id: str) -> None:
    _page_header(
        "HOW TO USE",
        "사용법·투자 활용",
        "채팅 심리와 공개 수급을 한쪽 결론이 아니라 검증 가능한 가설로 사용하는 방법입니다.",
    )
    st.markdown(
        """
        <div class="guide-hero">
          <h3>이 앱은 매수·매도 신호가 아니라 ‘심리와 수급의 교차검증판’입니다.</h3>
          <p>대화가 어느 쪽으로 기울었는지, 그 기울기가 며칠 이어졌는지, 실제 공개 수급과 함께 움직였는지를 분리해서 봅니다. 한 번의 코드보다 표본 수·확실성·반대 근거를 먼저 확인하세요.</p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    st.markdown('<div class="section-label">1. 처음 사용할 때</div>', unsafe_allow_html=True)
    st.markdown(
        """
        <div class="guide-grid">
          <article class="guide-card">
            <div class="guide-number">Step 01</div>
            <h4>방을 먼저 분리합니다</h4>
            <p>롱방·숏방·일반방·종목방을 한 표본에 섞지 마세요. 같은 사람의 말도 방의 목적에 따라 편향이 달라집니다.</p>
          </article>
          <article class="guide-card">
            <div class="guide-number">Step 02</div>
            <h4>TXT는 기간별로 누적합니다</h4>
            <p>카카오톡 전체 내보내기를 다시 올려도 기존 메시지는 중복 저장하지 않습니다. 같은 시각의 실제 반복 발언은 별도로 보존합니다.</p>
          </article>
          <article class="guide-card">
            <div class="guide-number">Step 03</div>
            <h4>현재 코드보다 표본을 봅니다</h4>
            <p>A1·A2 같은 코드는 대화 집계를 설명하기 위한 보조 코드입니다. 분류 표본이 적거나 확실성이 낮으면 관망으로 해석하세요.</p>
          </article>
          <article class="guide-card">
            <div class="guide-number">Step 04</div>
            <h4>원클릭 수급을 마지막에 누릅니다</h4>
            <p>채팅 심리를 먼저 읽고, 코스피 수급·선물·나스닥·환율·VIX를 가져와 같은 방향인지 다른 방향인지 비교합니다.</p>
          </article>
        </div>
        """,
        unsafe_allow_html=True,
    )

    st.markdown('<div class="section-label">2. 장전 10분 점검 루틴</div>', unsafe_allow_html=True)
    st.markdown(
        """
        <div class="routine-grid">
          <div class="routine-step"><strong>① 밤사이 환경</strong><span>나스닥100 선물·S&P500 선물·원/달러·VIX·미국 10년물을 먼저 봅니다.</span></div>
          <div class="routine-step"><strong>② 국내 수급</strong><span>코스피 외국인·기관·개인과 기관 세부, 코스피200 선물 누적을 확인합니다.</span></div>
          <div class="routine-step"><strong>③ 대화와 비교</strong><span>대화의 A/T/H 위치가 수급과 같은 방향인지, 서로 경고하는지 기록합니다.</span></div>
          <div class="routine-step"><strong>④ 행동 기준</strong><span>확인·축소·대기 세 시나리오와 손실 제한 기준을 미리 정한 뒤 판단합니다.</span></div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    st.markdown('<div class="section-label">3. 대시보드 읽는 순서</div>', unsafe_allow_html=True)
    st.markdown(
        """
        <table class="guide-table">
          <thead><tr><th>순서</th><th>화면</th><th>읽을 질문</th><th>다음 행동</th></tr></thead>
          <tbody>
            <tr><td>1</td><td>현재 통합 코드</td><td>세 관점의 공통 신호인가, 표본 부족인가?</td><td>확실성·분류 표본을 확인</td></tr>
            <tr><td>2</td><td>코스톨라니 달걀</td><td>심리가 축적·확산·과열·투매 중 어디로 이동하는가?</td><td>최근 점과 과거 점의 방향을 비교</td></tr>
            <tr><td>3</td><td>템플턴 곡선</td><td>회의에서 낙관으로 넘어가는가, 이미 도취인가?</td><td>추격 여부와 반대 시나리오를 점검</td></tr>
            <tr><td>4</td><td>하워드 막스 진자</td><td>위험선호가 가격보다 앞서거나 뒤처지는가?</td><td>포지션 크기와 실패 시 대응을 설계</td></tr>
            <tr><td>5</td><td>시장 흐름</td><td>채팅 심리와 실제 수급이 며칠 연속 일치하는가?</td><td>하루 수치만으로 결론 내리지 않기</td></tr>
          </tbody>
        </table>
        """,
        unsafe_allow_html=True,
    )

    st.markdown('<div class="section-label">4. 코드 빠른 해석</div>', unsafe_allow_html=True)
    st.markdown(
        """
        <table class="guide-table">
          <thead><tr><th>축</th><th>코드</th><th>뜻</th><th>주의할 점</th></tr></thead>
          <tbody>
            <tr><td>코스톨라니</td><td>A1·A2</td><td>초기 기대·상승 확산</td><td>상승 가능성과 확신은 다릅니다.</td></tr>
            <tr><td>코스톨라니</td><td>A3·B1~B3</td><td>과열·조정·하락 확산</td><td>공포 또는 탐욕이 실제 훼손인지 분리합니다.</td></tr>
            <tr><td>템플턴</td><td>T0~T3</td><td>비관 → 회의 → 낙관 → 도취</td><td>도취일수록 기대가 가격에 반영됐는지 확인합니다.</td></tr>
            <tr><td>하워드 막스</td><td>H-·H0·H+</td><td>위험회피·중립·위험선호</td><td>위험선호가 높아도 손실 가능성은 사라지지 않습니다.</td></tr>
          </tbody>
        </table>
        """,
        unsafe_allow_html=True,
    )

    st.markdown(
        """
        <div class="guide-warning"><b>반드시 지킬 원칙</b><br>
        표본이 적은 날, 비꼼 의심 발언이 많은 날, 장중 잠정 수급만 있는 날에는 결론의 확실성을 낮춰 보세요. 무료 공개 코스피200 값은 실제 KRX 야간선물 체결값이 아닌 대체 참고값이며, 이 앱은 자동주문·개인 맞춤 투자자문을 제공하지 않습니다.</div>
        """,
        unsafe_allow_html=True,
    )
    with st.expander("추천 기록 양식", expanded=False):
        st.markdown(
            """
            **오늘의 가설**: 채팅 심리 / 국내 수급 / 밤사이 해외 흐름이 같은 방향인가?

            **반대 근거**: 외국인·기관·선물 중 어느 항목이 반대인가? 표본의 비꼼·혼합 발언을 제외해도 같은가?

            **행동 기준**: 확인되면 무엇을 할지, 틀리면 어디서 줄일지, 아무것도 하지 않을 조건은 무엇인지 먼저 적습니다.
            """
        )


def render_settings(repository: Any, owner_id: str) -> None:
    _page_header(
        "PRIVACY & SYSTEM",
        "환경설정",
        "저장 정책, 연결 상태, AI 사용 여부를 확인합니다.",
    )
    _backend_status(repository)
    st.write(f"현재 작업자 식별자: {owner_id}")
    sheets_id_present = bool(str(_secret("GOOGLE_SHEETS_ID", "") or "").strip())
    service_account_present = bool(_credentials())
    if sheets_id_present and service_account_present and not isinstance(repository, GoogleSheetsRepository):
        if st.button("Google Sheets 연결 다시 시도"):
            st.session_state["retry_sheets_connection"] = True
            st.rerun()
    if not sheets_id_present or not service_account_present:
        missing = []
        if not sheets_id_present:
            missing.append("GOOGLE_SHEETS_ID")
        if not service_account_present:
            missing.append("gcp_service_account 또는 GOOGLE_SERVICE_ACCOUNT_JSON")
        st.warning(
            "Google Sheets가 연결되지 않은 이유: Streamlit Secrets에 "
            f"{', '.join(missing)}가 없어 로컬 SQLite 모드로 동작 중입니다. "
            "키 값 자체는 앱 화면에 표시하거나 저장하지 않습니다."
        )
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
            "rules_engine": ANALYZER_VERSION,
            "ai_configured": bool(_secret("OPENAI_API_KEY")),
            "ai_model": _ai_model(),
            "ai_monthly_limit": int(_secret("AI_MONTHLY_LIMIT", 100)),
            "google_sheets_configured": isinstance(repository, GoogleSheetsRepository),
            "google_sheets_id_present": sheets_id_present,
            "service_account_present": service_account_present,
            "local_db": str(_secret("LOCAL_DB_PATH", "data/market_psychology.db")),
        }
    )


def main() -> None:
    repository, owner_id = _get_context()
    st.sidebar.markdown(
        """
        <div class="brand-lockup">
            <div class="brand-mark">◒</div>
            <div class="brand-name">Market Psychology Lab</div>
            <div class="brand-sub">대화 기반 시장심리 분석</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    page_key = st.sidebar.radio(
        "메뉴",
        list(PAGE_LABELS),
        format_func=lambda key: PAGE_LABELS[key],
        label_visibility="collapsed",
    )
    page = PAGE_LABELS[page_key]
    backend_label = (
        "Google Sheets 연결됨"
        if isinstance(repository, GoogleSheetsRepository)
        else "로컬 캐시 모드"
    )
    st.sidebar.markdown(
        f'<div class="side-note"><b>저장 상태</b><br>{backend_label}<br><span style="color:#a9c1d8">원문은 기본 저장하지 않음</span></div>',
        unsafe_allow_html=True,
    )
    if page == "종합 대시보드":
        render_dashboard(repository, owner_id)
    elif page == "오픈채팅 분석":
        _page_header(
            "OPEN CHAT ANALYTICS",
            "오픈채팅 분석",
            "롱·숏·일반·종목방을 분리해 대화의 방향성과 온도를 비교합니다.",
        )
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
        _page_header(
            "CONTACT SENTIMENT",
            "지인 투자심리",
            "동의한 투자 관련 발언만 가명으로 분석하고 사적 대화는 저장하지 않습니다.",
        )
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
    elif page == "사용법·투자 활용":
        render_guide(repository, owner_id)
    else:
        render_settings(repository, owner_id)


if __name__ == "__main__":
    main()
