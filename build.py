#!/usr/bin/env python3
"""b2b-catalog-site: 产品表 → 多语言 B2B 产品目录静态站。

只用 Python 3.8+ 标准库。输入一个目录（site.json + products.csv + 可选 cases.csv / faq.csv / assets/），
输出可以直接丢到任何静态托管上的网站：首页、产品归档（按类别分组）、产品详情（参数表 + 询盘按钮）、
案例、FAQ、询盘表单页，外加 Product / FAQPage / Organization / BreadcrumbList 结构化数据、
带 hreflang 的 sitemap.xml、robots.txt、llms.txt。

CSV 约定：
  多语言字段写成  字段名@语言，如 name@en、name@es；缺某种语言时回落到默认语言并给出警告。
  参数字段写成    spec:参数名，如 spec:Pressure rating（参数名本身不翻译，值原样输出）。
  列表字段用英文分号分隔，如 applications@en = "Water; Power"。

用法：python build.py SRC_DIR -o OUT_DIR [--strict]
"""
import argparse
import csv
import html
import json
import os
import re
import shutil
import sys
import urllib.parse
from xml.sax.saxutils import escape as xml_escape

REQUIRED_SITE = ('company', 'base_url', 'default_lang', 'langs', 'email')
REQUIRED_PRODUCT = ('sku', 'slug', 'category', 'name')
SLUG_RE = re.compile(r'^[a-z0-9]+(?:-[a-z0-9]+)*$')


class BuildError(Exception):
    pass


def esc(s):
    return html.escape(str(s or ''), quote=True)


def slugify(s):
    s = re.sub(r'[^a-zA-Z0-9]+', '-', str(s or '')).strip('-').lower()
    return s or 'item'


def read_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding='utf-8-sig', newline='') as f:
        return [{(k or '').strip(): (v or '').strip() for k, v in row.items()} for row in csv.DictReader(f)]


