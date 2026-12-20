#!/usr/bin/env python3
"""
시설 단위 지역 키워드 사이트 생성기  (화환 3개 업종 공용)

  config.json + facilities.csv (+ crematorium.csv)  ->  out/   (Cloudflare Pages 업로드용)

  /                        전국 허브 (시도 목록)
  /{시도}{시설명사}/         시도 허브
  /{시군구}{시설명사}/       시군구 허브
  /{시설명}{핵심어}/         시설 페이지  ← 검색어 완전일치, 시설당 1개
  /{시도}화장시설안내/        화장시설 시도 허브 (crematorium.csv 있을 때만, 시설 단위 페이지 없음)
  /sitemap.xml /robots.txt

  페이지 구조·순서는 claude/구조사양서.md §2·§3을 따른다.

업종 전환은 config.json 한 개만 교체:
  장례  facility_noun=장례식장  primary_kw=화환   alt=근조화환/장례식화환/부고화환
  개업  facility_noun=전통시장  primary_kw=개업화환 alt=축하화환/화환
  결혼  facility_noun=예식장    primary_kw=결혼식화환 alt=축하화환/화환

  ribbons/bugo_url은 config에 없으면 해당 블록을 렌더하지 않는다 (버티컬별 선택 콘텐츠).

  python3 build.py            전체
  python3 build.py --stage 1  시설 페이지 30%만 (단계 발행 실험용)
"""
import json, csv, os, shutil, argparse, html, urllib.parse, hashlib, re
from collections import OrderedDict
from datetime import date

# 200 URL 시드 원칙(2026-12-20): 핵심 <200 URL만 index 유지.
# 홈 + 시도 허브 17 + 서울 시군구 허브 + 화장시설 허브 17 + 주요 대학병원·대형 장례식장.
CORE_HINT = (
    "대학교병원", "대학병원", "의료원", "국립중앙의료원", "보라매", "서울의료원",
    "서울대학교병원", "분당서울대", "삼성서울", "아산병원", "세브란스", "성모병원",
    "고려대", "경희", "한양대", "중앙대", "순천향", "인하대", "아주대", "이대",
    "건국대", "동국대", "연세대", "부산대", "경북대", "전남대", "전북대",
    "충남대", "충북대", "울산대", "강원대", "제주대",
)
CORE_SIDO_SGG = "서울특별시"
AI_ROBOTS = """User-agent: *
Allow: /

User-agent: Yeti
Allow: /

User-agent: Googlebot
Allow: /

User-agent: bingbot
Allow: /

User-agent: GPTBot
Allow: /

User-agent: OAI-SearchBot
Allow: /

User-agent: ChatGPT-User
Allow: /

User-agent: ClaudeBot
Allow: /

User-agent: Claude-User
Allow: /

User-agent: PerplexityBot
Allow: /

User-agent: Applebot-Extended
Allow: /
"""

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "out")
C = json.load(open(os.path.join(ROOT, "config.json"), encoding="utf-8"))
FN, KW = C["facility_noun"], C["primary_kw"]
ALT = C.get("alt_kws", [])
POOL_PATH = os.path.join(ROOT, "content_pool.json")
POOL = json.load(open(POOL_PATH, encoding="utf-8")) if os.path.isfile(POOL_PATH) else {}

def pick(pool_name, key, salt):
    """이름+salt 해시로 pool에서 결정적으로 하나 고른다 (재빌드해도 같은 시설은 항상 같은 문구)."""
    pool = POOL.get(pool_name)
    if not pool:
        return None
    h = hashlib.md5(f"{key}:{salt}".encode("utf-8")).hexdigest()
    return pool[int(h, 16) % len(pool)]

def esc(s): return html.escape(str(s or ""), quote=True)
def enc(p): return urllib.parse.quote(p, safe="/")
def has(r, k): return bool((r.get(k) or "").strip())
def positive(r, k):  # 0은 "있다"고 서술하면 안 되는 수치 항목(주차/빈소/안치)에 사용
    v = (r.get(k) or "").strip()
    return v.isdigit() and int(v) > 0

SGG_SLUG = {}  # (sido, sigungu) -> URL slug, 시도 간 동명 시군구는 시도명을 붙여 충돌 회피
def sgg_slug(sido, sgg): return SGG_SLUG.get((sido, sgg), sgg + FN)

SIDO_SHORT = {
    "서울특별시": "서울", "부산광역시": "부산", "대구광역시": "대구", "인천광역시": "인천",
    "광주광역시": "광주", "대전광역시": "대전", "울산광역시": "울산", "세종특별자치시": "세종",
    "경기도": "경기", "강원특별자치도": "강원", "충청북도": "충북", "충청남도": "충남",
    "전북특별자치도": "전북", "전라남도": "전남", "경상북도": "경북", "경상남도": "경남",
    "제주특별자치도": "제주"
}

CELEB_PATH = os.path.join(ROOT, "celebration_cities.json")
CELEB_CITIES = json.load(open(CELEB_PATH, encoding="utf-8")) if os.path.isfile(CELEB_PATH) else []
SIDO_CELEB = {}
CITY_CELEB = {}
for _c in CELEB_CITIES:
    SIDO_CELEB.setdefault(_c["sido"], []).append(_c)
    CITY_CELEB[(_c["sido"], _c["city"])] = _c

FEES_PATH = os.path.join(ROOT, "delivery_fees.json")
FEES_DATA = json.load(open(FEES_PATH, encoding="utf-8")) if os.path.isfile(FEES_PATH) else []
SGG_FEES = {}
FAC_FEE_MAP = {}
for _f in FEES_DATA:
    SGG_FEES.setdefault((_f["sido"], _f["sigungu"]), []).append(_f)

def get_fee_slug(entry):
    sgg = entry["sigungu"]
    emd = entry.get("emd", "")
    if emd:
        return f"{sgg} {emd} 근조화환 배송비"
    return f"{sgg} 근조화환 배송비"

def get_matching_celeb(sido, sgg):
    if (sido, sgg) in CITY_CELEB:
        return CITY_CELEB[(sido, sgg)]
    if " " in sgg:
        parent_city = sgg.split()[0]
        if (sido, parent_city) in CITY_CELEB:
            return CITY_CELEB[(sido, parent_city)]
    if (sido, sido) in CITY_CELEB:
        return CITY_CELEB[(sido, sido)]
    return None

def sgg_display(sido, sgg):
    if sgg.endswith("구") and " " not in sgg:
        short = SIDO_SHORT.get(sido, sido)
        return f"{short} {sgg}"
    return sgg


def load():
    rows = [r for r in csv.DictReader(open(os.path.join(ROOT, "facilities.csv"), encoding="utf-8"))
            if (r.get("name") or "").strip()]
    tree = OrderedDict()
    for r in rows:
        tree.setdefault(r["sido"], OrderedDict()).setdefault(r["sigungu"], []).append(r)
    return tree, rows

def load_crematorium():
    path = os.path.join(ROOT, "crematorium.csv")
    if not os.path.isfile(path):
        return OrderedDict()
    tree = OrderedDict()
    for r in csv.DictReader(open(path, encoding="utf-8")):
        if (r.get("name") or "").strip():
            tree.setdefault(r["sido"], []).append(r)
    return tree

def og_image():
    img = C.get("og_image")
    if not img:
        return ""
    url = f"https://{C['domain']}{img}"
    return f'<meta property="og:image" content="{esc(url)}">'

def favicon_tags():
    if not os.path.isdir(os.path.join(ROOT, "assets")):
        return ""
    return ('<link rel="icon" href="/assets/favicon.png" type="image/png">'
            '<link rel="apple-touch-icon" href="/assets/apple-touch-icon.png">')

def site_verification_tags():
    tags = ['<meta name="google-adsense-account" content="ca-pub-4296739080031121">']
    if C.get("naver_site_verification"):
        tags.append(f'<meta name="naver-site-verification" content="{esc(C["naver_site_verification"])}">')
    if C.get("google_site_verification"):
        tags.append(f'<meta name="google-site-verification" content="{esc(C["google_site_verification"])}">')
    return "".join(tags)

