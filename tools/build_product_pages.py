#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Build one static page per product for the Tamweenat store.

Why: a wa.me link can only carry text. WhatsApp turns a link in that text into a
preview card built from the page's Open Graph tags, so each product needs its own
URL whose og:image is that product's picture. The store's order button puts that
URL in the message, so the shop receives the order text plus the product picture.

Output:
  p/<sku>/index.html   one page per product, with og:* tags
  img/<sku>.jpg        pictures that only exist inside index.html as data: URIs

Input: index.html (CONFIG + SEED) and the Supabase products table (public read).

Run:  python3 tools/build_product_pages.py
"""
import base64
import html
import json
import os
import re
import struct
import sys
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = "https://craftwebdesign.github.io/tamweenat/"
PAGES_DIR = os.path.join(ROOT, "p")
IMG_DIR = os.path.join(ROOT, "img")
UA = {"User-Agent": "tamweenat-build/1.0"}


def read_index():
    with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
        return f.read()


def parse_config(doc):
    cfg = {}
    for key in ("phone", "store", "supabaseUrl", "supabaseKey"):
        m = re.search(r'%s\s*:\s*"([^"]*)"' % key, doc)
        cfg[key] = m.group(1) if m else ""
    return cfg


def parse_seed(doc):
    m = re.search(r"var SEED = (\[.*?\]);\n", doc, re.S)
    if not m:
        raise SystemExit("SEED not found in index.html")
    return json.loads(m.group(1))


def fetch_rows(cfg):
    if not cfg["supabaseUrl"] or cfg["supabaseUrl"].startswith("__"):
        return []
    url = (
        cfg["supabaseUrl"]
        + "/rest/v1/products?select=sku,id,name,size,price,offer_price,offer_text,"
        "image_url,active,sort_order,category&active=eq.true&order=sort_order.asc"
    )
    req = urllib.request.Request(
        url,
        headers={
            "apikey": cfg["supabaseKey"],
            "Authorization": "Bearer " + cfg["supabaseKey"],
            "User-Agent": UA["User-Agent"],
        },
    )
    with urllib.request.urlopen(req, timeout=45) as r:
        rows = json.loads(r.read().decode("utf-8"))
    return rows if isinstance(rows, list) else []


def merge(seed, rows):
    """Same merge the store page does, so a product page matches its card."""
    out = []
    for p in seed:
        out.append(
            {
                "id": p.get("id"),
                "sku": p.get("sku") or p.get("id") or "",
                "name": p.get("name") or "",
                "size": p.get("size") or "",
                "price": p.get("price"),
                "img": p.get("img") or "",
                "order": p.get("order", 0),
                "cat": p.get("cat") or "",
                "op": p.get("op"),
                "ot": p.get("ot") or "",
            }
        )
    by_sku = {p["sku"]: p for p in out if p["sku"]}
    by_id = {str(p["id"]): p for p in out if p["id"]}
    for r in rows:
        if not r or r.get("active") is False:
            continue
        t = by_sku.get(r.get("sku")) or by_id.get(str(r.get("id")))
        if t is not None:
            if r.get("price") not in (None, ""):
                t["price"] = r["price"]
            if r.get("size"):
                t["size"] = r["size"]
            if r.get("name"):
                t["name"] = r["name"]
            if r.get("image_url"):
                t["img"] = r["image_url"]
            if r.get("category") is not None:
                t["cat"] = r.get("category") or ""
            if "offer_price" in r:
                t["op"] = None if r.get("offer_price") in (None, "") else r["offer_price"]
            if "offer_text" in r:
                t["ot"] = r.get("offer_text") or ""
        else:
            out.append(
                {
                    "id": str(r.get("id")) if r.get("id") is not None else "n%d" % len(out),
                    "sku": r.get("sku") or "",
                    "name": r.get("name") or "",
                    "size": r.get("size") or "",
                    "price": r.get("price"),
                    "img": r.get("image_url") or "",
                    "order": 1000 + len(out),
                    "cat": r.get("category") or "",
                    "op": r.get("offer_price"),
                    "ot": r.get("offer_text") or "",
                }
            )
    return out


def jpeg_size(data):
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            h, w = struct.unpack(">HH", data[i + 5 : i + 9])
            return w, h
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        length = struct.unpack(">H", data[i + 2 : i + 4])[0]
        i += 2 + length
    return None


def remote_size(url):
    """Image width/height when cheap to get; None is fine, the tag is optional."""
    try:
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=20) as r:
            data = r.read(200000)
        if data[:2] == b"\xff\xd8":
            return jpeg_size(data)
    except Exception:
        pass
    return None


def fmt_price(p):
    if p in (None, ""):
        return ""
    t = str(p).strip()
    try:
        n = float(re.sub(r"[^\d.]", "", t.replace(",", ".")))
    except ValueError:
        return t
    s = ("%.2f" % n).rstrip("0").rstrip(".")
    return s


def write_seed_image(sku, data_uri):
    m = re.match(r"data:image/([a-zA-Z0-9.+-]+);base64,(.*)$", data_uri, re.S)
    if not m:
        return None
    ext = {"jpeg": "jpg", "jpg": "jpg", "png": "png", "webp": "webp"}.get(m.group(1).lower())
    if not ext:
        return None
    blob = base64.b64decode(m.group(2))
    os.makedirs(IMG_DIR, exist_ok=True)
    path = os.path.join(IMG_DIR, "%s.%s" % (sku, ext))
    with open(path, "wb") as f:
        f.write(blob)
    return "img/%s.%s" % (sku, ext), jpeg_size(blob) if ext == "jpg" else None


PAGE = """<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#0b0f0d">
<title>{title}</title>
<meta name="description" content="{desc}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="{store}">
<meta property="og:title" content="{title}">
<meta property="og:description" content="{desc}">
<meta property="og:url" content="{page_url}">
<meta property="og:image" content="{img_url}">
<meta property="og:image:secure_url" content="{img_url}">
<meta property="og:image:type" content="{img_type}">
{img_dims}<meta property="og:image:alt" content="{title}">
<meta property="og:locale" content="ar_SA">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{title}">
<meta name="twitter:description" content="{desc}">
<meta name="twitter:image" content="{img_url}">
<style>
  :root{{--bg:#0b0f0d;--card:#141b17;--line:#233029;--txt:#eef3ef;--dim:#93a79b;
         --green:#2fbf71;--green-d:#0a2a1c;--tile:#f5f7f5}}
  *{{box-sizing:border-box}}
  body{{margin:0;background:var(--bg);color:var(--txt);
       font-family:"Segoe UI",Tahoma,"Noto Kufi Arabic",system-ui,-apple-system,sans-serif;
       padding:16px 14px 34px}}
  .wrap{{max-width:430px;margin:0 auto}}
  .back{{display:inline-flex;align-items:center;gap:6px;color:var(--dim);text-decoration:none;
        font-size:12.5px;font-weight:700;margin-bottom:12px}}
  .card{{background:var(--card);border:1px solid var(--line);border-radius:18px;overflow:hidden}}
  .shot{{background:var(--tile);aspect-ratio:1/1;position:relative}}
  .shot img{{position:absolute;inset:10px;width:calc(100% - 20px);height:calc(100% - 20px);object-fit:contain}}
  .body{{padding:14px}}
  h1{{font-size:17px;line-height:1.5;margin:0 0 6px;font-weight:800}}
  .size{{font-size:12.5px;color:var(--dim);margin-bottom:8px}}
  .price{{font-size:18px;font-weight:800;color:var(--green);margin-bottom:14px}}
  .price .cur{{font-size:11px;font-weight:600;color:var(--dim);margin-inline-start:3px}}
  .price .old{{font-size:12px;font-weight:600;color:var(--dim);text-decoration:line-through;margin-inline-start:6px}}
  .order{{display:flex;align-items:center;justify-content:center;gap:7px;height:46px;border-radius:12px;
         background:var(--green);color:var(--green-d);text-decoration:none;font-size:14.5px;font-weight:800}}
  .order svg{{width:18px;height:18px}}
  .store{{display:block;text-align:center;margin-top:12px;color:var(--dim);font-size:12px;text-decoration:none}}
  .hint{{text-align:center;color:#5f7168;font-size:11px;margin-top:14px;line-height:1.6}}
</style>
</head>
<body>
<div class="wrap">
  <a class="back" href="{store_url}">‹ رجوع للمتجر</a>
  <article class="card">
    <div class="shot"><img src="{img_url}" alt="{title}"></div>
    <div class="body">
      <h1>{title}</h1>
      <div class="size">{size_line}</div>
      <div class="price">{price_html}</div>
      <a class="order" href="{order_href}" target="_blank" rel="noopener">
        <svg viewBox="0 0 24 24" fill="currentColor"><path d="M17.5 14.4c-.3-.2-1.7-.9-2-1-.3-.1-.5-.2-.7.1-.2.3-.7 1-.9 1.2-.2.2-.3.2-.6.1-.3-.2-1.3-.5-2.4-1.5-.9-.8-1.4-1.7-1.6-2-.2-.3 0-.5.1-.6l.5-.5c.1-.2.2-.3.3-.5.1-.2 0-.4 0-.5 0-.2-.7-1.6-.9-2.2-.2-.5-.4-.5-.6-.5h-.5c-.2 0-.5.1-.7.3-.3.3-1 .9-1 2.3 0 1.3.9 2.6 1.1 2.8.1.2 1.8 2.9 4.5 3.9 2.2.9 2.7.7 3.2.6.5 0 1.5-.6 1.7-1.2.2-.6.2-1.1.2-1.2-.1-.1-.3-.2-.6-.3zM12 2C6.5 2 2 6.5 2 12c0 1.8.5 3.4 1.3 4.9L2 22l5.3-1.4c1.4.8 3 1.2 4.7 1.2 5.5 0 10-4.5 10-10S17.5 2 12 2z"/></svg>
        اطلب واتساب
      </a>
    </div>
  </article>
  <a class="store" href="{store_url}">{store} · كل المنتجات</a>
  <div class="hint">الطلب يروح على واتساب المتجر مباشرة</div>
</div>
</body>
</html>
"""


def main():
    doc = read_index()
    cfg = parse_config(doc)
    seed = parse_seed(doc)
    rows = fetch_rows(cfg)
    products = merge(seed, rows)

    phone = cfg["phone"]
    store = cfg["store"] or "المتجر"
    store_url = BASE

    os.makedirs(PAGES_DIR, exist_ok=True)
    written = 0
    for p in products:
        sku = (p.get("sku") or "").strip()
        if not sku:
            continue
        sku_path = re.sub(r"[^A-Za-z0-9._-]", "", sku) or "item"
        img = (p.get("img") or "").strip()
        img_url, dims = "", None
        if img.startswith("data:"):
            made = write_seed_image(sku_path, img)
            if made:
                rel, dims = made
                img_url = BASE + rel
        elif img.startswith("http"):
            img_url = img
            dims = remote_size(img)
        if not img_url:
            img_url = BASE + "og-image.jpg"

        name = (p.get("name") or "").strip()
        size = (p.get("size") or "").strip()
        price = fmt_price(p.get("op")) or fmt_price(p.get("price"))
        old_price = fmt_price(p.get("price")) if fmt_price(p.get("op")) else ""
        page_url = BASE + "p/" + sku_path + "/"

        msg = "مرحبا، أرغب بطلب: " + name + (" - " + size if size else "") + "\n" + page_url + "\nمن " + store
        order_href = "https://wa.me/" + phone + "?text=" + urllib.parse.quote(msg)

        desc_bits = [b for b in [size, (price + " ر.س") if price else ""] if b]
        desc = " · ".join(desc_bits)
        desc = (desc + " · " if desc else "") + "اطلب على واتساب من " + store

        price_html = (price + '<span class="cur">ر.س</span>') if price else ""
        if old_price:
            price_html += '<s class="old">' + old_price + "</s>"

        img_dims = ""
        if dims:
            img_dims = (
                '<meta property="og:image:width" content="%d">\n'
                '<meta property="og:image:height" content="%d">\n' % (dims[0], dims[1])
            )

        page = PAGE.format(
            title=html.escape(name),
            desc=html.escape(desc),
            store=html.escape(store),
            page_url=page_url,
            store_url=store_url,
            img_url=html.escape(img_url),
            img_type="image/png" if img_url.lower().endswith(".png") else "image/jpeg",
            img_dims=img_dims,
            size_line=html.escape(size),
            price_html=price_html,
            order_href=html.escape(order_href, quote=True),
        )
        out_dir = os.path.join(PAGES_DIR, sku_path)
        os.makedirs(out_dir, exist_ok=True)
        with open(os.path.join(out_dir, "index.html"), "w", encoding="utf-8") as f:
            f.write(page)
        written += 1

    print("products: %d, pages written: %d" % (len(products), written))


if __name__ == "__main__":
    main()