class Site:
    def __init__(self, src, strict=False):
        self.src = src
        self.strict = strict
        self.warnings = []
        with open(os.path.join(src, 'site.json'), encoding='utf-8') as f:
            self.cfg = json.load(f)
        miss = [k for k in REQUIRED_SITE if not self.cfg.get(k)]
        if miss:
            raise BuildError('site.json 缺少字段：' + ', '.join(miss))
        self.langs = list(self.cfg['langs'])
        self.dl = self.cfg['default_lang']
        if self.dl not in self.langs:
            raise BuildError(f'default_lang={self.dl} 不在 langs 里')
        self.base = self.cfg['base_url'].rstrip('/')
        self.i18n = self.cfg.get('i18n') or {}
        self.products = self._load_products()
        self.cases = read_csv(os.path.join(src, 'cases.csv'))
        self.faq = read_csv(os.path.join(src, 'faq.csv'))
        by_slug = {p['slug'] for p in self.products}
        for c in self.cases:
            c['slug'] = c.get('slug') or slugify(self.field(c, 'title', self.dl))
            if c.get('product_slug') and c['product_slug'] not in by_slug:
                self.warn(f'案例 {c["slug"]} 关联的产品 {c["product_slug"]} 不存在')

    # ------------------------------------------------------------ 数据
    def warn(self, msg):
        self.warnings.append(msg)
        if self.strict:
            raise BuildError(msg)

    def t(self, lang, key):
        return (self.i18n.get(lang) or {}).get(key) or (self.i18n.get(self.dl) or {}).get(key) or key

    def field(self, row, name, lang, warn_ctx=None):
        v = row.get(f'{name}@{lang}') or (row.get(name) if lang == self.dl else '')
        if not v:
            v = row.get(f'{name}@{self.dl}') or row.get(name) or ''
            if v and lang != self.dl and warn_ctx:
                self.warn(f'{warn_ctx} 缺 {name}@{lang}，已用 {self.dl} 代替')
        return v

    def _load_products(self):
        rows = read_csv(os.path.join(self.src, 'products.csv'))
        if not rows:
            raise BuildError('products.csv 为空或不存在')
        seen, out = set(), []
        for i, r in enumerate(rows, start=2):
            r['slug'] = r.get('slug') or slugify(r.get(f'name@{self.dl}') or r.get('name') or r.get('sku'))
            for k in REQUIRED_PRODUCT:
                ok = r.get(k) or (k == 'name' and (r.get(f'name@{self.dl}')))
                if not ok:
                    raise BuildError(f'products.csv 第 {i} 行缺 {k}')
            if not SLUG_RE.match(r['slug']):
                raise BuildError(f'products.csv 第 {i} 行 slug 不合法：{r["slug"]!r}（只能小写字母、数字、连字符）')
            if r['slug'] in seen:
                raise BuildError(f'products.csv 第 {i} 行 slug 重复：{r["slug"]}')
            seen.add(r['slug'])
            r['_specs'] = [(k[5:].strip(), v) for k, v in r.items() if k.startswith('spec:') and v]
            out.append(r)
        return out

    def cat(self, lang, key):
        """类别显示名：products.csv 可加 category@es 这样的列翻译类别，分组仍按默认语言的 category。"""
        p = next((x for x in self.products if x['category'] == key), {})
        return p.get(f'category@{lang}') or key

    def categories(self):
        cats = []
        for p in self.products:
            if p['category'] not in cats:
                cats.append(p['category'])
        return cats

    # ------------------------------------------------------------ 路径
    def url(self, lang, path=''):
        return f'{self.base}/{lang}/{path}'

    def rel(self, lang, path=''):
        return f'/{lang}/{path}'

    # ------------------------------------------------------------ 页面骨架
    def page(self, lang, path, title, desc, body, jsonld=(), crumbs=()):
        alts = ''.join(f'<link rel="alternate" hreflang="{l}" href="{esc(self.url(l, path))}">' for l in self.langs)
        alts += f'<link rel="alternate" hreflang="x-default" href="{esc(self.url(self.dl, path))}">'
        nav = ''.join(f'<a href="{self.rel(lang, p)}">{esc(self.t(lang, k))}</a>'
                      for k, p in (('home', ''), ('products', 'products/'), ('cases', 'cases/'), ('faq', 'faq/'), ('contact', 'rfq/')))
        switch = ' | '.join(f'<a hreflang="{l}" href="{self.rel(l, path)}">{l.upper()}</a>' for l in self.langs)
        ld = list(jsonld)
        if crumbs:
            ld.append({'@context': 'https://schema.org', '@type': 'BreadcrumbList', 'itemListElement': [
                {'@type': 'ListItem', 'position': i + 1, 'name': n, 'item': self.url(lang, p)} for i, (n, p) in enumerate(crumbs)]})
        scripts = ''.join('<script type="application/ld+json">' + json.dumps(x, ensure_ascii=False).replace('</', '<\\/') + '</script>' for x in ld)
        bc = ''
        if crumbs:
            bc = '<nav class="crumbs">' + ' › '.join(f'<a href="{self.rel(lang, p)}">{esc(n)}</a>' for n, p in crumbs) + '</nav>'
        logo = self.cfg.get('logo')
        logo_html = f'<img src="/{esc(logo)}" alt="{esc(self.cfg["company"])} logo" height="36">' if logo else ''
        return f'''<!doctype html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
<meta name="description" content="{esc(desc[:160])}">
<link rel="canonical" href="{esc(self.url(lang, path))}">
{alts}
<meta property="og:title" content="{esc(title)}">
<meta property="og:description" content="{esc(desc[:160])}">
<meta property="og:url" content="{esc(self.url(lang, path))}">
<link rel="stylesheet" href="/assets/site.css">
{scripts}
</head>
<body>
<header><a class="brand" href="{self.rel(lang)}">{logo_html}<span>{esc(self.cfg["company"])}</span></a><nav>{nav}</nav><div class="lang">{switch}</div></header>
<main>
{bc}
{body}
</main>
<footer><p>{esc(self.cfg["company"])} · {esc(self.cfg.get("address", ""))} · <a href="mailto:{esc(self.cfg["email"])}">{esc(self.cfg["email"])}</a> {esc(self.cfg.get("phone", ""))}</p></footer>
</body>
</html>
'''

    # ------------------------------------------------------------ 各页面
    def org_ld(self):
        d = {'@context': 'https://schema.org', '@type': 'Organization', 'name': self.cfg['company'], 'url': self.base + '/',
             'email': self.cfg['email']}
        if self.cfg.get('phone'):
            d['telephone'] = self.cfg['phone']
        if self.cfg.get('address'):
            d['address'] = self.cfg['address']
        if self.cfg.get('founded'):
            d['foundingDate'] = self.cfg['founded']
        if self.cfg.get('logo'):
            d['logo'] = f'{self.base}/{self.cfg["logo"]}'
        return d

    def card(self, lang, p):
        name = self.field(p, 'name', lang)
        img = p.get('image')
        alt = f'{name} - {self.cat(lang, p["category"])} | {self.cfg["company"]}'
        im = f'<img src="/{esc(img)}" alt="{esc(alt)}" loading="lazy">' if img else ''
        return (f'<article class="card"><a href="{self.rel(lang, "products/" + p["slug"] + ".html")}">{im}<h3>{esc(name)}</h3></a>'
                f'<p>{esc(self.field(p, "summary", lang))}</p><p class="sku">{esc(p["sku"])}</p></article>')

    def home(self, lang):
        cats = ''.join(f'<section><h2>{esc(self.cat(lang, c))}</h2><div class="grid">' +
                       ''.join(self.card(lang, p) for p in self.products if p['category'] == c) + '</div></section>'
                       for c in self.categories())
        body = (f'<section class="hero"><h1>{esc(self.t(lang, "tagline"))}</h1><p>{esc(self.t(lang, "intro"))}</p>'
                f'<a class="btn" href="{self.rel(lang, "rfq/")}">{esc(self.t(lang, "contact"))}</a></section>{cats}')
        return self.page(lang, '', f'{self.cfg["company"]} | {self.t(lang, "tagline")}', self.t(lang, 'intro'), body,
                         jsonld=[self.org_ld()])

    def archive(self, lang):
        body = f'<h1>{esc(self.t(lang, "all"))}</h1>' + ''.join(
            f'<section id="{slugify(c)}"><h2>{esc(self.cat(lang, c))}</h2><div class="grid">' +
            ''.join(self.card(lang, p) for p in self.products if p['category'] == c) + '</div></section>'
            for c in self.categories())
        ld = {'@context': 'https://schema.org', '@type': 'ItemList', 'itemListElement': [
            {'@type': 'ListItem', 'position': i + 1, 'url': self.url(lang, f'products/{p["slug"]}.html'),
             'name': self.field(p, 'name', lang)} for i, p in enumerate(self.products)]}
        crumbs = [(self.t(lang, 'home'), ''), (self.t(lang, 'products'), 'products/')]
        return self.page(lang, 'products/', f'{self.t(lang, "products")} | {self.cfg["company"]}',
                         ', '.join(self.cat(lang, c) for c in self.categories()), body, jsonld=[ld], crumbs=crumbs)

    def rfq_link(self, lang, p):
        return self.rel(lang, 'rfq/') + '?' + urllib.parse.urlencode({'product': f'{p["sku"]} {self.field(p, "name", lang)}'})

    def detail(self, lang, p):
        ctx = f'产品 {p["slug"]}'
        name = self.field(p, 'name', lang, ctx)
        summary = self.field(p, 'summary', lang, ctx)
        apps = [a.strip() for a in self.field(p, 'applications', lang, ctx).split(';') if a.strip()]
        rows = ''.join(f'<tr><th>{esc(k)}</th><td>{esc(v)}</td></tr>' for k, v in p['_specs'])
        img = p.get('image')
        alt = f'{name} - {self.cat(lang, p["category"])} | {self.cfg["company"]}'
        im = f'<img class="hero-img" src="/{esc(img)}" alt="{esc(alt)}">' if img else ''
        rel = [x for x in self.products if x['category'] == p['category'] and x['slug'] != p['slug']][:4]
        cases = [c for c in self.cases if c.get('product_slug') == p['slug']]
        body = (f'<article class="product">{im}<div><h1>{esc(name)}</h1><p class="sku">{esc(p["sku"])} · {esc(self.cat(lang, p["category"]))}</p>'
                f'<p>{esc(summary)}</p>'
                + (f'<h2>{esc(self.t(lang, "applications"))}</h2><ul>' + ''.join(f'<li>{esc(a)}</li>' for a in apps) + '</ul>' if apps else '')
                + f'<a class="btn" href="{esc(self.rfq_link(lang, p))}">{esc(self.t(lang, "rfq_btn"))}</a></div></article>'
                + (f'<h2>{esc(self.t(lang, "specs"))}</h2><table class="specs">{rows}</table>' if rows else '')
                + (f'<h2>{esc(self.t(lang, "cases"))}</h2><ul>' + ''.join(
                    f'<li><a href="{self.rel(lang, "cases/" + c["slug"] + ".html")}">{esc(self.field(c, "title", lang))}</a></li>' for c in cases) + '</ul>' if cases else '')
                + (f'<h2>{esc(self.t(lang, "related"))}</h2><div class="grid">' + ''.join(self.card(lang, x) for x in rel) + '</div>' if rel else ''))
        ld = {'@context': 'https://schema.org', '@type': 'Product', 'name': name, 'sku': p['sku'], 'category': self.cat(lang, p['category']),
              'description': summary, 'brand': {'@type': 'Brand', 'name': self.cfg['company']},
              'manufacturer': {'@type': 'Organization', 'name': self.cfg['company']},
              'url': self.url(lang, f'products/{p["slug"]}.html')}
        if img:
            ld['image'] = f'{self.base}/{img}'
        if p['_specs']:
            ld['additionalProperty'] = [{'@type': 'PropertyValue', 'name': k, 'value': v} for k, v in p['_specs']]
        crumbs = [(self.t(lang, 'home'), ''), (self.t(lang, 'products'), 'products/'), (name, f'products/{p["slug"]}.html')]
        return self.page(lang, f'products/{p["slug"]}.html', f'{name} ({p["sku"]}) | {self.cfg["company"]}',
                         summary or name, body, jsonld=[ld], crumbs=crumbs)

    def cases_index(self, lang):
        items = ''.join(f'<li><a href="{self.rel(lang, "cases/" + c["slug"] + ".html")}">{esc(self.field(c, "title", lang))}</a>'
                        f' — {esc(self.field(c, "result", lang))}</li>' for c in self.cases)
        body = f'<h1>{esc(self.t(lang, "cases"))}</h1><ul class="cases">{items}</ul>'
        crumbs = [(self.t(lang, 'home'), ''), (self.t(lang, 'cases'), 'cases/')]
        return self.page(lang, 'cases/', f'{self.t(lang, "cases")} | {self.cfg["company"]}', self.t(lang, 'cases'), body, crumbs=crumbs)

    def case(self, lang, c):
        ctx = f'案例 {c["slug"]}'
        title = self.field(c, 'title', lang, ctx)
        body_txt = self.field(c, 'body', lang, ctx)
        result = self.field(c, 'result', lang, ctx)
        prod = next((p for p in self.products if p['slug'] == c.get('product_slug')), None)
        body = (f'<article><h1>{esc(title)}</h1><p>{esc(body_txt)}</p>'
                + (f'<p><strong>{esc(self.t(lang, "result"))}:</strong> {esc(result)}</p>' if result else '')
                + (f'<p><a href="{self.rel(lang, "products/" + prod["slug"] + ".html")}">{esc(self.field(prod, "name", lang))}</a></p>' if prod else '')
                + '</article>')
        ld = {'@context': 'https://schema.org', '@type': 'Article', 'headline': title, 'description': result or body_txt[:150],
              'author': {'@type': 'Organization', 'name': self.cfg['company']}}
        crumbs = [(self.t(lang, 'home'), ''), (self.t(lang, 'cases'), 'cases/'), (title, f'cases/{c["slug"]}.html')]
        return self.page(lang, f'cases/{c["slug"]}.html', f'{title} | {self.cfg["company"]}', result or body_txt, body,
                         jsonld=[ld], crumbs=crumbs)

    def faq_page(self, lang):
        qa = [(self.field(r, 'q', lang, 'FAQ'), self.field(r, 'a', lang, 'FAQ')) for r in self.faq]
        qa = [(q, a) for q, a in qa if q and a]
        body = f'<h1>{esc(self.t(lang, "faq"))}</h1>' + ''.join(f'<details open><summary>{esc(q)}</summary><p>{esc(a)}</p></details>' for q, a in qa)
        ld = {'@context': 'https://schema.org', '@type': 'FAQPage', 'mainEntity': [
            {'@type': 'Question', 'name': q, 'acceptedAnswer': {'@type': 'Answer', 'text': a}} for q, a in qa]}
        crumbs = [(self.t(lang, 'home'), ''), (self.t(lang, 'faq'), 'faq/')]
        return self.page(lang, 'faq/', f'{self.t(lang, "faq")} | {self.cfg["company"]}', qa[0][0] if qa else self.t(lang, 'faq'),
                         body, jsonld=[ld] if qa else [], crumbs=crumbs)

    def rfq(self, lang):
        ep = self.cfg.get('rfq_endpoint') or ''
        if ep:
            form_open = f'<form method="post" action="{esc(ep)}">'
        else:
            # 没配接收地址：用 mailto 兜底，至少能把询盘发到邮箱
            form_open = f'<form method="post" action="mailto:{esc(self.cfg["email"])}" enctype="text/plain">'
        L = lambda k: esc(self.t(lang, k))
        opts = ''.join(f'<option>{esc(p["sku"] + " " + self.field(p, "name", lang))}</option>' for p in self.products)
        body = (f'<h1>{L("contact")}</h1>{form_open}'
                f'<label>{L("name")}<input name="name" required maxlength="100"></label>'
                f'<label>{L("email")}<input name="email" type="email" required maxlength="200"></label>'
                f'<label>{L("company_f")}<input name="company" maxlength="200"></label>'
                f'<label>{L("country")}<input name="country" maxlength="100"></label>'
                f'<label>{L("product")}<input id="product" name="product" list="plist" maxlength="200"><datalist id="plist">{opts}</datalist></label>'
                f'<label>{L("qty")}<input name="quantity" maxlength="50"></label>'
                f'<label>{L("msg")}<textarea name="message" rows="6" maxlength="5000"></textarea></label>'
                '<input class="hp" name="website" tabindex="-1" autocomplete="off" aria-hidden="true">'
                f'<button type="submit">{L("send")}</button></form>'
                # 从产品页带过来的 ?product= 预填；用 textContent 赋值，不拼 HTML
                '<script>(function(){var v=new URLSearchParams(location.search).get("product");'
                'if(v){document.getElementById("product").value=v.slice(0,200);}})();</script>')
        crumbs = [(self.t(lang, 'home'), ''), (self.t(lang, 'contact'), 'rfq/')]
        return self.page(lang, 'rfq/', f'{self.t(lang, "contact")} | {self.cfg["company"]}', self.t(lang, 'intro'), body, crumbs=crumbs)

    # ------------------------------------------------------------ 站点级文件
    def all_paths(self):
        paths = ['', 'products/', 'cases/', 'faq/', 'rfq/']
        paths += [f'products/{p["slug"]}.html' for p in self.products]
        paths += [f'cases/{c["slug"]}.html' for c in self.cases]
        return paths

    def sitemap(self):
        out = ['<?xml version="1.0" encoding="UTF-8"?>',
               '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:xhtml="http://www.w3.org/1999/xhtml">']
        for path in self.all_paths():
            for lang in self.langs:
                out.append(f'<url><loc>{xml_escape(self.url(lang, path))}</loc>')
                for l2 in self.langs:
                    out.append(f'<xhtml:link rel="alternate" hreflang="{l2}" href="{xml_escape(self.url(l2, path))}"/>')
                out.append(f'<xhtml:link rel="alternate" hreflang="x-default" href="{xml_escape(self.url(self.dl, path))}"/>')
                out.append('</url>')
        out.append('</urlset>')
        return '\n'.join(out) + '\n'

    def llms_txt(self):
        """给 AI 抓取用的站点说明（llms.txt 约定），讲清公司是谁、有哪些产品页。"""
        lang = self.dl
        lines = [f'# {self.cfg["company"]}', '', f'> {self.t(lang, "tagline")}', '', self.t(lang, 'intro'), '']
        if self.cfg.get('founded') or self.cfg.get('address'):
            lines += [f'- Founded: {self.cfg.get("founded", "")}', f'- Address: {self.cfg.get("address", "")}',
                      f'- Contact: {self.cfg["email"]}', '']
        lines.append('## Products')
        for p in self.products:
            specs = '; '.join(f'{k}: {v}' for k, v in p['_specs'])
            lines.append(f'- [{self.field(p, "name", lang)} ({p["sku"]})]({self.url(lang, "products/" + p["slug"] + ".html")}): '
                         f'{self.field(p, "summary", lang)} {specs}'.rstrip())
        if self.cases:
            lines += ['', '## Case studies']
            lines += [f'- [{self.field(c, "title", lang)}]({self.url(lang, "cases/" + c["slug"] + ".html")})' for c in self.cases]
        lines += ['', '## Optional', f'- [FAQ]({self.url(lang, "faq/")})', f'- [Request a quote]({self.url(lang, "rfq/")})']
        return '\n'.join(lines) + '\n'