# ---------------- 셸 ----------------
def shell(title, desc, canon, body, extra_head=""):
    a = C["accent"]
    return f"""<!doctype html>
<html lang="ko"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)}</title>
<meta name="description" content="{esc(desc)}">
<link rel="canonical" href="{canon}">
<link rel="alternate" type="text/markdown" href="/llms.txt" title="llms.txt">
<meta property="og:type" content="website"><meta property="og:title" content="{esc(title)}">
<meta property="og:description" content="{esc(desc)}"><meta property="og:url" content="{canon}">
<meta property="og:locale" content="ko_KR"><meta property="og:site_name" content="{esc(C['brand'])}">
{og_image()}
{favicon_tags()}
{extra_head}
<meta name="theme-color" content="{a}">
<link rel="stylesheet" href="/assets/style.css">
<style>:root{{--a:{a}}}</style>
</head><body><div class="w">
{body}
<footer>{esc(C['brand'])} · 접수 {esc(C['phone'])}<br>매일 {esc(C['order_deadline'])}까지 접수 시 {esc(C['delivery_window'])} 배송</footer>
</div></body></html>"""

def not_found_page():
    return f"""<!doctype html>
<html lang="ko"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,follow">
<title>요청하신 페이지를 찾을 수 없습니다 | {esc(C['brand'])}</title>
<meta name="theme-color" content="{esc(C['accent'])}">
<link rel="stylesheet" href="/assets/style.css">
</head><body><main class="w">
<h1>페이지를 찾을 수 없습니다</h1>
<p>요청하신 주소의 페이지가 없거나 이동되었습니다.</p>
<p><a href="/">홈으로 돌아가기</a></p>
</main></body></html>"""

def cta():
    tel = C['phone'].replace('-', '')
    shop = C.get('shop_url')
    b = f"<a class='cta' href='tel:{tel}'>전화 주문 {esc(C['phone'])}</a>"
    if shop:
        b += (f"<a class='cta' style='background:#fff;color:var(--a);"
              f"border:2px solid var(--a)' href='{esc(shop)}' rel='nofollow'>"
              f"온라인 주문하기</a>")
    return b

def products():
    def row(p):
        thumb = (f"<img class='p-thumb' src='{esc(p['img'])}' alt='{esc(p['name'])}' "
                 f"width='56' height='56' loading='lazy'>" if p.get("img") else "")
        return (f"<tr><td style='display:flex;gap:10px;align-items:center'>{thumb}"
                f"<span>{esc(p['name'])}<br><span style='font-size:13px;color:var(--ink2)'>"
                f"{esc(p['note'])}</span></span></td><td class='p'>{esc(p['price'])}</td></tr>")
    r = "".join(row(p) for p in C["products"])
    return f"<h2>{esc(KW)} 가격</h2><table><tr><th>상품</th><th style='text-align:right'>가격</th></tr>{r}</table>"

def process(name):
    fmt = dict(name=name, brand=C['brand'], phone=C['phone'],
               deadline=C['order_deadline'], window=C['delivery_window'])
    dispatch = pick("dispatch_flow", name, "flow") or (
        "주문 접수 즉시 관내 전담 화원에 발주가 전달되며, 숙련된 플로리스트가 특상급 국화로 제작하여 전용 차량으로 안전하게 배송합니다.")
    return ("<h2>주문부터 배송까지</h2>"
            f"<p>{esc(dispatch)}</p>"
            "<ol class='pr'>" + "".join(
        f"<li><b>{esc(t)}</b> — {esc(d.format(**fmt))}</li>" for t, d in C["process"]) + "</ol>")

def ribbon(name):
    groups = C.get("ribbons")
    if not groups:
        return ""
    intro = pick("ribbon_intro", name, "ribbon") or (
        "리본은 왼쪽에 보내는 분 정보, 오른쪽에 애도의 뜻을 담은 문구를 적습니다. "
        "종교를 모르실 때는 공통 문구를 사용하시면 무난합니다.")
    body = "".join(
        f"<h3>{esc(g)}</h3><ul class='rb'>" + "".join(f"<li>{esc(l)}</li>" for l in lines) + "</ul>"
        for g, lines in groups)
    return (f"<h2>리본 문구 — 종교별</h2>"
            f"<p class='lede' style='margin-bottom:8px'>{esc(intro)}</p>{body}")

def facility_intro(r):
    name, sgg, typ = r["name"], r["sigungu"], r.get("type", "")
    tmpl = pick("facility_open", name, "open") or "{name}은 {sgg} 지역 {fn}입니다."
    s = esc(tmpl.format(name=name, sgg=sgg, fn=FN))
    if typ:
        clause = pick("facility_type_clause", name, "type") or " {type} 형태로 운영됩니다."
        s += esc(clause.format(type=typ))
    if positive(r, "rooms") and positive(r, "coffins"):
        s += (f" 총 {esc(r['rooms'])}개의 빈소와 {esc(r['coffins'])}구의 안치 시설을 갖추고 있어 "
              f"동시에 여러 건의 조문을 진행할 수 있습니다.")
    if positive(r, "parking"):
        s += f" 주차는 약 {esc(r['parking'])}대까지 가능해 조문객이 몰리는 시간대에도 비교적 여유 있게 이용할 수 있습니다."
    if has(r, "extras"):
        s += f" 이 외에도 {esc(r['extras'])} 등의 부대시설을 함께 갖추고 있습니다."
    return f"<p>{s}</p>"

def facility_deep_guide(r):
    return ("<h2>화환 주문 안내</h2>"
            "<p>빈소 호수와 상주 성함을 함께 알려주세요. "
            "리본에 넣을 보내시는 분의 이름이나 단체명도 함께 남겨주시면 됩니다.</p>")

def placement_section(name):
    txt = pick("placement_guide", name, "place") or (
        f"{name}은(는) 빈소 구조와 복도 동선에 따라 화환 진열 위치가 지정됩니다. 전문 배송 기사가 도착 즉시 호실을 교차 확인한 후 가장 돋보이고 단정한 자리에 배치합니다.")
    tmpl = txt.format(name=name) if "{name}" in txt else txt
    return f"<h2>{esc(name)} 화환 반입 및 현장 배치 안내</h2><p>{esc(tmpl)}</p>"

def delivery_context_section(r):
    name, sido, sgg = r["name"], r["sido"], r["sigungu"]
    disp = sgg_display(sido, sgg)
    txt = pick("delivery_context", name, "deliv") or (
        f"{sido} {disp} 관내 전담 화원 네트워크를 통해 주문 접수 즉시 신선한 국화로 화환을 제작합니다. {name}까지 최적 경로로 이동하여 {C['delivery_window']} 이내에 안착됩니다.")
    tmpl = txt.format(name=name, sido=sido, sigungu=disp, window=C['delivery_window'])
    return f"<h2>{esc(disp)} 관내 직배송 시스템 안내</h2><p>{esc(tmpl)}</p>"

def relation_tip_section(name):
    txt = pick("order_tip_by_relation", name, "rel") or (
        "개인 조문의 경우 3단 일반형 또는 고급형으로 정갈하게 마음을 표하는 것이 일반적이며, 회사나 단체 명의로 보내실 때는 단체의 품격을 나타낼 수 있는 고급형이나 특대형을 많이 선택하십니다.")
    return f"<h2>보내는 분(개인·기업·단체) 맞춤 화환 추천</h2><p>{esc(txt)}</p>"

def photo_report_section(name):
    txt = pick("photo_report_guide", name, "photo") or (
        f"화환이 {name} 빈소에 정확히 안착되면, 현장 설치 사진과 리본 문구가 선명하게 나온 확인 사진을 촬영하여 주문 고객님의 휴대전화로 전송해 드립니다.")
    tmpl = txt.format(name=name) if "{name}" in txt else txt
    return f"<h2>현장 안착 실물 사진 전송 서비스</h2><p>{esc(tmpl)}</p>"

