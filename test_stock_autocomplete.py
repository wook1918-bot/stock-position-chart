"""종목 검색 앞글자 자동완성 검증.

정욱 님 요청: "종목찾기할때 전체이름을 다써야하는데 앞글자만 쓰면 종목이름이 뜨게 해줘"

1) 순수 함수 단위 테스트
   - _norm_stock_query: 공백·대소문자 무시 비교 키
   - rank_stock_candidates: 정확 일치 → 앞글자 일치 → 이름 포함 → 코드 앞글자 순,
     중복 제거, limit, 빈 입력 처리
   - _index_candidates: '코스' → 코스피·코스닥 지수 후보
2) 실제 데이터 소스(네이버 증권 자동완성)로 suggest_stocks 확인
   - '삼성'·'삼'·'현'·'에코' 같은 앞글자로 국내 종목 후보가 여러 개 뜨는지
   - '0053' 종목코드 앞글자, '코스' 지수 후보, 빈 문자열/없는 이름 → 빈 목록
   - 네이버가 못 찾는 중간 글자('하이닉')는 시총 상위 목록 폴백으로 보충되는지
   - 외부 호출 실패 시 폴백, search_stock 기존 동작 유지(전체 이름·코드·지수)
3) Streamlit AppTest 통합 테스트
   - '삼성' 입력 → 차트 대신 후보 버튼(삼성전자·삼성전기·삼성SDI…)이 본문·사이드바에 뜸
   - 후보 클릭 → 종목 확정·차트 표시·후보 버튼 사라짐
   - 사이드바 후보 버튼(에코 → 에코프로) 클릭 → 차트 열림
   - 지수 후보('코스' → 코스피 지수) 클릭 → 지수 차트
   - 없는 검색어 → 오류 안내만 표시
   - 전체 이름('삼성전자') 입력은 기존처럼 바로 차트
   - '⛶ 가로 전체보기' → '↩️ 기본 화면으로' 복원 후에도 선택 종목 유지

실행: python3 test_stock_autocomplete.py
"""
import re
import sys

import requests
from streamlit.testing.v1 import AppTest

FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f" :: {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


TAB_CHART = "📈 종목·지수 차트"
HDR = {"User-Agent": "Mozilla/5.0"}


# ── 0. app.py에서 자동완성 헬퍼 구간만 추출 ──────────────────────────────
src = open("app.py", encoding="utf-8").read()


class _FakeSt:
    def cache_data(self, *args, **kwargs):
        return lambda f: f


ns = {"re": re, "requests": requests, "st": _FakeSt(), "HEADERS": HDR}

import urllib.parse  # noqa: E402

ns["urllib"] = type("U", (), {"parse": urllib.parse})

const_src = src[src.index("INDEX_ALIASES = {"):src.index("def is_index")]
exec(const_src, ns)
block = src[src.index("# ── 종목 앞글자 자동완성"):src.index("@st.cache_data(ttl=600)\ndef fetch_ohlcv")]
exec(block, ns)

ns["http_get"] = lambda url, timeout=15: requests.get(url, headers=HDR, timeout=timeout)
_real_fetch_top = lambda market="ALL", pages=2: []  # noqa: E731
ns["fetch_top_market_stocks"] = _real_fetch_top

norm = ns["_norm_stock_query"]
rank = ns["rank_stock_candidates"]
idx_cands = ns["_index_candidates"]
suggest = ns["suggest_stocks"]
resolved = ns["is_resolved_stock_query"]
search_stock = ns["search_stock"]

# ── 1. 순수 함수 ─────────────────────────────────────────────────────────
check("_norm_stock_query: 공백·대소문자 무시", norm(" 삼성 I&C ") == "삼성i&c", norm(" 삼성 I&C "))
check("_norm_stock_query: None/빈 문자열", norm(None) == "" and norm("  ") == "")

items = [
    {"code": "005935", "name": "삼성전자우"},
    {"code": "066570", "name": "LG전자"},
    {"code": "005930", "name": "삼성전자"},
    {"code": "006400", "name": "삼성SDI"},
    {"code": "123456", "name": "한국전자"},
    {"code": "005930", "name": "삼성전자"},  # 중복 코드
]
r_prefix = rank(items, "삼성")
check("rank: '삼성' → 앞글자 일치만, 중복 제거, 입력 순서 유지",
      [x["name"] for x in r_prefix] == ["삼성전자우", "삼성전자", "삼성SDI"],
      [x["name"] for x in r_prefix])
