# -*- coding: utf-8 -*-
"""茄草比价 · 云端快照抓取脚本

在 GitHub Actions 上运行：抓各站全目录/清仓区 → 写出 data/cigar.json、data/tobacco.json
供豆包工作台首页（经 jsDelivr CDN）读取。抓取逻辑复用 sources.py。

用法：python crawl.py           抓全部（雪茄 + 斗草）
      python crawl.py cigar     只抓雪茄
      python crawl.py tobacco   只抓斗草
"""

import json
import os
import sys
import threading
import time

import sources as S
import shops as SH

# 海淘多店（Shopify / WooCommerce 接口站）抓取缓存：启动时开线程并行抓，不拖慢原有站点
_SHOP_CACHE = {}
_SHOP_EVENT = threading.Event()


def _shop_prefetch():
    try:
        res = SH.crawl_all(log=lambda s: print(s, flush=True))
        _SHOP_CACHE.update(res)
    except Exception as e:
        print("[shops] prefetch ERR %r" % (e,), flush=True)
    finally:
        _SHOP_EVENT.set()


def get_shop_sites(kind):
    """等海淘多店抓完，返回该类目（cigar/tobacco）的 site 列表。"""
    _SHOP_EVENT.wait(timeout=20 * 60)
    return _SHOP_CACHE.get(kind) or []

OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")

# Actions 共享出口 IP 容易被这些站限流（429）：拉开同域名请求间隔，宁可慢一点也抓全
S.HOST_INTERVAL.update({
    "www.70cigars.com": 2.6,
    "hk.cohcigars.com": 1.8,
    "www.cigarplace.biz": 1.2,
    "www.tobaccolifestyle.com": 1.0,
    "dreamingpipes.com": 0.8,
})

# 各站目录页数上限（探测得到的实际页数：70站 25 页封顶 1000 款；COH 67 页约 1000 款；
# 生活站 10 页 218 款；DP 11 页 1008 款；CP 单支清仓 4 页 96 款）
S70_MAX_PAGES = 30
COH_MAX_PAGES = 75
TL_MAX_PAGES = 15
DP_MAX_PAGES = 20
CP_MAX_PAGES = 6

SP_BLOCKED = ("SP站有 Cloudflare 验证码拦截，云端快照取不到价格；"
              "点右侧「去SP站搜」直达官网搜索页。")
SO_UNSUPPORTED = "SO站（timecigar）搜索走站内脚本，快照未覆盖；点右侧「去SO站」直达官网。"
JU_UNSUPPORTED = ("茄营站是登录后才能看到价格的会员站，快照未覆盖；"
                  "点右侧「去茄营站」直达官网。")


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _dedupe(items):
    out, seen = [], set()
    for it in items:
        key = (it.get("url") or "").strip() or (it.get("title") or "").strip()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(it)
    return out


def _site(sid, status="ok", message="", link="", items=None, scanned=None, note=""):
    info = S.SITE_INFO[sid]
    d = {
        "id": sid, "name": info["name"], "currency": info["currency"], "home": info["home"],
        "status": status, "message": message, "link": link or info["home"],
        "items": items or [],
    }
    if scanned is not None:
        d["scanned"] = scanned
    if note:
        d["note"] = note
    return d


def _err_msg(prefix, e):
    s = repr(e)
    if "429" in s:
        return prefix + "限流（429），下次刷新再试"
    return prefix + "抓取失败：" + s[:100]


