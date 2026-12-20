# -*- coding: utf-8 -*-
"""茄草比价 · 云端快照抓取用到的站点解析与请求工具（从本地版 sources.py 裁剪而来，仅保留快照抓取用到的部分）。

所有价格均为「页面标价」，不含运费、税费。
"""

import gzip
import html as htmlmod
import json
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from lxml import html as LH

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

_CTX = ssl.create_default_context()

SITE_INFO = {
    "s70": {"id": "s70", "name": "70站", "currency": "USD", "home": "https://www.70cigars.com"},
    "sp": {"id": "sp", "name": "SP站", "currency": "USD", "home": "https://www.smokingpipes.com"},
    "cp": {"id": "cp", "name": "CP站", "currency": "USD", "home": "https://www.cigarplace.biz"},
    "coh": {"id": "coh", "name": "COH港站", "currency": "HKD", "home": "https://hk.cohcigars.com"},
    "so": {"id": "so", "name": "SO站", "currency": "USD", "home": "https://www.timecigar.com/sc"},
    "ju": {"id": "ju", "name": "茄营站", "currency": "HKD", "home": "https://www.pipeuncle.com"},
    "tl": {"id": "tl", "name": "生活站", "currency": "HKD", "home": "https://www.tobaccolifestyle.com"},
    "dp": {"id": "dp", "name": "DP站", "currency": "USD", "home": "https://dreamingpipes.com"},
}

CIGAR_SITE_IDS = ["s70", "sp", "cp", "coh", "so"]

TOBACCO_SITE_IDS = ["sp", "s70", "ju", "tl", "dp"]

# 只读抓取，客气一点：同域名最小请求间隔（秒）
HOST_INTERVAL = {
    "www.70cigars.com": 1.2,
    "www.cigarplace.biz": 0.6,
    "hk.cohcigars.com": 0.6,
    "www.tobaccolifestyle.com": 0.5,
    "dreamingpipes.com": 0.4,
    "www.smokingpipes.com": 0.5,
}

_HOST_LOCK = threading.Lock()

_HOST_LAST = {}

def _throttle(host):
    gap = HOST_INTERVAL.get(host, 0.25)
    while True:
        with _HOST_LOCK:
            now = time.time()
            last = _HOST_LAST.get(host, 0)
            if now - last >= gap:
                _HOST_LAST[host] = now
                return
            wait = gap - (now - last)
        time.sleep(min(max(wait, 0.05), 0.5))

def fetch(url, timeout=25, headers=None):
    """GET 一个 URL，返回解码后的文本。失败抛异常。"""
    host = urllib.parse.urlparse(url).netloc
    _throttle(host)
    h = {
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip",
    }
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout, context=_CTX) as r:
        data = r.read()
        if (r.headers.get("Content-Encoding") or "").lower() == "gzip":
            try:
                data = gzip.decompress(data)
            except Exception:
                pass
        return data.decode("utf-8", "ignore")

def _num(s):
    if s is None:
        return None
    m = re.search(r"(\d[\d,]*(?:\.\d+)?)", str(s))
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except Exception:
        return None

def _norm(s):
    return " ".join((s or "").split())

def grams_from_text(title):
    """从标题/标签里猜规格克重：支持 oz / lb / g / 克 / 盎司 / 磅。"""
    if not title:
        return None
    t = title.lower()
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:oz|ounce|ounces|盎司)", t)
    if m:
        return round(float(m.group(1)) * 28.3495, 1)
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:lb|lbs|pound|pounds|磅)", t)
    if m:
        return round(float(m.group(1)) * 453.6, 1)
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:g|gram|grams)(?![a-z])", t)
    if m:
        return float(m.group(1))
    m = re.search(r"(\d+(?:\.\d+)?)\s*克", title)
    if m:
        return float(m.group(1))
    return None

