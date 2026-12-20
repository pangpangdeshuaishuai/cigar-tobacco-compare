# -*- coding: utf-8 -*-
"""茄草比价 · 海淘多店抓取（Shopify products.json / WooCommerce Store API）

整理自 cigar.cab/nav 的海淘站里，开放商品接口的店：抓「商品 + 规格 + 价格 + 有货」，
输出与现有快照相同结构的 items，供 crawl.py 追加进 cigar.json / tobacco.json。

字段：{"title","url","currency","variants":[{"label","price","units","per","in_stock"}],
       "price_min","price_max","per_min","in_stock"}
- 雪茄 per = 单支价（price / units），units 从规格名 / 标题里猜；
- 斗草不做 per（前端按标题/规格里的克重折算每克价）。
"""

import html as htmlmod
import json
import re
import time
import urllib.parse

import sources as S

# 配件 / 非烟草类关键词：命中即跳过（在标题 + 类型 + 分类上匹配）
BLOCK = re.compile(
    r"(lighter|feuerzeug|flamme|ashtray|aschenbecher|\bascher\b|cutter|messer|humidor|hygromet|boveda|humidif|"
    r"etui|cigar case|punch\b|sticker|patch|keychain|magnet|\bhat\b|\bcap\b|shirt|towel|glove|"
    r"whisky|whiskey|\brum\b|\bgin\b|vodka|tequila|cognac|alcohol|spirituosen|champagne|\bwine\b|beer|\bbier\b|"
    r"chocolate|schokolade|coffee|kaffee|snuff|snus|nicotine|\bwrap\b|cones?\b|rolling paper|roller|"
    r"cleaner|reiniger|zubeh|accessor|\bbook\b|\bbuch\b|gift|gutschein|poster|glasses|\bmug\b|"
    r"pfeife|tabakpfeife|"
    r"打火机|雪茄剪|烟灰缸|保湿|烟盒|烟嘴|配件|滤嘴|烟纸|拉管|烟丝袋|烟斗(?![草烟])|"
    r"避孕套|condom|咖啡|白咖啡)",
    re.I,
)

# 每个店：id / 名称 / 域名 / 平台 / 币种 / 分类规则
#   cigar / tobacco 为正则，匹配「product_type + tags 或 categories」拼成的文本；
#   fallback：都没匹配到时归到哪类（不填则跳过）
SHOPS = [
    # ---------- Shopify ----------
    {"id": "samnaun", "name": "萨姆纳恩LCDH", "host": "lcdh-samnaun.ch", "plat": "shopify", "cur": "CHF",
     "cigar": r".+", "fallback": "cigar"},
    {"id": "geneve", "name": "日内瓦LCDH", "host": "lacasadelhabano-geneve.com", "plat": "shopify", "cur": "CHF",
     "cigar": r"cigar"},
    {"id": "cigarviu", "name": "维拉斯HS", "host": "cigarviu.com", "plat": "shopify", "cur": "CHF",
     "cigar": r"cigar"},
    {"id": "hava", "name": "HAVANA LCDH", "host": "havahavana.com", "plat": "shopify", "cur": "GBP",
     "cigar": r"cigar", "tobacco": r"pipe\s*tobacco"},
    {"id": "brussels", "name": "布鲁塞尔LCDH", "host": "lacasadelhabano.brussels", "plat": "shopify", "cur": "EUR",
     "cigar": r".+", "fallback": "cigar"},
    {"id": "ccigars", "name": "德国C茄HS", "host": "c-cigars.de", "plat": "shopify", "cur": "EUR",
     "cigar": r"zigarren|zigarillos|zigarillo", "tobacco": r"\btabak\b"},
    {"id": "siglomundo", "name": "楚格LCDH", "host": "siglomundo.ch", "plat": "shopify", "cur": "CHF",
     "cigar": r".+", "fallback": "cigar"},
    {"id": "egm", "name": "格鲁吉亚站-2", "host": "egmcigars.com", "plat": "shopify", "cur": "CHF",
     "cigar": r"cigar"},
    {"id": "pm", "name": "PM站", "host": "pipemoment.com", "plat": "shopify", "cur": "USD",
     "cigar": r"雪茄|单支|盒", "tobacco": r"烟斗"},
    {"id": "panda", "name": "熊猫站", "host": "pandacigar.com", "plat": "shopify", "cur": "USD",
     "cigar": r"cigar|雪茄"},
    {"id": "bnb", "name": "BNB烟草", "host": "bnbtobacco.com", "plat": "shopify", "cur": "USD",
     "cigar": r"premium cigars|machine made", "tobacco": r"pipe tobacco"},
    {"id": "noggins", "name": "4N站", "host": "4noggins.com", "plat": "shopify", "cur": "USD",
     "tobacco": r"tobacco|tinned|consignment|\btins\b"},
    # ---------- WooCommerce ----------
    {"id": "za", "name": "ZA站", "host": "zacigars.com", "plat": "woo", "cur": "EUR",
     "cigar": r".+", "fallback": "cigar"},
    {"id": "oxford", "name": "牛津站", "host": "oxfordcigarcompany.com", "plat": "woo", "cur": "USD",
     "cigar": r"cigar", "tobacco": r"pipe tobacco"},
    {"id": "pipehouse", "name": "德国烟屋HS", "host": "pipehouse.de", "plat": "woo", "cur": "EUR",
     "cigar": r"zigarren|zigarillos", "tobacco": r"tabak"},
    {"id": "koblenz", "name": "科布伦茨LCDH", "host": "la-casa-del-habano-koblenz.de", "plat": "woo", "cur": "EUR",
     "cigar": r"zigarren|zigarillos"},
]

