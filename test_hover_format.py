"""차트 마우스 오버(hover) 가격 표기 검증.

증상: 로그 스케일 y축에는 tickformat이 없어 Plotly 기본 포맷터가 SI 축약을 써서
     커서를 대면 '78.6k'처럼 보였다.
기대: 종목은 '78,600원'(정수 원·쉼표), 지수는 '2,543.21p'로 표시되고
     어떤 트레이스에도 SI 축약(k, M, ~s 등)이 나오지 않는다.
     일반 화면과 '⛶ 가로 전체보기'가 같은 build_position_chart를 쓰므로 양쪽 모두 검증한다.

1) build_position_chart 단위 테스트(종목/지수 × 로그/선형 × 일반/전체보기)
2) Streamlit AppTest 통합 테스트(실제 화면에 넘어가는 Plotly spec 확인)

실행: python3 test_hover_format.py
"""
import json
import re
import sys
import threading

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from streamlit.testing.v1 import AppTest

FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f" :: {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


# ── 0. app.py의 헬퍼 함수 구간만 추출 ────────────────────────────────────
src = open("app.py", encoding="utf-8").read()


def extract_def(name: str) -> str:
    m = re.search(rf"(?m)^def {re.escape(name)}\(", src)
    assert m, f"app.py에서 def {name} 을 찾지 못했습니다"
    rest = src[m.end():]
    nxt = re.search(r"(?m)^(?:def |@st\.|if |# ──|active_tab =)", rest)
    return src[m.start(): m.end() + nxt.start()] if nxt else src[m.start():]


class _FakeSt:
    def cache_data(self, *args, **kwargs):
        return lambda f: f


ns = {
    "np": np, "pd": pd, "re": re, "go": go, "make_subplots": make_subplots,
    "threading": threading, "st": _FakeSt(),
}
const_src = src[src.index('HEADERS = {"User-Agent"'):src.index("def is_index")]
exec(const_src, ns)
action_src = src[src.index("ACTION_GUIDE = ["):src.index("def classify_action")]
exec(action_src, ns)
for _fn in [
    "is_index", "pick_x_ticks", "fmt_price", "describe_price_zone", "classify_action",
    "knee_confirmed_cross", "support_break_markers", "build_position_chart",
]:
    exec(extract_def(_fn), ns)

build_position_chart = ns["build_position_chart"]
BAND_NAMES = ns["BAND_NAMES"]

FMT_RE = re.compile(r"%\{(\w+):([^}]+)\}")
# d3-format의 SI 접미사 타입(s 또는 ~s)을 쓰는 포맷 지정
SI_FMT_RE = re.compile(r"%\{[^}:]+:[^}]*[s~][^}]*\}")


def render(ht: str, **vals) -> str:
    """hovertemplate의 %{key:fmt}를 Python 포맷으로 흉내 내 실제 표시 문자열을 만든다."""
    body = re.sub(r"<extra>.*?</extra>", "", ht)
    return FMT_RE.sub(lambda m: format(vals[m.group(1)], m.group(2)), body)


def make_view(n: int = 120) -> pd.DataFrame:
    """매수·매도·지지 이탈 마커가 모두 뜨는 합성 DataFrame.

    35봉 횡보(무릎 위아래) → 25봉 상승(어깨·상투 돌파) → 하락(허벅지·허리 이탈).
    """
    t = np.arange(n)
    close = np.empty(n)
    close[:35] = 9800 + 150 * np.sin(np.arange(35) / 3.0)
    close[35:60] = np.linspace(10000, 14600, 25)
    close[60:] = np.linspace(14500, 9200, n - 60)
    open_ = np.concatenate(([close[0]], close[:-1]))
    high = np.maximum(open_, close) + 100
    low = np.minimum(open_, close) - 100
    idx = pd.bdate_range("2025-01-02", periods=n)
    df = pd.DataFrame({
        "date": [d.strftime("%Y%m%d") for d in idx],
        "date_str": [d.strftime("%Y-%m-%d") for d in idx],
        "open": open_, "high": high, "low": low, "close": close,
        "volume": 100000 + 5000 * (t % 17),
        "slow_k": 40 + 20 * np.sin(t / 6.0),
        "slow_d": 45 + 18 * np.sin(t / 8.0),
        "기준선": np.full(n, 10000.0),
        "변동성": np.full(n, 0.5),
    })
    bands = {
        "바닥(빨강)": 8000.0, "발목(보라)": 9000.0, "무릎(파랑)": 10000.0,
        "허벅지(주황)": 11000.0, "허리(검정)": 12000.0,
        "어깨(초록)": 13000.0, "상투(빨강)": 14000.0,
    }
    for k, v in bands.items():
        df[k] = np.full(n, v, dtype=float)
    return df


