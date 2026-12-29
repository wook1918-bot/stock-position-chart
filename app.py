from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import threading
import urllib.parse
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import requests
import streamlit as st

st.set_page_config(
    page_title="주가위치분석시스템 차트",
    page_icon="📊",
    layout="wide",
)

# ── 차트 가로 전체보기 모드 ────────────────────────────────────────────────
# '⛶ 가로 전체보기'를 누르면 chart_fullscreen=True가 되어 헤더·탭·사이드바·
# 검색/필터 폼·요약 카드·표·설명 캡션을 숨기고 화면을 Plotly 차트로 채운다.
# 전환은 세션 상태 키 하나로 관리하고, 들어가기 전 선택 종목·탭·조회 설정은
# chart_prefs에 보관해 '↩️ 기본 화면으로'로 돌아올 때 그대로 복원한다.
FULLSCREEN_KEY = "chart_fullscreen"
CHART_PREFS_KEY = "chart_prefs"
DEFAULT_CHART_PREFS = {
    "query": "신세계",
    "tf_label": "일봉",
    "use_log": True,
    "allow_zoom": False,
    "period": "1년",
    "active_tab": "📈 종목·지수 차트",
}
FULLSCREEN_MOBILE_HEIGHT = 320   # 휴대폰 가로 화면(높이 360~420px)에 맞춘 차트 높이
FULLSCREEN_DESKTOP_HEIGHT = 740  # PC 화면에서 세로 공간을 넓게 쓰는 차트 높이


def is_chart_fullscreen() -> bool:
    """전용 전체보기 모드인지."""
    return bool(st.session_state.get(FULLSCREEN_KEY, False))


FULLSCREEN_CSS = """
<style>
/* 전체보기: Streamlit 상단 바·사이드바·여백을 최소화해 차트 자리를 넓힌다 */
[data-testid="stHeader"] { display: none !important; height: 0 !important; }
[data-testid="stToolbar"] { display: none !important; }
[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"] { display: none !important; }
[data-testid="stMainBlockContainer"], .block-container {
    padding: 0.3rem 0.4rem 0.15rem 0.4rem !important;
    max-width: 100% !important;
}
[data-testid="stAppViewContainer"] { padding-top: 0 !important; }
[data-testid="stPlotlyChart"] { width: 100% !important; }
</style>
"""

fullscreen_mode = is_chart_fullscreen()
if fullscreen_mode:
    st.markdown(FULLSCREEN_CSS, unsafe_allow_html=True)
else:
    st.title("📊 주가위치분석시스템 차트 (KRX)")
    st.caption(
        "종목·지수 검색 차트(신호 마커 포함)와 '무릎(파랑) 아래' 저위치 종목 스캐너, "
        "매수 구간(무릎~허벅지) 종목 스캐너, 댕기왕자 블로그가 '무릎 아래'라고 한 종목 정리를 제공합니다. "
        "기준선(무릎)은 고가 120일·650일 이동평균을 혼합(0.3/0.7)한 값에 1.05를 곱한 값이며, "
        "각 단계는 기준선 × exp(z × s)로 계산합니다(z: 바닥 -1.62 ~ 상투 2.85, "
        "s는 연변동성에 따라 0.25~0.75로 조정). 단계 계수는 댕기왕자 블로그 차트 대조로 역산한 값입니다."
    )

HEADERS = {"User-Agent": "Mozilla/5.0"}

# 스레드별 HTTP 세션을 재사용해 TLS 핸드셰이크를 줄인다.
# (스캐너 100종목·초기 종목 자동 선정처럼 짧은 요청을 많이 보낼 때 체감 속도 차이가 크다)
_HTTP = threading.local()


def http_get(url: str, timeout: int = 15):
    """스레드 로컬 Session으로 GET. 연결을 재사용한다."""
    sess = getattr(_HTTP, "session", None)
    if sess is None:
        sess = _HTTP.session = requests.Session()
        sess.headers.update(HEADERS)
    return sess.get(url, timeout=timeout)


# ── 단계 정의 ───────────────────────────────────────────────────────────────
# 댕기왕자 블로그 차트 34개 지점(12종목) 대조로 역산한 계수.
# 중심선(무릎)에서 변동성 s배 만큼 exp(z*s) 만큼 떨어진 위치.
BAND_Z = [
    ("바닥(빨강)", -1.62, "#d62828", 1.6, "solid"),
    ("발목(보라)", -1.10, "#7a3fa8", 1.4, "dot"),
    ("무릎(파랑)", 0.00, "#0000ff", 2.4, "solid"),
    ("허벅지(주황)", 0.82, "#ff6600", 2.2, "solid"),
    ("허리(검정)", 1.66, "#000000", 2.4, "solid"),
    ("어깨(초록)", 2.25, "#008f32", 2.2, "solid"),
    ("상투(빨강)", 2.85, "#ff0000", 2.4, "solid"),
]
BAND_NAMES = [b[0] for b in BAND_Z]
PRICE_BANDS = ["바닥(빨강)", "발목(보라)", "무릎(파랑)", "허벅지(주황)", "허리(검정)", "어깨(초록)", "상투(빨강)"]

BASE_SCALE = 1.05          # 기준선 보정 계수
BASE_SHORT, BASE_LONG = 120, 650
BASE_W = 0.30              # 단기 이동평균 가중치
SIG_C0, SIG_C1 = 0.44, 0.30
SIG_MIN, SIG_MAX = 0.25, 0.75

# ── 차트 조회 기간 ──────────────────────────────────────────────────────────
# 1년 단위로 표시 봉수를 정확히 계산한다(일봉 250·주봉 52 기준).
PERIOD_LABELS = ["1년", "2년", "3년", "5년"]
PERIOD_BARS = {
    "day": {"1년": 250, "2년": 500, "3년": 750, "5년": 1250},
    "week": {"1년": 52, "2년": 104, "3년": 156, "5년": 260},
}

INDEX_ALIASES = {
    "코스피": ("KOSPI", "코스피 지수"),
    "kospi": ("KOSPI", "코스피 지수"),
    "코스피지수": ("KOSPI", "코스피 지수"),
    "종합주가지수": ("KOSPI", "코스피 지수"),
    "코스닥": ("KOSDAQ", "코스닥 지수"),
    "kosdaq": ("KOSDAQ", "코스닥 지수"),
    "코스닥지수": ("KOSDAQ", "코스닥 지수"),
}
INDEX_CODES = {"KOSPI", "KOSDAQ"}


def is_index(code: str) -> bool:
    return (code or "").upper() in INDEX_CODES


def pick_x_ticks(view: pd.DataFrame, timeframe: str, n: int = 7):
    """차트 X축(카테고리 축) 눈금.

    표시 구간의 첫 봉과 마지막 봉, 그리고 그 사이 지점을 고르게 골라
    tickvals(날짜 문자열)와 ticktext(YY.MM)를 만든다. 일봉은 월초 봉에
    눈금을 맞춰 달 단위로 읽기 쉽게 한다.
    """
    dates = list(view["date_str"])
    m = len(dates)
    if m == 0:
        return [], []

    def label_at(i: int) -> str:
        return pd.to_datetime(dates[i]).strftime("%y.%m")

    if m <= n:
        picked = list(range(m))
    else:
        picked = [0, m - 1]
        inner = n - 2
        if timeframe == "day" and inner > 0:
            dts = pd.to_datetime(pd.Series(dates))
            # 양끝 봉과 같은 달의 월초는 중간 눈금에서 제외해 라벨 중복을 막는다.
            edge_months = {label_at(0), label_at(m - 1)}
            starts = [
                i for i in range(1, m - 1)
                if dts.iloc[i].day <= 3 and label_at(i) not in edge_months
            ]
            if len(starts) >= inner:
                for k in range(1, n - 1):
                    target = k * (m - 1) / (n - 1)
                    picked.append(min(starts, key=lambda s: abs(s - target)))
            else:
                picked += [int(round(k * (m - 1) / (n - 1))) for k in range(1, n - 1)]
        else:
            picked += [int(round(k * (m - 1) / (n - 1))) for k in range(1, n - 1)]
        picked = sorted(set(picked))

    tickvals, ticktext = [], []
    for i in picked:
        label = label_at(i)
        if label in ticktext:
            # 라벨이 겹치면 마지막 봉 눈금을 우선한다(구간 끝이 항상 보이도록).
            if i == m - 1:
                k = ticktext.index(label)
                tickvals[k], ticktext[k] = dates[i], label
            continue
        tickvals.append(dates[i])
        ticktext.append(label)
    return tickvals, ticktext


def fmt_price(v: float, index: bool = False) -> str:
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return "-"
    return f"{v:,.2f}p" if index else f"{int(round(v)):,}원"


# ── 종목 앞글자 자동완성 ──────────────────────────────────────────────────
# 네이버 증권 자동완성(ac.stock.naver.com)은 '삼'·'현' 같은 앞글자만으로도 국내
# 상장 종목 이름을 실시간으로 돌려준다. 여기에 앞글자 일치 → 이름 포함 → 코드
# 앞글자 순의 정렬과 지수(코스피·코스닥) 후보를 얹어 후보 목록을 만든다.
INDEX_SUGGESTIONS = [("KOSPI", "코스피 지수"), ("KOSDAQ", "코스닥 지수")]
_SUGGESTION_MARKETS = {"KOSPI": "코스피", "KOSDAQ": "코스닥"}


def _norm_stock_query(text: str) -> str:
    """공백·대소문자를 무시한 비교용 키(예: '삼성 I&C' → '삼성i&c')."""
    return re.sub(r"\s+", "", str(text or "")).lower()


_INDEX_ALIAS_KEYS = {_norm_stock_query(k) for k in INDEX_ALIASES}


def _index_candidates(query: str) -> list:
    """'코스'·'코스피'처럼 지수 이름 앞부분이면 코스피·코스닥 지수 후보를 돌려준다."""
    q = _norm_stock_query(query)
    if not q or (q.isascii() and len(q) < 2):
        return []
    out = []
    for code, label in INDEX_SUGGESTIONS:
        aliases = {_norm_stock_query(k) for k, v in INDEX_ALIASES.items() if v[0] == code}
        if any(a.startswith(q) for a in aliases):
            out.append({"code": code, "name": label, "market": "지수"})
    return out


def rank_stock_candidates(items: list, query: str, limit: int = 12) -> list:
    """앞글자 일치 → 이름 포함 → 코드 앞글자 순으로 후보를 정렬한다(순수 함수).

    items 각 항목: {"code": ..., "name": ...} (있으면 market도 함께 돌려준다).
    같은 순위 안에서는 들어온 순서(네이버 자동완성의 인기·정확도 순)를 지킨다.
    """
    q = _norm_stock_query(query)
    if not q:
        return []
    exact, prefix_name, contains_name, prefix_code = [], [], [], []
    seen = set()
    for it in items or []:
        code = str(it.get("code", "")).strip()
        name = str(it.get("name", "")).strip()
        if not code or not name or code in seen:
            continue
        seen.add(code)
        nn = _norm_stock_query(name)
        rec = {"code": code, "name": name}
        market = str(it.get("market") or "").strip()
        if market:
            rec["market"] = _SUGGESTION_MARKETS.get(market, market)
        if nn == q or code == q:
            exact.append(rec)
        elif nn.startswith(q):
            prefix_name.append(rec)
        elif q in nn:
            contains_name.append(rec)
        elif code.startswith(q):
            prefix_code.append(rec)
    return (exact + prefix_name + contains_name + prefix_code)[:limit]


@st.cache_data(ttl=3600, show_spinner=False)
def _fetch_suggestions(query: str) -> list:
    """국내 종목 후보 원본(1시간 캐시). 네이버 자동완성 우선, 부족하면 시총 상위 목록 보충."""
    q = (query or "").strip()
    items = []
    try:
        url = f"https://ac.stock.naver.com/ac?q={urllib.parse.quote(q)}&target=stock"
        r = http_get(url, timeout=10)
        r.raise_for_status()
        for it in (r.json() or {}).get("items", []):
            code = str(it.get("code", "")).strip()
            name = str(it.get("name", "")).strip()
            if it.get("nationCode") == "KOR" and re.fullmatch(r"\d{6}", code) and name:
                items.append({
                    "code": code, "name": name,
                    "market": str(it.get("typeName") or ""),
                })
    except Exception:
        items = []
    # 네이버 자동완성은 이름 '앞글자'만 찾는다('하이닉' → 결과 없음).
    # 결과가 적으면 이미 캐시해 둔 시총 상위 종목에서 중간 글자 일치를 보충한다.
    qn = _norm_stock_query(q)
    if len(items) < 3 and len(qn) >= 2:
        try:
            for c, n, m in fetch_top_market_stocks("ALL", 2):
                if qn in _norm_stock_query(n) or str(c).startswith(qn):
                    if not any(it["code"] == c for it in items):
                        items.append({"code": c, "name": n, "market": m})
        except Exception:
            pass
    return items


def suggest_stocks(query: str, limit: int = 12) -> list:
    """앞글자·일부 글자·종목코드만으로 국내 종목·지수 후보를 찾는다.

    반환: [{"code": "005930", "name": "삼성전자", "market": "코스피"}, ...]
    정확히 일치하는 이름 → 앞글자 일치 → 이름에 포함 → 코드 앞글자 순.
    '코스'처럼 지수 이름 앞부분이면 코스피·코스닥 지수가 앞에 붙는다.
    """
    q_raw = (query or "").strip()
    q = _norm_stock_query(q_raw)
    if not q:
        return []
    # 지수 이름을 정확히 입력했으면(코스피·kospi·종합주가지수 등) 지수만 돌려준다.
    if q in _INDEX_ALIAS_KEYS:
        for code, label in INDEX_SUGGESTIONS:
            if any(_norm_stock_query(k) == q and v[0] == code for k, v in INDEX_ALIASES.items()):
                return [{"code": code, "name": label, "market": "지수"}]
    idx_part = _index_candidates(q_raw)
    try:
        fetched = _fetch_suggestions(q_raw)
    except Exception:
        fetched = []
    seen, stocks = set(), []
    for it in fetched:
        code = str(it.get("code", "")).strip()
        if not code or code in seen or code in INDEX_CODES:
            continue
        seen.add(code)
        stocks.append(it)
    return idx_part[:2] + rank_stock_candidates(stocks, q_raw, limit)


def is_resolved_stock_query(query: str) -> bool:
    """입력한 글자만으로 종목·지수가 하나로 확정되는지.

    정확한 이름·6자리 코드·지수 이름이거나, 검색 후보가 하나뿐이면 True.
    여러 후보가 남으면 False → 화면에서 목록을 보여주고 고르게 한다.
    """
    q = (query or "").strip()
    if not q:
        return False
    key = _norm_stock_query(q)
    if key in _INDEX_ALIAS_KEYS or re.fullmatch(r"\d{6}", q):
        return True
    cands = suggest_stocks(q)
    if not cands:
        return False
    if len(cands) == 1:
        return True
    return any(_norm_stock_query(c["name"]) == key or c["code"] == q for c in cands)


@st.cache_data(ttl=3600)
def search_stock(query: str):
    """종목명·종목코드·지수명을 (코드, 표시명)으로 변환.

    전체 이름이 아니어도 앞글자·일부 글자로 가장 잘 맞는 종목 하나를 고른다.
    후보 목록이 필요하면 suggest_stocks()를 쓴다.
    """
    q = (query or "").strip()
    if not q:
        return None, None

    key = _norm_stock_query(q)
    if key in INDEX_ALIASES:
        return INDEX_ALIASES[key]

    if re.fullmatch(r"\d{6}", q):
        try:
            items = _fetch_suggestions(q)
        except Exception:
            items = []
        for item in items:
            if item.get("code") == q:
                return q, item.get("name", q)
        return q, q

    try:
        ranked = rank_stock_candidates(_fetch_suggestions(q), q)
    except Exception:
        ranked = []
    if not ranked:
        return None, None
    for it in ranked:
        if _norm_stock_query(it["name"]) == key:
            return it["code"], it["name"]
    return ranked[0]["code"], ranked[0]["name"]