MAX_PER_SHOP = 700  # 单店单类最多留多少款，控制快照体积


def _clean(s):
    s = re.sub(r"<[^>]+>", " ", s or "")
    s = htmlmod.unescape(s)
    return " ".join(s.split())


def _fnum(v):
    try:
        return float(re.sub(r"[^0-9.]", "", str(v)))
    except Exception:
        return None


_DIM_RX = re.compile(r'\(?\s*\d+(?:[.,]\d+)?\s*["”″]?\s*x\s*\d+(?:[.,]\d+)?\s*["”″]?\s*\)?')
_CN_DIGIT = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def _cn2int(s):
    if s.isdigit():
        return int(s)
    if s == "十":
        return 10
    if "十" in s:
        a, b = s.split("十", 1)
        return (_CN_DIGIT.get(a, 1) if a else 1) * 10 + (_CN_DIGIT.get(b, 0) if b else 0)
    return _CN_DIGIT.get(s)


def _units_one(t):
    """单段文本（已去括号尺寸、无 /）→ 支数 / None"""
    t = t.strip()
    if not t:
        return None
    if t.isdigit():
        n = int(t)
        return n if 1 <= n <= 500 else None
    m = re.search(r"(\d+)\s*(?:packs?|boxes?|tins?|bundles?|pouches?|bags?|jars?|cans?)\s*of\s*(\d+)", t)
    if m:
        return int(m.group(1)) * int(m.group(2))
    if re.search(r"\b(single|each|einzeln|st(?:ü|ue)ck|individual)\b", t) or "单支" in t or "一支" in t:
        return 1
    m = re.search(r"([一二两三四五六七八九十]+)\s*(?:支|根|只|片|个|罐|盒|包|条)", t) or re.search(r"一盒\s*([一二两三四五六七八九十]+)", t)
    if m:
        n = _cn2int(m.group(1))
        if n:
            return n
    for rx in (
        r"(\d+)\s*(?:支|根|只|片|个|罐|盒|包|条)",
        r"(?:pack|box|boxes|tin|tins|bundle|bundles|cabinet|slb|jar|cans?|bag|pouch|tray|sleeve|kiste|dose|schachtel|beutel)\s*(?:of)?\s*(\d+)\b",
        r"\b(\d+)\s*[- ]?\s*(?:pack|packs|pk)\b",
        r"\b(\d+)\s*er\s*(?:kiste|dose|schachtel|beutel|pack|freshpack)\b",
        r"\b(\d+)\s*[- ]?(?:ct|count|pcs|pieces?|sticks?|cigars?)\b",
        r"\b(\d+)\s*[- ]?er\b",
    ):
        m = re.search(rx, t)
        if m:
            try:
                n = int(m.group(1))
            except Exception:
                continue
            if 1 <= n <= 500:
                return n
    return None


def units_from_text(s, allow_slash=False):
    """从规格名/标题里猜支数（一盒几支 / 单支）。猜不出返回 None。"""
    if not s:
        return None
    t = str(s).lower().replace("×", "x")
    if allow_slash:
        m = re.search(r"/\s*(\d{1,3})\b", t)
        if m and 1 <= int(m.group(1)) <= 200:
            return int(m.group(1))
        m = re.search(r"\((\d{1,3})\)\s*$", t.strip())  # ZA 站：标题末尾 "(25)" = 25 支装
        if m and 1 <= int(m.group(1)) <= 200:
            return int(m.group(1))
    t = _DIM_RX.sub(" ", t)
    parts = [x for x in t.split("/") if x.strip()]
    vals = set()
    for p in parts:
        u = _units_one(p)
        if u:
            vals.add(u)
    if len(vals) == 1:
        return vals.pop()
    if len(vals) > 1:
        return None  # "Box of 12 / Box of 25" 这种组合规格，无法确定对应支数
    return None