CSS = """*{box-sizing:border-box}body{margin:0;font:16px/1.6 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;color:#1d2a33}
header{display:flex;flex-wrap:wrap;gap:1rem;align-items:center;justify-content:space-between;padding:.8rem 1.5rem;border-bottom:1px solid #dde4ea}
header nav a,.lang a{margin-right:1rem;color:#1d4e89;text-decoration:none}.brand{display:flex;gap:.5rem;align-items:center;font-weight:700;color:inherit;text-decoration:none}
main{max-width:1100px;margin:0 auto;padding:1.5rem}.hero{padding:2rem 0}.btn,button{display:inline-block;background:#1d4e89;color:#fff;padding:.6rem 1.2rem;border:0;border-radius:4px;text-decoration:none;cursor:pointer}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:1rem}.card{border:1px solid #dde4ea;border-radius:6px;padding:1rem}.card img,.hero-img{max-width:100%;height:auto}
.card a{color:inherit;text-decoration:none}.sku{color:#667;font-size:.9rem}.product{display:grid;grid-template-columns:1fr 1fr;gap:2rem}
.specs{border-collapse:collapse;width:100%}.specs th,.specs td{border:1px solid #dde4ea;padding:.5rem;text-align:left}.specs th{background:#f3f6f9;width:35%}
.crumbs{font-size:.9rem;margin-bottom:1rem}form label{display:block;margin:.6rem 0}form input,form textarea{display:block;width:100%;max-width:520px;padding:.5rem;border:1px solid #c5d0da;border-radius:4px}
.hp{position:absolute;left:-9999px}footer{border-top:1px solid #dde4ea;padding:1rem 1.5rem;color:#556;font-size:.9rem}
@media(max-width:720px){.product{grid-template-columns:1fr}}
"""