def cond_message_section(name):
    txt = pick("cond_message_guide", name, "cond") or (
        "조의를 표할 때 가장 널리 쓰이는 표현은 '삼가 고인의 명복을 빕니다'입니다. 이는 망자가 저승에서 복을 누리기를 기원하는 뜻으로 종교를 불문하고 가장 정중하게 쓰이는 문구입니다.")
    return f"<h2>상황별 추모 문구 및 리본 작성 요령</h2><p>{esc(txt)}</p>"

def flower_quality_section(name):
    txt = pick("season_flower_info", name, "flw") or (
        "장례식장에 전달되는 근조화환은 무엇보다 신선한 백색 대국(국화)의 상태가 핵심입니다. 생화 특성상 제작 직후부터 수분을 흡수할 수 있도록 오아시스에 영양 보존액을 충분히 침투시켜 장례 3일 동안 생생함을 유지합니다.")
    return f"<h2>{esc(KW)} 품질 관리 및 신선도 유지</h2><p>{esc(txt)}</p>"

def size_guide_section(name):
    txt = pick("size_detail", name, "sz") or (
        "3단 일반형은 높이 약 2.2m의 표준 규격이며, 3단 고급형은 국화 밀도가 높고 포인트 꽃이 더해져 단체 조문에 적합합니다. 특대형은 압도적인 크기로 품격을 높여줍니다.")
    return f"<h2>상품 등급별 규격 및 특징</h2><p>{esc(txt)}</p>"

def refund_policy_section(name):
    txt = pick("refund_guide", name, "ref") or (
        "화환은 생화 특성상 주문 접수 즉시 제작이 시작되므로 취소 및 변경은 접수 후 30분 이내에 가능합니다. 배송 완료 후에는 사진을 전송해 드립니다.")
    return f"<h2>주문 변경 및 취소/환불 안내</h2><p>{esc(txt)}</p>"

def buying_guide(name):
    text = pick("buying_guide", name, "buying_guide") or (
        "근조화환은 크기와 꽃의 구성에 따라 가격이 달라집니다. 개인 명의로 조용히 조의를 표할 때는 3단 일반형이 무난하고, "
        "거래처·단체 명의로 보낼 때는 고급형을, 임원·귀빈 등 각별한 예우가 필요한 자리에는 특대형 이상을 선택하시는 경우가 많습니다. "
        "장례식장 공간이 좁거나 화환 반입이 제한되는 경우에는 오브제나 바구니 형태로 대체할 수 있습니다. "
        "주문 시 화환 크기, 리본 문구, 보내는 분 성함만 알려주시면 나머지는 담당자가 확인해 안내해 드립니다.")
    return f"<h2>{esc(KW)} 고르는 법</h2><p>{esc(text)}</p>"

def etiquette(name):
    text = pick("etiquette", name, "etiquette") or (
        "장례식장 방문 시에는 상복이 아니어도 검은색 계열의 단정한 복장이 무난합니다. "
        "조문객은 상주보다 먼저 인사말을 건네지 않고, 짧은 목례 후 분향 또는 헌화를 마친 뒤 "
        "상주와 맞절하거나 악수로 위로의 뜻을 전합니다. "
        "부의금은 흰 봉투에 넣어 앞면에 부의(賻儀) 또는 근조(謹弔)라고 적고, "
        "뒷면 왼쪽 아래에 보내는 사람의 이름을 세로로 적는 것이 일반적입니다. "
        "화환은 부의금과 별도로 준비하는 것이 예의이며, 사정상 직접 조문이 어려운 경우에도 "
        "화환을 통해 애도의 뜻을 전할 수 있습니다.")
    step = pick("etiquette_step", name, "step") or (
        "장례식장 조문 절차는 호상소 접수 후 분향실에서 분향 또는 헌화, 상주와의 맞절 순서로 진행됩니다. 상주에게 과도한 질문을 삼가고 짧은 위로의 뜻을 전하는 것이 예의입니다.")
    return f"<h2>조문 예절과 부의금 안내</h2><p>{esc(text)}</p><p>{esc(step)}</p>"

def checklist(name):
    intro = pick("checklist_intro", name, "checklist") or "아래 정보를 미리 준비해 주시면 더 빠르고 정확하게 배송해 드릴 수 있습니다."
    return f"""<h2>{esc(KW)} 주문 전 확인 사항</h2>
<p>{esc(intro)}</p>
<ul class="rb">
<li>장례식장명과 빈소 호실 (모르시면 상주 성함으로 대체 가능)</li>
<li>리본에 넣을 문구와 보내는 분 성함 또는 단체명</li>
<li>배송 확인 연락을 받으실 휴대전화 번호</li>
<li>희망하시는 화환 종류와 예산</li>
</ul>"""

def dynamic_faqs(r):
    name = r["name"]
    sido = r.get("sido", "")
    sgg = r.get("sigungu", "")
    disp = sgg_display(sido, sgg)
    out = []
    if positive(r, "rooms"):
        out.append((f"{name} 빈소는 몇 개인가요?",
                     f"총 {r['rooms']}개의 빈소를 운영하고 있습니다. 정확한 호실은 상주 성함으로 현장에서 확인해 드립니다."))
    if positive(r, "parking"):
        out.append((f"{name} 주차는 몇 대까지 가능한가요?",
                     f"약 {r['parking']}대까지 주차 가능한 것으로 확인됩니다. 조문객이 몰리는 시간대에는 여유 있게 방문하시길 권합니다."))
    elif has(r, "parking"):
        out.append((f"{name} 주차가 가능한가요?", "별도 전용 주차 공간이 부족할 수 있어 인근 공영주차장 이용을 권해 드립니다."))
    extras = r.get("extras", "")
    if "식당" in extras:
        out.append((f"{name} 조문객 식사가 가능한가요?", "네, 시설 내 식당이 마련되어 있어 조문객 식사가 가능합니다."))
    if "유족대기실" in extras:
        out.append((f"{name}에 유족이 머무를 공간이 있나요?", "네, 유족들이 휴식을 취할 수 있는 별도의 대기실을 갖추고 있습니다."))
    if "매점" in extras:
        out.append((f"{name} 매점을 이용할 수 있나요?", "네, 장례에 필요한 물품과 음료를 구매할 수 있는 매점이 운영됩니다."))
    if "장애인" in extras:
        out.append((f"{name} 장애인 편의시설이 있나요?", "네, 장애인 편의시설이 설치되어 있어 거동이 불편하신 분도 비교적 편안히 방문하실 수 있습니다."))

    out.append((f"{name}으로 배송 시 사진을 받아볼 수 있나요?",
                f"네, {name} 빈소 앞 안착 직후 리본 문구와 화환 실물이 선명하게 나오는 사진을 주문자 휴대전화로 전송해 드립니다."))
    out.append((f"{disp} 지역 당일 긴급 배송이 가능한가요?",
                f"네, {disp} 관내 제휴 화원에서 제작하여 접수 후 {C['delivery_window']} 이내에 {name}으로 신속하게 배송 완료합니다."))
    return out

def faqs(r):
    fmt = dict(deadline=C['order_deadline'], window=C['delivery_window'])
    common = [(q.format(**fmt), a.format(**fmt)) for q, a in C["faqs"]]
    dyn = dynamic_faqs(r)
    # 동적 FAQ 최대 5개 + 공통 FAQ를 결합하여 풍성하게 7~8개 구성
    items = (dyn[:5] + common)[:8]
    return f"<h2>{esc(r['name'])} {esc(KW)} 자주 묻는 질문</h2>" + "".join(
        f"<details><summary>{esc(q)}</summary><p>{esc(a)}</p></details>" for q, a in items)


