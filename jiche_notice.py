#!/usr/bin/env python3
"""전국 지자체 누리집의 고시공고에서 우리 일감이 될 공고만 골라 jiche_notice.json 에 쌓는다. 맥미니에서만 돌린다.

왜 따로 읽나: 나라장터는 이미 전국을 읽지만, 민간위탁·공모·보조사업자 모집은 지자체 누리집에만 올라오는 것이 많다.
어디를 읽나: jiche_sites.json. 시·군·구는 대부분 같은 프로그램(새올, kind=em)이라 한 방식으로 읽는다.
서울 서버에서는 부산시·경남도 누리집이 안 열려(12/27 실측) 맥미니가 읽고, 서버는 JSON 만 받아 화면을 만든다.
접속은 한 곳에 한 번씩 차례로, 막아 둔 곳(인천 남동구 방화벽)은 우회하지 않는다.
사용: jiche_notice.py [--days N] [--only 이름] [--dry]
"""
import concurrent.futures as cf
import argparse, datetime, html, json, os, re, subprocess, sys, time
from urllib.parse import urljoin
import g2b_scan as g

HERE = os.path.dirname(os.path.abspath(__file__))
OUT, SITES = os.path.join(HERE, "jiche_notice.json"), os.path.join(HERE, "jiche_sites.json")
KEEP_DAYS, WORKERS, MAX_PAGES = 30, 12, 12   # 처음 쌓을 때만 --pages 로 늘린다
EM = "/emwp/gov/mogaha/ntis/web/ofr/action/OfrAction.do"
CITY = "/citynet/jsp/sap/SAPGosiBizProcess.do"

# ── 거르기 ──
CALL = re.compile("용역|공모|제안서|제안 ?공고|위탁|수탁|보조사업자|대행사|사업자 ?(?:모집|선정)|수행기관|수행업체|운영사|참여업체|참가업체|업체 ?(?:모집|선정)|입찰|견적|과업")
# 이미 끝난 일·사람 뽑기·심사위원 모으기·인허가 알림
SKIP = re.compile("채용|기간제|공무직|근로자|강사|위원(?!회 ?운영)|후보자|취소|체결|배치기준|결과|선정 ?공고|선정 ?알림|최종|당첨|수상|심사|인가|결정|지형도면|열람|"
                  "송달|과태료|폐업|등록말소|회계감사|감리|허가|매각|대부|임대|사용자 ?모집|입주|평가 ?위|평가 ?공|실명|행정예고|입법예고|개정|규약|"
                  "공사|구매|단가|물품|농가|농업|농촌융복합|축산|어업|수산|산림|임산부|급식|방역|소독|청소|경로당|어린이집|돌봄|보육|요양|"
                  "직거래|장터|공모전|지방보조금|주민참여|주민제안|이차보전|융자|식당|카페|매점|주차|지적|폐기물|노래교실|"
                  "로컬푸드|다회용기|고지서|납부서|독촉장|수도정비|하천기본|전략환경|특정공법|안전점검|제안서 ?평가|수행능력 ?평가|사무장|위탁사실|입점|푸드트럭|부스 ?운영|이름 ?찾기|노동법률")
# 입찰·견적은 나라장터가 이미 전국을 읽는다. 제안서를 내는 협상 계약만 남긴다
BID, NEGO = re.compile("입찰|견적"), re.compile("협상|제안")
EXTRA = ["홍보", "콘텐츠", "축제", "행사", "엑스포", "박람회", "문화", "관광", "상권", "골목", "도시재생", "빈집",
         "영상", "마케팅", "마을만들기", "로컬", "SNS", "유튜브", "청년마을", "역량강화", "기본계획", "활성화계획", "소식지"]
# 다른 낱말 속에 우연히 들어 있는 것
FALSE = [("안전시설", "안전 시설"), ("대행사", "대행 사"), ("감사인", "감사 인"), ("수행사", "수행 사"), ("시행사", "시행 사"), ("운행사", "운행 사")]


def match(title):
    t = title
    for a, b in FALSE:
        t = t.replace(a, b)
    if not CALL.search(t) or SKIP.search(t) or (BID.search(t) and not NEGO.search(t)):
        return []
    if any(n in t for n in g.NEG if n not in g.NEG_SOFT):
        return []
    return list(dict.fromkeys(k for k in g.KW_STRONG + g.KW_WEAK + EXTRA if k in t))


def maybe(title):
    """목록에서 잘린 제목(...)인데 우리 분야 말이 보이면 원문 제목을 확인한다"""
    t = title
    for a, b in FALSE:
        t = t.replace(a, b)
    return bool(re.search(r"(\.\.\.?|…)\s*$", t)) and not SKIP.search(t) and any(k in t for k in g.KW_STRONG + g.KW_WEAK + EXTRA)


