"""b2b-catalog-site 测试：python test_build.py"""
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from html.parser import HTMLParser

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build  # noqa: E402

SAMPLE = os.path.join(HERE, 'sample')


class LD(HTMLParser):
    """收集页面里的 JSON-LD、hreflang 和 canonical。"""

    def __init__(self):
        super().__init__()
        self.ld, self.alts, self.canonical, self._in = [], {}, None, False
        self.buf = ''

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'script' and a.get('type') == 'application/ld+json':
            self._in, self.buf = True, ''
        if tag == 'link' and a.get('rel') == 'alternate' and a.get('hreflang'):
            self.alts[a['hreflang']] = a['href']
        if tag == 'link' and a.get('rel') == 'canonical':
            self.canonical = a['href']

    def handle_data(self, d):
        if self._in:
            self.buf += d

    def handle_endtag(self, tag):
        if tag == 'script' and self._in:
            self.ld.append(json.loads(self.buf))
            self._in = False


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def parse(path):
    p = LD()
    with open(path, encoding='utf-8') as f:
        p.feed(f.read())
    return p


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.out = os.path.join(self.tmp, 'dist')

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def copy_sample(self):
        dst = os.path.join(self.tmp, 'src')
        shutil.copytree(SAMPLE, dst)
        return dst


class TestSample(Base):
    def setUp(self):
        super().setUp()
        self.site, self.n = build.build(SAMPLE, self.out)

    def f(self, *parts):
        return os.path.join(self.out, *parts)

    def test_pages_exist(self):
        for lang in ('en', 'es'):
            for rel in ('index.html', 'products/index.html', 'faq/index.html', 'rfq/index.html', 'cases/index.html',
                        'products/cast-steel-gate-valve.html', 'cases/river-pump-station.html'):
                self.assertTrue(os.path.exists(self.f(lang, *rel.split('/'))), rel)
        for rel in ('index.html', 'sitemap.xml', 'robots.txt', 'llms.txt', 'assets/site.css', 'assets/gate.svg'):
            self.assertTrue(os.path.exists(self.f(*rel.split('/'))), rel)
        self.assertEqual(self.n, 18)
        self.assertEqual(self.site.warnings, [])

    def test_product_jsonld(self):
        p = parse(self.f('en', 'products', 'three-piece-ball-valve.html'))
        prod = [x for x in p.ld if x['@type'] == 'Product'][0]
        self.assertEqual(prod['sku'], 'BV-3PC')
        self.assertEqual(prod['brand']['name'], 'Example Valve Co., Ltd.')
        names = {x['name']: x['value'] for x in prod['additionalProperty']}
        self.assertEqual(names['Standard'], 'API 608')
        self.assertTrue(prod['image'].startswith('https://www.example.com/assets/'))
        crumbs = [x for x in p.ld if x['@type'] == 'BreadcrumbList'][0]
        self.assertEqual(len(crumbs['itemListElement']), 3)

    def test_translation_used(self):
        p = parse(self.f('es', 'products', 'three-piece-ball-valve.html'))
        prod = [x for x in p.ld if x['@type'] == 'Product'][0]
        self.assertEqual(prod['name'], 'Válvula de bola de tres piezas')
        self.assertEqual(prod['category'], 'Válvulas de bola')

    def test_hreflang_reciprocal(self):
        for lang in ('en', 'es'):
            p = parse(self.f(lang, 'products', 'wafer-butterfly-valve.html'))
            self.assertEqual(set(p.alts), {'en', 'es', 'x-default'})
            self.assertEqual(p.canonical, f'https://www.example.com/{lang}/products/wafer-butterfly-valve.html')
            self.assertEqual(p.alts['x-default'], 'https://www.example.com/en/products/wafer-butterfly-valve.html')

    def test_faq_and_org(self):
        faq = parse(self.f('en', 'faq', 'index.html'))
        f = [x for x in faq.ld if x['@type'] == 'FAQPage'][0]
        self.assertEqual(len(f['mainEntity']), 2)
        home = parse(self.f('es', 'index.html'))
        org = [x for x in home.ld if x['@type'] == 'Organization'][0]
        self.assertEqual(org['foundingDate'], '2008')

    def test_sitemap(self):
        tree = ET.parse(self.f('sitemap.xml'))
        ns = {'s': 'http://www.sitemaps.org/schemas/sitemap/0.9', 'x': 'http://www.w3.org/1999/xhtml'}
        urls = tree.getroot().findall('s:url', ns)
        self.assertEqual(len(urls), 18)
        for u in urls:
            self.assertEqual(len(u.findall('x:link', ns)), 3)

    def test_rfq_prefill_link_and_form(self):
        html = read(self.f('en', 'products', 'cast-steel-gate-valve.html'))
        self.assertIn('/en/rfq/?product=GV-150+Cast+Steel+Gate+Valve', html)
        rfq = read(self.f('en', 'rfq', 'index.html'))
        self.assertIn('action="mailto:sales@example.com"', rfq)   # 没配 rfq_endpoint 时 mailto 兜底
        self.assertIn('name="website"', rfq)                      # 防垃圾的隐藏字段
        self.assertNotIn('innerHTML', rfq)

    def test_llms_txt(self):
        t = read(self.f('llms.txt'))
        self.assertTrue(t.startswith('# Example Valve Co., Ltd.'))
        self.assertIn('(https://www.example.com/en/products/cast-steel-gate-valve.html)', t)
        self.assertIn('Pressure rating: Class 150–600', t)

    def test_image_alt(self):
        html = read(self.f('es', 'products', 'index.html'))
        self.assertIn('alt="Válvula de bola de tres piezas - Válvulas de bola | Example Valve Co., Ltd."', html)