def bugo_note():
    url = C.get("bugo_url")
    if not url:
        return ""
    return (f"<div class='note'><b>부고 소식은 이렇게 전하세요</b>"
            f"<p>아직 조문객들에게 부고를 알리는 문자나 카톡을 준비하지 못하셨다면 "
            f"<a href='{esc(url)}' rel='nofollow'>이지부고</a>의 무료 부고장 만들기를 이용해 보세요. "
            f"상주 성함, 빈소 위치, 발인 일정을 입력하면 모바일로 바로 공유할 수 있는 부고장이 만들어집니다.</p></div>")

def cremation_note(sido, cremation):
    if not cremation.get(sido):
        return ""
    slug = sido + "화장시설안내"
    return (f"<div class='note'><b>발인 이후 화장시설이 필요하신가요?</b>"
            f"<p>발인 이후 화장 절차를 준비 중이시라면, {esc(sido)} 화장시설의 주소·전화번호·화장로수 정보를 "
            f"확인해 보세요. <a href='/{enc(slug)}/'>{esc(sido)} 화장시설(화장장) 안내 보기 →</a></p></div>")

# ---------------- 시설 페이지 ----------------
def facility_page(r, siblings, cremation):
    name, sido, sgg = r["name"], r["sido"], r["sigungu"]
    slug = f"{name}{KW}"
    canon = f"https://{C['domain']}/{enc(slug)}/"
    kws = " · ".join([KW] + ALT[:2])
    disp = sgg_display(sido, sgg)
    title = f"{name} {KW} 주문 · {ALT[0] if ALT else KW} 배송 | {C['brand']}"
    desc = (f"{name} 빈소로 {ALT[0] if ALT else KW}을 배송합니다. "
            f"{C['products'][0]['price']}부터. {C['order_deadline']}까지 접수 시 {C['delivery_window']} 배송. "
            + (f"{r['address']}. " if has(r, 'address') else "") + f"{disp} {FN} {KW} 주문.")

    # 05 시설 정보
    rows = []
    if has(r, "address"): rows.append(("주소", r["address"]))
    if has(r, "phone"):   rows.append(("전화", r["phone"] + " (시설 대표번호 · 주문 접수 아님)"))
    if has(r, "rooms"):   rows.append(("빈소", f"{r['rooms']}실"))
    if has(r, "coffins"): rows.append(("안치", f"{r['coffins']}구"))
    if has(r, "parking"): rows.append(("주차", f"{r['parking']}대"))
    if has(r, "extras"):  rows.append(("시설", r["extras"]))
    if has(r, "type"):    rows.append(("운영", r["type"]))
    info = "".join(f"<div><b>{esc(k)}</b><span>{esc(v)}</span></div>" for k, v in rows)
    info_block = f"<h2>{esc(name)} 안내</h2><div class='info'>{info}</div>" if rows else ""
    if has(r, "map"):
        info_block += f"<p><a href='{esc(r['map'])}' rel='nofollow'>지도에서 위치 보기 →</a></p>"

    lede = (f"{esc(name)} 빈소로 {esc(kws)}을 배송합니다. {esc(C['products'][0]['price'])}부터, "
            f"매일 {esc(C['order_deadline'])}까지 접수 시 {esc(C['delivery_window'])} 배송합니다."
            + (f" {esc(r['address'])}." if has(r, 'address') else ""))

    sgg_url = sgg_slug(sido, sgg)
    sib = "".join(f"<li><a href='/{enc(s+KW)}/'>{esc(s)} {esc(KW)}</a></li>" for s in siblings)
    match_celeb = get_matching_celeb(sido, sgg)
    celeb_facility_note = ""
    if match_celeb:
        celeb_facility_note = (f"<div class='note'><b>{esc(match_celeb['city'])} 개업식·이전 축하화환이 필요하신가요?</b>"
                               f"<p>{esc(match_celeb['city'])} 전지역 당일 3시간 특급 배송, 축하 3단 화환 59,000원부터. "
                               f"<a href='/{enc(match_celeb['slug'])}/'>{esc(match_celeb['city'])} 축하화환 주문 안내 보기 →</a></p></div>")

    # 지역 추가배송비 안내 배너
    fee_entry = FAC_FEE_MAP.get(name)
    fee_facility_note = ""
    if fee_entry:
        f_disp = f"{fee_entry['sigungu']} {fee_entry['emd']}" if fee_entry.get("emd") else fee_entry["sigungu"]
        f_slug = get_fee_slug(fee_entry)
        fee_facility_note = (f"<div class='note'><b>{esc(name)} 배송비 안내 ({esc(f_disp)})</b>"
                             f"<p>{esc(name)}은(는) 관내 외곽·원거리 지역으로 분류되어 <b>{esc(fee_entry['fee'])}</b>의 거리 추가배송비가 적용됩니다. "
                             f"<a href='/{enc(f_slug)}/'>{esc(f_disp)} 근조화환 배송비 상세 안내 보기 →</a></p></div>")
    body = f"""
<nav class="bc"><a href="/">홈</a> › <a href="/{enc(sido+FN)}/">{esc(sido)}</a> › <a href="/{enc(sgg_url)}/">{esc(disp)}</a> › {esc(name)}</nav>
<h1>{esc(name)} {esc(KW)}</h1>
<p class="lede">{lede}</p>
{cta()}
{info_block}
{facility_intro(r)}
{facility_deep_guide(r)}
{products()}
{relation_tip_section(name)}
{size_guide_section(name)}
{delivery_context_section(r)}
{placement_section(name)}
{photo_report_section(name)}
{flower_quality_section(name)}
{buying_guide(name)}
{checklist(name)}
{process(name)}
{refund_policy_section(name)}
{ribbon(name)}
{cond_message_section(name)}
{etiquette(name)}
{faqs(r)}
{bugo_note()}
{cremation_note(sido, cremation)}
{fee_facility_note}
{celeb_facility_note}
<h2>{esc(disp)}의 다른 {esc(FN)}</h2>
<ul class="k">{sib}</ul>
<p style="margin-top:16px"><a href="/{enc(sgg_url)}/">{esc(disp)} {esc(FN)} 전체 보기 →</a></p>
{cta()}
"""
    # Schema.org JSON-LD 생성 (LocalBusiness + FAQPage)
    faq_items = dynamic_faqs(r)[:5] + [(q.format(deadline=C['order_deadline'], window=C['delivery_window']),
                                         a.format(deadline=C['order_deadline'], window=C['delivery_window'])) for q, a in C["faqs"]]
    faq_entities = [
        {
            "@type": "Question",
            "name": q,
            "acceptedAnswer": {
                "@type": "Answer",
                "text": a
            }
        } for q, a in faq_items[:8]
    ]

    schema_data = {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "Florist",
                "name": C["brand"],
                "url": canon,
                "telephone": C["phone"],
                "priceRange": f"{C['products'][0]['price']} ~ {C['products'][-1]['price']}"
            },
            {
                "@type": "BreadcrumbList",
                "itemListElement": [
                    {"@type": "ListItem", "position": 1, "name": "홈", "item": f"https://{C['domain']}/"},
                    {"@type": "ListItem", "position": 2, "name": sido, "item": f"https://{C['domain']}/{enc(sido+FN)}/"},
                    {"@type": "ListItem", "position": 3, "name": disp, "item": f"https://{C['domain']}/{enc(sgg_url)}/"},
                    {"@type": "ListItem", "position": 4, "name": name, "item": canon}
                ]
            },
            {
                "@type": "FAQPage",
                "mainEntity": faq_entities
            }
        ]
    }
    schema_json = json.dumps(schema_data, ensure_ascii=False)
    extra_head = f'<script type="application/ld+json">{schema_json}</script>'

    return slug, shell(title, desc, canon, body, extra_head=extra_head)