def units_from_label(label):
    """从包装标签推断支数（Single=1，Pack of 5 / 25支盒装 → 支数）。"""
    if not label:
        return None
    t = label.lower().strip()
    if t in ("single", "each", "single cigar", "1 cigar", "1 stick", "单支", "单支装", "default title"):
        return 1 if t != "default title" else None
    if any(k in t for k in ("single", "each", "单支")):
        return 1
    m = re.search(r"(\d+)\s*支", label)
    if m:
        return int(m.group(1))
    m = re.search(r"(?:pack|box|bundle|bag|pouch|tin|can|jar|case|case of)\D{0,5}(\d+)", t)
    if m:
        return int(m.group(1))
    m = re.search(r"(\d+)\s*(?:pack|ct|count|pk)\b", t)
    if m:
        return int(m.group(1))
    m = re.search(r"(\d+)\s*-?\s*(?:pack|pk)\b", t)
    if m:
        return int(m.group(1))
    m = re.search(r"\b(\d+)\s*(?:x|×)\s*\d+", t)
    if m:
        return int(m.group(1))
    return None

def make_variant(label, price, units=None, in_stock=None):
    label = _norm(label)
    if units is None:
        units = units_from_label(label)
    per = None
    if price is not None and units:
        per = round(price / units, 2)
    return {"label": label, "price": price, "units": units, "per": per, "in_stock": in_stock}

def _finalize_item(item):
    """补全 price_min / price_max / per_min / in_stock。"""
    vs = item.get("variants") or []
    prices = [v.get("price") for v in vs if v.get("price") is not None]
    item["price_min"] = min(prices) if prices else None
    item["price_max"] = max(prices) if prices else None
    pers = [v.get("per") for v in vs if v.get("per") is not None]
    item["per_min"] = min(pers) if pers else None
    st = [v.get("in_stock") for v in vs if v.get("in_stock") is not None]
    if st:
        item["in_stock"] = any(st)
    else:
        item["in_stock"] = item.get("in_stock")
    return item

S70_ORIGIN = "https://www.70cigars.com"

S70_CAT_CIGAR = "fb-3-4"   # 雪茄（分类筛选值，见搜索页 filter.p.t.category）

S70_CAT_TOBACCO = "fb-3-5"  # 烟草散叶（斗草）

def _s70_parse_search_html(text):
    """解析 70 搜索页结果格（40 个/页）。返回 items；若页面不是搜索结果页返回 None。"""
    try:
        doc = LH.fromstring(text)
    except Exception:
        return None
    grid = doc.xpath('//div[contains(concat(" ",normalize-space(@class)," ")," collection-grid ")]')
    if not grid:
        return None
    cards = doc.xpath('//div[contains(concat(" ",normalize-space(@class)," ")," collection-grid ")]'
                      '//div[@data-product-grid-item]')
    items = []
    for c in cards:
        handle = c.get("data-product-handle") or ""
        a = c.xpath('.//a[contains(@class,"grid-product__title")]')
        title = _norm(a[0].text_content()) if a else ""
        if not title:
            continue
        purl = S70_ORIGIN + "/products/" + handle if handle else ""
        if not purl and a and a[0].get("href"):
            purl = S70_ORIGIN + a[0].get("href").split("?")[0]
        vs = []
        for row in c.xpath('.//div[contains(@class,"variant-row")]'):
            vt = row.xpath('.//div[contains(@class,"v-title")]')
            label = _norm(vt[0].text_content()) if vt else ""
            price = None
            pe = row.xpath('./div[contains(@class,"v-meta")]/div[contains(@class,"cell") '
                           'and contains(@class,"price")]/span[contains(@class,"value")]'
                           '//span[contains(@class,"element-price")]')
            if not pe:
                pe = row.xpath('.//div[contains(@class,"cell") and contains(@class,"price")]'
                               '/span[contains(@class,"value")]//span[contains(@class,"element-price")]')
            if pe:
                price = _num(pe[0].text_content())
            stock_txt = ""
            st = row.xpath('.//div[contains(@class,"cell") and contains(@class,"stock")]')
            if st:
                stock_txt = st[0].text_content()
            stl = stock_txt.lower()
            in_stock = None
            if ("售罄" in stock_txt or "缺货" in stock_txt or "sold out" in stl or "out of stock" in stl
                    or "unavailable" in stl or "notify" in stl or "补货" in stock_txt):
                in_stock = False
            elif "有货" in stock_txt or "现货" in stock_txt or "in stock" in stl or "available" in stl:
                in_stock = True
            vs.append(make_variant(label, price, None, in_stock))
        if not vs:
            # 退化：取卡片里第一个显示价
            pe = c.xpath('.//div[contains(@class,"cell") and contains(@class,"price")]'
                         '/span[contains(@class,"value")]//span[contains(@class,"element-price")]')
            if pe:
                vs = [make_variant("", _num(pe[0].text_content()), None, None)]
        if not vs:
            continue
        item = {"title": title, "url": purl, "currency": "USD", "variants": vs}
        _finalize_item(item)
        items.append(item)
    return items

