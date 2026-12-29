"""현재가 라벨이 차트(캔들·밴드)를 가리지 않고 맨 우측 상단에 배치되는지 검증.

정욱 님 요청: "차트에 현재가 나오는 위치가 차트를 많이 가려. 맨우측 상단 등
그림을 가리지않게 바꿔줘."

1) build_position_chart 단위 테스트(합성 데이터)
   - 현재가 annotation은 플롯 안(xref='x domain', yref='y')이 아니라
     맨 우측 상단(xref='paper', x=1.0, xanchor='right', yref='y domain',
     y=1.0, yanchor='bottom', yshift>0)에 붙는다
   - 가격 서브플롯(yaxis) 위쪽에 라벨 박스가 들어갈 여백을 비워 둔다
     (domain[1] < 1.0, 여백 px >= 라벨 박스 높이 + yshift) → 캔들·밴드를 덮지 않음
   - 일반(680px)·전체보기 휴대폰(320px)·전체보기 PC(740px), 로그/선형,
     종목/지수 모두 같은 규칙
   - 현재가 빨간 점선(hline)은 데이터 좌표(yref='y', y=현재가)에 그대로 남는다
   - 라벨 문자열은 기존처럼 '현재가 78,600원' / 지수 '현재 2,543.21p'
2) Streamlit AppTest 통합 테스트
   - 일반 화면 차트 스펙의 annotation이 우측 상단 배치인지
   - '⛶ 가로 전체보기' 차트 스펙에서도 같은 규칙(휴대폰/PC 높이)인지
   - 현재가 라벨이 지표/밴드 트레이스와 겹치지 않는 위치인지(도메인 계산)

실행: python3 test_price_label_placement.py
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


# ── 0. app.py의 차트 헬퍼 함수 구간만 추출 ─────────────────────────────────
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


def make_view(n: int = 120, base: float = 10000.0) -> pd.DataFrame:
    idx = pd.bdate_range("2025-01-02", periods=n)
    dates = [d.strftime("%Y-%m-%d") for d in idx]
    t = np.arange(n)
    close = base + 0.06 * base * np.sin(t / 12.0) + 0.008 * base * np.cos(t / 5.0)
    open_ = close - 0.004 * base * np.sin(t / 7.0)
    high = np.maximum(open_, close) + 0.012 * base
    low = np.minimum(open_, close) - 0.012 * base
    df = pd.DataFrame({
        "date": [d.strftime("%Y%m%d") for d in idx],
        "date_str": dates,
        "open": open_, "high": high, "low": low, "close": close,
        "volume": 100000 + 5000 * (t % 17),
        "slow_k": 40 + 20 * np.sin(t / 6.0),
        "slow_d": 45 + 18 * np.sin(t / 8.0),
        "기준선": np.full(n, base),
        "변동성": np.full(n, 0.5),
    })
    bands = {
        "바닥(빨강)": base * 0.8, "발목(보라)": base * 0.9, "무릎(파랑)": base,
        "허벅지(주황)": base * 1.1, "허리(검정)": base * 1.2,
        "어깨(초록)": base * 1.3, "상투(빨강)": base * 1.4,
    }
    for k, v in bands.items():
        df[k] = np.full(n, v, dtype=float)
    return df


def price_annotations(fig):
    return [a for a in fig.layout.annotations if "현재" in (a.text or "")]


def badge_px(a) -> float:
    """annotation 박스 높이 어림(px): 글자 줄 높이 + 위아래 여백 + 테두리."""
    size = float(getattr(a.font, "size", None) or 12)
    pad = float(getattr(a, "borderpad", None) or 0)
    bw = float(getattr(a, "borderwidth", None) or 0)
    return size * 1.3 + 2 * pad + 2 * bw


# ── 1. build_position_chart 단위 검증 ─────────────────────────────────────
view = make_view(120)

CASES = [
    # (설명, idx_flag, use_log, allow_zoom, height, compact, cur_p)
    ("일반·로그·종목(680px)", False, True, False, 680, False, float(view["close"].iloc[-1])),
    ("일반·선형·종목(680px)", False, False, False, 680, False, float(view["close"].iloc[-1])),
    ("일반·로그·지수(680px)", True, True, False, 680, False, 2543.21),
    ("전체보기 휴대폰(320px)", False, True, True, 320, True, float(view["close"].iloc[-1])),
    ("전체보기 PC(740px)", False, True, True, 740, True, float(view["close"].iloc[-1])),
    ("전체보기 PC·지수(740px)", True, True, True, 740, True, 2543.21),
]
for label, idx_flag, use_log, allow_zoom, height, compact, cur_p in CASES:
    v = make_view(120, base=1000.0) if idx_flag else view
    fig = build_position_chart(
        v, idx_flag, cur_p, "day", allow_zoom, use_log, height=height, compact=compact,
    )
    annos = price_annotations(fig)
    check(f"[{label}] 현재가 annotation 1개", len(annos) == 1, [a.text for a in annos])
    if not annos:
        continue
    a = annos[0]
    check(f"[{label}] xref=paper · x=1.0 · xanchor=right (우측 끝 정렬)",
          a.xref == "paper" and float(a.x) == 1.0 and a.xanchor == "right",
          (a.xref, a.x, a.xanchor))
    check(f"[{label}] yref=y domain · y=1.0 · yanchor=bottom (플롯 위쪽)",
          a.yref == "y domain" and float(a.y) == 1.0 and a.yanchor == "bottom",
          (a.yref, a.y, a.yanchor))
    check(f"[{label}] yshift>0 (플롯 바깥 위로 띄움)", float(a.yshift or 0) > 0, a.yshift)
    check(f"[{label}] 옛 배치(플롯 안 x domain / 데이터 축 yref=y) 아님",
          a.xref != "x domain" and a.yref != "y", (a.xref, a.yref))
    check(f"[{label}] showarrow 없음(화살표가 캔들을 가리지 않음)", a.showarrow is False)
    # 가격 서브플롯 위쪽에 라벨 박스가 들어갈 여백을 비워 두었는지
    dom = list(fig.layout.yaxis.domain)
    reserve_px = (1.0 - dom[1]) * height
    need_px = float(a.yshift or 0) + badge_px(a)
    check(f"[{label}] 가격 플롯 위쪽 여백 {reserve_px:.0f}px ≥ 라벨 높이 {need_px:.0f}px",
          dom[1] < 1.0 and reserve_px + 0.5 >= need_px and dom[1] >= 0.8,
          (dom, reserve_px, need_px))
    check(f"[{label}] 라벨이 플롯(데이터 영역) 밖: domain_top + yshift ≥ domain_top",
          dom[1] < 1.0 and float(a.y) == 1.0)
    # 아래 두 서브플롯(Stochastic·거래량)은 그대로
    check(f"[{label}] Stochastic·거래량 서브플롯 위치 유지",
          np.allclose(list(fig.layout.yaxis2.domain), [0.2086, 0.3872], atol=1e-6)
          and np.allclose(list(fig.layout.yaxis3.domain), [0.0, 0.1786], atol=1e-6),
          (fig.layout.yaxis2.domain, fig.layout.yaxis3.domain))
    # 현재가 빨간 점선은 데이터 좌표에 그대로
    lines = [s for s in fig.layout.shapes if s.line and s.line.color == "#d62828"]
    check(f"[{label}] 현재가 빨간 점선 유지(yref=y, y=현재가)",
          bool(lines) and lines[0].yref == "y"
          and abs(float(lines[0].y0) - cur_p) < 1e-6 and abs(float(lines[0].y1) - cur_p) < 1e-6,
          [(s.yref, s.y0, s.y1) for s in lines])
    # 라벨 문자열
    txt = (a.text or "").replace("<b>", "").replace("</b>", "")
    if idx_flag:
        check(f"[{label}] 지수 라벨 문자열", "현재 2,543.21" in txt, txt)
    else:
        check(f"[{label}] 종목 라벨 문자열", txt == "현재가 " + ns["fmt_price"](cur_p, False), txt)
    # 라벨 색·박스
    check(f"[{label}] 빨간 글자·테두리",
          getattr(a.font, "color", None) == "#d62828" and a.bordercolor == "#d62828")

# 현재가가 화면 맨 위·맨 아래 어디에 있든 같은 우측 상단 자리
for tag, price in (("현재가 최고가 부근", float(view["high"].max())),
                   ("현재가 최저가 부근", float(view["low"].min())),
                   ("현재가 중간", 10000.0)):
    fig = build_position_chart(view, False, price, "day", False, True, height=680)
    annos = price_annotations(fig)
    check(f"[{tag}] 위치와 무관하게 우측 상단(고정)",
          len(annos) == 1 and annos[0].xref == "paper" and float(annos[0].x) == 1.0
          and annos[0].yref == "y domain" and float(annos[0].y) == 1.0,
          [(a.xref, a.x, a.yref, a.y) for a in annos])

# 차트 데이터는 그대로(라벨 이동이 트레이스·데이터에 영향 없음)
fig_a = build_position_chart(view, False, 10000.0, "day", False, True, height=680)
fig_b = build_position_chart(view, False, 10000.0, "day", True, True, height=320, compact=True)
check("트레이스 이름 구성은 일반/전체보기 동일",
      [t.name for t in fig_a.data] == [t.name for t in fig_b.data])
check("캔들 종가 데이터 그대로",
      list(next(t for t in fig_a.data if t.name == "주가").close) == list(view["close"]))


# ── 2. AppTest: 실제 차트 스펙의 annotation ────────────────────────────────
def exc_msgs(at):
    return [getattr(e, "message", None) or getattr(e, "value", None) for e in at.exception]


def by_key(seq, key):
    return next((x for x in seq if getattr(x, "key", None) == key), None)


def chart_spec(at):
    els = at.get("plotly_chart")
    if not els:
        return None
    spec = json.loads(els[0].proto.spec)
    return spec.get("figure", spec)


def check_spec(label, spec, height_expected=None):
    if spec is None:
        check(f"[{label}] 차트 스펙 존재", False)
        return
    annos = [a for a in spec["layout"].get("annotations", []) if "현재" in (a.get("text") or "")]
    check(f"[{label}] 현재가 annotation 존재", len(annos) == 1, [a.get("text") for a in annos])
    if not annos:
        return
    a = annos[0]
    check(f"[{label}] 우측 상단 배치(xref=paper, x=1.0, xanchor=right, yref='y domain', y=1.0, yanchor=bottom)",
          a.get("xref") == "paper" and float(a.get("x")) == 1.0 and a.get("xanchor") == "right"
          and a.get("yref") == "y domain" and float(a.get("y")) == 1.0 and a.get("yanchor") == "bottom",
          a)
    check(f"[{label}] yshift>0", float(a.get("yshift") or 0) > 0, a.get("yshift"))
    lay = spec["layout"]
    dom = list(lay["yaxis"]["domain"])
    height = float(height_expected or lay.get("height") or 680)
    reserve_px = (1.0 - dom[1]) * height
    size = float((a.get("font") or {}).get("size") or 12)
    pad = float(a.get("borderpad") or 0)
    bw = float(a.get("borderwidth") or 0)
    need_px = float(a.get("yshift") or 0) + size * 1.3 + 2 * pad + 2 * bw
    check(f"[{label}] 위쪽 여백 {reserve_px:.0f}px ≥ 라벨 높이 {need_px:.0f}px (플롯 안쪽 안 덮음)",
          dom[1] < 1.0 and reserve_px + 0.5 >= need_px, (dom, reserve_px, need_px))
    check(f"[{label}] 라벨이 플롯 영역(yaxis domain) 위, paper 위쪽 끝 안",
          float(a.get("y")) == 1.0 and dom[1] < 1.0
          and (dom[1] * height + need_px) <= height + 0.5, (dom, need_px, height))
    check(f"[{label}] 점선은 데이터 좌표(yref='y') 유지",
          any(s.get("yref") == "y" and abs(float(s.get("y0", 0)) - float(s.get("y1", 0))) < 1e-9
              for s in lay.get("shapes", []) if (s.get("line") or {}).get("color") == "#d62828"),
          lay.get("shapes"))
    check(f"[{label}] 데이터 트레이스 유지(주가 캔들 존재)",
          any(d.get("name") == "주가" for d in spec.get("data", [])))


at = AppTest.from_file("app.py", default_timeout=300).run()
check("앱 첫 실행 예외 없음", not at.exception, exc_msgs(at))
by_key(at.sidebar.text_input, "selected_query").set_value("삼성전자")
at.run()
check("삼성전자 조회 예외 없음", not at.exception, exc_msgs(at))
spec_norm = chart_spec(at)
check_spec("일반 화면·삼성전자", spec_norm)
if spec_norm is not None:
    check("[일반 화면·삼성전자] 차트 높이 680", spec_norm["layout"].get("height") == 680,
          spec_norm["layout"].get("height"))
    check("[일반 화면·삼성전자] 라벨 문자열 '현재가 …원'",
          "현재가" in spec_norm["layout"]["annotations"][0].get("text", "")
          and "원" in spec_norm["layout"]["annotations"][0].get("text", ""),
          spec_norm["layout"]["annotations"][0].get("text"))

# 전체보기(휴대폰 320px·PC 740px 어느 쪽이든) 스펙
fs_btn = by_key(at.button, "chart_fs_enter")
check("'⛶ 가로 전체보기' 버튼 존재", fs_btn is not None)
if fs_btn is not None:
    fs_btn.click()
    at.run()
    check("전체보기 예외 없음", not at.exception, exc_msgs(at))
    spec_fs = chart_spec(at)
    check_spec("전체보기", spec_fs)
    if spec_fs is not None:
        h = spec_fs["layout"].get("height")
        check("[전체보기] 높이는 휴대폰 320 또는 PC 740", h in (320, 740), h)
    by_key(at.button, "chart_fs_exit").click()
    at.run()
    check("기본 화면 복원 예외 없음", not at.exception, exc_msgs(at))

# 지수 차트도 같은 배치
by_key(at.sidebar.text_input, "selected_query").set_value("코스피")
at.run()
check("코스피 조회 예외 없음", not at.exception, exc_msgs(at))
spec_idx = chart_spec(at)
check_spec("일반 화면·코스피", spec_idx)
if spec_idx is not None:
    txt = spec_idx["layout"]["annotations"][0].get("text", "").replace("<b>", "").replace("</b>", "")
    check("[일반 화면·코스피] 라벨 '현재 5,211.72' 형식",
          bool(re.fullmatch(r"현재 [\d,]+\.\d{2}", txt)), txt)

print()
print("실패:", FAILS if FAILS else "없음")
sys.exit(1 if FAILS else 0)