view = make_view(120)
cur_p = float(view["close"].iloc[-1])

# ── 1. 종목 차트(로그 스케일) ─────────────────────────────────────────────
fig = build_position_chart(view, False, cur_p, "day", False, True)
lay = fig.layout
check("종목·로그: hovermode='x unified' 유지", lay.hovermode == "x unified", lay.hovermode)
check("종목·로그: y축 type=log", lay.yaxis.type == "log", lay.yaxis.type)
# 원인: 로그 축은 tickvals/ticktext만 있고 hoverformat이 비어 있어 SI 축약(78.6k)이 나왔다.
check("종목·로그: y축 hoverformat=',.0f' 지정", lay.yaxis.hoverformat == ",.0f",
      lay.yaxis.hoverformat)
check("종목·로그: y축 눈금 ticktext는 쉼표 숫자(접미사 없음)",
      not any(re.search(r"[kKMG]$", str(t)) for t in (lay.yaxis.ticktext or []))
      and all("," in str(t) for t in (lay.yaxis.ticktext or [])[:3]),
      (lay.yaxis.ticktext or [])[:3])

price_traces = [t for t in fig.data if (t.yaxis in (None, "y")) and t.hoverinfo != "skip"]
check("종목·로그: 가격 영역 트레이스 13개 이상(캔들·밴드 7·마커)",
      len(price_traces) >= 13, [t.name for t in price_traces])
check("종목·로그: 가격 트레이스 모두 hovertemplate 보유",
      all(bool(t.hovertemplate) for t in price_traces),
      [(t.name, t.hovertemplate) for t in price_traces if not t.hovertemplate])
check("종목·로그: 가격 트레이스 모두 '원' 단위 포함",
      all("원" in t.hovertemplate for t in price_traces),
      [(t.name, t.hovertemplate) for t in price_traces if "원" not in t.hovertemplate])
check("종목·로그: 가격 트레이스 어디에도 SI 축약 포맷 없음(s/~)",
      all(not SI_FMT_RE.search(t.hovertemplate) and "~" not in t.hovertemplate
          for t in fig.data if t.hovertemplate),
      [t.hovertemplate for t in fig.data if t.hovertemplate and SI_FMT_RE.search(t.hovertemplate)])
check("종목·로그: 모든 트레이스 hovertemplate에 k/M 접미사 없음",
      all(not re.search(r"\d\s*[kKmM]\b", t.hovertemplate) for t in fig.data if t.hovertemplate))

candle = next((t for t in fig.data if t.type == "candlestick"), None)
check("캔들 트레이스 존재", candle is not None)
if candle is not None:
    ht = candle.hovertemplate
    for part in ["시가 %{open:,.0f}원", "고가 %{high:,.0f}원", "저가 %{low:,.0f}원", "종가 %{close:,.0f}원"]:
        check(f"캔들 hovertemplate 포함: {part}", part in ht, ht)
    check("캔들 hovertemplate: 이름 라벨 extra=주가", "<extra>주가</extra>" in ht, ht)
    out = render(ht, open=78000, high=79000, low=77600, close=78600)
    check("캔들 hover 출력 예시: 78,600원(78.6k 아님)",
          out == "시가 78,000원<br>고가 79,000원<br>저가 77,600원<br>종가 78,600원"
          and "78.6k" not in out, out)

for bn in BAND_NAMES:
    tr = next((t for t in fig.data if t.name == bn), None)
    check(f"밴드 '{bn}' hovertemplate='%{{y:,.0f}}원'",
          tr is not None and tr.hovertemplate == "%{y:,.0f}원",
          None if tr is None else tr.hovertemplate)