def whole(title, page):
    """원문에서 잘린 제목과 같은 말로 시작하는 가장 긴 글을 찾는다. 없으면 그대로 둔다"""
    sq = lambda s: re.sub(r"[\s\W_]+", "", s)
    k = sq(re.sub(r"(\.\.\.?|…)\s*$", "", title))
    c = [text(x) for x in re.findall(r">([^<>]+)<", re.sub(r"<!--.*?-->|<(script|style)\b.*?</\1>", "", page, flags=re.S).replace("<br", " <br"))]
    c = [x for x in c if len(x) < 160 and sq(x).startswith(k) and not re.search(r"(\.\.\.?|…)$", x)]
    return max(c, key=len) if c else title


# ── 읽기 ──
def curl(url, *extra):
    r = subprocess.run(["/usr/bin/curl", "-skL", "--compressed", "-m", "15", "-A", "Mozilla/5.0", *extra, url], capture_output=True)
    try:
        return r.stdout.decode("utf-8")
    except UnicodeDecodeError:
        u, k = r.stdout.decode("utf-8", "replace"), r.stdout.decode("cp949", "replace")
        return u if u.count("\ufffd") <= k.count("\ufffd") else k


def text(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def dates(s, today):
    """행에 적힌 날짜 중 오늘까지의 가장 늦은 날(게시일). 게시 종료일이 함께 적힌 곳이 있다"""
    d = ["-".join((y, m.zfill(2), x.zfill(2))) for y, m, x in re.findall(r"(20\d\d)[-./]\s?(\d{1,2})[-./]\s?(\d{1,2})", s)]
    d = [x for x in d if x <= today]
    return max(d) if d else ""


def cells(block):
    """칸 글자들. 제목이 title 속성에 온전히 들어 있으면 그것을 쓴다"""
    out = []
    for c in re.findall(r"<(?:td|li)\b[^>]*>(.*?)</(?:td|li)>", block, re.S):
        out.append(text(c))
    return out


def title_of(cs):
    c = [x for x in cs if len(x) > 5 and not re.fullmatch(r"[\d.,: /~-]+", x) and not re.match(r"^\S*( \S+){0,3} ?(고시|공고)? ?제? ?20\d\d ?- ?\d+ ?호?$", x)]
    return max(c, key=len) if c else ""


def read_em(s, since, today, page):
    q = {"jndinm": "OfrNotAncmtEJB", "context": "NTIS", "method": "selectListOfrNotAncmt", "methodnm": "selectListOfrNotAncmtHomepage",
         "homepage_pbs_yn": "Y", "subCheck": s.get("sub", "Y"), "title": "", "initValue": "Y", "list_gubun": "A", "epcCheck": "Y", "countYn": "Y",
         "ofr_pageSize": "100", "pageIndex": str(page), "not_ancmt_se_code": "01,02,03,04,05"}
    if s.get("nodate"):
        q["not_ancmt_se_code"] = "01,04"
    else:                                     # 날짜를 안 주면 옛 공고까지 다 세느라 20초 넘게 걸린다
        q["pbs_hop_ymd_from"], q["pbs_hop_ymd_to"] = since.replace("-", ""), today.replace("-", "")
    t = curl(s["url"] + EM, *sum((["--data-urlencode", f"{k}={v}"] for k, v in q.items()), ["-m", str(s.get("wait", 15))]))
    rows = {}
    blocks = [b.split("</tr>")[0] for b in re.split(r"(?=<tr\b)", t)[1:]]      # 진주·남해는 줄 끝 표시를 빼먹는다
    pat = r"searchDetail\(\s*['\"]?(\d+)|not_ancmt_mgt_no=(\d+)"
    if not any(re.search(pat, b) for b in blocks):
        blocks = re.findall(r"<ul\b.*?</ul>", t, re.S)
    for b in blocks:
        m = re.search(pat, b)
        d = dates(b, today)
        cs = cells(b)
        if m and d and len(cs) >= 4:
            i = m[1] or m[2]
            rows[i] = {"id": i, "title": title_of(cs), "date": max([x for x in (dates(c, today) for c in cs if len(c) < 12) if x] or [d]),
                       "dept": next((c for c in cs if re.search(r"(과|실|국|관|단|소|팀|동|면|읍|센터|담당)$", c) and len(c) < 25), ""),
                       "url": f"{s['url']}{EM}?jndinm=OfrNotAncmtEJB&context=NTIS&method=selectOfrNotAncmt&methodnm=selectOfrNotAncmtRegst&homepage_pbs_yn=Y&subCheck={s.get('sub', 'Y')}&not_ancmt_mgt_no={i}"}
    alive = bool(rows) or "searchDetail" in t or "OfrNotAncmt" in t
    return list(rows.values()), alive, len(rows) >= 100


def read_city(s, since, today, page):
    t = curl(f"{s['url']}{CITY}?command=searchList&flag=gosiGL&svp=Y&sido=&currPageNo={page}")
    rows = []
    for no, gb, b in re.findall(r"<tr[^>]*viewData\('(\d+)',\s*'(\w)'\)[^>]*>(.*?)</tr>", t, re.S):
        cs = cells(b)
        if len(cs) >= 4:
            rows.append({"id": no, "title": cs[1], "dept": cs[2], "date": dates(cs[3], today) or today,
                         "url": f"{s['url']}{CITY}?command=searchDetail&flag=gosiGL&svp=Y&sido=&sno={no}&gosiGbn={gb}"})
    return rows, bool(rows), True


def read_gg(s, since, today, page):
    j = json.loads(curl("https://www.gg.go.kr/ajax/board/getList.do", "-H", "X-Requested-With: XMLHttpRequest", "--data",
                        f"bsIdx=469&bcIdx=0&menuId=1547&isManager=false&isCharge=false&offset={(page - 1) * 50}&limit=50"))
    rows = [{"id": x["B_IDX"], "title": html.unescape(x["SUBJECT"]), "dept": x.get("WRITER", ""), "date": x["WRITE_DATE2"],
             "url": f"https://www.gg.go.kr/bbs/boardView.do?bIdx={x['B_IDX']}&bsIdx=469&bcIdx=0&menuId=1547"} for x in j["items"]]
    return rows, bool(rows), True


def read_jeju(s, since, today, page):
    j = json.loads(curl(f"https://www.jeju.go.kr/tool/sido/api.jsp?act=index&page={page}"))
    rows = [{"id": x["no"], "title": html.unescape(x["title"]), "dept": x.get("dept") or "", "date": x["date"],
             "url": f"https://www.jeju.go.kr/news/gosi/law.htm#{x['gb']}_{x['no']}"} for x in j["gosis"]]
    return rows, bool(rows), True


def read_list(s, since, today, page):
    u = s["url"]
    data = []
    if page > 1 and s.get("post"):
        data = ["--data", s["post"].format(page)]
        u = s.get("next", u)
    elif page > 1:
        u += ("&" if "?" in u else "?") + s["page"] + "=" + str(page)
    t = re.sub(r"<(script|style)\b.*?</\1>|<!--.*?-->", "", curl(u, *data), flags=re.S)
    rows = []
    for b in re.findall(r"<tr\b.*?</tr>", t, re.S) + re.findall(r"<li\b(?:(?!<li\b|<tr\b).)*?</li>", t, re.S):
        a = [(text(x[1]), x[0]) for x in re.findall(r"<a\b([^>]*)>(.*?)</a>", b, re.S)]
        a = [x for x in a if len(x[0]) > 5]
        d = max([x for x in (dates(c, today) for c in cells(b) if len(c) < 40) if x] or [dates(re.sub(r"<a\b.*?</a>", "", b, flags=re.S), today)])
        d = d or dates(b, today)              # 사천·고창은 날짜까지 통째로 링크 안에 있다
        if not a or not d:
            continue
        ti, at = max(a, key=lambda x: len(x[0]))
        st = re.search(r"<a\b[^>]*>(?:(?!</a>).)*?<strong\b[^>]*>(.*?)</strong>", b, re.S)
        if st and len(text(st[1])) > 5:
            ti = re.sub(r"^\[\d+\]\s*|\s*첨부파일 있음$", "", text(st[1]))
        h = re.search(r"""(?:href|data-action)=["'](?!#|javascript)([^"']+)""", at)
        n = re.search(r"\(\s*['\"]?(\d+)['\"]?", at)
        link = urljoin(s["url"], re.sub(r";jsessionid=[^?]*", "", h[1].replace("&amp;", "&"))) if h else (s["view"].format(n[1]) if n and s.get("view") else s["url"])
        link = link if not h else re.sub(r"(?<=[?&])(?:pageIndex|curPage|page|pageNo|startPage|cpage|pgno|pageUnit|searchCnd\w*|searchKrwd|infoReturn|displayHeader|searchType|searchText|searchStDate|searchEnDate|sdate|edate|conifmstdt|conifmenddt)=[^&]*&?", "", link).rstrip("&?")
        rows.append({"id": (link if h else n[1] if n else "") or ti, "title": ti, "dept": next((c for c in cells(b) if re.search(r"(과|실|국|관|단|소|팀|센터|본부)$", c) and len(c) < 30), ""), "date": d, "url": link})
    return rows, len(rows) >= 3, bool(s.get("page") or s.get("post"))


READ = {"em": read_em, "city": read_city, "gg": read_gg, "jeju": read_jeju, "list": read_list}


def site(s, since, today):
    got, note = {}, ""
    try:
        top = min(MAX_PAGES, s.get("max", MAX_PAGES))
        for p in range(1, top + 1):
            for i in range(3):
                try:
                    rows, alive, more = READ[s["kind"]](s, since, today, p)
                except Exception:
                    rows, alive, more = [], False, False
                if alive:
                    break
                time.sleep(2)
            if not alive:
                note = "안 열림" if p == 1 else f"{p}쪽부터 못 읽음"
                break
            new = [r for r in rows if r["id"] not in got]
            got.update((r["id"], r) for r in rows)
            if not new or not more or max(r["date"] for r in rows) < since:
                break
            time.sleep(0.4)
        else:
            note = f"{top}쪽까지만 읽음"
    except Exception as e:
        note = str(e)[:80]
    rows = [r for r in got.values() if r["date"] >= since]
    hits = []
    for r in rows:
        if s["kind"] == "em" and maybe(r["title"]):
            r["title"] = whole(r["title"], curl(r["url"]))
        h = match(r["title"])
        if h:
            hits.append({"id": s["name"] + ":" + r["id"], "sido": s["sido"], "org": s["name"], "title": r["title"], "dept": r["dept"], "date": r["date"], "url": r["url"], "hits": h})
    return s["name"], bool(got) or not note, note, len(rows), hits


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int), ap.add_argument("--only"), ap.add_argument("--dry", action="store_true"), ap.add_argument("--pages", type=int)
    a = ap.parse_args()
    global MAX_PAGES
    MAX_PAGES = a.pages or MAX_PAGES
    now = datetime.datetime.now()
    today = now.strftime("%Y-%m-%d")
    day = lambda n: (now - datetime.timedelta(days=n)).strftime("%Y-%m-%d")
    conf = json.load(open(SITES, encoding="utf-8"))
    sites = [s for s in conf["sites"] if not a.only or a.only in s["name"]]
    old = json.load(open(OUT, encoding="utf-8")) if os.path.exists(OUT) else {}
    state = old.get("state", {})
    # 곳마다 마지막으로 읽은 날의 하루 전부터 되짚는다. 며칠 막혔다 풀려도 빈 날이 안 생긴다
    def since(s):
        if a.days:
            return day(a.days)
        last = state.get(s["name"])
        back = (now - datetime.datetime.strptime(last, "%Y-%m-%d")).days + 1 if last else KEEP_DAYS
        return day(min(back, KEEP_DAYS))
    t0 = time.time()
    with cf.ThreadPoolExecutor(WORKERS) as ex:
        res = list(ex.map(lambda s: site(s, since(s), today), sites))
    items = {x["id"]: x for x in old.get("items", []) if x["date"] >= day(KEEP_DAYS) and match(x["title"])}   # 거르는 말을 바꾸면 쌓인 것에도 바로 적용
    read = 0
    fail = []
    for name, ok, note, n, hits in res:
        read += n
        if ok and (not note or note.endswith("까지만 읽음")):      # 최신 쪽부터 읽으니 한도에 걸려도 새 공고는 다 본 것
            state[name] = today
        if note:
            fail.append({"name": name, "note": note, "last": state.get(name, "")})
        for h in hits:
            h["found"] = items.get(h["id"], {}).get("found") or (today if old else h["date"])
            items[h["id"]] = h
    good = sum(1 for r in res if r[1])
    print(f"{good}/{len(sites)}곳 · {read}건 읽음 · 일감 {len(items)}건 · {time.time() - t0:.0f}초")
    for f in fail:
        print("  !", f["name"], f["note"])
    if a.dry or a.only:
        for h in sum((r[4] for r in res), []):
            print(" ", h["date"], h["org"], h["title"][:60], h["hits"][:3])
        return
    if good < len(sites) * 0.7:
        raise RuntimeError(f"{len(sites)}곳 중 {good}곳만 열림")
    out = {"checked": now.strftime("%Y-%m-%d %H:%M"), "read": read, "keep_days": KEEP_DAYS, "ok": good, "total": len(sites) + len(conf["blocked"]),
           "fail": fail, "blocked": conf["blocked"], "state": state, "items": sorted(items.values(), key=lambda x: (x["date"], x["id"]), reverse=True)}
    with open(OUT + ".tmp", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    os.replace(OUT + ".tmp", OUT)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        sys.exit(f"지자체 고시공고 실패: {e}")