# ---------------- 허브 ----------------
def sigungu_page(sido, sgg, rows, other_sgg, cremation, *, include_sido=False):
    slug = sgg_slug(sido, sgg)
    canon = f"https://{C['domain']}/{enc(slug)}/"
    disp = sgg_display(sido, sgg)
    title_disp = f"{sido} {disp}" if include_sido else disp
    title = f"{title_disp} {FN} {KW} 주문 · {ALT[0] if ALT else KW} 당일 배송 | {C['brand']}"
    desc = f"{sido} {disp} 관내 {FN} {len(rows)}곳에 {ALT[0] if ALT else KW}을 3시간 이내에 당일 특급 배송합니다. 59,000원부터 정찰제, 현장 안착 사진 안심 문자 전송."
    lst = "".join(f"<li><a href='/{enc(r['name']+KW)}/'>{esc(r['name'])} {esc(KW)}</a></li>" for r in rows)
    oth = "".join(f"<li><a href='/{enc(sgg_slug(sido, s))}/'>{esc(sgg_display(sido, s))} {esc(FN)}</a></li>" for s in other_sgg)
    match_celeb = get_matching_celeb(sido, sgg)
    celeb_note = ""
    if match_celeb:
        celeb_note = (f"<div class='note'><b>{esc(match_celeb['city'])} 개업식·행사 축하화환이 필요하신가요?</b>"
                      f"<p>{esc(match_celeb['city'])} 전지역 3시간 당일 특급 배송, 개업식·이전 축하 3단 화환 및 대박 화분 59,000원부터. "
                      f"<a href='/{enc(match_celeb['slug'])}/'>{esc(match_celeb['city'])} 축하화환 주문 안내 보기 →</a></p></div>")

    # 지역 FAQ 및 JSON-LD 구성
    sgg_faqs = [
        (f"{disp} 지역 장례식장으로 당일 빠른 화환 배송이 가능한가요?",
         f"네, {sido} {disp} 관내 제휴 화원 네트워크를 통해 주문 접수 즉시 신선한 생화 국화로 맞춤 제작하여 3시간 이내에 빈소까지 신속하게 안착 배송합니다."),
        (f"{disp} 장례식장 빈소 호실을 아직 몰라도 주문할 수 있나요?",
         f"네, 상주 성함이나 고인 성함만 알려주시면 현장 배송 기사님이 {disp} 관내 장례식장 안내실에서 빈소 호실을 직접 교차 확인한 후 정확하게 설치해 드립니다."),
        (f"{disp} 화환 배송이 완료되면 현장 사진을 받아볼 수 있나요?",
         f"네, {disp} 관내 빈소 앞 안착 직후 리본 문구와 화환 전체가 선명하게 보이는 현장 확인 사진을 주문자님의 휴대전화 번호로 즉시 문자 전송해 드립니다."),
        (f"종교별(기독교·불교·천주교) 리본 문구 인쇄가 가능한가요?",
         f"네, 가장 보편적인 '삼가 故人의 冥福을 빕니다'뿐만 아니라 기독교(천국에서 영면하소서), 천주교(고인의 영식을 위해 기도드립니다), 불교(극락왕생 발원) 등 종교별 맞춤 리본을 무료로 제작해 드립니다.")
    ]
    faq_html = "".join(f"<details><summary>{esc(q)}</summary><p>{esc(a)}</p></details>" for q, a in sgg_faqs)

    sgg_schema = {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "Florist",
                "name": f"{disp} {FN} {KW} 배송 - {C['brand']}",
                "url": canon,
                "telephone": C["phone"],
                "priceRange": f"{C['products'][0]['price']} ~ {C['products'][-1]['price']}",
                "address": {
                    "@type": "PostalAddress",
                    "addressLocality": disp,
                    "addressRegion": sido,
                    "addressCountry": "KR"
                }
            },
            {
                "@type": "BreadcrumbList",
                "itemListElement": [
                    {"@type": "ListItem", "position": 1, "name": "홈", "item": f"https://{C['domain']}/"},
                    {"@type": "ListItem", "position": 2, "name": sido, "item": f"https://{C['domain']}/{enc(sido+FN)}/"},
                    {"@type": "ListItem", "position": 3, "name": disp, "item": canon}
                ]
            },
            {
                "@type": "FAQPage",
                "mainEntity": [
                    {
                        "@type": "Question",
                        "name": q,
                        "acceptedAnswer": {"@type": "Answer", "text": a}
                    } for q, a in sgg_faqs
                ]
            }
        ]
    }
    schema_json = json.dumps(sgg_schema, ensure_ascii=False)
    extra_head = f'<script type="application/ld+json">{schema_json}</script>'

    # 지역 추가배송비 안내 섹션
    sgg_fee_list = SGG_FEES.get((sido, sgg), [])
    fee_sgg_block = ""
    if sgg_fee_list:
        fee_lis = "".join(f"<li><a href='/{enc(get_fee_slug(x))}/'><b>{esc(x['emd'] if x.get('emd') else x['sigungu'])}</b> (추가배송비 {esc(x['fee'])})</a></li>" for x in sgg_fee_list)
        fee_sgg_block = (f"<h2>{esc(disp)} 지역별 거리 추가배송비 안내</h2>"
                         f"<p class='lede'>{esc(disp)} 관내 도서·산간 및 원거리 읍·면·동 지역은 공식 추가배송비가 적용됩니다.</p>"
                         f"<ul class='k'>{fee_lis}</ul>")

    body = f"""
<nav class="bc"><a href="/">홈</a> › <a href="/{enc(sido+FN)}/">{esc(sido)}</a> › {esc(disp)}</nav>
<h1>{esc(title_disp)} {esc(FN)} {esc(KW)}</h1>
<p class="lede">{esc(disp)} 관내 {esc(FN)} {len(rows)}곳에 {esc(KW)}을 당일 3시간 이내에 배송합니다. {esc(C['products'][0]['price'])}부터 정찰제, 현장 사진 전송.</p>
{cta()}
<h2>{esc(disp)}의 {esc(FN)} 목록</h2><ul class="k">{lst}</ul>
{products()}
{fee_sgg_block}
<h2>{esc(disp)} 관내 직배송 시스템 및 배송 안내</h2>
<p>{esc(sido)} {esc(disp)} 전지역은 당일 입고된 싱싱한 특상급 국화만을 사용하여 현지 전문 플로리스트가 정성을 다해 제작합니다. 주문 접수 즉시 3시간 이내 빠른 안착을 보장하며, 복도 동선과 빈소 여건에 맞춰 조문객의 통행을 방해하지 않는 최적의 위치에 단정하게 배치합니다.</p>
{process(disp)}
{ribbon(disp)}
{buying_guide(disp)}
{etiquette(disp)}
<h2>{esc(disp)} {esc(KW)} 자주 묻는 질문</h2>
{faq_html}
{celeb_note}
{cremation_note(sido, cremation)}
<h2>{esc(sido)}의 다른 지역</h2><ul class="k">{oth}</ul>
{cta()}
"""
    return slug, shell(title, desc, canon, body, extra_head=extra_head)