@st.cache_data(ttl=600)
def fetch_ohlcv(code: str, timeframe: str = "day", years: int = 8) -> pd.DataFrame:
    """일봉·주봉 OHLCV. 5년 차트에서도 650봉 장기 이동평균이 앞부분부터 계산되도록
    기본 8년치를 받아온다."""
    end_dt = datetime.now().strftime("%Y%m%d")
    start_dt = (datetime.now() - timedelta(days=365 * years)).strftime("%Y%m%d")
    url = (
        f"https://api.finance.naver.com/siseJson.naver?symbol={code}"
        f"&requestType=1&startTime={start_dt}&endTime={end_dt}&timeframe={timeframe}"
    )
    resp = http_get(url, timeout=15)
    rows = re.findall(
        r'\["(\d{8})",\s*([\d.]+),\s*([\d.]+),\s*([\d.]+),\s*([\d.]+),\s*([\d.]+)',
        resp.text,
    )
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows, columns=["date", "open", "high", "low", "close", "volume"])
    for c in ["open", "high", "low", "close", "volume"]:
        df[c] = df[c].astype(float)
    df["date_str"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
    return df


def compute_indicators(df: pd.DataFrame, timeframe: str, light: bool = False) -> pd.DataFrame:
    """주가위치 밴드 계산.

    기준선(무릎) = 1.05 × (고가 120봉 평균)^0.30 × (고가 650봉 평균)^0.70
    단계 = 기준선 × exp(z × s),  s = clip(0.44 + 0.30×(연변동성-0.5), 0.25, 0.75)
    (주봉은 봉 수를 1/5로 환산: 24/130봉, 변동성 52봉)

    light=True면 차트 보조지표(이동평균·Stochastics)를 건너뛰고 밴드만 계산한다.
    무릎·단계 값은 light=False와 완전히 같고, 다수 종목 위치만 빠르게 훑을 때 쓴다.
    """
    df = df.copy()
    if not light:
        for n in [5, 20, 40, 50, 60, 120]:
            df[f"sma_{n}"] = df["close"].rolling(n).mean()
            df[f"vsma_{n}"] = df["volume"].rolling(n).mean()

        hh = df["high"].rolling(12).max()
        ll = df["low"].rolling(12).min()
        fast_k = np.where(hh == ll, 50.0, (df["close"] - ll) / (hh - ll) * 100.0)
        df["slow_k"] = pd.Series(fast_k).rolling(5).mean()
        df["slow_d"] = df["slow_k"].rolling(5).mean()

    short_n = BASE_SHORT if timeframe == "day" else max(6, BASE_SHORT // 5)
    long_n = BASE_LONG if timeframe == "day" else max(30, BASE_LONG // 5)
    vol_n = 250 if timeframe == "day" else 52
    ann_factor = np.sqrt(vol_n)

    hi = df["high"]
    ma_short = hi.rolling(short_n, min_periods=max(10, short_n // 3)).mean()
    ma_long = hi.rolling(long_n, min_periods=max(40, long_n // 5)).mean()
    ma_long = ma_long.fillna(ma_short)
    ma_short = ma_short.fillna(ma_long)
    base = BASE_SCALE * np.exp(BASE_W * np.log(ma_short) + (1 - BASE_W) * np.log(ma_long))

    log_c = np.log(df["close"].replace(0, np.nan))
    ann_vol = (log_c.diff().rolling(vol_n).std() * ann_factor).fillna(0.5)
    sig = (SIG_C0 + SIG_C1 * (ann_vol - 0.5)).clip(SIG_MIN, SIG_MAX)

    df["기준선"] = base
    for name, z, _, _, _ in BAND_Z:
        df[name] = base * np.exp(z * sig)
    df["변동성"] = ann_vol
    return df


@st.cache_data(ttl=3600)
def _fetch_market_rank(market: str = "ALL", pages_per_market: int = 2):
    """네이버 시가총액 순위 원본. (코드, 종목명, 시장, 종류) 튜플 목록.

    종류(stockEndType)는 일반 주식이면 'stock', ETF·ETN이면 'etf'/'etn' 등이다.
    """
    mkts = ["KOSPI", "KOSDAQ"] if market == "ALL" else [market]

    def fetch_page(m_name: str, page: int) -> list:
        url = f"https://m.stock.naver.com/api/stocks/marketValue/{m_name}?page={page}&pageSize=50"
        return http_get(url, timeout=10).json().get("stocks", []) or []

    # 코스피·코스닥 × 페이지 요청을 병렬로(순차 4회면 이 단계에서만 3초 이상 쓴다)
    jobs = [(m_name, page) for m_name in mkts for page in range(1, pages_per_market + 1)]
    pages_data, errors = {}, []
    with ThreadPoolExecutor(max_workers=max(1, min(8, len(jobs)))) as ex:
        futures = {ex.submit(fetch_page, m_name, page): (m_name, page) for m_name, page in jobs}
        for f in as_completed(futures):
            key = futures[f]
            try:
                pages_data[key] = f.result()
            except Exception as e:  # 한 페이지라도 실패하면 기존처럼 전체 실패로 보인다
                pages_data[key] = []
                errors.append(e)
    if errors:
        raise errors[0]

    seen = set()
    stocks = []
    for m_name, page in jobs:
        for it in pages_data.get((m_name, page), []):
            code = str(it.get("itemCode", "")).strip()
            name = str(it.get("stockName", "")).strip()
            kind = str(it.get("stockEndType") or "").strip().lower()
            if re.fullmatch(r"\d{6}", code) and name and code not in seen:
                seen.add(code)
                stocks.append((code, name, m_name, kind))
    return stocks


@st.cache_data(ttl=3600)
def fetch_top_market_stocks(market: str = "ALL", pages_per_market: int = 2):
    """Fetch top market-cap stocks from Naver mobile stock JSON API (50 items per page)."""
    return [(c, n, m) for c, n, m, _ in _fetch_market_rank(market, pages_per_market)]


# ── 연간 실적·밸류에이션 ──────────────────────────────────────────────
# 네이버 증권 연간 실적 API의 rowList를 표시용·계산용으로 파싱한다.
# 단위: 매출액·영업이익·당기순이익 억원 / EPS·BPS·주당배당금 원 / 비율 % / PER·PBR 배
# 네이버 연간 실적 API가 주는 16개 항목만 쓴다(없는 항목은 '-'로 남는다).
# 영업활동현금흐름·현금성자산은 이 API에 없어 '정성 체크리스트'에서 직접 확인하도록 안내한다.
_FIN_ROWS = [
    ("매출액", "매출액(억원)", "{:,.0f}"),
    ("영업이익", "영업이익(억원)", "{:,.0f}"),
    ("영업이익률", "영업이익률(%)", "{:.2f}"),
    ("당기순이익", "당기순이익(억원)", "{:,.0f}"),
    ("지배주주순이익", "지배주주순이익(억원)", "{:,.0f}"),
    ("비지배주주순이익", "비지배주주순이익(억원)", "{:,.0f}"),
    ("순이익률", "순이익률(%)", "{:.2f}"),
    ("ROE", "ROE(%)", "{:.2f}"),
    ("부채비율", "부채비율(%)", "{:.2f}"),
    ("당좌비율", "당좌비율(%)", "{:.2f}"),
    ("유보율", "유보율(%)", "{:,.0f}"),
    ("EPS", "EPS(원)", "{:,.0f}"),
    ("PER", "PER(배)", "{:.2f}"),
    ("BPS", "BPS(원)", "{:,.0f}"),
    ("PBR", "PBR(배)", "{:.2f}"),
    ("주당배당금", "주당배당금(원)", "{:,.0f}"),
]


# ── 마지막으로 보던 종목 기억·복원 ──────────────────────────────────────────
# 예전에는 새로고침(F5)마다 세션이 새로 시작돼 '가장 저평가(최저 위치) 종목' 자동 선정이
# 다시 돌았고, 그래서 보던 종목이 바뀌었다. 이제는 마지막으로 본 종목을 세 곳에 기억해
# 두고, 아래 우선순위로 되살린다.
#   1) URL 쿼리 파라미터 `?q=005930`(종목코드) / `?q=KOSPI`(지수) — 새로고침에 100% 유지
#   2) 서버 프로세스 공용 메모리(st.cache_resource) — 맨 주소로 새 세션에 들어와도 복원
#   3) /tmp 런타임 파일 — 서버 프로세스가 재시작돼도 같은 컨테이너라면 복원
#      (Streamlit Cloud 컨테이너가 새로 만들어지면 3)은 초기화되지만 1)·2)는 그대로 동작)
# 어떤 저장 수단이 실패해도 앱은 멈추지 않는다(예외는 삼킨다).
LAST_STOCK_PARAM = "q"
LAST_STOCK_FILE_ENV = "STOCK_POSITION_LAST_STOCK_FILE"
LAST_STOCK_DEFAULT_FILE = "/tmp/stock_position_last_stock.json"


def last_stock_file_path() -> Path:
    """마지막 종목 런타임 파일 경로(테스트에서는 환경변수로 격리)."""
    override = (os.environ.get(LAST_STOCK_FILE_ENV) or "").strip()
    return Path(override) if override else Path(LAST_STOCK_DEFAULT_FILE)


def normalize_stock_code(value) -> str:
    """URL·저장값을 종목코드(6자리 숫자) 또는 지수 코드(KOSPI/KOSDAQ)로 정규화. 아니면 ''."""
    if isinstance(value, (list, tuple)):
        value = value[0] if value else ""
    v = str(value or "").strip()
    if re.fullmatch(r"\d{6}", v):
        return v
    if v.upper() in INDEX_CODES:
        return v.upper()
    return ""


def index_display_name(code: str) -> str:
    """지수 코드(KOSPI/KOSDAQ)의 화면 표시 이름."""
    key = "kospi" if (code or "").upper() == "KOSPI" else "kosdaq"
    return INDEX_ALIASES[key][1]


@st.cache_resource(show_spinner=False)
def _last_stock_store() -> dict:
    """서버 프로세스 동안 모든 세션에 공유되는 마지막 조회 종목 보관함."""
    return {"code": "", "name": ""}


def load_last_stock_memory() -> dict:
    """메모리에 남은 마지막 종목 {'code','name'} — 없거나 잘못됐으면 빈 dict."""
    try:
        raw = _last_stock_store() or {}
    except Exception:
        return {}
    code = normalize_stock_code(raw.get("code"))
    if not code:
        return {}
    return {"code": code, "name": str(raw.get("name") or "").strip()}


def load_last_stock_file() -> dict:
    """런타임 파일에 남은 마지막 종목 {'code','name'} — 없거나 깨졌으면 빈 dict."""
    try:
        with open(last_stock_file_path(), encoding="utf-8") as f:
            raw = json.load(f) or {}
    except Exception:
        return {}
    code = normalize_stock_code(raw.get("code"))
    if not code:
        return {}
    return {"code": code, "name": str(raw.get("name") or "").strip()}


def save_last_stock_file(code: str, name: str = "") -> None:
    """런타임 파일에 마지막 종목 기록(실패는 무시)."""
    try:
        path = last_stock_file_path()
        tmp = path.with_name(path.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"code": code, "name": name or ""}, f, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        pass


def load_last_stock() -> dict:
    """마지막 종목: 같은 서버 프로세스 메모리 → 런타임 파일 순으로 찾는다."""
    mem = load_last_stock_memory()
    if mem:
        return mem
    return load_last_stock_file()


def stock_query_for_last_stock(last: dict) -> str:
    """저장된 마지막 종목을 화면 검색어로 복원한다(이름이 있으면 이름, 없으면 코드)."""
    code = normalize_stock_code((last or {}).get("code"))
    if not code:
        return ""
    name = str((last or {}).get("name") or "").strip()
    if is_index(code):
        return name or index_display_name(code)
    return name or code


def initial_query_from_url() -> str:
    """URL의 `?q=종목코드/지수`를 검색어로 바꾼다. 없거나 잘못된 값이면 ''."""
    try:
        raw = st.query_params.get(LAST_STOCK_PARAM, "")
    except Exception:
        raw = ""
    code = normalize_stock_code(raw)
    if not code:
        return ""
    last = load_last_stock()
    if last.get("code") == code:
        return stock_query_for_last_stock(last)
    if is_index(code):
        return index_display_name(code)
    return code


def remember_last_stock(code: str, name: str = "") -> None:
    """지금 보고 있는 종목을 URL(?q=코드)·서버 메모리·런타임 파일에 기록한다."""
    code = normalize_stock_code(code)
    if not code:
        return
    name = (name or "").strip()
    try:
        info = _last_stock_store()
        info["code"] = code
        info["name"] = name
    except Exception:
        pass
    save_last_stock_file(code, name)
    try:
        raw = st.query_params.get(LAST_STOCK_PARAM, "")
        if isinstance(raw, (list, tuple)):
            raw = raw[0] if raw else ""
        if str(raw or "").strip() != code:
            st.query_params[LAST_STOCK_PARAM] = code
    except Exception:
        pass


def _to_num(cell: dict) -> float:
    """API 셀값('1,234' / '-' / cx='minus')을 float로 변환. 없으면 NaN."""
    if not isinstance(cell, dict):
        return np.nan
    s = str(cell.get("value", "")).strip().replace(",", "")
    if s in ("", "-", "N/A", "None"):
        return np.nan
    try:
        v = float(s)
    except ValueError:
        return np.nan
    if cell.get("cx") == "minus" and v > 0:
        v = -v
    return v


@st.cache_data(ttl=3600)
def fetch_finance_summary(code: str) -> dict:
    """네이버 증권 연간 실적·밸류에이션 요약.

    지수(KOSPI/KOSDAQ)나 실적 미제공 종목은 빈 딕셔너리를 돌려준다(예외 없음).
    반환: table(표시용 DataFrame), raw(지표별 연도 값), labels, eps_options,
          eps/per/pbr/roe/op/revenue/op_margin(최근 실제 연도), eps_consensus/per_consensus
    """
    if not code or is_index(code):
        return {}
    try:
        url = f"https://m.stock.naver.com/api/stock/{code}/finance/annual"
        resp = requests.get(url, headers=HEADERS, timeout=10)
        if resp.status_code != 200:
            return {}
        data = resp.json()
    except Exception:
        return {}

    fi = data.get("financeInfo") or {}
    cols = fi.get("trTitleList") or []
    if not cols:
        return {}

    # 컬럼 순서는 trTitleList 순서를 따른다(JSON의 columns 딕셔너리 순서는 연도순이 아님).
    keys, labels, is_actual = [], [], []
    for c in cols:
        k = str(c.get("key") or "").strip()
        if not k:
            continue
        title = str(c.get("title") or k).replace(".", "").strip()
        year = title[:4] if title[:4].isdigit() else title
        consensus = str(c.get("isConsensus", "N")).upper() == "Y"
        keys.append(k)
        labels.append(f"{year}(E)" if consensus else year)
        is_actual.append(not consensus)
    if not keys:
        return {}

    row_map = {r.get("title"): (r.get("columns") or {}) for r in (fi.get("rowList") or [])}
    raw = {}
    for title, _, _ in _FIN_ROWS:
        cells = row_map.get(title) or {}
        raw[title] = [_to_num(cells.get(k)) for k in keys]

    table = pd.DataFrame(
        {
            label: ["-" if np.isnan(v) else fmt.format(v) for v in raw[title]]
            for title, label, fmt in _FIN_ROWS
        },
        index=labels,
    ).T

    n = len(labels)
    actual_with_eps = [i for i in range(n) if is_actual[i] and not np.isnan(raw["EPS"][i])]
    if actual_with_eps:
        latest_i = actual_with_eps[-1]
    else:
        cand = [
            i for i in range(n)
            if is_actual[i] and (not np.isnan(raw["영업이익"][i]) or not np.isnan(raw["PER"][i]))
        ]
        latest_i = cand[-1] if cand else None
    cons_with_eps = [i for i in range(n) if not is_actual[i] and not np.isnan(raw["EPS"][i])]
    cons_i = cons_with_eps[-1] if cons_with_eps else None

    def pick(title: str, i):
        if i is None:
            return np.nan
        v = raw[title][i]
        return np.nan if np.isnan(v) else float(v)

    eps_options = []
    for i in range(n):
        e = raw["EPS"][i]
        if np.isnan(e) or e == 0:
            continue
        tag = "예상" if not is_actual[i] else "실적"
        eps_options.append({"label": f"{labels[i]} {tag}", "eps": float(e), "idx": i})
    default_opt = 0
    for pos, opt in enumerate(eps_options):
        if latest_i is not None and opt["idx"] == latest_i:
            default_opt = pos

    # 추정 주식수: 지배주주순이익(억원) ÷ EPS(원). 자사주·비지배주주 몫이 섞이지 않는다.
    shares_est = estimate_share_count(pick("지배주주순이익", latest_i), pick("EPS", latest_i))

    # 실적 연도 기준 매출 CAGR (첫 실적 연도 → 최근 실적 연도)
    rev_actual = [
        (i, raw["매출액"][i]) for i in range(n)
        if is_actual[i] and not np.isnan(raw["매출액"][i]) and raw["매출액"][i] > 0
    ]
    revenue_cagr = np.nan
    if len(rev_actual) >= 2:
        (i0, v0), (i1, v1) = rev_actual[0], rev_actual[-1]
        revenue_cagr = annual_cagr(v0, v1, i1 - i0)

    # 영업이익 → 지배주주순이익 전환율: 실적 3개년 중앙값(일회성 이익·손실 왜곡 완화)
    conv = [
        raw["지배주주순이익"][i] / raw["영업이익"][i]
        for i in range(n)
        if is_actual[i]
        and not np.isnan(raw["영업이익"][i]) and raw["영업이익"][i] > 0
        and not np.isnan(raw["지배주주순이익"][i])
    ]
    net_to_op = float(np.clip(np.median(conv[-3:]), 0.0, 1.5)) if conv else np.nan

    # 증분 영업이익률: 최근 2개 연속 확정 실적 연도(컨센서스(E) 제외) — Δ영업이익 ÷ Δ매출
    # 두 연도 모두 매출액·영업이익이 있고 서로 연속된 연도일 때만 계산한다.
    inc_pairs = [
        i for i in range(n)
        if is_actual[i]
        and not np.isnan(raw["매출액"][i])
        and not np.isnan(raw["영업이익"][i])
    ]
    incremental = None
    if len(inc_pairs) >= 2:
        i_cur, i_prev = inc_pairs[-1], inc_pairs[-2]
        y_cur, y_prev = labels[i_cur][:4], labels[i_prev][:4]
        if y_cur.isdigit() and y_prev.isdigit():
            consecutive = int(y_cur) - int(y_prev) == 1
        else:
            consecutive = i_cur - i_prev == 1
        if consecutive:
            incremental = incremental_op_margin(
                raw["매출액"][i_prev], raw["영업이익"][i_prev],
                raw["매출액"][i_cur], raw["영업이익"][i_cur],
                labels[i_prev], labels[i_cur],
            )

    # 2026 컨센서스 매출 성장률(최근 실적 대비, 1년)
    # 컨센서스 매출이 최근 실적의 0.5~2배를 벗어나면 데이터 오류로 보고 쓰지 않는다.
    revenue_growth_cons = np.nan
    r_l, r_c = pick("매출액", latest_i), pick("매출액", cons_i)
    if pd.notna(r_l) and pd.notna(r_c) and r_l > 0 and 0.5 <= r_c / r_l <= 2.0:
        revenue_growth_cons = (r_c / r_l - 1) * 100

    # 시나리오 기준 연도 후보(매출액이 있는 열)
    year_options = [
        {
            "label": labels[i],
            "idx": i,
            "revenue": float(raw["매출액"][i]),
            "op_margin": pick("영업이익률", i),
            "is_actual": bool(is_actual[i]),
        }
        for i in range(n)
        if not np.isnan(raw["매출액"][i])
    ]
    default_year = 0
    for pos, opt in enumerate(year_options):
        if latest_i is not None and opt["idx"] == latest_i:
            default_year = pos

    # 실적 연도 PER 중간값: 목표 PER 기본치. 연간 EPS 기준과 배수를 맞춘다.
    per_actual = [raw["PER"][i] for i in range(n)
                  if is_actual[i] and not np.isnan(raw["PER"][i]) and raw["PER"][i] > 0]
    per_median = float(np.clip(np.median(per_actual[-5:]), 3, 60)) if per_actual else np.nan

    return {
        "labels": labels,
        "table": table,
        "raw": raw,
        "is_actual": is_actual,
        "latest_i": latest_i,
        "cons_i": cons_i,
        "latest_label": labels[latest_i] if latest_i is not None else "-",
        "eps": pick("EPS", latest_i),
        "per": pick("PER", latest_i),
        "pbr": pick("PBR", latest_i),
        "roe": pick("ROE", latest_i),
        "op": pick("영업이익", latest_i),
        "revenue": pick("매출액", latest_i),
        "net_income": pick("당기순이익", latest_i),
        "net_parent": pick("지배주주순이익", latest_i),
        "net_minority": pick("비지배주주순이익", latest_i),
        "net_margin": pick("순이익률", latest_i),
        "op_margin": pick("영업이익률", latest_i),
        "debt_ratio": pick("부채비율", latest_i),
        "quick_ratio": pick("당좌비율", latest_i),
        "reserve_ratio": pick("유보율", latest_i),
        "dividend_per_share": pick("주당배당금", latest_i),
        "shares_est": shares_est,
        "revenue_cagr": revenue_cagr,
        "incremental": incremental,
        "net_to_op": net_to_op,
        "year_options": year_options,
        "default_year": default_year,
        "per_median": per_median,
        "eps_options": eps_options,
        "default_eps_option": default_opt,
        "consensus_label": labels[cons_i] if cons_i is not None else None,
        "eps_consensus": pick("EPS", cons_i),
        "per_consensus": pick("PER", cons_i),
        "revenue_consensus": pick("매출액", cons_i),
        "revenue_growth_cons": revenue_growth_cons,
        "op_consensus": pick("영업이익", cons_i),
        "op_margin_consensus": pick("영업이익률", cons_i),
        "net_consensus": pick("당기순이익", cons_i),
    }


@st.cache_data(ttl=3600)
def fetch_market_snapshot(code: str) -> dict:
    """네이버 종목 종합정보에서 시가총액·배당수익률·52주 고저만 뽑는다."""
    if not code or is_index(code):
        return {}
    try:
        url = f"https://m.stock.naver.com/api/stock/{code}/integration"
        data = requests.get(url, headers=HEADERS, timeout=10).json()
    except Exception:
        return {}
    items = {it.get("code"): it.get("value") for it in (data.get("totalInfos") or [])}

    def num(key):
        s = str(items.get(key, "")).replace(",", "").replace("%", "").replace("배", "").replace("원", "").strip()
        try:
            return float(s)
        except ValueError:
            return np.nan

    return {
        "market_cap_eok": parse_krw_amount(items.get("marketValue")),
        "dividend_yield": num("dividendYieldRatio"),
        "high52": num("highPriceOf52Weeks"),
        "low52": num("lowPriceOf52Weeks"),
        "per_trailing": num("per"),
        "eps_trailing": num("eps"),
    }


# ── 댕기왕자식 3시나리오 밸류에이션 ──────────────────────────────────
# 블로그 표(비관·기본·낙관)와 같은 순서: 매출액 → 영업이익 → EPS → 목표주가.
SCENARIO_NAMES = ["비관", "기본", "낙관"]


def annual_cagr(first_value, last_value, years) -> float:
    """연평균 성장률(%). 값이나 연수가 0 이하면 NaN."""
    try:
        if years <= 0 or first_value <= 0 or last_value <= 0:
            return float("nan")
        return ((last_value / first_value) ** (1 / years) - 1) * 100
    except (TypeError, ValueError):
        return float("nan")


def incremental_op_margin(prev_rev, prev_op, rev, op,
                          prev_label: str = "", cur_label: str = ""):
    """최근 2개 연속 연간 실적의 증분 영업이익률(Δ영업이익 ÷ Δ매출 × 100).

    매출 100원이 늘거나 줄 때 영업이익이 몇 원 변했는지(원/%)를 돌려준다.
    값이 없거나(NaN·None) 매출 증감이 0이면 None.
    - pct: 증분 영업이익률(%), 매출 증감 방향과 같은 방향이면 +.
    - per_100: 매출 100원 증감당 영업이익 증감(원). 매출이 늘면 Δ영업이익÷Δ매출×100,
      매출이 줄면 Δ영업이익÷|Δ매출|×100(매출 감소 방향에 따른 부호).
    - text: 오해 없게 방향을 밝힌 표시 문장.
    """
    try:
        vals = [float(v) for v in (prev_rev, prev_op, rev, op)]
    except (TypeError, ValueError):
        return None
    if not all(np.isfinite(v) for v in vals):
        return None
    prev_rev, prev_op, rev, op = vals
    d_rev = rev - prev_rev
    d_op = op - prev_op
    if d_rev == 0:
        return None
    direction = "up" if d_rev > 0 else "down"
    pct = d_op / d_rev * 100.0
    per_100 = d_op / abs(d_rev) * 100.0
    if direction == "up":
        text = f"매출 +100원당 영업이익 {per_100:+.1f}원 (증분 영업이익률 {pct:+.1f}%)"
    else:
        text = f"매출 감소 100원당 영업이익 {per_100:+.1f}원 (증분 영업이익률 {pct:+.1f}%)"
    return {
        "pct": pct,
        "per_100": per_100,
        "rev_delta": d_rev,
        "op_delta": d_op,
        "direction": direction,
        "prev_label": str(prev_label or ""),
        "label": str(cur_label or ""),
        "text": text,
    }


def estimate_share_count(net_parent_eok, eps) -> float:
    """지배주주순이익(억원)·EPS(원)로 추정 주식수. 적자면 NaN."""
    try:
        if net_parent_eok <= 0 or eps <= 0:
            return float("nan")
        return net_parent_eok * 1e8 / eps
    except (TypeError, ValueError):
        return float("nan")


def parse_krw_amount(text) -> float:
    """네이버 시가총액 문자열('2조 2,162억')을 억원 단위 숫자로."""
    if text is None:
        return float("nan")
    s = str(text).replace(",", "").replace(" ", "").strip()
    m = re.fullmatch(r"(?:(\d+(?:\.\d+)?)조)?(?:(\d+(?:\.\d+)?)억)?", s)
    if not m or not (m.group(1) or m.group(2)):
        return float("nan")
    return float(m.group(1) or 0) * 10000 + float(m.group(2) or 0)


def scenario_valuation(base_revenue_eok, growth_pct, op_margin_pct, target_per,
                       net_to_op, shares, current_price, base_eps=None) -> dict:
    """2년 뒤 3시나리오 목표주가.

    매출액 기준: 매출×(1+성장률)² → 영업이익(매출×이익률) → 지배주주순이익(×전환율)
    → EPS(÷추정 주식수) → 목표주가(EPS×목표 PER). 시가총액은 억원.
    base_eps를 주면(TTM 기준) 매출·영업이익 없이 EPS에 성장률만 적용한다.
    """
    out = {
        "매출액": np.nan, "영업이익": np.nan, "영업이익률": op_margin_pct,
        "EPS": np.nan, "목표PER": target_per, "목표주가": np.nan,
        "상승여력": np.nan, "시가총액": np.nan,
    }
    if base_eps is not None:
        if not (np.isfinite(base_eps) and base_eps > 0):
            return out
        if growth_pct is None or not np.isfinite(growth_pct) or target_per is None or not np.isfinite(target_per):
            return out
        out["영업이익률"] = np.nan
        out["EPS"] = base_eps * (1 + growth_pct / 100.0) ** 2
        if not (np.isfinite(out["EPS"]) and out["EPS"] > 0 and target_per > 0):
            return out
        out["목표주가"] = out["EPS"] * target_per
        if shares and np.isfinite(shares) and shares > 0:
            out["시가총액"] = out["목표주가"] * shares / 1e8
        if current_price and current_price > 0:
            out["상승여력"] = (out["목표주가"] / current_price - 1) * 100
        return out
    for v in (base_revenue_eok, growth_pct, op_margin_pct, target_per):
        if v is None or not np.isfinite(v):
            return out
    rev2 = base_revenue_eok * (1 + growth_pct / 100.0) ** 2
    op2 = rev2 * op_margin_pct / 100.0
    out["매출액"], out["영업이익"] = rev2, op2
    if not (shares and np.isfinite(shares) and shares > 0):
        return out
    if net_to_op is None or not np.isfinite(net_to_op):
        return out
    net2 = op2 * net_to_op
    eps2 = net2 * 1e8 / shares
    out["EPS"] = eps2
    if eps2 <= 0 or target_per <= 0:
        return out
    out["목표주가"] = eps2 * target_per
    out["시가총액"] = net2 * target_per
    if current_price and current_price > 0:
        out["상승여력"] = (out["목표주가"] / current_price - 1) * 100
    return out


def scenario_defaults(revenue_growth_cons, revenue_cagr, op_margin, per_now) -> dict:
    """비관·기본·낙관 입력값 기본치(성장률·영업이익률·목표 PER)."""
    g = revenue_growth_cons if pd.notna(revenue_growth_cons) else revenue_cagr
    g = float(np.clip(g, -15, 50)) if pd.notna(g) else 5.0
    opm = float(np.clip(op_margin, 0.5, 80)) if pd.notna(op_margin) else 10.0
    per = float(np.clip(per_now, 3, 60)) if pd.notna(per_now) and per_now > 0 else 10.0
    return {
        "비관": {"성장률": round(max(-15.0, g - 8), 1),
                 "영업이익률": round(max(0.5, opm - 3), 1),
                 "목표PER": round(max(3.0, per * 0.7), 1)},
        "기본": {"성장률": round(g, 1), "영업이익률": round(opm, 1), "목표PER": round(per, 1)},
        "낙관": {"성장률": round(min(60.0, g + 12), 1),
                 "영업이익률": round(min(80.0, opm + 3), 1),
                 "목표PER": round(min(60.0, per * 1.3), 1)},
    }


def describe_price_zone(price: float, row) -> str:
    """가격이 차트의 어느 단계 사이에 있는지 문장으로 돌려준다."""
    if price is None or (isinstance(price, float) and np.isnan(price)):
        return "-"
    bands = [
        (name.split("(")[0], float(row[name]))
        for name, _, _, _, _ in BAND_Z
        if name in row.index and pd.notna(row[name])
    ]
    if not bands:
        return "-"
    if price < bands[0][1]:
        return f"{bands[0][0]} 이하"
    label = f"{bands[0][0]} 이하"
    for i, (nm, v) in enumerate(bands):
        if price >= v:
            label = f"{nm} ~ {bands[i + 1][0]} 사이" if i + 1 < len(bands) else f"{nm} 이상"
    return label


# ── 매수·매도 행동 구간 (댕기왕자 투자 메뉴얼 기준) ─────────────────────────
# 출처: https://blog.naver.com/deekelly/224280566920
# 바닥·발목에서는 투자하지 않고, 매수는 무릎 통과 후 허벅지 전까지,
# 보유는 어깨 이상까지, 어깨에서 분할 매도(70%), 상투에서 전량 매도가 원칙이다.
ACTION_GUIDE = [
    ("바닥 이하", "투자 제외", "바닥·발목 구간은 원칙적으로 투자하지 않음"),
    ("바닥 ~ 발목 사이", "투자 제외", "바닥·발목 구간은 원칙적으로 투자하지 않음"),
    ("발목 ~ 무릎 사이", "관찰 · 무릎 통과 대기", "무릎 통과와 지지 확인 후 매수 검토"),
    ("무릎 ~ 허벅지 사이", "매수 구간", "무릎 통과 후 허벅지 전까지가 매수 허용 구간"),
    ("허벅지 ~ 허리 사이", "보유 · 신규 매수 마감", "허벅지 위에서는 신규 매수 구간으로 보지 않음"),
    ("허리 ~ 어깨 사이", "보유 · 비중 축소 준비", "어깨 도달 시 분할 매도 준비"),
    ("어깨 ~ 상투 사이", "분할 매도 구간", "어깨에서 70% 매도, 상투에서 전량 매도가 원칙"),
    ("상투 이상", "전량 매도 구간", "상투 이상은 대상투·광기 영역으로 봄"),
]


def classify_action(price: float, row):
    """현재 위치를 메뉴얼 기준 행동 구간 (구간명, 행동, 설명)으로 돌려준다."""
    zone = describe_price_zone(price, row)
    for z_name, action, desc in ACTION_GUIDE:
        if zone == z_name:
            return zone, action, desc
    return zone, "-", ""


def knee_confirmed_cross(view: pd.DataFrame, confirm_bars: int = 5) -> pd.Series:
    """무릎선 상향 통과 후 confirm_bars봉 연속 종가가 무릎선 위에 머문 지점.

    블로그는 통과 후 지지 확인을 요구하지만 기간을 명시하지 않으므로,
    확인 봉 수는 앱의 가정이다(일봉 5봉·주봉 2봉으로 호출).
    마커는 확인이 끝난 봉에 찍는다.
    """
    above = view["close"] >= view["무릎(파랑)"]
    cross = above & ~above.shift(1, fill_value=False)
    out = pd.Series(False, index=view.index)
    idx = list(view.index)
    for pos, is_cross in enumerate(cross):
        if not is_cross:
            continue
        end = pos + confirm_bars
        if end <= len(view) and bool(above.iloc[pos:end].all()):
            out.iloc[end - 1] = True
    return out


def support_break_markers(view: pd.DataFrame) -> pd.DataFrame:
    """어깨/상투 도달 후 지지선(허벅지/허리)을 종가가 이탈한 지점.

    메뉴얼: 어깨에서 70% 매도 후 조정 시 허벅지 이탈이면 남은 물량 전량 매도,
    상투 후 하락 시 허리 이탈이면 정리. 각 지지선 이탈은 도달 이후 첫 이탈만 표시한다.
    반환: date_str, low, label 컬럼 DataFrame.
    """
    rows = []
    for peak_band, support_band, label in [
        ("어깨(초록)", "허벅지(주황)", "지지 이탈 매도 (어깨 후 허벅지 이탈)"),
        ("상투(빨강)", "허리(검정)", "지지 이탈 매도 (상투 후 허리 이탈)"),
    ]:
        reached = view["close"] >= view[peak_band]
        if not reached.any():
            continue
        first_reach = int(reached.to_numpy().argmax())
        after = view.iloc[first_reach + 1:]
        broke = after["close"] < after[support_band]
        if broke.any():
            r = after[broke].iloc[0]
            rows.append({"date_str": r["date_str"], "low": r["low"], "label": label})
    return pd.DataFrame(rows)


def is_faded_knee(view: pd.DataFrame) -> bool:
    """상투·어깨를 찍고 내려와 무릎 아래에 있는 '가짜 무릎'인지.

    메뉴얼: 상투 후 하락해 무릎에 닿은 것은 매수 자리가 아니라 에너지 소멸로 본다.
    표시 구간 안에서 어깨 이상을 찍은 적이 있고 현재가가 무릎 아래면 True.
    """
    if view.empty:
        return False
    last = view.iloc[-1]
    if pd.isna(last["무릎(파랑)"]) or last["close"] >= last["무릎(파랑)"]:
        return False
    return bool((view["close"] >= view["어깨(초록)"]).any())


def enrich_scan_with_finance(rows: list):
    """무릎 아래로 걸러진 종목에만 연간 실적을 병렬 조회해 컬럼을 붙인다."""
    if not rows:
        return rows
    fin_map = {}
    with ThreadPoolExecutor(max_workers=8) as ex:
        futures = {ex.submit(fetch_finance_summary, r["코드"]): r["코드"] for r in rows}
        for f in as_completed(futures):
            c = futures[f]
            try:
                fin_map[c] = f.result() or {}
            except Exception:
                fin_map[c] = {}

    for r in rows:
        fin = fin_map.get(r["코드"]) or {}
        eps = fin.get("eps", np.nan)
        op = fin.get("op", np.nan)
        roe = fin.get("roe", np.nan)
        cur_p = float(r["현재가"])
        r["영업이익(억)"] = None if pd.isna(op) else int(round(op))
        r["PER"] = round(cur_p / eps, 1) if pd.notna(eps) and eps > 0 else None
        r["ROE(%)"] = None if pd.isna(roe) else round(float(roe), 1)
        r["실적연도"] = fin.get("latest_label", "-") if fin else "-"
    return rows


# ── 매수 구간 종목 스캐너 (댕기왕자 투자 메뉴얼 '정석' 필터) ─────────────────
# 메뉴얼: 바닥·발목에서는 투자하지 않고, 무릎을 통과해 지지를 확인한 뒤
# 허벅지 전까지가 매수 허용 구간이다. 상투·어깨를 찍고 내려온 '가짜 무릎'은
# 에너지 소멸로 보고 매수하지 않는다. 그 기준을 기계적 1차 필터로 옮긴다.
BUY_CONFIRM_BARS = 5      # 무릎 통과 후 지지 확인 봉 수(일봉, 차트의 매수 검토 마커와 같은 가정)
BUY_LOOKBACK_BARS = 250   # '최근 1년' 일봉 봉 수(고점 위치·어깨 이력 판정 구간)
BUY_ZONE_RULE = (
    "① 현재가가 무릎(파랑) 이상·허벅지(주황) 미만(매수 허용 구간) "
    f"② 최근 일봉 {BUY_CONFIRM_BARS}봉 연속 종가가 무릎선 이상 유지(지지 확인) "
    f"③ 최근 1년({BUY_LOOKBACK_BARS}봉) 종가가 어깨(초록) 이상을 찍은 적 없음(가짜 무릎 제외) "
    "④ 최근 연간 영업이익 > 0(흑자)"
)
BUY_ZONE_COLUMNS = [
    "종목명", "코드", "시장", "현재가", "무릎 대비(%)", "허벅지까지 여력(%)",
    "1년 고점 위치", "고점 대비(%)", "5봉 지지", "어깨 이력",
    "영업이익(억)", "PER", "ROE(%)", "실적연도",
]
BUY_SORT_OPTIONS = {
    "무릎 대비(%) 오름차순 (무릎에 막 올라탄 순)": ("무릎 대비(%)", True),
    "허벅지까지 여력(%) 큰 순": ("허벅지까지 여력(%)", False),
    "영업이익(억) 큰 순": ("영업이익(억)", False),
    "1년 고점 대비(%) 낮은 순": ("고점 대비(%)", True),
}


def shoulder_history(view: pd.DataFrame, lookback: int = BUY_LOOKBACK_BARS) -> bool:
    """최근 lookback봉 안에서 종가가 어깨(초록) 이상을 찍은 적이 있는지.

    is_faded_knee는 '어깨 이상 이력이 있고 현재가가 무릎 아래'일 때만 True이므로,
    매수 구간(무릎~허벅지) 종목에서 가짜 무릎(에너지 소멸) 위험을 거르는 데는
    이 함수를 따로 쓴다.
    """
    if view is None or len(view) == 0 or "어깨(초록)" not in view.columns:
        return False
    w = view.tail(lookback).dropna(subset=["close", "어깨(초록)"])
    if w.empty:
        return False
    return bool((w["close"] >= w["어깨(초록)"]).any())


def knee_support_count(view: pd.DataFrame, confirm_bars: int = BUY_CONFIRM_BARS) -> int:
    """최근 confirm_bars봉 중 종가가 무릎(파랑)선 이상으로 마감한 봉 수."""
    if view is None or len(view) == 0:
        return 0
    w = view.tail(confirm_bars)
    return int((w["close"] >= w["무릎(파랑)"]).fillna(False).sum())


def _peak_zone_one_year(view: pd.DataFrame, lookback: int = BUY_LOOKBACK_BARS):
    """최근 lookback봉 고가 최고점이 닿은 단계 문구와 그 고가."""
    recent = view.tail(lookback)
    if recent.empty:
        return "-", np.nan
    peak_row = recent.loc[recent["high"].idxmax()]
    peak_p = float(peak_row["high"])
    zone = "무릎 아래"
    for b_name in ["무릎(파랑)", "허벅지(주황)", "허리(검정)", "어깨(초록)", "상투(빨강)"]:
        b_val = float(peak_row[b_name])
        if not np.isnan(b_val) and peak_p >= b_val:
            zone = f"{b_name.split('(')[0]} 이상"
    return zone, peak_p


def buy_zone_metrics(view: pd.DataFrame, confirm_bars: int = BUY_CONFIRM_BARS,
                     lookback: int = BUY_LOOKBACK_BARS) -> dict:
    """현재가가 메뉴얼 정석 매수 구간의 가격 조건 3가지에 맞는지 판정한다(순수 함수).

    view: compute_indicators()로 단계선이 붙은 일봉 DataFrame(최신 봉이 마지막).
          고점 위치·어깨 이력은 뒤의 lookback봉(기본 1년=250봉)만 본다.
    반환 dict: 가격조건_통과(①구간 ②5봉 지지 ③어깨 이력 없음)와 조건별 불리언,
              거리 지표, 제외사유 목록. 흑자(④)는 evaluate_buy_zone에서 판단한다.
    """
    out = {
        "가격조건_통과": False,
        "in_zone": False,
        "support_ok": False,
        "shoulder_history": False,
        "현재가": np.nan,
        "무릎": np.nan,
        "허벅지": np.nan,
        "무릎 대비(%)": np.nan,
        "허벅지까지 여력(%)": np.nan,
        "5봉_지지_봉수": 0,
        "1년 고점 위치": "-",
        "1년 고점 대비(%)": np.nan,
        "제외사유": [],
    }
    if view is None or len(view) == 0:
        out["제외사유"] = ["시세 데이터 없음"]
        return out
    need = ["close", "무릎(파랑)", "허벅지(주황)", "어깨(초록)"]
    if any(c not in view.columns for c in need):
        out["제외사유"] = ["단계선 미계산"]
        return out
    last = view.iloc[-1]
    try:
        cur = float(last["close"])
        knee = float(last["무릎(파랑)"])
        thigh = float(last["허벅지(주황)"])
    except (TypeError, ValueError):
        out["제외사유"] = ["현재가·단계선 계산 불가"]
        return out
    if not all(np.isfinite(v) for v in (cur, knee, thigh)) or cur <= 0 or knee <= 0 or thigh <= 0:
        out["제외사유"] = ["현재가·단계선 계산 불가"]
        return out

    out["현재가"] = cur
    out["무릎"] = knee
    out["허벅지"] = thigh
    out["무릎 대비(%)"] = round((cur / knee - 1.0) * 100.0, 1)
    out["허벅지까지 여력(%)"] = round((thigh / cur - 1.0) * 100.0, 1)

    reasons = []
    # ① 무릎 ≤ 현재가 < 허벅지 (메뉴얼 매수 허용 구간)
    out["in_zone"] = bool(knee <= cur < thigh)
    if not out["in_zone"]:
        if cur < knee:
            reasons.append("무릎 미만(매수 구간 아님)")
        else:
            reasons.append("허벅지 이상(신규 매수 구간 지남)")

    # ② 최근 confirm_bars봉 연속 종가가 무릎선 이상
    cnt = knee_support_count(view, confirm_bars)
    out["5봉_지지_봉수"] = cnt
    out["support_ok"] = bool(len(view) >= confirm_bars and cnt == confirm_bars)
    if not out["support_ok"]:
        reasons.append(f"최근 {confirm_bars}봉 지지 미충족({cnt}/{confirm_bars}봉)")

    # ③ 최근 1년 안에 어깨 이상을 찍은 이력이 있으면 가짜 무릎 위험
    out["shoulder_history"] = shoulder_history(view, lookback)
    if out["shoulder_history"]:
        reasons.append("최근 1년 어깨 이상 이력(가짜 무릎 위험)")

    zone, peak_p = _peak_zone_one_year(view, lookback)
    out["1년 고점 위치"] = zone
    if np.isfinite(peak_p) and peak_p > 0:
        out["1년 고점 대비(%)"] = round((cur / peak_p - 1.0) * 100.0, 1)

    out["제외사유"] = reasons
    out["가격조건_통과"] = bool(out["in_zone"] and out["support_ok"] and not out["shoulder_history"])
    return out


def evaluate_buy_zone(view: pd.DataFrame, op=None, confirm_bars: int = BUY_CONFIRM_BARS,
                      lookback: int = BUY_LOOKBACK_BARS) -> dict:
    """메뉴얼 정석 매수 구간 종목 판정 (가격 조건 + 흑자 조건, 순수 함수).

    op: 최근 연간 영업이익(억원). None·NaN·0 이하는 적자이거나 확인 불가로 본다.
    반환: buy_zone_metrics() 결과에 흑자 판정과 최종 '통과' 여부를 더한 dict.
    """
    out = buy_zone_metrics(view, confirm_bars, lookback)
    try:
        op_val = float(op) if op is not None else np.nan
    except (TypeError, ValueError):
        op_val = np.nan
    out["영업이익(억)"] = None if not np.isfinite(op_val) else int(round(op_val))
    out["profitable"] = bool(np.isfinite(op_val) and op_val > 0)
    if not out["profitable"]:
        out["제외사유"].append("흑자 아님 또는 영업이익 확인 불가")
    out["통과"] = bool(out["가격조건_통과"] and out["profitable"])
    return out


def analyze_buy_zone_stock(item, confirm_bars: int = BUY_CONFIRM_BARS,
                           lookback: int = BUY_LOOKBACK_BARS):
    """한 종목의 매수 구간 후보 지표를 계산한다(현재가가 무릎~허벅지 구간일 때만 반환).

    5봉 지지·어깨 이력은 컬럼으로 함께 남겨 화면 필터에서 켜고 끌 수 있게 한다.
    흑자 여부는 여기서 보지 않고 enrich_scan_with_finance() 뒤에 건다.
    """
    code, name, m_name = item
    try:
        df = fetch_ohlcv(code, "day", years=4)
        if df.empty or len(df) < 320:
            return None
        df = compute_indicators(df, "day", light=True)
        view = df.tail(lookback).reset_index(drop=True)
        m = buy_zone_metrics(view, confirm_bars, lookback)
        if not (np.isfinite(m["현재가"]) and m["in_zone"]):
            return None
        return {
            "종목명": name,
            "코드": code,
            "시장": m_name,
            "현재가": int(round(m["현재가"])),
            "무릎(파랑)": int(round(m["무릎"])),
            "무릎 대비(%)": m["무릎 대비(%)"],
            "허벅지까지 여력(%)": m["허벅지까지 여력(%)"],
            "1년 고점 위치": m["1년 고점 위치"],
            "고점 대비(%)": m["1년 고점 대비(%)"],
            "5봉 지지": f"{'충족' if m['support_ok'] else '미충족'} ({m['5봉_지지_봉수']}/{confirm_bars}봉)",
            "어깨 이력": "있음" if m["shoulder_history"] else "없음",
            "_support_ok": bool(m["support_ok"]),
            "_shoulder_history": bool(m["shoulder_history"]),
        }
    except Exception:
        return None


def scan_buy_zone_candidates(stocks: list, max_workers: int = 10) -> list:
    """후보 종목을 병렬 계산해 현재가가 매수 구간(무릎~허벅지)에 있는 종목만 모은다."""
    rows = []
    if not stocks:
        return rows
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        futures = [ex.submit(analyze_buy_zone_stock, s) for s in stocks]
        for f in as_completed(futures):
            try:
                r = f.result()
            except Exception:
                continue
            if r is not None:
                rows.append(r)
    return rows


def filter_buy_zone_rows(df: pd.DataFrame, require_support: bool = True,
                         exclude_shoulder: bool = True, require_profit: bool = True,
                         sort_col: str = "무릎 대비(%)", ascending: bool = True) -> pd.DataFrame:
    """매수 구간 후보 표에 화면 필터(5봉 지지·가짜 무릎 제외·흑자)와 정렬을 적용한다(순수 함수)."""
    if df is None or len(df) == 0:
        return pd.DataFrame() if df is None else df
    out = df.copy()
    if require_support and "_support_ok" in out.columns:
        out = out[out["_support_ok"].fillna(False).astype(bool)]
    if exclude_shoulder and "_shoulder_history" in out.columns:
        out = out[~out["_shoulder_history"].fillna(False).astype(bool)]
    if require_profit and "영업이익(억)" in out.columns:
        op_num = pd.to_numeric(out["영업이익(억)"], errors="coerce")
        out = out[op_num.notna() & (op_num > 0)]
    if sort_col in out.columns and len(out) > 0:
        out = out.sort_values(sort_col, ascending=ascending, na_position="last")
    return out.reset_index(drop=True)


def analyze_single_stock(item):
    code, name, m_name = item
    try:
        df = fetch_ohlcv(code, "day", years=4)
        if df.empty or len(df) < 320:
            return None
        df = compute_indicators(df, "day")
        last = df.iloc[-1]
        prev = df.iloc[-2]

        cur_p = float(last["close"])
        prev_p = float(prev["close"])
        chg = (cur_p - prev_p) / prev_p * 100.0

        knee = float(last["무릎(파랑)"])
        if np.isnan(knee) or cur_p > knee:
            return None

        if cur_p <= float(last["바닥(빨강)"]):
            stage = "바닥 이하"
        else:
            stage = "바닥~무릎"

        # Check 1-year (250 trading days) high and which band it reached at that peak
        recent = df.tail(250)
        peak_idx = recent["high"].idxmax()
        peak_row = recent.loc[peak_idx]
        peak_p = float(peak_row["high"])
        drawdown_pct = (cur_p - peak_p) / peak_p * 100.0

        peak_zone = "무릎 아래"
        for b_name in ["무릎(파랑)", "허벅지(주황)", "허리(검정)", "어깨(초록)", "상투(빨강)"]:
            b_val = float(peak_row[b_name])
            if not np.isnan(b_val) and peak_p >= b_val:
                peak_zone = f"{b_name.split('(')[0]} 이상"

        knee_gap = (cur_p - knee) / knee * 100.0
        return {
            "종목명": name,
            "코드": code,
            "시장": m_name,
            "현재가": int(cur_p),
            "등락률(%)": round(chg, 2),
            "무릎(파랑)": int(knee),
            "무릎 대비(%)": round(knee_gap, 1),
            "현재 구간": stage,
            "1년 고점 위치": peak_zone,
            "고점 대비(%)": round(drawdown_pct, 1),
        }
    except Exception:
        return None


# ── 초기 화면 기본 종목: 코스피·코스닥 '흑자 기업 중' 최저 위치 자동 선정 ──────
# 첫 화면은 "코스피·코스닥 흑자 기업 중 현재 주가 위치가 가장 낮은 종목"으로 연다.
# 코스피·코스닥 시가총액 상위 100종목씩(시장별 50종목 × 2페이지)에서 일반 주식
# (ETF·ETN·스팩·우선주 제외)의 무릎 대비 괴리율(현재가/무릎-1)을 병렬 계산해 낮은
# 순으로 정렬한 뒤, 낮은 종목부터 소규모 배치(5개)로 최근 연간 영업이익을 조회해
# 첫 흑자 종목에서 멈춘다(전 종목 재무를 긁지 않아 빠르다). 흑자를 하나도 못 찾거나
# 재무 조회가 모두 실패하면 흑자 필터 없이 가장 낮은 종목으로, 그것도 실패하면
# 기존 기본값(신세계)으로 돌린다.
DEFAULT_STOCK = "신세계"
LOWEST_SCAN_PAGES = 2            # 시장별 50종목 × 2페이지 = 시장당 상위 100종목
LOWEST_SCAN_MARKETS = 2          # 코스피 + 코스닥
LOWEST_SCAN_COUNT = LOWEST_SCAN_PAGES * 50 * LOWEST_SCAN_MARKETS
LOWEST_SCAN_WORKERS = 32
LOWEST_PICK_TTL = 1800           # 30분 캐시
PROFIT_CHECK_BATCH = 5           # 흑자 확인 재무 조회 배치 크기
MARKET_LABELS = {"KOSPI": "코스피", "KOSDAQ": "코스닥"}

_PREFERRED_NAME_RE = re.compile(r"\d?우[BC]?$")


def is_common_stock_name(name: str) -> bool:
    """일반 주식이 아닌 이름(우선주·스팩)을 걸러낸다."""
    nm = (name or "").strip()
    if not nm or "스팩" in nm:
        return False
    return not _PREFERRED_NAME_RE.search(nm)


@st.cache_data(ttl=LOWEST_PICK_TTL, show_spinner=False)
def fetch_top_common_stocks(market: str = "ALL", pages: int = LOWEST_SCAN_PAGES) -> list:
    """시가총액 상위 일반 주식 (코드, 종목명, 시장).

    market='ALL'이면 코스피·코스닥을 각각 pages 페이지(50종목씩)만큼 가져온다.
    """
    return [
        (c, n, m) for c, n, m, kind in _fetch_market_rank(market, pages)
        if kind == "stock" and is_common_stock_name(n)
    ]


def stock_position(code: str, name: str, market: str = "KOSPI"):
    """한 종목의 현재가·무릎·무릎 대비 괴리율(%). 계산 불가면 None.

    스캐너의 analyze_single_stock과 달리 무릎 위 종목도 그대로 돌려준다
    (시장 전체가 무릎 위일 때도 가장 낮은 종목을 고를 수 있게).
    """
    try:
        df = fetch_ohlcv(code, "day", years=4)
        if df.empty or len(df) < 320:
            return None
        df = compute_indicators(df, "day", light=True)
        last = df.iloc[-1]
        cur_p = float(last["close"])
        knee = float(last["무릎(파랑)"])
        if not np.isfinite(cur_p) or not np.isfinite(knee) or cur_p <= 0 or knee <= 0:
            return None
        gap = (cur_p / knee - 1) * 100.0
        return {
            "종목명": name,
            "코드": code,
            "시장": market,
            "현재가": int(round(cur_p)),
            "무릎": int(round(knee)),
            "무릎 대비(%)": round(gap, 1),
            "_gap": gap,
        }
    except Exception:
        return None


def all_stock_positions(stocks: list, max_workers: int = LOWEST_SCAN_WORKERS) -> list:
    """여러 종목의 위치(현재가·무릎·괴리율)를 병렬 계산해 성공한 것만 모은다."""
    if not stocks:
        return []
    rows = []
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        futures = [ex.submit(stock_position, c, n, m) for c, n, m in stocks]
        for f in as_completed(futures):
            try:
                r = f.result()
            except Exception:
                continue
            if r is not None:
                rows.append(r)
    return rows


def lowest_position_stock(stocks: list, max_workers: int = LOWEST_SCAN_WORKERS):
    """여러 종목 중 무릎 대비 괴리율이 가장 낮은(가장 아래에 있는) 종목."""
    rows = all_stock_positions(stocks, max_workers)
    if not rows:
        return None
    return min(rows, key=lambda r: r["_gap"])


@st.cache_data(ttl=LOWEST_PICK_TTL, show_spinner=False)
def fetch_latest_annual_op(code: str) -> float:
    """네이버 연간 실적의 최근 실적(비컨센서스) 연도 영업이익(억원). 없으면 NaN.

    흑자 판별만 필요하므로 연간 실적 API에서 '영업이익' 행과 연도 목록만 읽는다.
    """
    if not code or is_index(code):
        return np.nan
    try:
        url = f"https://m.stock.naver.com/api/stock/{code}/finance/annual"
        resp = http_get(url, timeout=10)
        if resp.status_code != 200:
            return np.nan
        fi = (resp.json() or {}).get("financeInfo") or {}
    except Exception:
        return np.nan

    keys, is_actual = [], []
    for c in fi.get("trTitleList") or []:
        k = str(c.get("key") or "").strip()
        if not k:
            continue
        keys.append(k)
        is_actual.append(str(c.get("isConsensus", "N")).upper() != "Y")
    if not keys:
        return np.nan
    cells = {}
    for r in fi.get("rowList") or []:
        if r.get("title") == "영업이익":
            cells = r.get("columns") or {}
            break
    for i in range(len(keys) - 1, -1, -1):  # 최근 실적 연도부터 거꾸로
        if not is_actual[i]:
            continue
        v = _to_num(cells.get(keys[i]))
        if np.isfinite(v):
            return float(v)
    return np.nan


def pick_lowest_profitable(positions: list, batch_size: int = PROFIT_CHECK_BATCH):
    """무릎 대비 가장 낮은 종목부터 흑자(최근 연간 영업이익 > 0)인 첫 종목을 고른다.

    괴리율 오름차순으로 batch_size개씩 묶어 재무를 병렬 조회하고, 배치 안에서도
    괴리율이 가장 낮은 흑자 종목을 골라 반환한다. 흑자가 없으면 None.
    (재무 조회가 실패한 종목은 흑자로 확인되지 않으므로 건너뛴다)
    """
    if not positions:
        return None
    ordered = sorted(positions, key=lambda r: r["_gap"])
    for start in range(0, len(ordered), batch_size):
        batch = ordered[start:start + batch_size]
        ops = {}
        with ThreadPoolExecutor(max_workers=len(batch)) as ex:
            futures = {ex.submit(fetch_latest_annual_op, r["코드"]): r["코드"] for r in batch}
            for f in as_completed(futures):
                c = futures[f]
                try:
                    ops[c] = f.result()
                except Exception:
                    ops[c] = np.nan
        for r in batch:  # 배치 안에서도 괴리율 낮은 순서 유지
            op = ops.get(r["코드"], np.nan)
            if pd.notna(op) and op > 0:
                return {**r, "흑자": True, "영업이익(억)": int(round(float(op)))}
    return None


@st.cache_data(ttl=LOWEST_PICK_TTL, show_spinner=False)
def get_lowest_market_stock(market: str = "ALL"):
    """코스피·코스닥 흑자 기업 중 현재가가 무릎 대비 가장 낮은 종목.

    흑자를 하나도 확인하지 못하면 흑자 필터 없이 최저 위치 종목으로 대체하고,
    위치 계산 자체가 실패하면 None(=기본값 사용)을 돌려준다.
    반환 딕셔너리의 '흑자'는 흑자 필터가 실제로 적용됐는지를 뜻한다.
    """
    try:
        positions = all_stock_positions(fetch_top_common_stocks(market, LOWEST_SCAN_PAGES))
    except Exception:
        return None
    if not positions:
        return None
    try:
        pick = pick_lowest_profitable(positions)
    except Exception:
        pick = None
    if pick:
        return {**pick, "후보수": len(positions)}
    lowest = min(positions, key=lambda r: r["_gap"])
    return {**lowest, "흑자": False, "영업이익(억)": None, "후보수": len(positions)}


# 호환용 별칭(이전 이름으로 부르던 곳이 있어도 동작하게)
get_lowest_kospi_stock = get_lowest_market_stock


if "selected_query" not in st.session_state:
    if fullscreen_mode:
        # 전체보기 중에는 사이드바 위젯이 사라져 세션 키가 비워질 수 있어 보관해 둔 종목으로 복원
        _prefs = dict(DEFAULT_CHART_PREFS)
        _prefs.update(st.session_state.get(CHART_PREFS_KEY) or {})
        st.session_state["selected_query"] = _prefs.get("query") or DEFAULT_STOCK
    else:
        # 보던 종목 복원 우선순위
        #   1) URL `?q=종목코드/지수` → 최저 위치 종목을 조회하지 않고 그 종목을 바로 연다
        #   2) 맨 주소로 다시 들어온 경우 → 마지막으로 보던 종목(메모리 → 런타임 파일)
        #   3) 저장된 종목이 하나도 없을 때만 기존처럼 최저 위치 종목을 자동 선정한다
        _restore_query = initial_query_from_url() or stock_query_for_last_stock(load_last_stock())
        if _restore_query:
            st.session_state["selected_query"] = _restore_query
        else:
            with st.spinner("코스피·코스닥 흑자 기업 중 가장 위치가 낮은 종목을 찾는 중..."):
                auto_pick = get_lowest_market_stock("ALL")
            if auto_pick:
                st.session_state["selected_query"] = auto_pick["종목명"]
                st.session_state["auto_pick"] = auto_pick
            else:
                st.session_state["selected_query"] = DEFAULT_STOCK


# 상단 화면 전환용 탭 이름.
# st.tabs는 버튼 콜백에서 활성 탭을 바꿀 수 없어 '선택 종목 차트 열기'를 눌러도
# 차트 탭으로 넘어가지 않았다. 라디오를 탭 바처럼 두고 선택한 화면만 그린다.
TAB_CHART = "📈 종목·지수 차트"
TAB_BUY = "✅ 매수 구간 종목 스캐너"
TAB_SCAN = "🔍 무릎 아래 종목 스캐너"
TAB_DEEKELLY = "📝 댕기왕자 무릎 아래 종목"
TAB_LABELS = [TAB_CHART, TAB_BUY, TAB_SCAN, TAB_DEEKELLY]


def _current_chart_prefs() -> dict:
    """일반 화면의 선택 종목·탭·조회 설정을 전체보기에서도 유지하도록 복사한다."""
    prefs = dict(DEFAULT_CHART_PREFS)
    prefs.update(st.session_state.get(CHART_PREFS_KEY) or {})
    for prefs_key, widget_key in (
        ("query", "selected_query"),
        ("tf_label", "tf_label"),
        ("use_log", "use_log"),
        ("allow_zoom", "allow_zoom"),
        ("period", "chart_period"),
        ("active_tab", "active_tab"),
    ):
        if widget_key in st.session_state:
            prefs[prefs_key] = st.session_state[widget_key]
    return prefs


def enter_chart_fullscreen():
    """'⛶ 가로 전체보기' 콜백: 현재 선택 종목·설정을 보관하고 전체보기로 전환."""
    st.session_state[CHART_PREFS_KEY] = _current_chart_prefs()
    st.session_state[FULLSCREEN_KEY] = True


def exit_chart_fullscreen():
    """'↩️ 기본 화면으로' 콜백: 전체보기를 닫고 기존 선택 종목·탭·설정을 복원."""
    prefs = dict(DEFAULT_CHART_PREFS)
    prefs.update(st.session_state.get(CHART_PREFS_KEY) or {})
    st.session_state[FULLSCREEN_KEY] = False
    st.session_state["selected_query"] = prefs.get("query") or DEFAULT_STOCK
    st.session_state["tf_label"] = prefs.get("tf_label") or "일봉"
    st.session_state["use_log"] = bool(prefs.get("use_log", True))
    st.session_state["allow_zoom"] = bool(prefs.get("allow_zoom", False))
    st.session_state["chart_period"] = prefs.get("period") or "1년"
    st.session_state["active_tab"] = prefs.get("active_tab") or TAB_CHART


def set_selected_stock(stock_name: str):
    st.session_state["selected_query"] = stock_name
    st.session_state.pop("auto_pick", None)
    # 어느 목록 탭에서 눌러도 차트 화면으로 바로 이동
    st.session_state["active_tab"] = TAB_CHART


def render_suggestion_buttons(query_text: str, prefix: str, heading: bool = False) -> bool:
    """앞글자 검색 후보를 버튼으로 보여준다. 누르면 그 종목 이름으로 차트를 연다.

    입력이 이미 종목·지수 하나로 확정됐거나 후보가 없으면 아무것도 그리지 않는다.
    반환값: 후보 목록을 실제로 그렸는지.
    """
    q = (query_text or "").strip()
    if not q or re.fullmatch(r"\d{6}", q) or is_resolved_stock_query(q):
        return False
    cands = suggest_stocks(q)
    if not cands:
        return False
    if heading:
        st.markdown(f"#### 🔎 '{q}' 검색 결과 {len(cands)}개")
        st.caption(
            "종목을 누르면 바로 차트가 열립니다. 글자를 더 입력하면 목록이 좁혀집니다."
        )
    else:
        st.caption(f"🔎 '{q}' 앞글자 검색 후보 {len(cands)}개 — 누르면 차트가 열립니다")
    for c in cands:
        st.button(
            f"{c['name']} ({c['code']})",
            key=f"{prefix}_sug_{c['code']}",
            on_click=set_selected_stock,
            args=(c["name"],),
            use_container_width=True,
        )
    return True


if fullscreen_mode:
    # 전체보기에서는 사이드바·검색/설정 폼을 숨기고 보관해 둔 조회 설정을 그대로 쓴다.
    _fs_prefs = dict(DEFAULT_CHART_PREFS)
    _fs_prefs.update(st.session_state.get(CHART_PREFS_KEY) or {})
    tf_label = _fs_prefs.get("tf_label") or "일봉"
    use_log = bool(_fs_prefs.get("use_log", True))
    allow_zoom = bool(_fs_prefs.get("allow_zoom", False))
    query = st.session_state.get("selected_query") or _fs_prefs.get("query") or DEFAULT_STOCK
else:
    with st.sidebar:
        st.header("조회 설정")
        query = st.text_input(
            "종목명·종목코드·지수",
            key="selected_query",
            placeholder="앞글자만 입력: 삼성 → 삼성전자·삼성SDI, 005930, 코스피",
            help="앞글자만 입력하고 엔터를 누르면 맞는 종목 이름이 목록으로 뜹니다. 목록에서 누르면 차트가 열립니다.",
        )
        render_suggestion_buttons(query, "side")
        tf_label = st.radio("봉 구분", ["일봉", "주봉"], horizontal=True, key="tf_label")
        if "use_log" not in st.session_state:
            st.session_state["use_log"] = True
        if "allow_zoom" not in st.session_state:
            st.session_state["allow_zoom"] = False
        use_log = st.checkbox("로그 스케일", key="use_log")
        allow_zoom = st.checkbox(
            "차트 드래그/확대 켜기 (모바일 스크롤 시 끄기 권장)", key="allow_zoom"
        )
        st.markdown("---")
        st.caption(
            "※ 본 차트와 스캐너는 공개된 블로그 차트 패턴을 역산·재현한 참고용 지표이며 투자 권유가 아닙니다. "
            "댕기왕자 블로그 차트 34개 지점 대조 기준 평균 절대오차 약 7.4%, 중앙값 3.8%. "
            "최근 글 차트는 블로그가 밸류에이션 목표가에 밴드를 맞춘 경우가 있어 차이가 커질 수 있습니다(3시나리오 계산기로 교차 확인)."
        )

timeframe = "day" if tf_label == "일봉" else "week"

# ── 댕기왕자 블로그 '무릎 아래' 종목 (최근 3개월) ─────────────────────────────
DEEK_DATA_PATH = Path(__file__).resolve().parent / "data" / "deekelly_below_knee.json"
DEEK_SOURCE_URL = "https://blog.naver.com/deekelly"
DEEK_COLUMNS = [
    "작성일", "종목명", "코드", "시장", "블로그 위치", "위치 구분",
    "상승여력/목표가", "핵심 요약", "글 제목", "원문",
]


@st.cache_data(ttl=3600, show_spinner=False)
def load_deekelly_data(path: str = str(DEEK_DATA_PATH)) -> dict:
    """블로그 '무릎 아래' 종목 정리 JSON. 크롤링 없이 레포 파일만 읽는다."""
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        # 파일이 없거나 깨져도 나머지 탭은 살린다
        return {"items": [], "boundary_items": [], "index_items": []}


def filter_deekelly_items(items: list, zone_group: str = "전체", query: str = "") -> list:
    """위치 구분·종목명/코드 검색으로 목록을 거른다(순수 함수)."""
    out = list(items)
    if zone_group and zone_group != "전체":
        if zone_group == "바닥·발목":
            out = [r for r in out if r.get("zone_group") in ("바닥", "발목")]
        else:
            out = [r for r in out if r.get("zone_group") == zone_group]
    q = (query or "").strip()
    if q:
        out = [r for r in out if q in r.get("name", "") or q in r.get("code", "")]
    return out


def deekelly_rows(items: list) -> list:
    """JSON 항목을 표로 쓰기 좋은 dict 목록으로 바꾼다."""
    rows = []
    for r in items:
        hist = r.get("history") or []
        summary = r.get("summary", "")
        if hist:
            prev = "; ".join(f"{h.get('date', '')} {h.get('zone', '')}" for h in hist)
            summary = f"{summary} (이전 글: {prev})"
        rows.append(
            {
                "작성일": r.get("date", ""),
                "종목명": r.get("name", ""),
                "코드": r.get("code", ""),
                "시장": r.get("market", ""),
                "블로그 위치": r.get("zone", ""),
                "위치 구분": r.get("zone_group", ""),
                "상승여력/목표가": r.get("upside", ""),
                "핵심 요약": summary,
                "글 제목": r.get("title", ""),
                "원문": r.get("url", ""),
            }
        )
    return rows


@st.cache_data(ttl=600, show_spinner=False)
def deekelly_current_position(code: str, name: str, market: str):
    """선택 종목의 현재가·앱 기준 무릎 대비 괴리율(%)."""
    return stock_position(code, name, market)


def _is_mobile_client() -> bool:
    """요청 User-Agent로 휴대폰 브라우저인지 대략 판별한다."""
    try:
        for k, v in st.context.headers.items():
            if str(k).lower() == "user-agent":
                ua = str(v).lower()
                return any(tok in ua for tok in ("android", "iphone", "ipad", "mobile"))
    except Exception:
        pass
    return False


def fullscreen_chart_height() -> int:
    """전체보기 차트 높이(px). 휴대폰 가로 화면에 들어가게 낮추고 PC는 넓게 쓴다."""
    return FULLSCREEN_MOBILE_HEIGHT if _is_mobile_client() else FULLSCREEN_DESKTOP_HEIGHT


def prepare_chart_view(query_text: str, timeframe: str, period_label: str):
    """선택 종목·지수의 봉 데이터를 불러 지표를 계산하고 표시 구간만 남긴다.

    일반 차트 화면과 전체보기 화면이 같은 조회·계산 경로를 쓰도록 분리한 헬퍼.
    반환: (데이터 dict 또는 None, 오류 종류 None|'empty'|'error'|'warning', 메시지)
    """
    q_now = (query_text or "").strip()
    if not q_now:
        return None, "empty", ""
    code, name = search_stock(q_now)
    if not code:
        return None, "error", (
            f"'{q_now}'에 해당하는 국내 상장 종목·지수를 찾지 못했습니다. (지수는 '코스피', '코스닥'으로 입력)"
        )
    idx_flag = is_index(code)
    raw_df = fetch_ohlcv(code, timeframe)
    if raw_df.empty or len(raw_df) < 60:
        return None, "warning", f"{name}({code})의 주가 데이터가 충분하지 않습니다."
    df = compute_indicators(raw_df, timeframe)
    bars = PERIOD_BARS[timeframe][period_label]
    view = df.tail(bars).reset_index(drop=True)
    return {"code": code, "name": name, "idx_flag": idx_flag, "view": view, "bars": bars}, None, ""


def summarize_chart_position(view: pd.DataFrame, idx_flag: bool) -> dict:
    """최신 봉 기준 현재가·등락률·현재 추정 위치·행동 구간을 계산한다."""
    last = view.iloc[-1]
    prev = view.iloc[-2] if len(view) >= 2 else last
    chg = (last["close"] - prev["close"]) / prev["close"] * 100.0
    cur_p = last["close"]
    # 현재 위치는 구간명(예: 바닥 ~ 발목 사이)으로 표시하고,
    # 바로 위 단계선까지의 거리도 함께 보여준다.
    zone = describe_price_zone(cur_p, last)
    _above = [
        (b_name.split("(")[0], float(last[b_name]))
        for b_name, _, _, _, _ in BAND_Z
        if pd.notna(last[b_name]) and cur_p < float(last[b_name])
    ]
    if _above:
        _hi_name, _hi_val = _above[0]
        zone = f"{zone} ({_hi_name} 대비 {(cur_p / _hi_val - 1.0) * 100.0:+.1f}%)"
    _zone_name, _action, _action_desc = classify_action(cur_p, last)
    return {
        "last": last, "prev": prev, "chg": chg, "cur_p": cur_p,
        "zone": zone, "zone_name": _zone_name,
        "action": _action, "action_desc": _action_desc,
    }


def build_position_chart(
    view: pd.DataFrame, idx_flag: bool, cur_p: float, timeframe: str,
    allow_zoom: bool, use_log: bool, height: int = 680, compact: bool = False,
):
    """주가 위치 밴드·Slow Stochastic·거래량 3단 차트 Figure를 만든다.

    일반 차트 화면과 전체보기 화면이 같은 표시 규칙을 쓰도록 공유한다.
    compact=True는 전체보기용으로 여백만 줄인다(계산·트레이스는 동일).
    """
    fig = make_subplots(
        rows=3, cols=1, shared_xaxes=True,
        vertical_spacing=0.03,
        row_heights=[0.62, 0.19, 0.19],
    )

    # 호버(마우스 오버) 가격 표기: 종목은 '78,600원', 지수는 '2,543.21p'.
    # y축에 tickformat이 없으면(로그 스케일 등) Plotly가 78.6k 같은 SI 축약을 쓰므로
    # 모든 가격 트레이스에 hovertemplate으로 단위·형식을 직접 지정하고
    # y축에도 hoverformat을 깔아 둔다.
    price_fmt = ",.2f" if idx_flag else ",.0f"
    price_unit = "p" if idx_flag else "원"
    price_ht = f"%{{y:{price_fmt}}}{price_unit}"
    ohlc_ht = (
        f"시가 %{{open:{price_fmt}}}{price_unit}<br>"
        f"고가 %{{high:{price_fmt}}}{price_unit}<br>"
        f"저가 %{{low:{price_fmt}}}{price_unit}<br>"
        f"종가 %{{close:{price_fmt}}}{price_unit}<extra>주가</extra>"
    )
    low_ht = f"저가 %{{customdata:{price_fmt}}}{price_unit}"
    high_ht = f"고가 %{{customdata:{price_fmt}}}{price_unit}"

    # 매수 구간(무릎~허벅지)·매도 구간(어깨~상투) 음영
    for _lo, _hi, _label, _rgba in [
        ("무릎(파랑)", "허벅지(주황)", "매수 구간", "rgba(0,160,60,0.10)"),
        ("어깨(초록)", "상투(빨강)", "분할·전량 매도 구간", "rgba(220,40,40,0.10)"),
    ]:
        fig.add_trace(
            go.Scatter(
                x=view["date_str"], y=view[_hi], mode="lines",
                line=dict(width=0), showlegend=False, hoverinfo="skip",
            ),
            row=1, col=1,
        )
        fig.add_trace(
            go.Scatter(
                x=view["date_str"], y=view[_lo], mode="lines",
                line=dict(width=0), fill="tonexty", fillcolor=_rgba,
                name=_label, hoverinfo="skip", showlegend=not compact,
            ),
            row=1, col=1,
        )

    fig.add_trace(
        go.Candlestick(
            x=view["date_str"],
            open=view["open"], high=view["high"],
            low=view["low"], close=view["close"],
            increasing_line_color="#e61919", increasing_fillcolor="#e61919",
            decreasing_line_color="#1955e6", decreasing_fillcolor="#1955e6",
            name="주가", hovertemplate=ohlc_ht,
        ),
        row=1, col=1,
    )

    for b_name, _, col, lw, dash in BAND_Z:
        fig.add_trace(
            go.Scatter(
                x=view["date_str"], y=view[b_name],
                mode="lines", line=dict(color=col, width=lw, dash=dash),
                name=b_name, hovertemplate=price_ht,
            ),
            row=1, col=1,
        )

    # 매수·매도 마커 (메뉴얼 기준)
    # 매수: 무릎선 통과 후 지지 확인(일봉 5봉·주봉 2봉 연속 종가 유지, 앱 가정)
    _confirm = 5 if timeframe == "day" else 2
    knee_ok = knee_confirmed_cross(view, _confirm)
    if knee_ok.any():
        pts = view[knee_ok]
        fig.add_trace(
            go.Scatter(
                x=pts["date_str"], y=pts["low"] * 0.95,
                customdata=pts["low"], hovertemplate=low_ht,
                mode="markers",
                marker=dict(symbol="triangle-up", size=11, color="#00a03c"),
                name="매수 검토 (무릎 통과 확인)",
            ),
            row=1, col=1,
        )

    # 매도: 어깨선·상투선 종가 상향 통과 지점
    for _band, _label, _color in [
        ("어깨(초록)", "분할 매도 시작 (어깨 도달)", "#ff7f00"),
        ("상투(빨강)", "전량 매도 구간 (상투 도달)", "#d62828"),
    ]:
        _above = view["close"] >= view[_band]
        _cross = _above & ~_above.shift(1, fill_value=False)
        if _cross.any():
            pts = view[_cross]
            fig.add_trace(
                go.Scatter(
                    x=pts["date_str"], y=pts["high"] * 1.05,
                    customdata=pts["high"], hovertemplate=high_ht,
                    mode="markers",
                    marker=dict(symbol="triangle-down", size=11, color=_color),
                    name=_label,
                ),
                row=1, col=1,
            )

    _breaks = support_break_markers(view)
    for _label, _grp in _breaks.groupby("label") if not _breaks.empty else []:
        fig.add_trace(
            go.Scatter(
                x=_grp["date_str"], y=_grp["low"] * 0.92,
                customdata=_grp["low"], hovertemplate=low_ht,
                mode="markers",
                marker=dict(symbol="x", size=12, color="#7a3fa8", line=dict(width=2)),
                name=_label,
            ),
            row=1, col=1,
        )

    fig.add_trace(
        go.Scatter(x=view["date_str"], y=view["slow_k"], mode="lines", line=dict(color="#ff6600", width=1.2), name="Slow %K(12,5)", hovertemplate="%{y:.1f}"),
        row=2, col=1,
    )
    fig.add_trace(
        go.Scatter(x=view["date_str"], y=view["slow_d"], mode="lines", line=dict(color="#7b2cbf", width=1.2), name="Slow %D(5)", hovertemplate="%{y:.1f}"),
        row=2, col=1,
    )

    v_colors = ["#e61919" if c >= o else "#1955e6" for o, c in zip(view["open"], view["close"])]
    fig.add_trace(
        go.Bar(x=view["date_str"], y=view["volume"], marker_color=v_colors, name="거래량", opacity=0.8,
               hovertemplate="%{y:,.0f}주"),
        row=3, col=1,
    )

    legend_cfg = dict(orientation="h", yanchor="bottom", y=1.01, xanchor="left", x=0)
    if compact:
        legend_cfg["font"] = dict(size=9)
        legend_cfg["tracegroupgap"] = 0
        margin_cfg = dict(l=8, r=58, t=34, b=6)
    else:
        margin_cfg = dict(l=15, r=65, t=40, b=20)
    fig.update_layout(
        height=height,
        xaxis_rangeslider_visible=False,
        hovermode="x unified",
        dragmode="zoom" if allow_zoom else False,
        legend=legend_cfg,
        margin=margin_cfg,
    )
    if not allow_zoom:
        fig.update_xaxes(fixedrange=True)
        fig.update_yaxes(fixedrange=True)
    if use_log:
        y_min = float(min(view["low"].min(), view["바닥(빨강)"].min())) * 0.9
        y_max = float(max(view["high"].max(), view["상투(빨강)"].max())) * 1.1
        cand_ticks = []
        for exp in range(2, 8):
            base = 10 ** exp
            for mult in [1, 1.5, 2, 3, 4, 5, 7, 8]:
                v = int(base * mult)
                if y_min <= v <= y_max:
                    cand_ticks.append(v)
        fig.update_yaxes(
            type="log",
            tickvals=cand_ticks,
            ticktext=[f"{v:,}" for v in cand_ticks],
            hoverformat=price_fmt,
            showgrid=True,
            gridcolor="#e5e5e5",
            row=1, col=1,
        )
    else:
        fig.update_yaxes(
            tickformat=",",
            hoverformat=price_fmt,
            showgrid=True,
            gridcolor="#e5e5e5",
            row=1, col=1,
        )
    # 현재가: 빨간 점선은 그대로 두고, 금액 라벨은 캔들·밴드를 가리지 않도록
    # 가격 서브플롯 위에 미리 비워 둔 맨 우측 상단 여백에 붙인다.
    # (예전에는 점선 위 플롯 오른쪽 안쪽에 두어 최근 캔들과 밴드를 덮었다.)
    if idx_flag:
        price_tag = f"현재 {cur_p:,.2f}"
    else:
        price_tag = f"현재가 {fmt_price(cur_p, idx_flag)}"
    _badge_px = 30 if compact else 34        # 라벨 박스가 들어갈 위쪽 여백(px)
    _domain = list(fig.layout.yaxis.domain)  # make_subplots가 정한 1행(가격) 영역
    _reserve = min(0.15, _badge_px / float(max(height, 120)))
    _plot_top = float(_domain[1]) - _reserve
    fig.update_yaxes(domain=[float(_domain[0]), _plot_top], row=1, col=1)
    fig.add_hline(
        y=cur_p, line_dash="dot", line_color="#d62828", line_width=1.3,
        row=1, col=1,
    )
    fig.add_annotation(
        xref="paper", yref="y domain", x=1.0, y=1.0,
        text=f"<b>{price_tag}</b>",
        showarrow=False,
        xanchor="right", yanchor="bottom", yshift=4,
        font=dict(color="#d62828", size=11 if compact else 12),
        bgcolor="rgba(255,255,255,0.95)",
        bordercolor="#d62828", borderwidth=1, borderpad=2 if compact else 3,
    )
    fig.update_yaxes(range=[0, 100], hoverformat=".1f", row=2, col=1)
    fig.update_yaxes(hoverformat=",.0f", row=3, col=1)

    # X축 눈금: 표시 구간 시작~끝을 고르게 7개 지점으로 직접 지정
    tickvals, ticktext = pick_x_ticks(view, timeframe)
    fig.update_xaxes(
        type="category",
        tickmode="array",
        tickvals=tickvals,
        ticktext=ticktext,
    )
    return fig


def render_fullscreen_helper_button():
    """지원 브라우저에서 Fullscreen API + 가로 고정을 시도하는 작은 보조 버튼.

    Streamlit iframe/모바일 브라우저 보안 정책상 차단될 수 있다. 실패해도 아무 일도
    일어나지 않으며, chart_fullscreen 전용 화면 자체는 JS 없이도 동작한다.
    """
    html = """
    <div style="display:flex;">
      <button id="fsbtn" type="button" style="
        width:100%; padding:5px 4px; border:1px solid #bbb; border-radius:8px;
        background:#f6f6f6; color:#333; font-size:11px; cursor:pointer; white-space:nowrap;">
        ⤢ 전체화면
      </button>
    </div>
    <script>
      (function () {
        const btn = document.getElementById("fsbtn");
        const label = "⤢ 전체화면";
        try {
          window.parent.document.addEventListener("fullscreenchange", function () {
            btn.textContent = window.parent.document.fullscreenElement ? "전체화면 해제" : label;
          });
        } catch (e) { /* 부모 문서 접근이 막히면 아래 버튼 동작만 try/catch로 처리 */ }
        btn.addEventListener("click", async function () {
          try {
            const P = window.parent;
            const pdoc = P.document;
            if (pdoc.fullscreenElement) {
              await pdoc.exitFullscreen();
              btn.textContent = label;
              return;
            }
            await pdoc.documentElement.requestFullscreen();
            btn.textContent = "전체화면 해제";
            try {
              if (P.screen && P.screen.orientation && P.screen.orientation.lock) {
                await P.screen.orientation.lock("landscape");
              }
            } catch (e2) { /* 가로 고정은 지원 브라우저에서만 된다 */ }
          } catch (e) {
            btn.textContent = "전체화면 불가 — 직접 가로로";
          }
        });
      })();
    </script>
    """
    try:
        import streamlit.components.v1 as components
        components.html(html, height=38, scrolling=False)
    except Exception:
        # 컴포넌트 호출이 막힌 환경에서도 전용 전체보기 화면은 그대로 동작한다.
        st.caption("휴대폰을 가로로 돌리면 더 넓게 볼 수 있어요.")


active_tab = TAB_CHART if fullscreen_mode else st.radio(
    "화면 선택",
    TAB_LABELS,
    horizontal=True,
    key="active_tab",
    label_visibility="collapsed",
)

if fullscreen_mode:
    # ── 전용 전체보기 모드: 한 줄 요약 + 닫기 버튼 뒤 화면을 차트로 채운다 ──────
    _fs_prefs = dict(DEFAULT_CHART_PREFS)
    _fs_prefs.update(st.session_state.get(CHART_PREFS_KEY) or {})
    period_label = st.session_state.get("chart_period")
    if period_label not in PERIOD_LABELS:
        period_label = _fs_prefs.get("period")
    if period_label not in PERIOD_LABELS:
        period_label = PERIOD_LABELS[0]
    q_now = (st.session_state.get("selected_query") or query or "").strip()
    chart_data, _err_kind, _err_msg = prepare_chart_view(q_now, timeframe, period_label)
    if chart_data is None:
        if _err_kind == "error":
            st.error(_err_msg)
        elif _err_kind == "warning":
            st.warning(_err_msg)
        st.button("↩️ 기본 화면으로", on_click=exit_chart_fullscreen, key="chart_fs_exit")
    else:
        code = chart_data["code"]
        name = chart_data["name"]
        idx_flag = chart_data["idx_flag"]
        view = chart_data["view"]
        remember_last_stock(code, name)
        pos = summarize_chart_position(view, idx_flag)
        cur_p = pos["cur_p"]
        hdr_l, hdr_btn, hdr_exit = st.columns([4.6, 1.2, 1.7], vertical_alignment="center")
        with hdr_l:
            st.markdown(
                "<div style='font-size:0.98rem;font-weight:700;line-height:1.25;"
                "white-space:nowrap;overflow:hidden;text-overflow:ellipsis'>"
                f"{name} ({code}) · 현재가 {fmt_price(cur_p, idx_flag)} ({pos['chg']:+.2f}%) "
                f"· {pos['zone']} · {pos['action']}</div>"
                "<div style='font-size:0.72rem;color:#666;line-height:1.2'>"
                "📱 휴대폰을 가로로 돌리면 더 넓게 볼 수 있어요. "
                f"차트는 드래그·스크롤로 확대/이동할 수 있어요 ({period_label}, {tf_label}).</div>",
                unsafe_allow_html=True,
            )
        with hdr_btn:
            render_fullscreen_helper_button()
        with hdr_exit:
            st.button(
                "↩️ 기본 화면으로",
                on_click=exit_chart_fullscreen,
                key="chart_fs_exit",
                use_container_width=True,
            )
        fig = build_position_chart(
            view, idx_flag, cur_p, timeframe,
            allow_zoom=True, use_log=use_log,
            height=fullscreen_chart_height(), compact=True,
        )
        st.plotly_chart(
            fig,
            use_container_width=True,
            config={
                "scrollZoom": True,
                "displayModeBar": True,
                "displaylogo": False,
                "responsive": True,
            },
        )

elif active_tab == TAB_CHART:
    if "chart_period" not in st.session_state:
        st.session_state["chart_period"] = PERIOD_LABELS[0]
    period_label = st.radio(
        "조회 기간",
        PERIOD_LABELS,
        horizontal=True,
        key="chart_period",
        help="선택한 기간만큼의 일봉·주봉을 차트에 표시합니다(일봉 1년=250봉, 주봉 1년=52봉).",
    )
    bars = PERIOD_BARS[timeframe][period_label]
    q_now = st.session_state["selected_query"].strip()
    auto_pick = st.session_state.get("auto_pick")
    if auto_pick and q_now == auto_pick["종목명"]:
        op = auto_pick.get("영업이익(억)")
        mk = MARKET_LABELS.get(auto_pick.get("시장"), auto_pick.get("시장") or "")
        mk_txt = f"{mk} · " if mk else ""
        if auto_pick.get("흑자"):
            basis = (
                f"코스피·코스닥 시가총액 상위 일반 종목 {auto_pick.get('후보수', LOWEST_SCAN_COUNT)}개 중 "
                f"최근 연간 영업이익이 흑자인 기업 가운데 무릎(파랑) 대비 가장 낮은"
            )
            op_txt = f" · 최근 영업이익 {op:,}억원" if op is not None else ""
        else:
            basis = (
                f"코스피·코스닥 시가총액 상위 일반 종목 {auto_pick.get('후보수', LOWEST_SCAN_COUNT)}개 중 "
                f"흑자 기업을 확인하지 못해 무릎(파랑) 대비 가장 낮은"
            )
            op_txt = ""
        st.caption(
            f"초기 종목: {basis} **{auto_pick['종목명']}**({mk_txt}"
            f"{auto_pick['무릎 대비(%)']:+.1f}%, 현재가 {auto_pick['현재가']:,}원 · "
            f"무릎 {auto_pick['무릎']:,}원{op_txt})을 자동 선택했습니다. 사이드바에서 종목을 바꿀 수 있습니다."
        )
    if q_now and not is_resolved_stock_query(q_now):
        # 앞글자만 입력한 단계: 차트 대신 후보 목록을 먼저 보여주고 고르게 한다.
        if not render_suggestion_buttons(q_now, "main", heading=True):
            st.error(
                f"'{q_now}'에 해당하는 국내 상장 종목·지수를 찾지 못했습니다. "
                "(지수는 '코스피', '코스닥'으로 입력)"
            )
        q_now = ""
    if q_now:
        chart_data, _err_kind, _err_msg = prepare_chart_view(q_now, timeframe, period_label)
        if _err_kind == "error":
            st.error(_err_msg)
        elif _err_kind == "warning":
            st.warning(_err_msg)
        else:
            if chart_data is not None:
                code = chart_data["code"]
                name = chart_data["name"]
                idx_flag = chart_data["idx_flag"]
                view = chart_data["view"]
                remember_last_stock(code, name)
                st.caption(
                    f"차트 표시 구간: {view['date_str'].iloc[0]} ~ {view['date_str'].iloc[-1]} "
                    f"· {len(view):,}봉 ({period_label}, {tf_label})"
                )
                pos = summarize_chart_position(view, idx_flag)
                last = pos["last"]
                prev = pos["prev"]
                chg = pos["chg"]
                cur_p = pos["cur_p"]
                zone = pos["zone"]
                _zone_name = pos["zone_name"]
                _action = pos["action"]
                _action_desc = pos["action_desc"]
                c1, c2, c3, c4 = st.columns(4)
                c1.metric(f"{name} ({code})", fmt_price(cur_p, idx_flag), f"{chg:+.2f}%")
                c2.metric("현재 추정 위치", zone)
                c3.metric("행동 구간 (메뉴얼 기준)", _action, _action_desc, delta_color="off")
                c4.metric("기준일", last["date_str"])

                if is_faded_knee(view):
                    st.warning(
                        "⚠️ 표시 구간에서 어깨 이상을 찍고 내려와 무릎 아래에 있습니다. "
                        "메뉴얼에서는 상투 후 하락해 닿은 무릎을 매수 자리가 아닌 에너지 소멸로 봅니다. "
                        "진짜 무릎은 오랜 바닥·발목 횡보 후 위로 통과하는 경우입니다."
                    )

                _link_col, _fs_col = st.columns([3.6, 1.8])
                with _link_col:
                    st.markdown("[⬇️ 아래 단계별 가격표로 바로 이동](#price-table)")
                with _fs_col:
                    st.button(
                        "⛶ 가로 전체보기",
                        on_click=enter_chart_fullscreen,
                        key="chart_fs_enter",
                        use_container_width=True,
                        help="헤더·표·설명을 숨기고 차트를 화면에 꽉 채워 봅니다. "
                             "휴대폰을 가로로 돌리면 더 넓게 볼 수 있어요.",
                    )

                fig = build_position_chart(
                    view, idx_flag, cur_p, timeframe, allow_zoom, use_log, height=680,
                )
                st.plotly_chart(
                    fig,
                    use_container_width=True,
                    config={"scrollZoom": allow_zoom, "displayModeBar": allow_zoom},
                )
                _confirm = 5 if timeframe == "day" else 2
                st.caption(
                    "초록 음영은 매수 구간(무릎~허벅지), 빨간 음영은 분할·전량 매도 구간(어깨~상투)입니다. "
                    "▲ 매수 검토 마커는 무릎선 통과 후 종가가 무릎선 위에 "
                    f"{_confirm}봉 연속 머문 지점(확인 기간은 앱 가정)이며, "
                    "▼ 마커는 어깨선·상투선을 종가가 처음 넘어선 지점, "
                    "✕ 마커는 어깨 도달 후 허벅지선·상투 도달 후 허리선을 종가가 이탈한 지점(남은 물량 매도 기준)입니다. "
                    "댕기왕자 투자 메뉴얼(blog.naver.com/deekelly/224280566920) 기준 표시로, "
                    "과거 위치 표시일 뿐 수익을 보장하지 않습니다."
                )
                st.markdown('<div id="price-table"></div>', unsafe_allow_html=True)
                st.subheader("단계별 가격표 (최신 기준)")
                table_rows = []
                for b_name, _, _, _, _ in reversed(BAND_Z):
                    val = last[b_name]
                    if pd.notna(val):
                        diff_pct = (val - cur_p) / cur_p * 100.0
                        _act = classify_action(val, last)[1]
                        table_rows.append({
                            "구간": b_name,
                            "가격": fmt_price(val, idx_flag),
                            "현재가 대비": f"{diff_pct:+.1f}%",
                            "이 가격대 행동 (메뉴얼)": _act,
                        })
                st.dataframe(pd.DataFrame(table_rows), use_container_width=True, hide_index=True)
                _sig = float(np.clip(SIG_C0 + SIG_C1 * (last["변동성"] - 0.5), SIG_MIN, SIG_MAX))
                _mult = {
                    b_name: float(last[b_name] / last["기준선"])
                    for b_name in ("허리(검정)", "어깨(초록)", "상투(빨강)")
                    if pd.notna(last[b_name]) and pd.notna(last["기준선"]) and last["기준선"]
                }
                _mult_txt = (
                    " · ".join(f"{k.split('(')[0]} {v:.2f}배" for k, v in _mult.items())
                    if _mult else "-"
                )
                st.caption(
                    f"기준일 {last['date_str']} · 연변동성 {last['변동성']:.0%} · "
                    f"기준선(무릎) {fmt_price(last['기준선'], idx_flag)} · 단계 폭 s={_sig:.2f} "
                    f"(기준선 대비 {_mult_txt}). "
                    "기준선은 고가 120·650봉 이동평균 혼합값 × 1.05이며, 실적 기반 적정주가가 아닙니다. "
                    "‘현재가 대비’는 단계선까지의 거리일 뿐 목표 수익률이 아닙니다."
                )

                # ── 연간 실적 및 밸류에이션 ─────────────────────────────
                fin = {} if idx_flag else fetch_finance_summary(code)
                if fin:
                    st.subheader("📊 연간 실적 및 밸류에이션")
                    st.dataframe(fin["table"], use_container_width=True)
                    st.caption(
                        "단위: 매출액·영업이익·순이익 억원, EPS·BPS·주당배당금 원, 비율 %. "
                        "출처: 네이버 증권 연간 실적. (E)는 증권가 예상(컨센서스) 값입니다."
                    )

                    # ── 재무 안정성·이익의 질 ─────────────────────────────
                    snap = fetch_market_snapshot(code)
                    shares = fin.get("shares_est", np.nan)
                    if pd.isna(shares):
                        mc_eok = snap.get("market_cap_eok", np.nan)
                        if pd.notna(mc_eok) and cur_p > 0:
                            shares = mc_eok * 1e8 / cur_p
                    net_to_op = fin.get("net_to_op", np.nan)
                    net_parent = fin.get("net_parent", np.nan)
                    net_total = fin.get("net_income", np.nan)
                    sel_share = (
                        net_parent / net_total * 100
                        if pd.notna(net_parent) and pd.notna(net_total) and net_total
                        else np.nan
                    )

                    def _num(v, fmt="{:.1f}"):
                        return "-" if v is None or not np.isfinite(v) else fmt.format(v)

                    st.markdown("**🧱 재무 안정성·이익의 질**")
                    s1, s2, s3, s4 = st.columns(4)
                    s1.metric("부채비율", _num(fin.get("debt_ratio"), "{:.1f}%"))
                    s2.metric("당좌비율", _num(fin.get("quick_ratio"), "{:.1f}%"))
                    s3.metric("유보율", _num(fin.get("reserve_ratio"), "{:,.0f}%"))
                    s4.metric("배당수익률", _num(snap.get("dividend_yield"), "{:.2f}%"))
                    s5, s6, s7, s8 = st.columns(4)
                    s5.metric("지배주주순이익 비중", _num(sel_share, "{:.0f}%"))
                    s6.metric("영업이익→지배순이익", _num(net_to_op * 100 if pd.notna(net_to_op) else np.nan, "{:.0f}%"))
                    s7.metric("시가총액", _num(snap.get("market_cap_eok"), "{:,.0f}억"))
                    s8.metric(
                        "52주 고가/저가",
                        f"{fmt_price(snap.get('high52'), idx_flag)} / {fmt_price(snap.get('low52'), idx_flag)}",
                    )
                    st.caption(
                        "부채비율 100% 이하·당좌비율 100% 이상이면 재무가 안정적입니다. 유보율은 내부에 쌓아 둔 이익의 두께, "
                        "지배주주순이익 비중이 낮으면 자회사(비지배) 몫이 크다는 뜻입니다. 영업이익→지배순이익 전환율이 "
                        "100%를 크게 벗어나면 일회성 이익·손실을 의심하세요. 순현금·영업현금흐름은 이 데이터에 없어 아래 체크리스트로 확인합니다."
                    )

                    # ── 증분 영업이익률 (매출 증감분이 영업이익으로 얼마나 이어졌나) ──
                    inc = fin.get("incremental")
                    st.markdown("**📈 증분 영업이익률 — 매출 증감분의 영업이익 기여**")
                    s9, s10, s11, s12 = st.columns(4)
                    if inc:
                        inc_title = f"증분 영업이익률 ({inc['label']} vs {inc['prev_label']})"
                        per_label = (
                            "매출 +100원당 영업이익" if inc["direction"] == "up"
                            else "매출 감소 100원당 영업이익"
                        )
                        s9.metric(inc_title, f"{inc['pct']:+.1f}%")
                        s10.metric(per_label, f"{inc['per_100']:+.1f}원")
                        s11.metric("매출 증감", f"{inc['rev_delta']:+,.0f}억원")
                        s12.metric("영업이익 증감", f"{inc['op_delta']:+,.0f}억원")
                        inc_caption = (
                            f"{inc['text']}. 증분 영업이익률 = Δ영업이익 ÷ Δ매출 × 100으로, 매출 증감분 100원이 "
                            "영업이익으로 얼마나 이어졌는지 보여 줍니다. 기존 영업이익률보다 낮아지고 있다면 "
                            "마케팅비·물류비·환율·제품 믹스 중 어느 쪽 때문인지 아래 체크리스트 12번으로 확인하세요."
                        )
                    else:
                        s9.metric("증분 영업이익률", "-")
                        s10.metric("매출 100원당 영업이익", "-")
                        s11.metric("매출 증감", "-")
                        s12.metric("영업이익 증감", "-")
                        inc_caption = (
                            "증분 영업이익률 = Δ영업이익 ÷ Δ매출 × 100. 최근 2개 연속 확정 실적(컨센서스 제외)이 "
                            "없거나 매출 증감이 0이면 '-'로 표시합니다."
                        )
                    st.caption(inc_caption)

                    # ── 3시나리오 적정주가 계산기 ─────────────────────────
                    st.subheader("🎯 3시나리오 적정주가 계산기 (댕기왕자 방식)")
                    year_opts = fin.get("year_options") or []
                    per_ttm = snap.get("per_trailing", np.nan)
                    per_med = fin.get("per_median", np.nan)
                    if not year_opts or pd.isna(shares) or pd.isna(net_to_op):
                        st.info("매출액·주식수·순이익 전환율 데이터가 부족해 시나리오 계산을 할 수 없습니다.")
                    else:
                        eps_ttm = snap.get("eps_trailing", np.nan)
                        y_default = year_opts[fin.get("default_year", 0)]
                        eps_annual = (
                            y_default["revenue"] * (y_default["op_margin"] / 100) * net_to_op * 1e8 / shares
                            if pd.notna(y_default["op_margin"]) else np.nan
                        )
                        # 최근 TTM 이익이 연간 기준과 크게 다르면 TTM 기준을 기본으로 보여 준다.
                        ttm_first = (
                            pd.notna(eps_ttm) and eps_ttm > 0 and pd.notna(eps_annual) and eps_annual > 0
                            and abs(eps_ttm / eps_annual - 1) >= 0.5
                        )
                        choices = []
                        if pd.notna(eps_ttm) and eps_ttm > 0:
                            choices.append({"kind": "ttm", "label": f"TTM(최근 4분기) · EPS {eps_ttm:,.0f}원"})
                        for opt in year_opts:
                            tag = "실적" if opt["is_actual"] else "예상"
                            choices.append({"kind": "year", "opt": opt,
                                            "label": f"{opt['label']} {tag} · 매출 {opt['revenue']:,.0f}억원"})
                        default_choice = fin.get("default_year", 0) + (1 if choices and choices[0]["kind"] == "ttm" else 0)
                        default_choice = 0 if ttm_first else default_choice
                        y_sel = st.selectbox(
                            "기준(매출·이익 기준)",
                            options=list(range(len(choices))),
                            index=default_choice,
                            format_func=lambda i: choices[i]["label"],
                            key=f"sc_year_{code}",
                        )
                        is_ttm = choices[y_sel]["kind"] == "ttm"
                        if is_ttm:
                            base_rev, opm_now, eps_base = np.nan, np.nan, float(eps_ttm)
                            per_default = per_ttm if pd.notna(per_ttm) and per_ttm > 0 else per_med
                            st.caption(
                                f"기준: TTM(최근 4분기) EPS {eps_ttm:,.0f}원 · 추정 주식수 {shares / 1e4:,.1f}만주 · "
                                f"현재가 {fmt_price(cur_p, idx_flag)} (TTM PER {_num(per_ttm, '{:.1f}배')}) — "
                                "매출·영업이익률 대신 EPS에 성장률을 직접 적용합니다."
                            )
                        else:
                            y_opt = choices[y_sel]["opt"]
                            base_rev, opm_now = y_opt["revenue"], y_opt["op_margin"]
                            eps_base = (
                                base_rev * (opm_now / 100) * net_to_op * 1e8 / shares
                                if pd.notna(opm_now) else np.nan
                            )
                            comparable = (
                                pd.notna(eps_ttm) and eps_ttm > 0 and pd.notna(eps_base) and eps_base > 0
                                and abs(eps_ttm / eps_base - 1) < 0.5
                            )
                            per_default = per_ttm if comparable else per_med
                            st.caption(
                                f"기준: {y_opt['label']} 매출 {base_rev:,.0f}억원 · 영업이익률 {_num(opm_now, '{:.2f}%')} · "
                                f"영업이익→지배순이익 {net_to_op * 100:.0f}% · 추정 주식수 {shares / 1e4:,.1f}만주 · "
                                f"현재가 {fmt_price(cur_p, idx_flag)} (TTM PER {_num(per_ttm, '{:.1f}배')}, 실적연도 PER 중간값 {_num(per_med, '{:.1f}배')})"
                            )
                            if pd.notna(eps_ttm) and eps_ttm > 0 and pd.notna(eps_base) and eps_base > 0:
                                diff_pct = (eps_ttm / eps_base - 1) * 100
                                if abs(diff_pct) >= 50:
                                    st.warning(
                                        f"최근 TTM EPS({eps_ttm:,.0f}원)가 기준 연도 환산 EPS({eps_base:,.0f}원)와 "
                                        f"{diff_pct:+.0f}% 차이납니다. 목표 PER은 실적연도 중간값({_num(per_default, '{:.1f}배')})으로 잡았습니다. "
                                        "기준을 TTM으로 바꾸면 최근 이익을 반영할 수 있습니다."
                                    )
                        if pd.isna(per_default) or per_default <= 0:
                            per_default = fin.get("per_consensus", np.nan)
                        defaults = scenario_defaults(
                            fin.get("revenue_growth_cons"), fin.get("revenue_cagr"),
                            fin.get("op_margin") if is_ttm or pd.isna(opm_now) else opm_now,
                            per_default,
                        )
                        vals, cols3 = {}, st.columns(3)
                        for col, sname in zip(cols3, SCENARIO_NAMES):
                            d = defaults[sname]
                            with col:
                                st.markdown(f"**{sname}**")
                                g_in = st.number_input(
                                    "2년 EPS 성장률(%/년)" if is_ttm else "2년 매출 성장률(%/년)",
                                    min_value=-30.0, max_value=100.0,
                                    value=float(d["성장률"]), step=1.0, key=f"sc_g_{code}_{sname}",
                                )
                                if is_ttm:
                                    m_in = np.nan
                                    st.caption("TTM 기준: 영업이익률 없이 EPS에 성장률을 적용")
                                else:
                                    m_in = st.number_input(
                                        "영업이익률(%)", min_value=-20.0, max_value=80.0,
                                        value=float(d["영업이익률"]), step=0.5, key=f"sc_m_{code}_{sname}",
                                    )
                                p_in = st.number_input(
                                    "목표 PER(배)", min_value=1.0, max_value=100.0,
                                    value=float(d["목표PER"]), step=0.5, key=f"sc_p_{code}_{sname}",
                                )
                            vals[sname] = scenario_valuation(
                                base_rev, g_in, m_in, p_in, net_to_op, shares, cur_p,
                                base_eps=eps_base if is_ttm else None,
                            )

                        def _cell(v, fmt):
                            return "-" if v is None or not np.isfinite(v) else fmt.format(v)

                        rows = []
                        for sname in SCENARIO_NAMES:
                            r = vals[sname]
                            rows.append({
                                "구분": sname,
                                "매출액(억원)": _cell(r["매출액"], "{:,.0f}"),
                                "영업이익(억원)": _cell(r["영업이익"], "{:,.0f}"),
                                "영업이익률(%)": _cell(r["영업이익률"], "{:,.1f}"),
                                "예상 EPS(원)": _cell(r["EPS"], "{:,.0f}"),
                                "목표 PER(배)": _cell(r["목표PER"], "{:,.1f}"),
                                "목표주가(원)": _cell(r["목표주가"], "{:,.0f}"),
                                "상승여력(%)": _cell(r["상승여력"], "{:+.1f}"),
                                "2년 뒤 시가총액(억원)": _cell(r["시가총액"], "{:,.0f}"),
                                "차트 위치": describe_price_zone(r["목표주가"], last),
                            })
                        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

                        b = vals["기본"]
                        m1, m2, m3 = st.columns(3)
                        m1.metric(
                            "기본 시나리오 목표주가", fmt_price(b["목표주가"], idx_flag),
                            _cell(b["상승여력"], "{:+.1f}% (현재가 대비)"),
                        )
                        m2.metric("2년 뒤 예상 시가총액", _cell(b["시가총액"], "{:,.0f}억원"))
                        m3.metric("기본 목표가 차트 위치", describe_price_zone(b["목표주가"], last))
                        st.caption(
                            "※ 댕기왕자 표와 같은 순서(매출액→영업이익→예상 EPS→목표주가)입니다. "
                            "기본 성장률은 2026 컨센서스 매출 성장률(없으면 실적 CAGR), 목표 PER은 실적 연도 PER 중간값(현재 TTM PER이 있으면 참고)으로 잡았습니다. "
                            "성장률·이익률·목표 PER을 바꾸면 세 시나리오가 함께 갱신됩니다. 적자 시나리오는 상승여력이 음수로 나오며, 투자 권유가 아닙니다."
                        )

                    with st.expander("🔎 정성 점검 체크리스트 — 숫자로 안 잡히는 부분"):
                        st.markdown(
                            """
**1. 이익의 질**
- 영업활동현금흐름이 당기순이익보다 크거나 비슷한가? (현금흐름표)
- 자산매각·관계기업 지분법·소송충당 등 일회성 이익이 순이익을 부풀리지 않았는가?

**2. 재무 건전성**
- 순현금/순차입금 = (현금성자산 + 단기금융상품) − (총차입금 + 리스부채)
- 이자보상배율(영업이익 ÷ 이자비용)이 3배 이상인가?

**3. 지배주주 몫**
- 비지배주주순이익 비중이 큰가? (자회사 이익이 지배주주에게 오지 않음)
- 자사주가 많으면 EPS·주당가치가 왜곡된다.

**4. 성장의 근거와 비용**
- 수주잔고·계약잔액이 실제 매출로 이어지는가?
- 신규 공장·설비 준공 일정이 밀리지 않는가? CAPEX·이자비용 부담은?
- 가동률·판가·원가율 추이.

**5. 산업·경쟁 리스크**
- AI 음원·콘텐츠처럼 수익 구조를 흔드는 대체재가 있는가?
- 규제·환율·원자재·경쟁 심화.

**6. 밸류에이션 점검**
- 목표 PER의 근거(과거 밸류에이션 밴드·동종 업계)가 있는가?
- 2년 뒤 기본 시나리오 상승여력이 30% 이상인가? (댕기왕자 기준)
- 기본 목표가가 차트의 어느 단계(무릎~허벅지 등)에 놓이는가?

**7. 운전자본·내부거래**
- 매출채권+재고자산이 총자산에서 차지하는 비중이 과도해 현금이 묶여 있지는 않은가? 늘어난 매출이 현금으로 회수되고 있는가?
- 특수관계인(그룹사) 내부거래 비중이 크지 않은가? 그룹 안에서 매출과 매입이 도는 구조라면 이익의 질을 따로 봐야 한다.

**8. 자회사 이익 소진·판관비**
- 지주·모회사 구조에서 알짜 자회사 이익이 적자 자회사 손실로 소진되지 않는가? (부문별·자회사별 영업손익)
- 판관비 증가율이 매출총이익 증가율을 앞질러 이익 개선을 상쇄하고 있지는 않은가?

**9. 시클리컬 피크아웃·낙관 편향**
- 경기 민감(시클리컬) 업종의 단기 반짝 실적(피크아웃)인가? 사이클 고점 이익에 PER을 곱하고 있지는 않은가?
- 기본 시나리오 상승여력은 부족한데 낙관 시나리오(고PER)에만 기대고 있지는 않은가? 비관·기본·낙관 중 어디에 무게를 두는지 밝혀 두기.

**10. 지분 투자·테마주 구분**
- 장비·서비스 납품으로 매출이 느는 실적 주도주인가, 보유 지분 가치 기대감에 움직이는 테마주인가?
- 언론에 보도된 투자금이 그룹·모회사 몫이 아니라 이 회사(또는 자회사) 몫이 맞는가? 장부상 평가익이 실제 매각·현금 회수로 이어졌는가?
- 기대감이 주가에 이미 선반영되지 않았는가? (영업이익이 적자인데도 주가가 오르는 구조인지)

**11. 반복 매출 전환과 교체비 회수**
- 단발성 제작·수주에서 임대·구독 같은 반복 매출로 넘어가는 과정인가? (수주잔고·계약 고객 수·고객당 연 매출)
- 기존 자산(위성 등)에 고객을 추가할 때 재제작비는 줄더라도 자산 수명·교체 투자(CAPEX)·발사비·운용비·보험료까지 회수되는 구조인가?
- 그 반복 매출이 영업활동현금흐름 흑자 전환으로 이어지고 있는가?

**12. 성장 기여도와 핵심 비용률**
- 전체 매출 비중이 작아 보여도 매출 *증가분*이 어느 지역·제품·사업부에서 나오는지 확인했는가? (예: 해외 비중은 작아도 증가분의 대부분이 해외에서 발생)
- 브랜드·제조사는 광고선전비율(매출 대비 %) 추이와 유입 고객의 재구매 여부, 유통사는 운반비율(운반비 증가액 vs 영업이익 증가액)과 매출총이익률(GPM)을 나란히 확인했는가?
- 증분 영업이익률(Δ영업이익 ÷ Δ매출)이 기존 영업이익률보다 낮아지고 있다면, 마케팅비·물류비·환율·제품 믹스 중 어느 쪽 때문인지 구분했는가?

**13. 영업현금흐름 착시·FCF·감가상각비**
- 재고자산·매출채권이 줄어 영업활동현금흐름이 일시적으로 크게 좋아 보이는 착시(기말 출고·결제 타이밍)는 아닌가?
- 영업활동현금흐름에서 유형·무형자산 취득액(CAPEX)을 뺀 **잉여현금흐름(FCF)**이 전년 대비 실제로 늘었는가?
- 신규 설비·공장이 가동된 뒤 감가상각비 증가를 감당하고도 영업이익이 늘어나는 구조인가?

> 최근 글에서 실제로 적용된 예: 에스엠 순현금 약 4,619억원(리스부채 964억 차감), 지니언스 영업현금흐름 적자,
> 안랩 자사주 제외, 바이넥스 오송 공장 준공 2027-05-31로 지연·투자비 증가,
> 가온전선 매출채권+재고가 총자산의 59.4%(약 1조229억원)·9월 누적 영업현금흐름 -1,589억원 유출·LS전선 그룹거래(누적 매출 6,205억·매입 6,519억),
> 비츠로테크 비츠로셀 이익이 비츠로일렉트릭·넥스텍 적자로 소진(지배주주 순손실 약 23억원)·판관비 +39.5%,
> 버핏 추모 글에서 한국 시장 70% 이상이 시클리컬 제조업이라며 피크아웃과 낙관 시나리오 의존을 경계,
> 미래에셋벤처투자·아주IB투자 스페이스X 테마주(3분기 모두 영업적자, 보도된 약 40억 원은 과거 투자 원금으로 미래에셋그룹·증권 투자분과 구분,
> 아주IB투자 '9293 Titans' 지분은 취득원가 약 39억 원→6월 말 장부가 약 491억 원이나 실제 매각·현금 회수 미확인, 실적이 아닌 기대감 선반영),
> 쎄트렉아이 위성 영상 임대 반복 매출 확대 기대(SpaceEye-T 4개 권역 계약·증권가 추정 고객당 연 70억~80억 원)와
> 위성 수명·교체 투자·발사비·보험·운용비 회수, 영업현금흐름 적자(운전자본) 흑자 전환 시점 확인 필요,
> 푸드웰(2026-12-21): 해외 매출 비중은 약 31%지만 3분기 매출 증가분의 약 89%가 해외에서 발생. 3분기 누적 영업현금흐름이 128.6억 원 늘었으나 그중 약 85억 원(약 2/3)이 재고·매출채권 변동 효과였고, CAPEX 지출이 164.5억 원 더 늘어 FCF는 36억 원 감소(122.2억→86.3억 원). 4분기 연간 해외 매출과 새 설비 감가상각비 부담 확인 필요,
> 에이피알·실리콘투(2026-12-21): 3분기 전년비 매출 100원 증가당 영업이익 증가는 에이피알 16.9원(매출 +3,872억·영익 +655억), 실리콘투 5.2원(매출 +1,250억·영익 +65억). 두 회사 모두 영업이익률이 하락했는데 에이피알은 광고선전비율 17.46%→20.95%(674억→1,619억 원, 환율 영향 병존), 실리콘투는 운반비 +71억 원(60억→132억 원)·매출총이익률 31.56%→28.70%.
                            """
                        )
                elif not idx_flag:
                    st.info("이 종목의 연간 실적 데이터를 네이버 증권에서 가져오지 못했습니다.")

elif active_tab == TAB_BUY:
    st.subheader("✅ 매수 구간 종목 스캐너 (메뉴얼 정석 필터 · 일봉 기준)")
    st.caption(
        "댕기왕자 투자 메뉴얼의 매수 기준을 기계적 1차 필터로 옮긴 목록입니다. "
        f"{BUY_ZONE_RULE}. "
        f"무릎 지지 확인은 일봉 {BUY_CONFIRM_BARS}봉·최근 1년은 {BUY_LOOKBACK_BARS}봉 기준(앱 가정)이고, "
        "지지 확인 봉 수는 차트의 '매수 검토' ▲ 마커와 같은 기준입니다. "
        "스캔 대상은 시가총액 상위 일반 주식(ETF·ETN·스팩·우선주 제외)입니다."
    )

    b_mkt, b_rng, b_go = st.columns([1.8, 1.8, 1.3])
    with b_mkt:
        buy_market_opt = st.selectbox(
            "대상 시장", ["ALL (코스피+코스닥)", "KOSPI", "KOSDAQ"], key="buy_market"
        )
    with b_rng:
        buy_pages_opt = st.selectbox(
            "스캔 범위", [1, 2, 3], index=1,
            format_func=lambda p: f"시장별 상위 {p * 50}종목", key="buy_pages",
        )
    with b_go:
        st.write("")
        st.write("")
        run_buy = st.button(
            "매수 구간 스캔 시작", type="primary", use_container_width=True, key="buy_run"
        )

    bf1, bf2, bf3 = st.columns(3)
    with bf1:
        buy_require_support = st.checkbox(
            f"{BUY_CONFIRM_BARS}봉 지지 확인 (최근 {BUY_CONFIRM_BARS}봉 연속 종가 ≥ 무릎)",
            value=True, key="buy_req_support",
            help="최근 일봉 5봉이 모두 무릎선 위에서 마감했는지 봅니다.",
        )
    with bf2:
        buy_exclude_shoulder = st.checkbox(
            "가짜 무릎 제외 (최근 1년 어깨 이상 이력 없음)",
            value=True, key="buy_excl_shoulder",
            help="최근 1년 안에 종가가 어깨(초록)선 이상을 찍은 적이 있으면 에너지 소멸로 보고 뺍니다.",
        )
    with bf3:
        buy_require_profit = st.checkbox(
            "흑자 기업만 (최근 연간 영업이익 > 0)",
            value=True, key="buy_req_profit",
            help="최근 확정 연도 영업이익이 흑자인 기업만 남깁니다. 재무 조회 실패 종목은 제외됩니다.",
        )

    buy_market_key = buy_market_opt.split()[0]

    if run_buy:
        with st.spinner("일반 주식 목록과 일봉 데이터를 불러와 매수 구간을 계산하는 중..."):
            buy_stock_list = fetch_top_common_stocks(buy_market_key, buy_pages_opt)
            buy_found = scan_buy_zone_candidates(buy_stock_list)
        if buy_found:
            with st.spinner(f"매수 구간 진입 {len(buy_found)}개 종목의 연간 실적을 병렬 조회하는 중..."):
                buy_found = enrich_scan_with_finance(buy_found)
            st.session_state["buy_scan_results"] = pd.DataFrame(buy_found)
        else:
            st.session_state["buy_scan_results"] = pd.DataFrame()
        st.session_state["buy_scan_total"] = len(buy_stock_list)

    if "buy_scan_results" in st.session_state:
        buy_all_df = st.session_state["buy_scan_results"]
        buy_total_cnt = st.session_state.get("buy_scan_total", 0)
        if buy_all_df.empty:
            st.info(f"스캔한 {buy_total_cnt}개 종목 중 현재가가 무릎~허벅지 구간에 있는 종목이 없습니다.")
        else:
            buy_sort_opt = st.selectbox("정렬", list(BUY_SORT_OPTIONS.keys()), key="buy_sort")
            _sort_col, _sort_asc = BUY_SORT_OPTIONS[buy_sort_opt]
            buy_shown = filter_buy_zone_rows(
                buy_all_df,
                require_support=buy_require_support,
                exclude_shoulder=buy_exclude_shoulder,
                require_profit=buy_require_profit,
                sort_col=_sort_col,
                ascending=_sort_asc,
            )
            if buy_shown.empty:
                st.info(
                    f"스캔한 {buy_total_cnt}개 종목 중 무릎~허벅지 구간 진입이 {len(buy_all_df)}개 있었지만, "
                    "선택한 필터 조건을 모두 만족하는 종목이 없습니다. 위 필터를 풀어 보세요."
                )
            else:
                st.success(
                    f"스캔한 {buy_total_cnt}개 종목 중 매수 구간 조건에 맞는 **{len(buy_shown)}개** 종목입니다 "
                    f"(무릎~허벅지 구간 진입 {len(buy_all_df)}개)."
                )
                _show_cols = [c for c in BUY_ZONE_COLUMNS if c in buy_shown.columns]
                st.dataframe(buy_shown[_show_cols], use_container_width=True, hide_index=True)
                st.caption(
                    "무릎 대비(%) = 현재가 ÷ 무릎 − 1, 허벅지까지 여력(%) = 허벅지 ÷ 현재가 − 1입니다. "
                    "5봉 지지·어깨 이력은 위 필터 체크를 풀면 조건 미달 종목도 함께 볼 수 있습니다. "
                    "'어깨 이력'은 최근 1년 종가가 어깨(초록)선 이상을 찍었는지, '1년 고점 위치'는 같은 기간 고가 최고점이 닿은 단계입니다. "
                    "재무 조회에 실패한 종목은 흑자로 확인되지 않아 기본 목록에서 빠집니다."
                )
                buy_pick = st.selectbox(
                    "바로 차트로 볼 종목 선택", buy_shown["종목명"].tolist(), key="buy_pick"
                )
                st.button(
                    "선택 종목 차트 열기", on_click=set_selected_stock, args=(buy_pick,),
                    key="buy_open_chart", type="primary", use_container_width=True,
                )

    st.markdown("---")
    st.caption(
        "※ 투자 권유가 아니라 댕기왕자 투자 메뉴얼 기준 기계적 1차 필터 결과입니다. "
        "실제 매수 전 종목 차트의 재무 안정성·증분 영업이익률·체크리스트 1~13을 직접 확인하세요."
    )

elif active_tab == TAB_SCAN:
    st.subheader("🔍 현재가 ≤ 무릎(파랑) 종목 스캐너 (일봉 기준)")
    st.caption(
        "시가총액 상위 종목 중 현재 주가가 무릎(파랑) 선 아래에 있는 종목을 찾고, 최근 1년 고점 위치와 고점 대비 하락률, "
        "그 종목의 연간 실적(영업이익·PER·ROE)까지 함께 표시합니다. PER은 현재가 ÷ 최근 연간 EPS입니다. "
        "메뉴얼 기준 무릎 아래는 매수 구간이 아니라 관찰 구간입니다. 바닥·발목에서는 투자하지 않고, "
        "무릎 통과와 지지 확인 후 허벅지 전까지를 매수 구간으로 봅니다."
    )

    col_m, col_n, col_f, col_btn = st.columns([1.6, 1.6, 2.0, 1.3])
    with col_m:
        market_opt = st.selectbox("대상 시장", ["ALL (코스피+코스닥)", "KOSPI", "KOSDAQ"])
    with col_n:
        pages_opt = st.selectbox("스캔 범위", [1, 2, 3], index=1, format_func=lambda p: f"시장별 상위 {p * 50}종목")
    with col_f:
        filter_opt = st.selectbox("필터 조건", ["무릎 아래 전체", "허리·어깨 이상 찍고 무릎 아래 하락"])
    with col_btn:
        st.write("")
        st.write("")
        run_scan = st.button("스캔 시작", type="primary", use_container_width=True)

    col_p, col_r = st.columns([1.6, 1.6])
    with col_p:
        only_profit = st.checkbox("흑자 기업만 보기 (최근 영업이익 > 0)", value=False)
    with col_r:
        per_opt = st.selectbox("PER 조건", ["전체", "PER ≤ 15", "PER ≤ 10"])

    market_key = market_opt.split()[0]

    if run_scan:
        with st.spinner("종목 목록과 일봉 데이터를 불러와 계산하는 중..."):
            stock_list = fetch_top_market_stocks(market_key, pages_opt)
            found = []
            with ThreadPoolExecutor(max_workers=10) as ex:
                futures = [ex.submit(analyze_single_stock, s) for s in stock_list]
                for f in as_completed(futures):
                    res = f.result()
                    if res is not None:
                        found.append(res)
        if found:
            with st.spinner(f"무릎 아래 {len(found)}개 종목의 연간 실적을 병렬 조회하는 중..."):
                found = enrich_scan_with_finance(found)

        if found:
            res_df = pd.DataFrame(found)
            col_order = [
                "종목명", "코드", "시장", "현재가", "등락률(%)", "무릎(파랑)", "무릎 대비(%)",
                "영업이익(억)", "PER", "ROE(%)", "실적연도",
                "현재 구간", "1년 고점 위치", "고점 대비(%)",
            ]
            res_df = res_df[[c for c in col_order if c in res_df.columns]]
            res_df = res_df.sort_values("무릎 대비(%)", ascending=True).reset_index(drop=True)
            st.session_state["scan_results"] = res_df
            st.session_state["scan_total"] = len(stock_list)
        else:
            st.session_state["scan_results"] = pd.DataFrame()
            st.session_state["scan_total"] = len(stock_list)

    if "scan_results" in st.session_state:
        res_df = st.session_state["scan_results"]
        total_cnt = st.session_state.get("scan_total", 0)
        if not res_df.empty and filter_opt == "허리·어깨 이상 찍고 무릎 아래 하락":
            res_df = res_df[res_df["1년 고점 위치"].isin(["허리 이상", "어깨 이상", "상투 이상"])].reset_index(drop=True)
        if not res_df.empty and only_profit and "영업이익(억)" in res_df.columns:
            op_num = pd.to_numeric(res_df["영업이익(억)"], errors="coerce")
            res_df = res_df[op_num > 0].reset_index(drop=True)
        if not res_df.empty and per_opt != "전체" and "PER" in res_df.columns:
            limit = 15.0 if per_opt == "PER ≤ 15" else 10.0
            per_num = pd.to_numeric(res_df["PER"], errors="coerce")
            res_df = res_df[per_num.notna() & (per_num <= limit)].reset_index(drop=True)

        if res_df.empty:
            st.info(f"스캔한 {total_cnt}개 종목 중 해당 조건에 맞는 종목이 없습니다.")
        else:
            st.success(f"총 {total_cnt}개 종목 중 조건에 맞는 **{len(res_df)}개** 종목을 찾았습니다.")
            st.dataframe(res_df, use_container_width=True, hide_index=True)

            pick = st.selectbox("바로 차트로 볼 종목 선택", res_df["종목명"].tolist())
            st.button("선택 종목 차트 열기", on_click=set_selected_stock, args=(pick,))

elif active_tab == TAB_DEEKELLY:
    st.subheader("📝 댕기왕자 블로그가 '무릎 아래'라고 한 종목 (최근 3개월)")
    _deek = load_deekelly_data()
    _items = _deek.get("items", [])
    _boundary = _deek.get("boundary_items", [])
    _indices = _deek.get("index_items", [])
    st.caption(
        f"기준 기간 **{_deek.get('window_start', '')} ~ {_deek.get('window_end', '')}** "
        f"(댕기왕자 블로그 글 {_deek.get('collected_at', '')} 기준 48편 전수 확인). "
        "작성일은 글 발행일이고, **블로그 위치는 그 글을 쓴 시점의 평가**라 현재 주가·앱 기준 위치와 다를 수 있습니다. "
        "‘무릎 아래’는 바닥·발목·무릎 아래/이하를 뜻하며, 허벅지·허리·어깨·상투(무릎 위)는 제외했습니다."
    )
    st.markdown(f"원문 블로그: [{DEEK_SOURCE_URL}]({DEEK_SOURCE_URL}) · 투자 권유가 아닌 기록 정리입니다.")

    _grp_counts = {}
    for _r in _items:
        _grp_counts[_r.get("zone_group", "")] = _grp_counts.get(_r.get("zone_group", ""), 0) + 1
    st.markdown(
        " · ".join(
            [
                f"**무릎 아래 {len(_items)}종목**",
                f"바닥 {_grp_counts.get('바닥', 0)}",
                f"발목 {_grp_counts.get('발목', 0)}",
                f"무릎 아래 {_grp_counts.get('무릎 아래', 0)}",
                f"(참고: 무릎 위/부근 {len(_boundary)}종목)",
            ]
        )
    )

    col_z, col_q = st.columns([1.4, 1.8])
    with col_z:
        zone_opt = st.selectbox(
            "위치 구분",
            ["전체", "바닥·발목", "무릎 아래", "바닥", "발목"],
            index=0,
            help="블로그 본문에 적힌 위치 표현으로 나눕니다. ‘발목 통과’처럼 발목을 막 지나 무릎 아래에 있는 종목은 발목으로 묶었습니다.",
        )
    with col_q:
        q_deek = st.text_input("종목명·종목코드 검색", value="", placeholder="예: 현대차, 005380")

    _filtered = filter_deekelly_items(_items, zone_opt, q_deek)
    _rows = sorted(deekelly_rows(_filtered), key=lambda r: r["작성일"], reverse=True)

    if not _rows:
        st.info("조건에 맞는 종목이 없습니다. 위치 구분이나 검색어를 바꿔 보세요.")
    else:
        _df = pd.DataFrame(_rows, columns=DEEK_COLUMNS)
        st.dataframe(
            _df,
            use_container_width=True,
            hide_index=True,
            column_config={
                "작성일": st.column_config.TextColumn("작성일", width="small"),
                "종목명": st.column_config.TextColumn("종목명", width="small"),
                "코드": st.column_config.TextColumn("코드", width="small"),
                "시장": st.column_config.TextColumn("시장", width="small"),
                "블로그 위치": st.column_config.TextColumn("블로그 위치", width="small"),
                "위치 구분": st.column_config.TextColumn("위치 구분", width="small"),
                "상승여력/목표가": st.column_config.TextColumn("상승여력/목표가", width="medium"),
                "핵심 요약": st.column_config.TextColumn("핵심 요약", width="large"),
                "글 제목": st.column_config.TextColumn("글 제목", width="medium"),
                "원문": st.column_config.LinkColumn("원문", display_text="블로그 열기", width="small"),
            },
        )

        _names = [r["종목명"] for r in _rows]
        pick_deek = st.selectbox("바로 차트로 볼 종목 선택", _names, key="deek_pick")
        _sel = next((r for r in _filtered if r.get("name") == pick_deek), None)
        _c1, _c2 = st.columns([1.1, 3.0])
        with _c1:
            st.button(
                "선택 종목 차트 열기",
                on_click=set_selected_stock,
                args=(pick_deek,),
                type="primary",
                use_container_width=True,
            )
        with _c2:
            if _sel:
                _pos = deekelly_current_position(_sel.get("code", ""), _sel.get("name", ""), _sel.get("market", "KOSPI"))
                if _pos:
                    st.caption(
                        f"현재 앱 기준(일봉): 현재가 {_pos['현재가']:,}원 · 무릎 {_pos['무릎']:,}원 · "
                        f"무릎 대비 **{_pos['무릎 대비(%)']:+.1f}%** — "
                        f"블로그 작성일 {_sel.get('date', '')} 기준 위치: ‘{_sel.get('zone', '')}’. "
                        "지금 위치는 달라졌을 수 있으니 차트로 확인하세요."
                    )
                else:
                    st.caption(
                        f"블로그 작성일 {_sel.get('date', '')} 기준 위치: ‘{_sel.get('zone', '')}’. "
                        "현재가·무릎 계산은 지금 불러오지 못했습니다(차트 탭에서 종목을 열어 확인)."
                    )

    with st.expander(f"무릎 위·부근으로 분류해 제외한 종목 ({len(_boundary)})"):
        st.caption(
            "같은 기간 글에서 위치가 허벅지·무릎 통과·상투권 등 **무릎 위**로 언급됐거나, "
            "무릎 아래로 내려오는 조건만 제시된 종목입니다. 목록에는 넣지 않고 참고로만 남깁니다."
        )
        if _boundary:
            _bdf = pd.DataFrame(
                [
                    {
                        "작성일": r.get("date", ""),
                        "종목명": r.get("name", ""),
                        "코드": r.get("code", ""),
                        "블로그 위치": r.get("zone", ""),
                        "상승여력/목표가": r.get("upside", ""),
                        "핵심 요약": r.get("summary", ""),
                        "원문": r.get("url", ""),
                    }
                    for r in _boundary
                ]
            ).sort_values("작성일", ascending=False)
            st.dataframe(
                _bdf,
                use_container_width=True,
                hide_index=True,
                column_config={
                    "핵심 요약": st.column_config.TextColumn("핵심 요약", width="large"),
                    "원문": st.column_config.LinkColumn("원문", display_text="블로그 열기"),
                },
            )
        if _indices:
            st.markdown("**지수(종목 아님)**")
            for r in sorted(_indices, key=lambda x: x.get("date", ""), reverse=True):
                st.markdown(
                    f"- {r.get('date', '')} **{r.get('name', '')}** — {r.get('zone', '')} "
                    f"([{r.get('title', '')[:45]}…]({r.get('url', '')}))"
                )