r_exact = rank(items, "삼성전자")
check("rank: 정확히 같은 이름이 맨 앞",
      [x["name"] for x in r_exact][:2] == ["삼성전자", "삼성전자우"],
      [x["name"] for x in r_exact])
r_contains = rank(items, "전자")
check("rank: '전자' → 이름 포함 후보(앞글자 일치 없음)",
      [x["name"] for x in r_contains] == ["삼성전자우", "LG전자", "삼성전자", "한국전자"],
      [x["name"] for x in r_contains])
r_code = rank(items, "0059")
check("rank: '0059' → 코드 앞글자 일치",
      [x["code"] for x in r_code] == ["005935", "005930"], [x["code"] for x in r_code])
r_space = rank(items, "삼성 sdi")
check("rank: 공백·대소문자 무시 정확 일치", [x["name"] for x in r_space][:1] == ["삼성SDI"],
      [x["name"] for x in r_space])
check("rank: limit 적용", len(rank(items, "전자", limit=2)) == 2)
check("rank: 빈 검색어 → 빈 목록", rank(items, "") == [] and rank(items, "   ") == [])
check("rank: 맞는 종목 없음 → 빈 목록", rank(items, "zzzz") == [])
r_mkt = rank([{"code": "005930", "name": "삼성전자", "market": "KOSPI"}], "삼성")
check("rank: 시장 코드 → 한글 시장명", r_mkt and r_mkt[0].get("market") == "코스피", r_mkt)

ic = idx_cands("코스")
check("_index_candidates: '코스' → 코스피·코스닥 지수",
      [(x["code"], x["name"]) for x in ic] == [("KOSPI", "코스피 지수"), ("KOSDAQ", "코스닥 지수")], ic)
ic2 = idx_cands("코스피")
check("_index_candidates: '코스피' → 코스피만", [x["code"] for x in ic2] == ["KOSPI"], ic2)
check("_index_candidates: '삼성' → 없음", idx_cands("삼성") == [])

# ── 2. 실제 네이버 자동완성으로 suggest_stocks ─────────────────────────────
c_sam = suggest("삼성")
names_sam = [x["name"] for x in c_sam]
check("suggest('삼성'): 후보 여러 개", len(c_sam) >= 5, names_sam)
check("suggest('삼성'): 삼성전자·삼성전기·삼성SDI 포함, 앞글자 우선",
      {"삼성전자", "삼성전기", "삼성SDI"} <= set(names_sam[:5])
      and all(n.replace(" ", "").startswith("삼성") for n in names_sam[:5]),
      names_sam[:6])
check("suggest('삼성'): 첫 후보 = 삼성전자(005930)",
      c_sam and c_sam[0]["code"] == "005930" and c_sam[0]["name"] == "삼성전자", c_sam[:1])
check("suggest('삼성'): 시장 표시", c_sam and c_sam[0].get("market") == "코스피", c_sam[:1])

c_ss = suggest("삼")
check("suggest('삼') 1글자도 목록 표시", len(c_ss) >= 5 and c_ss[0]["name"] == "삼성전자", c_ss[:2])

c_hyun = suggest("현")
names_hyun = [x["name"] for x in c_hyun]
check("suggest('현'): 현대차·현대모비스… 앞글자 목록",
      len(c_hyun) >= 5 and names_hyun[0] == "현대차"
      and all(n.startswith("현") for n in names_hyun[:5]), names_hyun[:6])

c_eco = suggest("에코")
names_eco = [x["name"] for x in c_eco]
check("suggest('에코'): 에코프로·에코프로비엠·에코프로머티 등 여러 후보",
      {"에코프로", "에코프로비엠", "에코프로머티"} <= set(names_eco), names_eco)
check("suggest('에코'): 해외 종목(도쿄 '에코') 제외",
      all(x["code"].isdigit() and len(x["code"]) == 6 for x in c_eco), c_eco[:3])