def sido_page(sido, sgg_map, total, other_sido, cremation):
    slug = sido + FN
    canon = f"https://{C['domain']}/{enc(slug)}/"
    title = f"{sido} {FN} {KW} 주문 · {ALT[0] if ALT else KW} 당일 배송 | {C['brand']}"
    desc = f"{sido} 전지역 {FN} {total}곳에 {ALT[0] if ALT else KW}을 3시간 이내에 당일 특급 배송합니다. 59,000원부터 정찰제, 매일 {C['order_deadline']}까지 접수, 안착 사진 전송."
    
    # 세종처럼 시도==시군구(하위 시군구가 시도 자신 1개만 있어 시군구 허브가 별도로 없는 경우)는 시설 목록을 직접 렌더
    is_single_sgg = (len(sgg_map) == 1 and list(sgg_map.keys())[0] == sido)
    if is_single_sgg:
        facilities_list = list(sgg_map.values())[0]
        sub_heading = f"{esc(sido)} {esc(FN)} 목록"
        lst = "".join(f"<li><a href='/{enc(r['name']+KW)}/'>{esc(r['name'])} {esc(KW)}</a></li>"
                      for r in facilities_list)
    else:
        sub_heading = f"시·군·구별 {esc(FN)}"
        lst = "".join(f"<li><a href='/{enc(sgg_slug(sido, s))}/'>{esc(sgg_display(sido, s))} <span style='color:#888'>{len(v)}</span></a></li>"
                      for s, v in sgg_map.items())

    oth = "".join(f"<li><a href='/{enc(s+FN)}/'>{esc(s)}</a></li>" for s in other_sido)
    celeb_sido = SIDO_CELEB.get(sido, [])
    celeb_block = ""
    if celeb_sido:
        c_items = "".join(f"<li><a href='/{enc(c['slug'])}/'>{esc(c['city'])} 축하화환</a></li>" for c in celeb_sido)
        celeb_block = f"<h2>{esc(sido)} 개업식·행사 축하화환 당일 배달</h2><ul class='k'>{c_items}</ul>"

    sido_faqs = [
        (f"{sido} 전지역 당일 빠른 화환 배송이 가능한가요?",
         f"네, {sido} 전역 시·군·구 관내 제휴 화원 네트워크를 통해 주문 접수 즉시 신선한 생화로 제작하여 3시간 이내에 빈소까지 신속하게 안착 배송합니다."),
        (f"{sido} 지역 장례식장 화환 배송 후 확인 사진을 받아볼 수 있나요?",
         f"네, 빈소 앞 안착 직후 리본 문구와 화환 전체가 선명하게 촬영된 확인 사진을 주문 고객님의 휴대전화 번호로 문자로 즉시 발송해 드립니다."),
        (f"주말이나 공휴일, 야간에도 배송 접수가 가능한가요?",
         f"네, 연중무휴 365일 매일 밤 {C['order_deadline']}까지 전문 상담원이 상주하여 신속하게 주문을 접수하고 당일 배송해 드립니다.")
    ]
    faq_html = "".join(f"<details><summary>{esc(q)}</summary><p>{esc(a)}</p></details>" for q, a in sido_faqs)

    sido_schema = {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "Florist",
                "name": f"{sido} {FN} {KW} 배송 - {C['brand']}",
                "url": canon,
                "telephone": C["phone"],
                "priceRange": f"{C['products'][0]['price']} ~ {C['products'][-1]['price']}",
                "address": {
                    "@type": "PostalAddress",
                    "addressRegion": sido,
                    "addressCountry": "KR"
                }
            },
            {
                "@type": "BreadcrumbList",
                "itemListElement": [
                    {"@type": "ListItem", "position": 1, "name": "홈", "item": f"https://{C['domain']}/"},
                    {"@type": "ListItem", "position": 2, "name": sido, "item": canon}
                ]
            },
            {
                "@type": "FAQPage",
                "mainEntity": [
                    {
                        "@type": "Question",
                        "name": q,
                        "acceptedAnswer": {"@type": "Answer", "text": a}
                    } for q, a in sido_faqs
                ]
            }
        ]
    }
    schema_json = json.dumps(sido_schema, ensure_ascii=False)
    extra_head = f'<script type="application/ld+json">{schema_json}</script>'

    # 도 전체 기준 추가배송비 안내 (시군구 허브가 없는 계룡시 등 도달 보장)
    sido_fee_list = [f for f in FEES_DATA if f["sido"] == sido]
    sido_fee_block = ""
    if sido_fee_list:
        sido_fee_lis = "".join(f"<li><a href='/{enc(get_fee_slug(x))}/'><b>{esc(x['sigungu'])} {esc(x['emd'] if x.get('emd') else '')}</b> (배송비 {esc(x['fee'])})</a></li>" for x in sido_fee_list[:18])
        sido_fee_block = (f"<h2>{esc(sido)} 지역별 거리 추가배송비 안내</h2>"
                          f"<p class='lede'>{esc(sido)} 관내 도서·산간 및 외곽 지역 장례식장 화환 배송 시 공식 추가배송비 안내</p>"
                          f"<ul class='k'>{sido_fee_lis}</ul>")

    body = f"""
<nav class="bc"><a href="/">홈</a> › {esc(sido)}</nav>
<h1>{esc(sido)} {esc(FN)} {esc(KW)}</h1>
<p class="lede">{esc(sido)} 전지역 {esc(FN)} {total}곳에 {esc(KW)}을 신속하고 정갈하게 배송합니다. 매일 {esc(C['order_deadline'])}까지 접수.</p>
{cta()}
<h2>{sub_heading}</h2><ul class="k">{lst}</ul>
{products()}
{sido_fee_block}
<h2>{esc(sido)} 전지역 신속 배송 네트워크</h2>
<p>{esc(sido)} 관내 각 시·군·구에 위치한 직영 제휴 화원을 통해 배송지 인근에서 즉시 제작하므로, 장거리 이동 중 꽃이 시들거나 훼손되는 일 없이 최상의 신선도를 유지한 상태로 빈소에 안착됩니다. 현장 안착 사진 안심 문자 서비스를 통해 조문 현장에 직접 가시지 못하는 분들도 안심하고 이용하실 수 있습니다.</p>
{process(sido)}
{ribbon(sido)}
{buying_guide(sido)}
{etiquette(sido)}
<h2>{esc(sido)} {esc(KW)} 자주 묻는 질문</h2>
{faq_html}
{celeb_block}
{cremation_note(sido, cremation)}
<h2>다른 지역</h2><ul class="k">{oth}</ul>
{cta()}
"""
    return slug, shell(title, desc, canon, body, extra_head=extra_head)