knee_tr = next((t for t in fig.data if t.name == "무릎(파랑)"), None)
if knee_tr is not None:
    check("밴드 hover 출력 예시: 78,600원", render(knee_tr.hovertemplate, y=78600) == "78,600원",
          render(knee_tr.hovertemplate, y=78600))

for nm, prefix in [
    ("매수 검토 (무릎 통과 확인)", "저가"),
    ("분할 매도 시작 (어깨 도달)", "고가"),
    ("전량 매도 구간 (상투 도달)", "고가"),
    ("지지 이탈 매도 (어깨 후 허벅지 이탈)", "저가"),
    ("지지 이탈 매도 (상투 후 허리 이탈)", "저가"),
]:
    tr = next((t for t in fig.data if t.name == nm), None)
    ok = (tr is not None and tr.customdata is not None
          and len(tr.customdata) == len(tr.x)
          and tr.hovertemplate == f"{prefix} %{{customdata:,.0f}}원")
    check(f"마커 '{nm}' customdata(실제 저가/고가)·hovertemplate", ok,
          None if tr is None else (tr.hovertemplate, None if tr.customdata is None else len(tr.customdata)))
    if ok:
        v = float(tr.customdata[0])
        check(f"마커 '{nm}' hover 출력 예시", render(tr.hovertemplate, customdata=v) == f"{prefix} {v:,.0f}원",
              render(tr.hovertemplate, customdata=v))

k_tr = next((t for t in fig.data if t.name == "Slow %K(12,5)"), None)
d_tr = next((t for t in fig.data if t.name == "Slow %D(5)"), None)
check("Stoch y축(yaxis2) hoverformat='.1f'", lay.yaxis2.hoverformat == ".1f", lay.yaxis2.hoverformat)
check("Stoch K·D hovertemplate='%{y:.1f}'",
      k_tr is not None and d_tr is not None
      and k_tr.hovertemplate == "%{y:.1f}" and d_tr.hovertemplate == "%{y:.1f}")
vtr = next((t for t in fig.data if t.type == "bar"), None)
check("거래량 y축(yaxis3) hoverformat=',.0f'", lay.yaxis3.hoverformat == ",.0f", lay.yaxis3.hoverformat)
check("거래량 hovertemplate='%{y:,.0f}주'", vtr is not None and vtr.hovertemplate == "%{y:,.0f}주",
      None if vtr is None else vtr.hovertemplate)
if vtr is not None:
    check("거래량 hover 출력 예시: 12,345,678주",
          render(vtr.hovertemplate, y=12345678) == "12,345,678주",
          render(vtr.hovertemplate, y=12345678))

# ── 2. 지수 차트(로그 스케일) ─────────────────────────────────────────────
fig_idx = build_position_chart(view, True, cur_p, "day", False, True)
lay_i = fig_idx.layout
check("지수·로그: y축 hoverformat=',.2f'", lay_i.yaxis.hoverformat == ",.2f", lay_i.yaxis.hoverformat)
price_traces_i = [t for t in fig_idx.data if (t.yaxis in (None, "y")) and t.hoverinfo != "skip"]
check("지수·로그: 가격 트레이스 모두 hovertemplate에 'p' 단위",
      all(t.hovertemplate and re.search(r"p($|<)", t.hovertemplate) for t in price_traces_i)
      and all("원" not in (t.hovertemplate or "") for t in price_traces_i),
      [(t.name, t.hovertemplate) for t in price_traces_i])
candle_i = next((t for t in fig_idx.data if t.type == "candlestick"), None)
if candle_i is not None:
    out_i = render(candle_i.hovertemplate, open=2540.0, high=2550.25, low=2530.5, close=2543.214)
    check("지수 캔들 hover 출력 예시: 2,543.21p(2543p·2.54k 아님)",
          out_i == "시가 2,540.00p<br>고가 2,550.25p<br>저가 2,530.50p<br>종가 2,543.21p"
          and "k" not in out_i, out_i)
band_i = next((t for t in fig_idx.data if t.name == "무릎(파랑)"), None)
if band_i is not None:
    check("지수 밴드 hover 출력 예시: 2,543.21p",
          render(band_i.hovertemplate, y=2543.214) == "2,543.21p",
          render(band_i.hovertemplate, y=2543.214))