c_code = suggest("0053")
check("suggest('0053'): 코드 앞글자 후보",
      len(c_code) >= 3 and all(x["code"].startswith("0053") for x in c_code[:5])
      and c_code[0]["name"] == "현대차", [(x["code"], x["name"]) for x in c_code[:5]])

c_idx = suggest("코스")
check("suggest('코스'): 지수 후보가 앞에, 뒤에 코스* 종목",
      [(x["code"], x["name"]) for x in c_idx[:2]] == [("KOSPI", "코스피 지수"), ("KOSDAQ", "코스닥 지수")]
      and any(x["name"].startswith("코스") and x["code"].isdigit() for x in c_idx[2:]),
      [(x["code"], x["name"]) for x in c_idx[:4]])
check("suggest('코스피'): 지수 하나만", [x["code"] for x in suggest("코스피")] == ["KOSPI"])
check("suggest('kospi'): 대소문자 무시 지수", [x["code"] for x in suggest("kospi")] == ["KOSPI"])
check("suggest(''): 빈 입력 → []", suggest("") == [] and suggest("   ") == [])
check("suggest(없는 이름): 빈 목록",
      suggest("존재하지않는종목명xyz") == [], suggest("존재하지않는종목명xyz"))

# 확정 여부
check("resolved('삼성') = False (여러 후보)", resolved("삼성") is False)
check("resolved('삼성전자') = True (정확한 이름)", resolved("삼성전자") is True)
check("resolved('005930') = True (6자리 코드)", resolved("005930") is True)
check("resolved('코스피') = True (지수)", resolved("코스피") is True)
check("resolved('코스') = False (지수+종목 후보)", resolved("코스") is False)
check("resolved('현대오토에') = True (후보 하나뿐)", resolved("현대오토에") is True)
check("resolved('없는종목xyz') = False", resolved("없는종목xyz") is False)

# 중간 글자('하이닉')는 네이버 자동완성이 못 찾음 → 시총 상위 목록 폴백으로 보충
ns["fetch_top_market_stocks"] = lambda market="ALL", pages=2: [
    ("005930", "삼성전자", "KOSPI"), ("006400", "삼성SDI", "KOSDAQ"), ("000660", "SK하이닉스", "KOSPI"),
]
c_ni = suggest("하이닉")
check("suggest('하이닉'): 폴백 목록에서 중간 글자 일치 보충",
      [(x["code"], x["name"], x.get("market")) for x in c_ni] == [("000660", "SK하이닉스", "코스피")],
      c_ni)
c_fb = suggest("삼성")
check("suggest('삼성'): 네이버 결과가 있으면 폴백 없이도 앞글자 후보",
      len(c_fb) >= 5 and c_fb[0]["name"] == "삼성전자", [x["name"] for x in c_fb[:3]])


def _boom(url, timeout=15):
    raise requests.ConnectionError("offline")


ns["http_get"] = _boom
check("외부 호출 실패 시 폴백 목록으로 후보 표시",
      [x["name"] for x in suggest("삼성")] == ["삼성전자", "삼성SDI"],
      [x["name"] for x in suggest("삼성")])
ns["http_get"] = lambda url, timeout=15: requests.get(url, headers=HDR, timeout=timeout)
ns["fetch_top_market_stocks"] = _real_fetch_top

# search_stock 기존 동작 유지
check("search_stock('삼성전자') = (005930, 삼성전자)", search_stock("삼성전자") == ("005930", "삼성전자"),
      search_stock("삼성전자"))
check("search_stock('코스피') = 지수", search_stock("코스피") == ("KOSPI", "코스피 지수"), search_stock("코스피"))
check("search_stock('005930') = 코드", search_stock("005930") == ("005930", "삼성전자"), search_stock("005930"))
check("search_stock('삼') = 최우선 후보(삼성전자)",
      search_stock("삼") == ("005930", "삼성전자"), search_stock("삼"))
check("search_stock(없는 이름) = (None, None)", search_stock("존재하지않는종목명xyz") == (None, None))


# ── 3. Streamlit AppTest: 실제 화면 흐름 ──────────────────────────────────
def exc_msgs(at):
    return [getattr(e, "message", None) or getattr(e, "value", None) for e in at.exception]