def build(src, out, strict=False):
    s = Site(src, strict=strict)
    if os.path.isdir(out):
        shutil.rmtree(out)
    os.makedirs(out)

    def w(rel, text):
        p = os.path.join(out, *rel.split('/'))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)

    src_assets = os.path.join(src, 'assets')
    if os.path.isdir(src_assets):
        shutil.copytree(src_assets, os.path.join(out, 'assets'))
    for p in s.products:
        if p.get('image') and not os.path.exists(os.path.join(src, p['image'])):
            s.warn(f'产品 {p["slug"]} 的图片 {p["image"]} 不存在')
    w('assets/site.css', CSS)
    n = 0
    for lang in s.langs:
        w(f'{lang}/index.html', s.home(lang))
        w(f'{lang}/products/index.html', s.archive(lang))
        for p in s.products:
            w(f'{lang}/products/{p["slug"]}.html', s.detail(lang, p))
        w(f'{lang}/cases/index.html', s.cases_index(lang))
        for c in s.cases:
            w(f'{lang}/cases/{c["slug"]}.html', s.case(lang, c))
        w(f'{lang}/faq/index.html', s.faq_page(lang))
        w(f'{lang}/rfq/index.html', s.rfq(lang))
        n += 5 + len(s.products) + len(s.cases)
    # 根目录跳到默认语言
    w('index.html', f'<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="0; url=/{s.dl}/">'
                    f'<link rel="canonical" href="{esc(s.url(s.dl))}"><a href="/{s.dl}/">{esc(s.cfg["company"])}</a>\n')
    w('sitemap.xml', s.sitemap())
    w('robots.txt', f'User-agent: *\nAllow: /\nSitemap: {s.base}/sitemap.xml\n')
    w('llms.txt', s.llms_txt())
    return s, n


def main(argv=None):
    ap = argparse.ArgumentParser(description='产品表 → 多语言 B2B 产品目录静态站')
    ap.add_argument('src', help='输入目录：site.json、products.csv，可选 cases.csv、faq.csv、assets/')
    ap.add_argument('-o', '--out', default='dist', help='输出目录（会先清空）')
    ap.add_argument('--strict', action='store_true', help='有任何警告（缺翻译、缺图片等）就失败')
    a = ap.parse_args(argv)
    try:
        s, n = build(a.src, a.out, strict=a.strict)
    except BuildError as e:
        print('构建失败：' + str(e), file=sys.stderr)
        return 2
    for m in s.warnings:
        print('警告：' + m, file=sys.stderr)
    print(f'完成：{len(s.langs)} 种语言、{len(s.products)} 个产品、{len(s.cases)} 个案例，共 {n} 个页面 → {a.out}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