def cremation_hub_page(sido, rows):
    slug = sido + "화장시설안내"
    canon = f"https://{C['domain']}/{enc(slug)}/"
    title = f"{sido} 화장시설(화장장) 안내 · 위치 및 이용 정보 | {C['brand']}"
    desc = f"{sido} 관내 화장시설(화장장) {len(rows)}곳의 상세 위치, 연락처, 화장로수 및 예약 절차 안내. 발인 이후 승화원 화장 절차 가이드."
    trows = "".join(
        f"<tr><td><b>{esc(r['name'])}</b><br><span style='font-size:13px;color:var(--ink2)'>{esc(r['address'])}</span></td>"
        f"<td style='white-space:nowrap'>{esc(r['phone'])}</td></tr>" for r in rows)

    crem_faqs = [
        (f"{sido} 화장시설 예약은 어떻게 진행하나요?",
         "전국 화장시설 예약은 보건복지부 'e하늘 장사정보시스템(1577-4129)'을 통해 온라인으로 접수하실 수 있습니다. 사망 진단 후 장례식장 또는 상조회사를 통해 희망 일시와 회차를 지정하여 예약합니다."),
        ("화장시설 방문 시 준비해야 할 필수 서류는 무엇인가요?",
         "사망진단서(또는 사체검안서) 원본 1부와 직계 유족의 신분증이 반드시 필요합니다. 관내 주민 감면 혜택을 받으시려면 고인의 주민등록초본(말소자 초본)을 지참하셔야 합니다."),
        ("화장 절차 소요 시간은 얼마나 걸리나요?",
         "화로 진입부터 화장, 냉각, 유골 수골(봉안함 안치)까지 평균 1시간 30분에서 2시간 정도 소요됩니다.")
    ]
    faq_html = "".join(f"<details><summary>{esc(q)}</summary><p>{esc(a)}</p></details>" for q, a in crem_faqs)

    crem_schema = {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "BreadcrumbList",
                "itemListElement": [
                    {"@type": "ListItem", "position": 1, "name": "홈", "item": f"https://{C['domain']}/"},
                    {"@type": "ListItem", "position": 2, "name": f"{sido} 장례식장", "item": f"https://{C['domain']}/{enc(sido+FN)}/"},
                    {"@type": "ListItem", "position": 3, "name": f"{sido} 화장시설 안내", "item": canon}
                ]
            },
            {
                "@type": "FAQPage",
                "mainEntity": [
                    {
                        "@type": "Question",
                        "name": q,
                        "acceptedAnswer": {"@type": "Answer", "text": a}
                    } for q, a in crem_faqs
                ]
            }
        ]
    }
    schema_json = json.dumps(crem_schema, ensure_ascii=False)
    extra_head = f'<script type="application/ld+json">{schema_json}</script>'

    body = f"""
<nav class="bc"><a href="/">홈</a> › <a href="/{enc(sido+FN)}/">{esc(sido)}</a> › {esc(sido)} 화장시설 안내</nav>
<h1>{esc(sido)} 화장시설(화장장) 안내</h1>
<p class="lede">발인 이후 화장 절차를 준비 중이시라면 {esc(sido)} 관내 화장시설 {len(rows)}곳의 위치, 대표 연락처 및 이용 안내를 확인해 보세요.</p>
{cta()}
<h2>{esc(sido)} 화장시설 목록</h2>
<table><tr><th>시설명 · 주소</th><th>대표 전화</th></tr>{trows}</table>

<h2>화장시설 이용 절차 및 유의사항</h2>
<div class='note'>
<b>1. e하늘 장사정보시스템 사전 예약</b>
<p>전국 모든 공설 화장시설은 온라인 사전 예약제로 운영됩니다. 발인 시각과 이동 동선을 고려하여 적절한 회차를 미리 예약하셔야 일정에 차질이 없습니다.</p>
</div>
<div class='note'>
<b>2. 관내 거주자 감면 요건 확인</b>
<p>고인의 주민등록상 주소지가 {esc(sido)} 관내에 등록되어 있는 경우 관외 거주자에 비해 대폭 감면된 이용 요금이 적용됩니다. 주민등록초본을 반드시 지참하세요.</p>
</div>
<div class='note'>
<b>3. 봉안당 및 자연장 연계</b>
<p>화장 종료 후 유골을 봉안당(납골당), 수목장, 잔디장 등으로 안치하기 위한 서류(화장증명서)는 수골 후 해당 화장시설 관리사무소에서 즉시 발급됩니다.</p>
</div>

<h2>화장시설 이용 자주 묻는 질문</h2>
{faq_html}

<p style="margin-top:20px"><a href="/{enc(sido+FN)}/">{esc(sido)} {esc(FN)} {esc(KW)} 목록 보기 →</a></p>
{cta()}
"""
    return slug, shell(title, desc, canon, body, extra_head=extra_head)

def home(tree, total, cremation):
    canon = f"https://{C['domain']}/"
    title = f"전국 {FN} {KW} 주문 · {ALT[0] if ALT else KW} 배송 | {C['brand']}"
    desc = (f"전국 {FN} {total}곳에 {ALT[0] if ALT else KW} 당일배송. {C['products'][0]['price']}부터 배송비 포함, "
            f"매일 {C['order_deadline']}까지 접수, {C['delivery_window']} 빈소 안착·현장 사진 전송. 전화주문 {C['phone']}.")
    lst = "".join(f"<li><a href='/{enc(sd+FN)}/'>{esc(sd)} <span style='color:#888'>"
                  f"{sum(len(v) for v in m.values())}</span></a></li>" for sd, m in tree.items())
    celeb_links = "".join(f"<li><a href='/{enc(c['slug'])}/'>{esc(c['city'])} 축하화환</a></li>" for c in CELEB_CITIES)
    fee_top_links = "".join(f"<li><a href='/{enc(get_fee_slug(f))}/'>{esc(f['sigungu'])} {esc(f['emd'] if f.get('emd') else '')} ({esc(f['fee'])})</a></li>" for f in FEES_DATA[:30])
    body = f"""
<h1>전국 {esc(FN)} {esc(KW)}</h1>
<p class="lede">{esc(C['hero_line'])}</p>
{cta()}
<h2>지역별 {esc(FN)}</h2><ul class="k">{lst}</ul>
{products()}
{process('해당 ' + FN)}
{ribbon('전국')}
{faqs({'name': '전국 ' + FN, 'rooms': '', 'parking': '', 'extras': ''})}
<h2>개업식·행사 축하화환 당일 배달</h2>
<p class="lede">전국 주요 시 단위 개업식, 이전, 창립기념 축하화환 및 개업 화분 빠른 당일 배송 서비스</p>
<ul class="k">
{celeb_links}
</ul>
<h2>지역별 근조화환 추가배송비 안내</h2>
<p class="lede">전국 192개 도서·산간 및 원거리 읍·면·동 지역 장례식장 화환 배송비 정찰제 안내</p>
<ul class="k">
{fee_top_links}
</ul>
"""
    fmt = dict(deadline=C['order_deadline'], window=C['delivery_window'])
    home_faqs = [(q.format(**fmt), a.format(**fmt)) for q, a in C["faqs"]]
    home_schema = {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "Florist",
                "@id": f"https://{C['domain']}/#organization",
                "name": C["brand"],
                "url": f"https://{C['domain']}/",
                "telephone": C["phone"],
                "priceRange": f"{C['products'][0]['price']} ~ {C['products'][-1]['price']}",
                "address": {"@type": "PostalAddress", "streetAddress": "부산광역시 동구 중앙대로 328, 10층", "addressCountry": "KR"},
                "areaServed": {"@type": "Country", "name": "대한민국"}
            },
            {
                "@type": "WebSite",
                "@id": f"https://{C['domain']}/#website",
                "name": C["brand"],
                "url": f"https://{C['domain']}/",
                "inLanguage": "ko-KR",
                "publisher": {"@id": f"https://{C['domain']}/#organization"}
            },
            {
                "@type": "FAQPage",
                "mainEntity": [
                    {"@type": "Question", "name": q,
                     "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in home_faqs
                ]
            }
        ]
    }
    extra_head = site_verification_tags() + '<script type="application/ld+json">' + json.dumps(home_schema, ensure_ascii=False) + '</script>'
    return shell(title, desc, canon, body, extra_head=extra_head)

