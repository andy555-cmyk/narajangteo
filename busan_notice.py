#!/usr/bin/env python3
"""부산시 고시공고(www.busan.go.kr/nbgosi)에서 우리 일감이 될 공고만 골라 busan_notice.json 에 쌓는다.

부산시 누리집은 서울 서버(hayday-relay)에서 열리지 않아(12/27 실측, 연결 자체가 안 됨) 맥미니에서만 돌린다.
서버는 하던 대로 git pull 뒤 build_dashboard.py 가 이 JSON 을 읽어 화면에 넣는다.
못 읽으면 JSON 을 건드리지 않고 오류로 끝낸다. 화면의 「마지막 확인」 시각이 그대로 남아 멈춘 것이 드러난다.
"""
import datetime, html, json, os, re, subprocess, sys, time, urllib.parse
import g2b_scan as g

BASE = "https://www.busan.go.kr"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "busan_notice.json")
KEEP_DAYS = 40
MAX_PAGES = 50
# 고시공고에는 인가·채용·결과 알림이 대부분이라, 사람을 부르는 공고만 남긴다
CALL = re.compile("용역|공모|제안서|입찰|견적|위탁|보조사업자|수행기관|수행업체|운영사|참가업체|참여업체")
SKIP = re.compile("채용|기간제|공무직|위원 |위원회 위원|취소|계약 ?체결|배치기준|결과|선정 공고|인가|결정|지형도면|열람")
# 나라장터 키워드에 더해, 시 공고에만 자주 나오는 우리 분야 말
EXTRA = ["홍보", "콘텐츠", "축제", "행사", "엑스포", "박람회", "문화", "관광", "상권", "골목",
         "도시재생", "빈집", "영상", "마케팅"]


def match(title):
    """우리 일감이면 걸린 낱말 목록, 아니면 []"""
    if not CALL.search(title) or SKIP.search(title):
        return []
    t = title.replace("안전시설", "안전 시설")      # '교통안전시설'이 '전시'로 걸리지 않게
    if any(n in t for n in g.NEG if n not in g.NEG_SOFT):
        return []
    hits = [k for k in g.KW_STRONG + g.KW_WEAK + EXTRA if k in t]
    return list(dict.fromkeys(hits))


def parse(page_html):
    rows = []
    for tr in re.findall(r"<tr>(.*?)</tr>", page_html, re.S):
        m = re.search(r'href="([^"]*nbgosi/view[^"]*)"', tr)
        if not m:
            continue
        td = [html.unescape(re.sub(r"<[^>]+>", "", c)).strip()
              for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        url = urllib.parse.urljoin(BASE, html.unescape(m.group(1)))
        sno = re.search(r"sno=(\d+)", url)
        if len(td) < 4 or not sno or not re.fullmatch(r"\d{4}\.\d\d\.\d\d", td[3]):
            continue
        rows.append({"id": sno.group(1), "title": td[1], "dept": td[2],
                     "date": td[3].replace(".", "-"),
                     "url": re.sub(r"&curPage=\d+", "", url)})
    return rows


def fetch(page):
    err = "빈 화면"
    for i in range(4):
        # 이 누리집은 답을 주다 말고 연결만 붙잡는 때가 있다(12/27 실측). 전체 시간을 끊을 수 있게 curl 을 쓴다
        r = subprocess.run(["/usr/bin/curl", "-sS", "-f", "-m", "6", "-A", "Mozilla/5.0",
                            f"{BASE}/nbgosi?curPage={page}"], capture_output=True)
        rows = parse(r.stdout.decode("utf-8", "replace")) if r.returncode == 0 else []
        if rows:
            return rows
        err = r.stderr.decode("utf-8", "replace").strip() or "빈 화면"
        print(f"  {page}쪽 다시({i + 1}): {err}", flush=True)
        time.sleep(1)
    raise RuntimeError(f"{page}쪽을 못 읽음: {err}")


def main():
    now = datetime.datetime.now()
    floor = (now - datetime.timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
    old = {}
    if os.path.exists(OUT):
        with open(OUT, encoding="utf-8") as f:
            old = json.load(f)
    # 지난번 확인한 날 하루 전까지만 되짚는다(처음이면 40일치)
    since = floor
    if old.get("checked"):
        last = datetime.datetime.strptime(old["checked"][:10], "%Y-%m-%d") - datetime.timedelta(days=1)
        since = max(floor, last.strftime("%Y-%m-%d"))
    items = {x["id"]: x for x in old.get("items", []) if x["date"] >= floor}
    seen = 0
    for p in range(1, MAX_PAGES + 1):
        rows = fetch(p)
        seen += len(rows)
        for r in rows:
            hits = match(r["title"])
            if hits and r["date"] >= floor:
                items[r["id"]] = {**r, "hits": hits, "found": items.get(r["id"], {}).get("found") or (now.strftime("%Y-%m-%d") if old else r["date"])}
        if min(r["date"] for r in rows) < since:
            break
        time.sleep(0.3)
    else:
        raise RuntimeError(f"{MAX_PAGES}쪽을 읽고도 {since}까지 못 감")
    out = {"checked": now.strftime("%Y-%m-%d %H:%M"), "read": seen, "keep_days": KEEP_DAYS,
           "items": sorted(items.values(), key=lambda x: (x["date"], x["id"]), reverse=True)}
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    os.replace(tmp, OUT)
    print(f"{seen}건 읽음 · 일감 {len(items)}건 · {since}까지")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        sys.exit(f"부산시 고시공고 실패: {e}")
