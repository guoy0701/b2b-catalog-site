# b2b-catalog-site

把一张**产品表（CSV）**变成一个**多语言 B2B 产品目录网站**（纯静态 HTML），适合工业品外贸 SOHO、小工厂官网：

- 首页、产品归档（按类别分组）、产品详情（参数表 + “询价这个产品”按钮）、案例、FAQ、询盘表单页
- 每页都有 `canonical`、`hreflang`（含 `x-default`）、Open Graph 和描述
- 结构化数据：`Product`（含 SKU、品牌、参数 `additionalProperty`）、`FAQPage`、`Organization`、`BreadcrumbList`、`ItemList`
- 站点级：带 hreflang 互指的 `sitemap.xml`、`robots.txt`，以及给 AI 搜索读的 `llms.txt`（公司是谁、每个产品一行带参数）
- 图片 ALT 按“产品名 - 类别 | 公司名”自动生成
- 询盘表单：配了接收地址（任意表单服务的 POST 地址）就发过去；没配就用 `mailto:` 兜底；带防垃圾隐藏字段；从产品页点进来自动预填产品型号

只用 Python 3.8+ 标准库，没有第三方依赖，生成的网站不需要数据库和后端，丢到任何静态托管（Nginx、对象存储、GitHub Pages、Cloudflare Pages 等）都能跑。

## 快速开始

```bash
python build.py sample -o dist        # 用自带样例（虚构的阀门公司）生成网站
python -m http.server -d dist 8000    # 本地预览 http://localhost:8000/
python test_build.py                  # 15 项测试
```

样例里的公司、地址、电话、案例数字**全部是虚构的**。

## 输入格式

一个目录，里面放：

| 文件 | 必需 | 内容 |
|---|---|---|
| `site.json` | 是 | 公司名、网址、语言列表、联系方式、界面文字翻译，见 `sample/site.json` |
| `products.csv` | 是 | 每行一个产品 |
| `cases.csv` | 否 | 案例，可用 `product_slug` 关联产品 |
| `faq.csv` | 否 | 常见问题，生成 FAQPage 结构化数据 |
| `assets/` | 否 | 图片、logo，原样复制到网站的 `/assets/` |

CSV 列名约定：

- **多语言字段**写成 `字段名@语言`：`name@en`、`name@es`、`summary@en`、`category@es`……缺某种语言时自动用默认语言代替，并打出警告；加 `--strict` 则有警告就失败。
- **参数字段**写成 `spec:参数名`：`spec:Pressure rating`、`spec:Body material`……生成参数表和 `additionalProperty`。想加参数就加一列，不用改代码。
- **列表字段**（如 `applications@en`）用英文分号 `;` 分隔。
- `slug` 只能是小写字母、数字、连字符，重复会直接报错（防止两个产品互相覆盖）。

## 网站结构

```
dist/
  index.html                 跳转到默认语言
  sitemap.xml  robots.txt  llms.txt
  assets/site.css ...
  en/  index.html  products/index.html  products/<slug>.html
       cases/index.html  cases/<slug>.html  faq/index.html  rfq/index.html
  es/  ...（每种语言一套）
```

## 想用 WordPress 怎么办

很多外贸站指定 WordPress（例如 GeneratePress + GenerateBlocks + ACF + Rank Math）。本工具的数据结构可以一一对应过去，产品表可以当作导入前的“数据底稿”：

| 本工具 | WordPress 里对应 |
|---|---|
| `products.csv` 一行 | 自定义文章类型（CPT）`product` 的一篇 |
| `spec:*` 列 | ACF 字段组里的参数字段（每列一个字段） |
| `category` | 产品分类法（taxonomy） |
| `cases.csv` | CPT `case_study`，用关系字段关联产品 |
| `Product` / `FAQPage` 结构化数据 | SEO 插件的 Schema 模板，变量绑定 ACF 字段 |
| 产品详情页布局 | 主题的单篇模板 / 动态循环模板 |
| `rfq/` 询盘页 | 表单插件页面，产品页按钮带 `?product=` 预填 |

先用本工具把产品数据、参数字段、页面结构和结构化数据“跑通一遍、给客户看样子”，确认后再照着搭 WordPress，能少返工。

## 不做什么

- 不做购物车、在线支付、会员登录（B2B 询盘站一般用不到）。
- 不翻译内容：翻译请自己填进 CSV，工具只负责缺翻译时提醒。
- 不保证搜索排名或 AI 推荐，结构化数据只是让机器更容易读懂页面。

## 许可

MIT

## 作者

格里灰丝 · [myagilab.com](https://myagilab.com)：做 AI 落地和业务自动化。有问题欢迎提 Issue。
