# aiinfra_information

抓取 AI Infra 方向的博客和技术文章，落成本地 Markdown（含图片），支持每日增量运行。

站点按「原始内容怎么拿」分六类，配置在 [`sites.yaml`](sites.yaml)：

| type | 取法 | 站点示例 |
|---|---|---|
| `github` | GitHub API 列目录 + raw 取原文，**不 clone**（限流时回退目录页 HTML） | vllm、lmsys、ezyang、tensorrt-llm-tech-blog |
| `clone` | 浅 clone 仓库读 `.md`（内容里没日期，只能靠 git 提交时间） | yang-yifan、mlc |
| `github_release` | GitHub Releases API（限流回退 `releases.atom`），自动跳过预发布 | tensorrt、tensorrt-llm、cutlass、nccl、triton、flash-attention、flashinfer、nvidia-dynamo、mooncake、lmcache、verl、megatron-lm、torchtitan、deepspeed、jax、llama-cpp、mlx 等 |
| `static` | 走 feed / sitemap / 列表页 / 版本化单页，抓 HTML 抽正文 | veitner、modular、leimao、aleksagordic、cuda-release-notes、deepseek、qwen、fireworks、anyscale、primeintellect、amd-rocm、anthropic-eng、thinkingmachines、openai、cursor、horace、siboehm、hazyresearch 等 |
| `cms` | WordPress REST API / Substack / RSS | colfax、nvidia、nvidia-cuda、nvidia-tensorrt、nvidia-tensorrt-llm、cudaforfun、chipsandcheese、pytorch-blog、semianalysis、meta-engineering、cloudflare、timdettmers、servethehome、nextplatform |
| `huggingface` | Hugging Face API 按 `createdAt` 追踪组织最新模型卡（`README.md`） | hf-deepseek、hf-qwen、hf-glm、hf-kimi、hf-minimax、hf-seed、hf-stepfun |

## 快速开始

```bash
pip install -r requirements.txt
python3 run.py
```

```
python3 run.py                      # 全部站点，增量
python3 run.py -s lmsys -s leimao   # 只跑指定站点
python3 run.py --full               # 忽略已见记录，重新输出
python3 run.py --list               # 列出站点
python3 run.py -w 13                # 并发度（默认 5）
```

## 输出

```
output/<type>/<site>/<YYYY-MM-DD>-<slug>.md           # 正文
output/<type>/<site>/<YYYY-MM-DD>-<slug>_assets/      # 正文图片
.state/seen.json                                      # 已抓条目（每站保留最近 500 条）
.cache/git/<site>/                                    # clone 类型的仓库缓存
```

front matter：`title / date / author / source / site`。

## 生成 HTML 速览

```bash
python3 tools/summarize_zh.py --days 3           # 生成中文大纲（缓存，增量只补新的）
python3 tools/render_html.py --days 3            # 近 3 天 -> output/report.html
python3 tools/render_html.py --days 7 --out output/week.html
```

读 `output/` 里的 Markdown，按日期过滤后渲染成一个自包含的单页 HTML（无外部依赖，
双击就能看）。按「源码博客 / 工程博客 / 媒体与平台 / 版本发布 / 模型发布」分组，
支持关键词搜索和分组筛选，同一篇按 `source` 去重。

**每张卡片必须给中文大纲 + 原文链接**：英文源占多数，`summarize_zh.py` 用 codex 批量把
标题和正文开头压成一两句中文，按 `source` 缓存到 `.state/zh_summaries.json`，重复渲染
不会重复调用模型；没有缓存时 `render_html.py` 回退到原文摘要。

## 增量逻辑

每次只落地 `.state/seen.json` 里没有的条目，重复跑不会重复产出。
`--max-per-site`（默认 3）控制单站单次最多写几篇，超出的候选会被标记为已见，
等下次有更新的文章时再一起发现——适合每天跑一次。

## 每日定时

见 [`deploy/crontab.example`](deploy/crontab.example)。`run.py` 有站点失败时返回 1，
可以在 cron 里接告警。

GitHub API 未认证只有 60 次/小时/IP，而全量一轮约消耗 26 次，跑两轮就没了。
把 token 放 `deploy/.env`（已 gitignore）：

```bash
echo 'GITHUB_TOKEN=github_pat_xxx' > deploy/.env && chmod 600 deploy/.env
```

生成方式见文末「GitHub token」。crontab 里先 `set -a; . deploy/.env; set +a` 再跑。

## 目录结构

```
run.py                     命令行入口：并发调度、增量过滤、写盘
sites.yaml                 站点配置（唯一来源）
crawler/
├── config.py              路径常量、加载 sites.yaml
├── http.py                线程内复用 Session、带重试的 GET
├── models.py              Article
├── text.py                日期/标题/文件名规范化
├── markdown.py            HTML -> Markdown（DOM 渲染器 + trafilatura 兜底）
├── images.py              图片下载（并发、带 Referer）
├── state.py               增量状态
└── sources/
    ├── __init__.py        类型注册表
    ├── github.py          type: github
    ├── github_release.py  type: github_release
    ├── clone.py           type: clone
    ├── static.py          type: static
    ├── cms.py             type: cms
    └── huggingface.py     type: huggingface
```

每种 source 只实现两个函数：

```python
discover(site)                       -> [item, ...]   # 便宜，只拿元数据
load(site, item, out_dir, assets)    -> Article       # 才去拉正文和图片
```

## 实现要点

- **并发**：站点之间线程池并发；图片在单篇内并发下载。
- **类型一日期**：front matter → 路径里的日期 → 一次 `git log --name-only` 建立的提交时间表。
- **类型一选文**：排除索引页（`blogs.md`、`index.md`）、翻译副本（`*_cn.md`）、`zh/` 目录。
- **正文抽取**：feed / API 的正文片段用 DOM 渲染器（保留代码块、列表、行内代码）；
  完整页面先试站点配置的 `content` 选择器，不行再回退 trafilatura。
  leimao 这类代码密集的页面必须走选择器，否则会被压成一行。
- **front matter**：标题按 YAML 标量转义，含冒号也不会破坏解析。
- **话题收窄**：泛科技站配 `keywords` 后，只保留标题/摘要命中关键词的条目（某站语料里芯片相关
  太少就会长期无产出，这类站不如不配）。sitemap 站可用 `url_regex` 精确筛文章 URL，
  用 `title_from_page` 从页面取真实标题（针对 URL 是数字 ID 的站）。

## 已知限制

- `github` 类型未认证限流 60 次/小时/IP，是所有站点共享的。列目录在限流时会自动回退到
  目录页 HTML（不占配额）；按提交时间取日期的那几个站会退化成本次没有 `date`。
  配 `GITHUB_TOKEN` 提到 5000 次/小时可彻底避免。
- `clone` 类型的两个仓库合计约 200M，首次 clone 较慢，之后每次 `git pull` 不到 1 秒。
- 带大量配图的文章（如 aleksagordic 35 张图 / 14MB）单篇要 15–20 秒，是整轮主要耗时来源。
- 站点改版（选择器 / feed 结构变化）需要改 `sites.yaml`；失败的站点会出现在运行汇总里。