def _s70_search_via_html(q, sort=None, cat=None, page=None):
    params = {"q": q, "type": "product"}
    if sort:
        params["sort_by"] = sort
    if cat:
        params["filter.p.t.category"] = cat
    if page and page > 1:
        params["page"] = str(page)
    url = S70_ORIGIN + "/search?" + urllib.parse.urlencode(params)
    return fetch(url, timeout=45)

CP_CLEARANCE_URL = "https://www.cigarplace.biz/cigars/single-cigar-clearance.html?p=%d"

def _cp_parse_grid(text):
    """解析分类页 li.item 网格版（单支清仓页）：取名称、链接、最低价。"""
    try:
        doc = LH.fromstring(text)
    except Exception:
        return []
    out = []
    for li in doc.xpath('//li[contains(concat(" ",normalize-space(@class)," ")," item ")][.//h2[contains(@class,"product-name")]]'):
        a = li.xpath('.//h2[contains(@class,"product-name")]/a')
        if not a:
            continue
        title = _norm(a[0].text_content())
        href = a[0].get("href") or ""
        if href.startswith("/"):
            href = "https://www.cigarplace.biz" + href
        # 清仓页卡片同时列出多个规格（Box of 24 / Pack of 5 / Single Cigar），按 swatcher 一一对应取价
        in_stock = ("out-of-stock" not in LH.tostring(li, encoding="unicode"))
        vs = []
        sws = li.xpath('.//div[contains(@class,"product-options")]//span[contains(@class,"swatcher")]')
        for sw in sws:
            label = _norm(sw.text_content())
            sid = sw.get("id") or ""
            price = None
            if sid:
                blocks = li.xpath('.//div[contains(@class,"product-price") and contains(@class,"%s")]' % sid)
                if blocks:
                    p = blocks[0].xpath('.//*[contains(@class,"regular-price")]//span[contains(@class,"price")]')
                    if not p:
                        p = blocks[0].xpath('.//span[contains(@class,"price")]')
                    if p:
                        price = _num(p[0].text_content())
            if price is not None and label:
                vs.append(make_variant(label, price, None, in_stock))
        if not vs:
            price = None
            sp = li.xpath('.//p[contains(@class,"special-price")]//span[contains(@class,"price")]')
            if sp:
                price = _num(sp[0].text_content())
            if price is None:
                ps = li.xpath('.//div[contains(@class,"price-box")]//span[contains(@class,"price")]')
                nums = [x for x in (_num(p.text_content()) for p in ps) if x is not None]
                price = min(nums) if nums else None
            vs = [make_variant("Single Cigar", price, 1, in_stock)]
        item = {"title": title, "url": href, "currency": "USD", "variants": vs}
        _finalize_item(item)
        out.append(item)
    return out

