# aiinfra_information

抓取 AI Infra 方向的博客/技术文章，落成本地 Markdown（含图片）。

按「能否拿到原始 Markdown 源」把站点分两类（第一类再分两种取法）：

| 类型 | 方式 | 站点 |
|---|---|---|
| `github` | GitHub API 列目录 + raw 取原文，**不 clone** | vllm、lmsys、ezyang |
| `git` | clone 源码仓库读 `.md`（内容里没有日期，只能用 git 提交时间） | yang-yifan、mlc |
| `static` | 源码私有，走 feed / sitemap 抓 HTML | veitner、modular、leimao、aleksagordic |
| `cms` | 富文本平台，走官方 API / feed | colfax、nvidia、cudaforfun、chipsandcheese |

站点清单在 [`sites.yaml`](sites.yaml)，加站点只改配置。

## 用法

```bash
pip install -r requirements.txt

python3 run.py                      # 全部站点，增量
python3 run.py -s lmsys -s leimao   # 只跑指定站点
python3 run.py --full               # 忽略已见记录，重新输出
python3 run.py -w 8                 # 并发度（默认 5）
python3 run.py --list               # 列出站点
```

## 输出

```
output/<type>/<site>/<YYYY-MM-DD>-<slug>.md          # 正文
output/<type>/<site>/<YYYY-MM-DD>-<slug>_assets/     # 正文图片
.state/seen.json                                     # 已抓条目（每站保留最近 500 条）
.cache/git/<site>/                                   # 第一类的仓库缓存
```

front matter：`title / date / author / source / site`。

## 增量逻辑

每次运行只落地 `.state/seen.json` 里没有的条目，所以重复跑不会重复产出。
`--max-per-site`（默认 3）控制单站单次最多写几篇，超出的候选会被标记为已见，
等下次有更新的文章时再一起被发现——适合每天跑一次。

## 每日定时

```bash
# 每天 07:23 抓一次，日志按天切
23 7 * * * cd /home/hupeng/orca/aiinfra_information && /usr/bin/python3 run.py >> logs/crawl-$(date +\%F).log 2>&1
```

`run.py` 有站点失败时返回 1，可以在 cron 里接告警。

## 实现要点

- **并发**：站点之间用线程池并发，单站内部串行（避免对同一站点打过快）。
- **类型一日期**：front matter → 路径里的日期 → 一次 `git log --name-only` 建立的全仓库提交时间表。
  不再对每个文件起一个 git 子进程。
- **类型一选文**：排除索引页（`blogs.md`、章节 `index.md`）、翻译副本（`*_cn.md`）、`zh/` 目录。
- **正文抽取**：feed / API 给的正文片段用 DOM 渲染器（保留代码块、列表、行内代码）；
  完整页面先试站点自带 CSS 选择器（`content:` 配置），不行再回退 trafilatura。
  leimao 这类代码密集的 Hexo 页面必须走选择器，否则 trafilatura 会把整篇压成一行。
- **图片**：按文章单独存目录，下载时带 `Referer`，兼容防盗链。
- **重试**：GET 失败重试 3 次，4xx 不重试。

## 已知限制

- vllm 仓库较大（首次 clone 约 500MB+），其余仓库合计约 1G，都在 `.cache/` 下，已 gitignore。
- `yang-yifan`、`mlc` 的仓库没有文章日期，依赖 git 提交时间，首次需要 `fetch --unshallow`。
- 站点改版（选择器 / feed 结构变化）需要改 `sites.yaml`；`run.py` 会把失败站点列到汇总里。