class TestErrors(Base):
    def edit_products(self, src, fn):
        p = os.path.join(src, 'products.csv')
        rows = read(p).splitlines()
        rows = fn(rows)
        with open(p, 'w', encoding='utf-8') as f:
            f.write('\n'.join(rows) + '\n')

    def test_duplicate_slug(self):
        src = self.copy_sample()
        self.edit_products(src, lambda r: r + [r[1]])
        with self.assertRaisesRegex(build.BuildError, '重复'):
            build.build(src, self.out)

    def test_bad_slug(self):
        src = self.copy_sample()
        self.edit_products(src, lambda r: [r[0], r[1].replace('cast-steel-gate-valve', 'Cast Steel', 1)] + r[2:])
        with self.assertRaisesRegex(build.BuildError, 'slug 不合法'):
            build.build(src, self.out)

    def test_missing_translation_warns_and_strict_fails(self):
        src = self.copy_sample()
        self.edit_products(src, lambda r: [r[0], r[1].replace('Válvula de compuerta de acero fundido', '', 1)] + r[2:])
        s, _ = build.build(src, self.out)
        self.assertTrue(any('name@es' in w for w in s.warnings))
        html = read(os.path.join(self.out, 'es', 'products', 'cast-steel-gate-valve.html'))
        self.assertIn('Cast Steel Gate Valve', html)   # 回落到英文
        with self.assertRaises(build.BuildError):
            build.build(src, self.out, strict=True)

    def test_missing_site_field(self):
        src = self.copy_sample()
        p = os.path.join(src, 'site.json')
        cfg = json.loads(read(p))
        del cfg['email']
        with open(p, 'w', encoding='utf-8') as f:
            json.dump(cfg, f)
        with self.assertRaisesRegex(build.BuildError, 'email'):
            build.build(src, self.out)

    def test_html_and_script_escaping(self):
        src = self.copy_sample()
        evil = '<script>alert(1)</script> & "q"'
        self.edit_products(src, lambda r: [r[0], r[1].replace('Bolted bonnet', evil.replace('"', '""'), 1)] + r[2:])
        build.build(src, self.out)
        html = read(os.path.join(self.out, 'en', 'products', 'cast-steel-gate-valve.html'))
        self.assertNotIn('<script>alert(1)</script>', html)
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;', html)
        # JSON-LD 里的 </ 被转义，不会提前闭合 script 标签
        self.assertIn('<\\/script>', html)
        parse(os.path.join(self.out, 'en', 'products', 'cast-steel-gate-valve.html'))  # JSON 仍可解析

    def test_cli_exit_codes(self):
        src = self.copy_sample()
        self.assertEqual(build.main([src, '-o', self.out]), 0)
        os.remove(os.path.join(src, 'products.csv'))
        self.assertEqual(build.main([src, '-o', self.out]), 2)


if __name__ == '__main__':
    unittest.main(verbosity=1)