def _classify(shop, text_type, text_cats, title):
    """返回 'cigar' / 'tobacco' / None"""
    label = ((text_type or "") + " " + (text_cats or "")).lower()
    if BLOCK.search((title or "") + " " + label):
        return None
    if shop.get("cigar") and re.search(shop["cigar"], label, re.I):
        return "cigar"
    if shop.get("tobacco") and re.search(shop["tobacco"], label, re.I):
        return "tobacco"
    return shop.get("fallback")


def _mk_item(kind, title, url, cur, variants, units_hint=None):
    """variants: [(label, price, in_stock)] → 统一 item 结构"""
    vs = []
    for label, price, stock in variants:
        if price is None or price <= 0:
            continue
        units = None
        if kind == "cigar":
            units = units_hint or units_from_text(label) or units_from_text(title, allow_slash=True)
        per = round(price / units, 4) if (kind == "cigar" and units) else None
        vs.append({"label": label or "", "price": round(price, 2), "units": units, "per": per, "in_stock": bool(stock)})
    if not vs:
        return None
    if kind == "cigar" and len(vs) >= 3:
        # 同一款各规格的单支价应大致相当：个别规格标签与价格明显对不上（如 "Pack of 5 2020" 卖单支价）
        # 时按异常处理，不参与单支价排名
        pers = sorted(v["per"] for v in vs if v["per"] is not None)
        if len(pers) >= 2:
            med = pers[len(pers) // 2]
            if med > 0:
                for v in vs:
                    if v["per"] is not None and (v["per"] < 0.3 * med or v["per"] > 4 * med):
                        v["units"] = None
                        v["per"] = None
    prices = [v["price"] for v in vs]
    pers = [v["per"] for v in vs if v["per"] is not None]
    return {
        "title": title, "url": url, "currency": cur,
        "variants": vs[:8],
        "price_min": min(prices), "price_max": max(prices),
        "per_min": min(pers) if pers else None,
        "in_stock": any(v["in_stock"] for v in vs),
    }


def _get_json(url, tries=3, timeout=60, pause=4):
    """GET + 解析 JSON，失败重试 tries 次。"""
    last = None
    for i in range(tries):
        try:
            return json.loads(S.fetch(url, timeout=timeout))
        except Exception as e:
            last = e
            if i + 1 < tries:
                time.sleep(pause)
    raise last


def _shopify_fetch_shop(shop):
    host = shop["host"]
    cur = shop.get("cur") or "USD"
    out = {"cigar": [], "tobacco": []}
    seen = set()
    for pg in range(1, 9):
        url = "https://%s/products.json?limit=250&page=%d" % (host, pg)
        try:
            j = _get_json(url)
        except Exception:
            if pg == 1:
                raise
            break
        ps = (j or {}).get("products") or []
        if not ps:
            break
        for p in ps:
            title = _clean(p.get("title"))
            handle = p.get("handle") or ""
            if not title or not handle:
                continue
            pt = p.get("product_type") or ""
            tags = p.get("tags")
            if isinstance(tags, list):
                tags = " ".join(str(x) for x in tags)
            kind = _classify(shop, pt, tags or "", title)
            if not kind:
                continue
            purl = "https://%s/products/%s" % (host, handle)
            if purl in seen:
                continue
            variants = []
            for v in (p.get("variants") or []):
                vl = _clean(v.get("title"))
                if vl.lower() == "default title":
                    vl = ""
                variants.append((vl, _fnum(v.get("price")), bool(v.get("available"))))
            it = _mk_item(kind, title, purl, cur, variants)
            if it:
                seen.add(purl)
                out[kind].append(it)
        if len(ps) < 250:
            break
    return out


def _woo_fetch_shop(shop):
    host = shop["host"]
    out = {"cigar": [], "tobacco": []}
    seen = set()
    base = "https://%s/wp-json/wc/store/v1/products" % host
    per_page = 100
    pg = 1
    while pg <= 8:
        try:
            arr = _get_json("%s?per_page=%d&page=%d" % (base, per_page, pg), tries=2)
        except Exception:
            if per_page == 100:
                per_page = 50  # 有的店大分页会被 WAF 拦，换小页再试一次
                try:
                    arr = _get_json("%s?per_page=%d&page=%d" % (base, per_page, pg), tries=2)
                except Exception:
                    if pg == 1:
                        raise
                    break
            else:
                if pg == 1:
                    raise
                break
        if not isinstance(arr, list) or not arr:
            break
        for p in arr:
            title = _clean(p.get("name"))
            link = p.get("permalink") or ""
            if not title or not link:
                continue
            cats = p.get("categories") or []
            cat_txt = " ".join(_clean(c.get("name")) for c in cats if isinstance(c, dict))
            kind = _classify(shop, "", cat_txt, title)
            if not kind:
                continue
            prices = p.get("prices") or {}
            cur = prices.get("currency_code") or shop.get("cur") or "USD"
            try:
                minor = int(prices.get("currency_minor_unit", 2))
                price = float(prices.get("price")) / (10 ** minor)
            except Exception:
                price = None
            stock = p.get("is_in_stock")
            if stock is None:
                stock = True
            # 多规格商品（variable）：接口只给最低价 + 各规格选项名，取「支数最少的选项」当最低价对应的规格
            opt_units, opt_label = None, ""
            if p.get("variations"):
                for v in (p.get("variations") or []):
                    for a in (v.get("attributes") or []):
                        val = _clean(a.get("value") or "")
                        if not val:
                            continue
                        u = units_from_text(val)
                        if u and (opt_units is None or u < opt_units):
                            opt_units, opt_label = u, val
            key = (title.lower(), price)
            if key in seen:
                continue
            it = _mk_item(kind, title, link, cur, [(opt_label, price, stock)], units_hint=opt_units)
            if it:
                seen.add(key)
                out[kind].append(it)
        if len(arr) < per_page:
            break
        pg += 1
    return out


def crawl_shop(shop):
    if shop["plat"] == "shopify":
        res = _shopify_fetch_shop(shop)
    else:
        res = _woo_fetch_shop(shop)
    for k in ("cigar", "tobacco"):
        res[k] = res[k][:MAX_PER_SHOP]
    return res


def _err_site(shop, kind, msg):
    return {"id": "sh_" + shop["id"], "name": shop["name"], "currency": shop.get("cur") or "USD",
            "home": "https://" + shop["host"], "status": "error", "message": msg,
            "link": "https://" + shop["host"], "search": shop_search_tpl(shop), "items": [], "shop": True}


def crawl_all(log=print):
    """抓全部海淘店 → {'cigar': [site...], 'tobacco': [site...]}（每个店一个 site dict，4 店并行）"""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    by_kind = {"cigar": [], "tobacco": []}
    results = {}
    t_start = time.time()
    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = {ex.submit(crawl_shop, shop): shop for shop in SHOPS}
        for fut in as_completed(futs):
            shop = futs[fut]
            try:
                results[shop["id"]] = fut.result()
            except Exception as e:
                log("[shop] %s ERR %r" % (shop["id"], e))
                results[shop["id"]] = e
            r = results[shop["id"]]
            if isinstance(r, dict):
                log("[shop] %s cigar=%d tobacco=%d" % (shop["id"], len(r.get("cigar") or []), len(r.get("tobacco") or [])))
            else:
                log("[shop] %s FAILED" % shop["id"])
    for shop in SHOPS:  # 按 SHOPS 顺序组装
        r = results.get(shop["id"])
        if isinstance(r, Exception):
            msg = "抓取失败：" + repr(r)[:100]
            for kind in ("cigar", "tobacco"):
                if shop.get(kind):
                    by_kind[kind].append(_err_site(shop, kind, msg))
            continue
        if not isinstance(r, dict):
            continue
        for kind in ("cigar", "tobacco"):
            items = r.get(kind) or []
            if not items:
                continue
            by_kind[kind].append({
                "id": "sh_" + shop["id"],
                "name": shop["name"],
                "short": shop.get("short") or shop["name"],
                "currency": items[0].get("currency") or shop.get("cur") or "USD",
                "home": "https://" + shop["host"],
                "status": "ok",
                "message": "",
                "link": "https://" + shop["host"],
                "search": shop_search_tpl(shop),
                "items": items,
                "scanned": len(items),
                "note": "接口目录 %d 款（%s）" % (len(items), "Shopify" if shop["plat"] == "shopify" else "WooCommerce"),
                "shop": True,
            })
    log("[shop] total %.1fs" % (time.time() - t_start))
    return by_kind


def shop_search_tpl(shop):
    if shop["plat"] == "shopify":
        return "https://%s/search?q={q}" % shop["host"]
    return "https://%s/?s={q}&post_type=product" % shop["host"]