buy_i = next((t for t in fig_idx.data if t.name == "매수 검토 (무릎 통과 확인)"), None)
check("지수 마커 hovertemplate도 .2f p", buy_i is not None and buy_i.hovertemplate == "저가 %{customdata:,.2f}p",
      None if buy_i is None else buy_i.hovertemplate)

# ── 3. 선형 스케일(로그 끔) ───────────────────────────────────────────────
fig_lin = build_position_chart(view, False, cur_p, "day", False, False)
check("종목·선형: tickformat=',' 유지 + hoverformat=',.0f'",
      fig_lin.layout.yaxis.tickformat == "," and fig_lin.layout.yaxis.hoverformat == ",.0f",
      (fig_lin.layout.yaxis.tickformat, fig_lin.layout.yaxis.hoverformat))
fig_lin_idx = build_position_chart(view, True, cur_p, "day", False, False)
check("지수·선형: tickformat=',' 유지 + hoverformat=',.2f'",
      fig_lin_idx.layout.yaxis.tickformat == "," and fig_lin_idx.layout.yaxis.hoverformat == ",.2f",
      (fig_lin_idx.layout.yaxis.tickformat, fig_lin_idx.layout.yaxis.hoverformat))
check("선형·로그의 트레이스별 hovertemplate 동일",
      [(t.name, t.hovertemplate) for t in fig_lin.data] == [(t.name, t.hovertemplate) for t in fig.data])

# ── 4. 가로 전체보기(compact) ─────────────────────────────────────────────
fig_fs = build_position_chart(view, False, cur_p, "day", True, True, height=320, compact=True)
check("전체보기: 높이만 다르고 hover 설정은 일반 화면과 동일",
      fig_fs.layout.height == 320
      and fig_fs.layout.yaxis.hoverformat == ",.0f"
      and fig_fs.layout.hovermode == "x unified"
      and [(t.name, t.hovertemplate) for t in fig_fs.data]
      == [(t.name, t.hovertemplate) for t in fig.data])
fig_fs_idx = build_position_chart(view, True, cur_p, "day", True, True, height=740, compact=True)
check("전체보기(지수): hoverformat ',.2f'·p 단위 반영",
      fig_fs_idx.layout.yaxis.hoverformat == ",.2f"
      and all("p" in (t.hovertemplate or "") for t in fig_fs_idx.data
              if (t.yaxis in (None, "y")) and t.hoverinfo != "skip"))


# ── 5. AppTest: 실제 앱 화면에 넘어가는 Plotly spec ─────────────────────────
def exc_msgs(at):
    return [getattr(e, "message", None) or getattr(e, "value", None) for e in at.exception]


def plotly_spec(at):
    els = at.get("plotly_chart")
    return json.loads(els[0].proto.spec) if els else None


def by_key(seq, key):
    return next((x for x in seq if getattr(x, "key", None) == key), None)


def spec_price_traces(spec):
    return [d for d in spec["data"]
            if d.get("yaxis", "y") in ("y", None) and d.get("hoverinfo") != "skip"]