# ---------------- 빌드 ----------------
def write(p, s):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "w", encoding="utf-8").write(s)

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--stage", type=int, default=0)
    st = ap.parse_args().stage
    tree, rows = load()
    cremation = load_crematorium()

    # 시설명 -> 추가배송비 매핑 구성
    for e in FEES_DATA:
        for f in rows:
            if f['sido'] == e['sido'] or (e['sido'] == '전라남도' and f['sido'] in ['전라남도', '광주광역시']):
                sgg_clean = e['sigungu'].split()[0]
                if sgg_clean in f['sigungu'] or e['sigungu'] in f['sigungu']:
                    if e.get('emd'):
                        if e['emd'] in f['address'] or e['emd'] in f['name']:
                            FAC_FEE_MAP[f['name']] = e
                    else:
                        if f['name'] not in FAC_FEE_MAP:
                            FAC_FEE_MAP[f['name']] = e

    if os.path.isdir(OUT): shutil.rmtree(OUT)
    urls = []
    indexable = {""}  # 홈 + 핵심 <200 URL (200 URL 시드 원칙)
    total = len(rows)

    sgg_sido = {}
    for sd, m in tree.items():
        for sg in m:
            sgg_sido.setdefault(sg, set()).add(sd)
    ambiguous_sgg_titles = {
        sg: len(sidos) > 1 and len({sgg_display(sd, sg) for sd in sidos}) == 1
        for sg, sidos in sgg_sido.items()
    }
    for sd, m in tree.items():
        for sg in m:
            SGG_SLUG[(sd, sg)] = (sd + sg + FN) if len(sgg_sido[sg]) > 1 else (sg + FN)

    write(os.path.join(OUT, "index.html"), home(tree, total, cremation))
    write(os.path.join(OUT, "404.html"), not_found_page())
    urls.append(("", "1.0", "daily"))

    sidos = list(tree)
    for sd in sidos:
        m = tree[sd]
        others = [x for x in sidos if x != sd]
        slug, page = sido_page(sd, m, sum(len(v) for v in m.values()), others, cremation)
        write(os.path.join(OUT, slug, "index.html"), page); urls.append((slug, "0.9", "weekly"))
        indexable.add(slug)
        sggs = list(m)
        for sg in sggs:
            rs = m[sg]
            if sg != sd:  # 세종처럼 시군구=시도 자신이면 시도 허브와 슬러그가 겹쳐 별도 페이지 생략
                slug, page = sigungu_page(
                    sd, sg, rs, [x for x in sggs if x != sg][:12], cremation,
                    include_sido=ambiguous_sgg_titles[sg],
                )
                write(os.path.join(OUT, slug, "index.html"), page); urls.append((slug, "0.8", "weekly"))
                if sd == CORE_SIDO_SGG:
                    indexable.add(slug)
            pick = rs if st == 0 else rs[:max(1, int(len(rs) * (0.3 if st == 1 else 0.7)))]
            for r in pick:
                sib = [x["name"] for x in rs if x["name"] != r["name"]][:12]
                slug, page = facility_page(r, sib, cremation)
                write(os.path.join(OUT, slug, "index.html"), page); urls.append((slug, "0.7", "weekly"))
                if any(k in r["name"] for k in CORE_HINT):
                    indexable.add(slug)

    for sd, rs in cremation.items():
        slug, page = cremation_hub_page(sd, rs)
        write(os.path.join(OUT, slug, "index.html"), page); urls.append((slug, "0.6", "monthly"))
        indexable.add(slug)

    # 개업식 축하화환 시 단위 페이지 빌드
    cities_file = os.path.join(ROOT, "celebration_cities.json")
    celeb_count = 0
    if os.path.isfile(cities_file):
        try:
            import build_celebration
            for c in build_celebration.CITIES:
                c_slug, c_html = build_celebration.build_celebration_page(c)
                write(os.path.join(OUT, c_slug, "index.html"), c_html)
                urls.append((c_slug, "0.8", "weekly"))
                celeb_count += 1
        except Exception as e:
            print(f"축하화환 빌드 중 경고: {e}")

    # 지역별 추가배송비 안내 페이지 빌드
    fee_count = 0
    if os.path.isfile(FEES_PATH):
        try:
            import build_delivery_fees
            for entry in build_delivery_fees.FEES:
                f_slug, f_html = build_delivery_fees.build_fee_page(entry)
                write(os.path.join(OUT, f_slug, "index.html"), f_html)
                urls.append((f_slug, "0.8", "weekly"))
                fee_count += 1
        except Exception as e:
            print(f"추가배송비 페이지 빌드 중 경고: {e}")

    assets_dir = os.path.join(ROOT, "assets")
    if os.path.isdir(assets_dir):
        shutil.copytree(assets_dir, os.path.join(OUT, "assets"))

    base = f"https://{C['domain']}"
    lastmod = date.today().isoformat()

    def _entry(e):
        s0, pr0, cf0 = e
        return (f"<url><loc>{base}/{enc(s0)}{'/' if s0 else ''}</loc><lastmod>{lastmod}</lastmod>"
                f"<changefreq>{cf0}</changefreq><priority>{pr0}</priority></url>\n")

    def _urlset(entries):
        return ('<?xml version="1.0" encoding="UTF-8"?>\n'
                '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                + "".join(_entry(e) for e in entries) + "</urlset>\n")

    # 200 URL 시드 원칙: indexable(핵심 <200 URL)만 index 유지 + 사이트맵 수록, 나머지는 noindex,follow
    indexable_core = [e for e in urls if e[0] in indexable]
    assert len(indexable_core) < 200, f"core URL count over 200: {len(indexable_core)}"
    write(os.path.join(OUT, "sitemap.xml"), _urlset(indexable_core))

    robots_re = re.compile(r'<meta name="robots"[^>]*>')
    for e in urls:
        s0 = e[0]
        rel = "index.html" if s0 == "" else os.path.join(s0, "index.html")
        p = os.path.join(OUT, rel)
        if not os.path.isfile(p):
            continue
        html_txt = open(p, encoding="utf-8").read()
        tag = ('<meta name="robots" content="%s">'
               % ("index,follow,max-image-preview:large" if s0 in indexable else "noindex,follow"))
        if robots_re.search(html_txt):
            html_txt = robots_re.sub(tag, html_txt, count=1)
        elif '<meta name="description"' in html_txt:
            html_txt = html_txt.replace('<meta name="description"', tag + '\n<meta name="description"', 1)
        else:
            html_txt = html_txt.replace("</head>", tag + "\n</head>", 1)
        open(p, "w", encoding="utf-8").write(html_txt)

    write(os.path.join(OUT, "robots.txt"), AI_ROBOTS + f"\nSitemap: {base}/sitemap.xml\n")

    # llms.txt (AI 검색·인용용 사이트 요약)
    sido_links = "\n".join(f"- {sd}: {base}/{enc(sd+FN)}/" for sd in sidos)
    crem_links = "\n".join(f"- {sd} 화장시설 안내: {base}/{enc(sd+'화장시설안내')}/" for sd in cremation)
    prod_lines = "\n".join(f"- {p['name']}: {p['price']} — {p['note']}" for p in C["products"])
    major_core = [e for e in indexable_core if e[1] == "0.7"]
    llms_txt = f"""# {C['brand']} ({C['domain']})

> 전국 장례식장에 근조화환을 당일 배송하는 {C['brand']}의 정적 안내 사이트입니다. 시·도·시군구별 장례식장 목록, 근조화환 가격, 리본 문구, 배송 소요시간, 화장시설 안내와 주문 방법을 제공합니다.

## 사업자 · 주문 정보
- 브랜드: {C['brand']} / 도메인: https://{C['domain']}
- 대표 전화: {C['phone']} (매일 {C['order_deadline']}까지 접수, 접수 후 {C['delivery_window']} 배송)
- 온라인 주문: {C.get('shop_url', '')}
- 배송: 전국 장례식장 빈소까지 배송 (지역별 추가배송비 안내 별도 제공)

## 상품 가격
{prod_lines}

## 주요 페이지
- 홈: {base}/
- 지역별 장례식장 허브 (시·도):
{sido_links}
- 화장시설 안내 (시·도):
{crem_links}

## 색인·정본 안내
- 정본 도메인: https://{C['domain']} (모든 페이지가 자기 URL을 canonical로 가리킵니다)
- 사이트맵: {base}/sitemap.xml — 색인 핵심 {len(indexable_core)} URL만 수록
- 색인 정책(200 URL 시드 원칙): 홈·시도 허브 17·서울 시군구 허브·화장시설 허브 17·주요 대학병원/대형 장례식장 {len(major_core)}곳 = {len(indexable_core)} URL만 index, 나머지 시군구·시설·축하화환·추가배송비 페이지는 noindex,follow
- 크롤링: robots.txt에서 검색봇(Googlebot·Yeti·bingbot)과 AI 검색·크롤러(GPTBot·OAI-SearchBot·ChatGPT-User·ClaudeBot·Claude-User·PerplexityBot·Applebot-Extended)를 허용
- 최종 갱신: {lastmod}
"""
    write(os.path.join(OUT, "llms.txt"), llms_txt)

    key = C.get("indexnow_key")
    if key:
        write(os.path.join(OUT, f"{key}.txt"), key)  # 재빌드해도 안 사라지게 config 값으로 매번 재생성

    print(f"시설 {total}곳 + 화장시설 {len(cremation)}개 시도 + 축하화환 {celeb_count}개 시 + 추가배송비 {fee_count}개 지역 → {len(urls)}개 URL 생성  ({OUT})")
    print(f"색인 핵심 {len(indexable_core)}개 index / 나머지 {len(urls) - len(indexable_core)}개 noindex,follow")

if __name__ == "__main__":
    main()