def _load_prev(name):
    """读上一份快照（Actions 里是仓库里 commit 过的旧 data/*.json），用于失败兜底。"""
    try:
        with open(os.path.join(OUT_DIR, name), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _with_fallback(sites, name):
    """本次某站 error 或抓到的数量明显少于上一份快照（疑似被限流截断）时，沿用上一份里该站的 ok 数据（标记 stale）。"""
    prev = _load_prev(name)
    if not prev:
        return sites
    pm = {s.get("id"): s for s in prev.get("sites", []) if isinstance(s, dict)}
    for i, s in enumerate(sites):
        p = pm.get(s.get("id"))
        if not (p and p.get("status") == "ok" and p.get("items")):
            continue
        bad = s.get("status") == "error"
        if s.get("status") == "ok" and len(s.get("items", [])) < 0.7 * len(p.get("items", [])):
            bad = True  # 抓到的数量明显变少：多半被限流截断，用上一份完整的
        if not bad:
            continue
        ns = dict(p)
        ns["stale"] = True
        ns["message"] = "本次抓取异常（%s），沿用上一次成功快照（%s）" % (
            s.get("message") or ("只抓到 %d 款" % len(s.get("items", []))), prev.get("updated", ""))
        sites[i] = ns
        print("[fallback] %s 沿用上次快照 items=%d" % (s.get("id"), len(ns.get("items", []))), flush=True)
    return sites


# ---------------- 雪茄 ----------------

def crawl_s70(kind):
    cat = S.S70_CAT_CIGAR if kind == "cigar" else S.S70_CAT_TOBACCO
    q = "cigar" if kind == "cigar" else "pipe tobacco"
    items, pages_ok, page_err = [], 0, None
    for pg in range(1, S70_MAX_PAGES + 1):
        got = None
        for attempt in (1, 2):
            try:
                text = S._s70_search_via_html(q, sort="price-ascending", cat=cat, page=pg)
                got = S._s70_parse_search_html(text) or []
                break
            except Exception:
                if pg == 1:
                    if attempt == 2:
                        raise
                    time.sleep(20)
                    continue
                if attempt == 1:
                    time.sleep(25)  # 中途某页被限流：等一会儿重试同一页
                    continue
                page_err = "第 %d 页抓取失败，已保留前 %d 页" % (pg, pages_ok)
        if got is None:
            break
        if not got:
            break
        items.extend(got)
        pages_ok += 1
    items = _dedupe(items)
    note = "全目录 %d 款（按价格升序）" % len(items)
    if page_err:
        note += "；" + page_err
    return _site("s70", "ok", "", note=note, items=items, scanned=len(items))


def crawl_coh():
    import urllib.parse
    out, seen = [], set()
    pages_ok = 0
    for pg in range(1, COH_MAX_PAGES + 1):
        params = {"q": "雪茄", "type": "product", "sort_by": "price-ascending"}
        if pg > 1:
            params["page"] = str(pg)
        url = "https://hk.cohcigars.com/search?" + urllib.parse.urlencode(params)
        try:
            text = S.fetch(url, timeout=60)
            part = S._coh_parse(text)
        except Exception:
            if pg == 1:
                raise
            break
        if not part:
            break
        pages_ok += 1
        for it in part:
            t = it.get("title") or ""
            tl = t.lower()
            if "boveda" in tl or "humidity" in tl or "accessories" in tl or "humidifier" in tl:
                continue
            if "雪茄" not in t and "cigar" not in tl:
                continue
            key = it.get("url") or t
            if key in seen:
                continue
            seen.add(key)
            out.append(it)
    return _site("coh", "ok", "", note="全目录 %d 款（按价格升序）" % len(out),
                 items=out, scanned=len(out))


def crawl_cp():
    """CP 站：单支清仓区（96 款，只有这里全是可单支下单的便宜货）。"""
    out = []
    for pg in range(1, CP_MAX_PAGES + 1):
        url = S.CP_CLEARANCE_URL % pg
        try:
            text = S.fetch(url, timeout=40)
        except Exception:
            if pg == 1:
                raise
            break
        part = S._cp_parse_grid(text)
        if not part:
            break
        out.extend(part)
    out = _dedupe(out)
    return _site("cp", "ok", "", note="单支清仓区 %d 款（全站 6000+ 款实时搜索请点直达）" % len(out),
                 items=out, scanned=len(out),
                 link="https://www.cigarplace.biz/cigars.html")


def crawl_cigar():
    sites = []
    for sid, fn in (("s70", lambda: crawl_s70("cigar")), ("cp", crawl_cp), ("coh", crawl_coh)):
        t0 = time.time()
        r, last_e = None, None
        for attempt in (1, 2):
            try:
                r = fn()
                last_e = None
                break
            except Exception as e:
                last_e = e
                print("[cigar] %s attempt%d ERR %r" % (sid, attempt, e), flush=True)
                if attempt == 1:
                    time.sleep(25)
        if last_e is None:
            print("[cigar] %s ok items=%d %.1fs" % (sid, len(r["items"]), time.time() - t0), flush=True)
            sites.append(r)
        else:
            sites.append(_site(sid, "error", _err_msg(S.SITE_INFO[sid]["name"], last_e)))
    sites.append(_site("sp", "blocked", SP_BLOCKED,
                       link="https://www.smokingpipes.com/search/main-search.cfm?searchTerm="))
    sites.append(_site("so", "unsupported", SO_UNSUPPORTED, link="https://www.timecigar.com/sc"))
    order = {s: i for i, s in enumerate(S.CIGAR_SITE_IDS)}
    sites.sort(key=lambda x: order.get(x["id"], 99))
    core = _with_fallback(sites, "cigar.json")
    # 海淘多店（cigar.cab/nav 里开放商品接口的店）
    shops_sites = get_shop_sites("cigar")
    if shops_sites:
        core = _with_fallback(core + shops_sites, "cigar.json")
        print("[cigar] +shops sites=%d items=%d" % (len(shops_sites), sum(len(s.get("items") or []) for s in shops_sites)), flush=True)
    return {"updated": now_iso(), "kind": "cigar", "sites": core}


# ---------------- 斗草 ----------------

def crawl_tl():
    out = []
    for pg in range(1, TL_MAX_PAGES + 1):
        url = S.TL_PIPE_SEARCH + ("&page=%d" % pg if pg > 1 else "")
        try:
            text = S.fetch(url, timeout=45)
            part = S._tl_parse_search_html(text)
        except Exception:
            if pg == 1:
                raise
            break
        if not part:
            break
        out.extend(part)
    out = _dedupe(out)
    return _site("tl", "ok", "", note="斗草全目录 %d 款（按价格升序，仅在有货）" % len(out),
                 items=out, scanned=len(out))


def crawl_dp():
    out = []
    for pg in range(1, DP_MAX_PAGES + 1):
        url = S.DP_API + "?per_page=100&page=%d&orderby=price&order=asc&category=%d" % (pg, S.DP_TOBACCO_CAT)
        arr = json.loads(S.fetch(url, timeout=45))
        if not isinstance(arr, list) or not arr:
            break
        for p in arr:
            out.append(S._dp_map(p))
        if len(arr) < 100:
            break
    out = _dedupe(out)
    return _site("dp", "ok", "", note="斗草全目录 %d 款（按价格升序）" % len(out),
                 items=out, scanned=len(out))


def crawl_tobacco():
    sites = []
    for sid, fn in (("s70", lambda: crawl_s70("tobacco")), ("tl", crawl_tl), ("dp", crawl_dp)):
        t0 = time.time()
        r, last_e = None, None
        for attempt in (1, 2):
            try:
                r = fn()
                last_e = None
                break
            except Exception as e:
                last_e = e
                print("[tobacco] %s attempt%d ERR %r" % (sid, attempt, e), flush=True)
                if attempt == 1:
                    time.sleep(25)
        if last_e is None:
            print("[tobacco] %s ok items=%d %.1fs" % (sid, len(r["items"]), time.time() - t0), flush=True)
            sites.append(r)
        else:
            sites.append(_site(sid, "error", _err_msg(S.SITE_INFO[sid]["name"], last_e)))
    sites.append(_site("sp", "blocked", SP_BLOCKED,
                       link="https://www.smokingpipes.com/search/main-search.cfm?searchTerm="))
    sites.append(_site("ju", "unsupported", JU_UNSUPPORTED, link="https://www.pipeuncle.com/"))
    order = {s: i for i, s in enumerate(S.TOBACCO_SITE_IDS)}
    sites.sort(key=lambda x: order.get(x["id"], 99))
    core = _with_fallback(sites, "tobacco.json")
    shops_sites = get_shop_sites("tobacco")
    if shops_sites:
        core = _with_fallback(core + shops_sites, "tobacco.json")
        print("[tobacco] +shops sites=%d items=%d" % (len(shops_sites), sum(len(s.get("items") or []) for s in shops_sites)), flush=True)
    return {"updated": now_iso(), "kind": "tobacco", "sites": core}


# ---------------- main ----------------

def write_json(name, obj):
    os.makedirs(OUT_DIR, exist_ok=True)
    path = os.path.join(OUT_DIR, name)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    print("wrote %s (%.1f KB)" % (name, os.path.getsize(path) / 1024.0), flush=True)


def main():
    what = sys.argv[1] if len(sys.argv) > 1 else "all"
    # 海淘多店抓取与原有站点并行（约 6–10 分钟），不额外拉长整体时间
    threading.Thread(target=_shop_prefetch, daemon=True).start()
    if what in ("all", "cigar"):
        write_json("cigar.json", crawl_cigar())
    if what in ("all", "tobacco"):
        write_json("tobacco.json", crawl_tobacco())
    _SHOP_EVENT.wait(timeout=60)


if __name__ == "__main__":
    main()