at = AppTest.from_file("app.py", default_timeout=300).run()
check("앱 첫 실행 예외 없음", not at.exception, exc_msgs(at))
q_box = by_key(at.sidebar.text_input, "selected_query")
check("사이드바 종목 입력 상자 존재", q_box is not None)
if q_box is not None:
    q_box.set_value("삼성전자")
    at.run()
    spec = plotly_spec(at)
    check("앱(삼성전자): 예외 없음", not at.exception, exc_msgs(at))
    check("앱(삼성전자): 차트 1개", spec is not None)
    if spec is not None:
        lay_s = spec["layout"]
        check("앱(삼성전자): layout.yaxis.hoverformat=',.0f'",
              lay_s.get("yaxis", {}).get("hoverformat") == ",.0f",
              lay_s.get("yaxis", {}).get("hoverformat"))
        check("앱(삼성전자): hovermode='x unified'", lay_s.get("hovermode") == "x unified",
              lay_s.get("hovermode"))
        check("앱(삼성전자): yaxis2.hoverformat='.1f'·yaxis3.hoverformat=',.0f'",
              lay_s.get("yaxis2", {}).get("hoverformat") == ".1f"
              and lay_s.get("yaxis3", {}).get("hoverformat") == ",.0f",
              (lay_s.get("yaxis2", {}).get("hoverformat"), lay_s.get("yaxis3", {}).get("hoverformat")))
        pts = spec_price_traces(spec)
        check("앱(삼성전자): 가격 트레이스 모두 hovertemplate에 '원'·SI 없음",
              len(pts) >= 8
              and all("원" in (d.get("hovertemplate") or "") for d in pts)
              and all(not SI_FMT_RE.search(d.get("hovertemplate") or "") for d in spec["data"] if d.get("hovertemplate")),
              (len(pts), [(d.get("name"), d.get("hovertemplate")) for d in pts if "원" not in (d.get("hovertemplate") or "")]))
        cd_candle = next((d for d in spec["data"] if d.get("type") == "candlestick"), None)
        check("앱(삼성전자): 캔들 hovertemplate '종가 %{close:,.0f}원' 포함",
              cd_candle is not None and "종가 %{close:,.0f}원" in (cd_candle.get("hovertemplate") or ""),
              None if cd_candle is None else cd_candle.get("hovertemplate"))
        norm_pairs = [(d.get("name"), d.get("hovertemplate")) for d in spec["data"]]

        # 로그 스케일 끄기 → 선형 축 경로에서도 같은 표기
        log_cb = by_key(at.checkbox, "use_log")
        check("사이드바 로그 스케일 체크박스 존재", log_cb is not None)
        if log_cb is not None:
            log_cb.set_value(False)
            at.run()
            spec_lin = plotly_spec(at)
            check("앱(삼성전자·선형): 예외 없음", not at.exception, exc_msgs(at))
            if spec_lin is not None:
                lay_l = spec_lin["layout"]
                check("앱(삼성전자·선형): tickformat=','·hoverformat=',.0f'",
                      lay_l.get("yaxis", {}).get("tickformat") == ","
                      and lay_l.get("yaxis", {}).get("hoverformat") == ",.0f",
                      (lay_l.get("yaxis", {}).get("tickformat"), lay_l.get("yaxis", {}).get("hoverformat")))
                check("앱(삼성전자·선형): 트레이스 hovertemplate 동일",
                      [(d.get("name"), d.get("hovertemplate")) for d in spec_lin["data"]] == norm_pairs)
            log_cb.set_value(True)
            at.run()

        # 가로 전체보기 화면도 같은 hover 표기
        fs_btn = by_key(at.button, "chart_fs_enter")
        check("'⛶ 가로 전체보기' 버튼 존재", fs_btn is not None)
        if fs_btn is not None:
            fs_btn.click()
            at.run()
            spec_fs = plotly_spec(at)
            check("앱(전체보기): 예외 없음", not at.exception, exc_msgs(at))
            if spec_fs is not None:
                check("앱(전체보기): hoverformat=',.0f'·같은 hovertemplate",
                      spec_fs["layout"].get("yaxis", {}).get("hoverformat") == ",.0f"
                      and [(d.get("name"), d.get("hovertemplate")) for d in spec_fs["data"]] == norm_pairs)
            ex_btn = by_key(at.button, "chart_fs_exit")
            check("전체보기 닫기 버튼 존재", ex_btn is not None)
            if ex_btn is not None:
                ex_btn.click()
                at.run()

        # 지수(코스피) 차트는 p 단위
        q_box2 = by_key(at.sidebar.text_input, "selected_query")
        if q_box2 is not None:
            q_box2.set_value("코스피")
            at.run()
            spec_i = plotly_spec(at)
            check("앱(코스피): 예외 없음", not at.exception, exc_msgs(at))
            if spec_i is not None:
                lay_i2 = spec_i["layout"]
                check("앱(코스피): hoverformat=',.2f'·p 단위",
                      lay_i2.get("yaxis", {}).get("hoverformat") == ",.2f"
                      and all(re.search(r"p($|<)", d.get("hovertemplate") or "")
                              for d in spec_price_traces(spec_i))
                      and all("원" not in (d.get("hovertemplate") or "") for d in spec_price_traces(spec_i)),
                      lay_i2.get("yaxis", {}).get("hoverformat"))

print()
print("실패:", FAILS if FAILS else "없음")
sys.exit(1 if FAILS else 0)