def _coh_parse(text):
    try:
        doc = LH.fromstring(text)
    except Exception:
        return []
    cards = doc.xpath('//div[contains(concat(" ",normalize-space(@class)," ")," product-item ") and @data-json-product]')
    out, seen = [], set()
    for c in cards:
        # 跳过头部「搜索下拉推荐」里的卡片（不是本次搜索结果）
        if c.xpath('ancestor::*[contains(@class,"quickSearchProduct") or contains(@class,"search-block")]'):
            continue
        try:
            j = json.loads(htmlmod.unescape(c.get("data-json-product")))
        except Exception:
            continue
        handle = j.get("handle") or ""
        if handle in seen:
            continue
        seen.add(handle)
        title, href = "", ""
        for x in c.xpath('.//a[contains(@href,"/products/")]'):
            t = (x.get("title") or "").strip()
            if t:
                title, href = t, x.get("href") or ""
                break
        if not title:
            a = c.xpath('.//a[contains(@href,"/products/")]')
            if a:
                title = _norm(a[0].text_content())
                href = a[0].get("href") or ""
        if href.startswith("/"):
            href = "https://hk.cohcigars.com" + href
        href = href.split("?")[0]
        vs = []
        for v in j.get("variants", []):
            price = (v.get("price") or 0) / 100.0
            label = v.get("title") or v.get("public_title") or ""
            vs.append(make_variant(label, price, None, v.get("available")))
        item = {"title": title, "url": href, "currency": "HKD", "variants": vs}
        _finalize_item(item)
        out.append(item)
    return out

TL_PIPE_SEARCH = ("https://www.tobaccolifestyle.com/search?q=pipe+tobacco&type=product"
                  "&sort_by=price-ascending&filter.p.product_type=PIPE+TOBACCO&filter.v.availability=1")

def _tl_parse_search_html(text):
    """解析生活站搜索页卡片（Shopify 主题 card-wrapper）：标题、链接、HK$ 价格、规格说明。"""
    try:
        doc = LH.fromstring(text)
    except Exception:
        return []
    out = []
    for c in doc.xpath('//*[contains(concat(" ",normalize-space(@class)," ")," product-card-wrapper ")]'):
        a = c.xpath('.//h3[contains(@class,"card__heading")]//a')
        if not a:
            continue
        title = _norm(a[0].text_content())
        href = a[0].get("href") or ""
        href = href.split("?")[0]
        m = re.search(r"/products/([^/]+)$", href)
        if m:
            purl = "https://www.tobaccolifestyle.com/products/" + m.group(1)
        elif href.startswith("/"):
            purl = "https://www.tobaccolifestyle.com" + href
        else:
            purl = href
        ps = c.xpath('.//*[contains(@class,"price-item--regular")] | .//*[contains(@class,"price-item--sale")]')
        price = _num(ps[0].text_content()) if ps else None
        spec = c.xpath('.//*[contains(@class,"product-spec-info")]')
        spec = _norm(spec[0].text_content()) if spec else ""
        if not title or price is None:
            continue
        note = "价格因规格而异，显示为最低价" if "from" in _norm(ps[0].text_content()).lower() else ""
        v = make_variant("", price, None, None)
        item = {"title": title, "url": purl, "currency": "HKD", "variants": [v], "spec": spec, "note": note}
        _finalize_item(item)
        out.append(item)
    return out

DP_API = "https://dreamingpipes.com/wp-json/wc/store/products"

DP_TOBACCO_CAT = 27   # Pipe Tobacco

def _dp_map(p):
    prices = p.get("prices") or {}
    minor = prices.get("currency_minor_unit", 2) or 2
    try:
        price = int(prices.get("price")) / (10 ** minor)
    except Exception:
        price = None
    cats = [(c.get("name") or "") for c in (p.get("categories") or [])]
    stock = p.get("stock_availability") or {}
    v = make_variant("", price, None, p.get("is_in_stock"))
    item = {
        "title": _norm(htmlmod.unescape(p.get("name") or "")),
        "url": p.get("permalink") or "",
        "currency": prices.get("currency_code") or "USD",
        "variants": [v],
        "cats": cats,
        "note": stock.get("text") or "",
    }
    _finalize_item(item)
    return item