def by_key(seq, key):
    return next((x for x in seq if getattr(x, "key", None) == key), None)


def chart_spec(at):
    els = at.get("plotly_chart")
    if not els:
        return None
    spec = __import__("json").loads(els[0].proto.spec)
    return spec.get("figure", spec)


def set_query(at, text):
    box = by_key(at.sidebar.text_input, "selected_query")
    box.set_value(text)
    at.run()


at = AppTest.from_file("app.py", default_timeout=300).run()
check("앱 첫 실행 예외 없음", not at.exception, exc_msgs(at))
check("첫 화면엔 자동 선정 종목 차트 1개", chart_spec(at) is not None)

# '삼성' → 후보 목록
set_query(at, "삼성")
check("'삼성' 입력 예외 없음", not at.exception, exc_msgs(at))
main_btns = [b for b in at.button if (b.key or "").startswith("main_sug_")]
side_btns = [b for b in at.button if (b.key or "").startswith("side_sug_")]
check("'삼성': 본문 후보 버튼 여러 개", len(main_btns) >= 5, [(b.key, b.label) for b in main_btns])
check("'삼성': 사이드바 후보 버튼도 표시", len(side_btns) >= 5, len(side_btns))
b_930 = by_key(main_btns, "main_sug_005930")
b_400 = by_key(main_btns, "main_sug_006400")
check("'삼성': 삼성전자 (005930) 버튼", b_930 is not None and b_930.label == "삼성전자 (005930)",
      [(b.key, b.label) for b in main_btns[:3]])
check("'삼성': 삼성SDI (006400) 버튼", b_400 is not None and b_400.label == "삼성SDI (006400)")
check("'삼성': 앞글자 일치가 먼저(첫 후보 = 삼성전자)",
      main_btns and main_btns[0].key == "main_sug_005930", [b.key for b in main_btns[:3]])
check("'삼성': 후보를 고르는 동안엔 차트를 그리지 않음", chart_spec(at) is None)
check("'삼성': 본문에 검색 결과 안내",
      any("'삼성' 검색 결과" in m.value for m in at.markdown),
      [m.value[:40] for m in at.markdown])
check("'삼성': 사이드바에 앞글자 검색 안내",
      any("'삼성' 앞글자 검색 후보" in c.value for c in at.caption),
      [c.value[:40] for c in at.caption])

# 후보 클릭 → 삼성SDI 차트
by_key(at.button, "main_sug_006400").click()
at.run()
check("후보 클릭 예외 없음", not at.exception, exc_msgs(at))
check("후보 클릭: selected_query = 삼성SDI", at.session_state["selected_query"] == "삼성SDI",
      at.session_state["selected_query"])
check("후보 클릭: 사이드바 입력칸에도 삼성SDI",
      by_key(at.sidebar.text_input, "selected_query").value == "삼성SDI")
check("후보 클릭: 후보 버튼 사라짐",
      not any((b.key or "").endswith("_sug_006400") or (b.key or "").startswith("main_sug_")
              for b in at.button), [b.key for b in at.button])
spec_sdi = chart_spec(at)
check("후보 클릭: 삼성SDI 차트 표시", spec_sdi is not None)
metrics = {m.label: m.value for m in at.metric}
check("후보 클릭: 지표 카드 종목명 = 삼성SDI (006400)", "삼성SDI (006400)" in metrics, list(metrics)[:3])
if spec_sdi is not None:
    annos = spec_sdi["layout"].get("annotations", [])
    check("후보 클릭: 현재가 라벨이 맨 우측 상단(paper x=1, y domain 1.0)에 배치",
          bool(annos) and annos[0].get("xref") == "paper" and annos[0].get("x") == 1.0
          and annos[0].get("xanchor") == "right" and annos[0].get("yref") == "y domain"
          and annos[0].get("y") == 1.0 and annos[0].get("yanchor") == "bottom", annos[:1])

# 가로 전체보기 → 기본 화면 복원 시 선택 종목 유지
by_key(at.button, "chart_fs_enter").click()
at.run()
check("전체보기 진입 예외 없음", not at.exception, exc_msgs(at))
check("전체보기: chart_fullscreen=True, 보관된 종목 = 삼성SDI",
      at.session_state.get("chart_fullscreen") is True
      and (at.session_state.get("chart_prefs") or {}).get("query") == "삼성SDI",
      at.session_state.get("chart_prefs"))
by_key(at.button, "chart_fs_exit").click()
at.run()
check("기본 화면 복원 예외 없음", not at.exception, exc_msgs(at))
check("복원: chart_fullscreen=False, selected_query 삼성SDI 유지",
      at.session_state.get("chart_fullscreen") is False and at.session_state["selected_query"] == "삼성SDI")
check("복원: 사이드바 입력칸 삼성SDI, 후보 버튼 없음",
      by_key(at.sidebar.text_input, "selected_query").value == "삼성SDI"
      and not any((b.key or "").startswith(("main_sug_", "side_sug_")) for b in at.button))
check("복원: 차트 다시 표시", chart_spec(at) is not None)

# 사이드바 후보 클릭: '에코' → 에코프로
set_query(at, "에코")
check("'에코' 입력 예외 없음", not at.exception, exc_msgs(at))
side_eco = [b for b in at.button if (b.key or "").startswith("side_sug_")]
check("'에코': 사이드바 후보에 에코프로(086520)·에코프로비엠(247540)",
      by_key(side_eco, "side_sug_086520") is not None
      and by_key(side_eco, "side_sug_086520").label == "에코프로 (086520)"
      and by_key(side_eco, "side_sug_247540") is not None,
      [(b.key, b.label) for b in side_eco[:4]])
by_key(at.button, "side_sug_086520").click()
at.run()
check("사이드바 후보 클릭 예외 없음", not at.exception, exc_msgs(at))
check("사이드바 후보 클릭: selected_query = 에코프로, 차트 표시",
      at.session_state["selected_query"] == "에코프로" and chart_spec(at) is not None)
check("사이드바 후보 클릭: 지표 카드 에코프로 (086520)",
      any(m.label == "에코프로 (086520)" for m in at.metric), [m.label for m in at.metric][:3])

# 지수 후보: '코스' → 코스피 지수
set_query(at, "코스")
check("'코스' 입력 예외 없음", not at.exception, exc_msgs(at))
main_cos = [b for b in at.button if (b.key or "").startswith("main_sug_")]
check("'코스': 지수가 맨 앞 두 후보(코스피 지수·코스닥 지수)",
      [b.key for b in main_cos[:2]] == ["main_sug_KOSPI", "main_sug_KOSDAQ"]
      and main_cos[0].label == "코스피 지수 (KOSPI)",
      [(b.key, b.label) for b in main_cos[:3]])
by_key(at.button, "main_sug_KOSPI").click()
at.run()
check("지수 후보 클릭 예외 없음", not at.exception, exc_msgs(at))
check("지수 후보 클릭: selected_query = 코스피 지수, 차트 표시",
      at.session_state["selected_query"] == "코스피 지수" and chart_spec(at) is not None)
check("지수 차트 지표 카드 = 코스피 지수 (KOSPI)",
      any(m.label == "코스피 지수 (KOSPI)" for m in at.metric), [m.label for m in at.metric][:3])

# 없는 검색어 → 오류만
set_query(at, "존재하지않는종목명xyz")
check("없는 검색어 입력 예외 없음", not at.exception, exc_msgs(at))
check("없는 검색어: 차트 없음, 오류 안내",
      chart_spec(at) is None and any("찾지 못했습니다" in e.value for e in at.error),
      [e.value[:40] for e in at.error])
check("없는 검색어: 후보 버튼 없음",
      not any((b.key or "").startswith(("main_sug_", "side_sug_")) for b in at.button))

# 전체 이름은 기존처럼 바로 차트
set_query(at, "삼성전자")
check("'삼성전자' 입력 예외 없음", not at.exception, exc_msgs(at))
check("'삼성전자': 바로 차트(후보 버튼 없음)",
      chart_spec(at) is not None
      and not any((b.key or "").startswith(("main_sug_", "side_sug_")) for b in at.button)
      and any(m.label == "삼성전자 (005930)" for m in at.metric),
      [m.label for m in at.metric][:3])

print()
print("실패:", FAILS if FAILS else "없음")
sys.exit(1 if FAILS else 0)
