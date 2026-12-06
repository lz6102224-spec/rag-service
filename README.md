# rag-service

医疗用药问答的检索服务。给定一个用药问题，从医学教材语料中找出能回答它的原文片段。

> 当前阶段：**W3 完成**（`/search` `/chat` 两个接口 + 流式 + 引用校验）。W4 做并发与压测收尾。

## 现状

| 模块 | 状态 | 说明 |
|---|---|---|
| 语料入库 | ✅ | 《临床药物治疗学》318,378 字，三组切片共存（A 1244 / B 711 / D 356 片） |
| 向量检索 | ✅ | pgvector + HNSW 余弦索引，DashScope `text-embedding-v3`（1024 维） |
| 重排 | ✅ | DashScope `gte-rerank-v2`，20 候选 → top-5 |
| 评测集 | ✅ | 50 题，四类问法 4:3:2:1（直接 20 / 口语 15 / 带噪 10 / 跨条款 5） |
| 基线指标 | ✅ | hit@1 = 0.580，MRR = 0.734 |
| 四组实验 | ✅ | 见下节，结论是切片粒度不是主要瓶颈 |
| HTTP 接口 | ✅ | `/health` `/search` `/chat`（SSE 流式 + 引用校验） |
| 压测 | ✅ | 见「性能」一节，并发 10 时 QPS 6.0 |

## 四组切片实验（W2 交付物）

holdout 15 题（未参与任何调参），主指标 hit@5 / MRR@5：

| 组 | size | overlap | 重排 | hit@5 | MRR@5 | p95 |
|---|---|---|---|---|---|---|
| A | 256 | 0 | 否 | 0.800 | 0.606 | 1152 ms |
| **B** | **512** | **64** | **否** | **0.933** | **0.833** | **1184 ms** |
| C | 512 | 64 | 是 | 1.000 | 0.830 | 2196 ms |
| D | 1024 | 128 | 是 | 0.933 | 0.850 | 2278 ms |

**结论：切片粒度不是当前的主要瓶颈，重排的收益不稳定而成本明确。**

- 50 题里 1 道题 = 0.067 hit@5。A/B/D 之间 0.03–0.13 的差距在 15 题上都在噪声范围内，且 dev 与 holdout 方向经常相反，不足以支撑"某组更好"。
- 唯一稳定且量级明显的差异是延迟：重排让 p95 从 1.2 s 涨到 2.2 s（+85%），没换来稳定的指标提升。
- 重排逐题看是「10 题变好、15 题变差」：救回了错别字（Q36 第 6→1 名）和跨章节语义错位（Q44 第 8→1 名），却把 11 道原本第 1 的题挤到 2–8 名。
- A 组低分有明确机制：256 字装不下一个完整药物条目，剂量句被劈开，切出来的那片连药名都不剩，向量里没有"二甲双胍"这个概念。

完整分析（含消融、条件重排、gold 跨粒度映射的方法论）见 [`results/grid.md`](results/grid.md)。

## 评测结果

50 题，cfg=B，711 片（512/64 切片）：

| k | hit@k | 直接问 | 口语问 | 带噪问 | 跨条款问 |
|---|---|---|---|---|---|
| 1 | **0.580** | 0.600 | 0.667 | 0.600 | 0.200 |
| 3 | 0.880 | 0.900 | 0.933 | 0.700 | 1.000 |
| 5 | 0.940 | 1.000 | 1.000 | 0.700 | 1.000 |
| 10 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |

**主指标取 hit@1 + MRR。** hit@5 及以上在 711 片的库上没有分辨力——top-10 已覆盖全部语料的 1.4%，任何查询都能捞到相关片段，用它证明检索质量属于自欺。

> 上表是 gold 经人工盲测修订后的结果。第 1 轮一致性检验 `Po = 0.65`（未达 0.9），暴露了 3 处 gold 标错和 1 处题目歧义，已修正 5 条；详见 `eval/README.md` 第 7 节。

## 接口

启动：`uvicorn app.main:app --reload --port 8000`

### `POST /search` — 只检索

```bash
curl -s -X POST 127.0.0.1:8000/search -H "Content-Type: application/json" \
  -d '{"question":"二甲双胍的起始剂量是多少","k":3,"cfg":"B","rerank":false}'
```

```json
{"question":"...","cfg":"B","hits":[
  {"rank":1,"uid":"pharmacotherapy#0568","score":0.68,"head":"本品可能出现上呼吸道感染…"}]}
```

### `POST /chat` — 检索 + 生成，SSE 流式

```bash
curl -N -X POST 127.0.0.1:8000/chat -H "Content-Type: application/json" \
  -d '{"question":"二甲双胍的起始剂量是多少","k":3}'
```

`-N` 关掉 curl 缓冲，能看到字一个个出来。

> ⚠️ **Windows / Git Bash 用户：上面这条 curl 会返回 400 `There was an error parsing the body`。**
> 原因不是服务写错了，是 Windows 的 `curl.exe` 是原生程序，Git Bash 把命令行参数交给它时按系统代码页（cp936/GBK）转码，中文到了服务端就不是合法 UTF-8，JSON 解析失败。
> 用 `python scripts/ask.py "问题"` 代替（源码 UTF-8，httpx 按 UTF-8 编码，绕开这层转换）；非要 curl 就把 body 写进 UTF-8 文件再 `--data-binary @q.json`。

三个事件：

```
data: {"type":"refs","items":[{"n":1,"uid":"pharmacotherapy#0568","score":0.68,"head":"…"}]}
data: {"type":"delta","text":"二甲双胍的起始"}
data: {"type":"done","citations":["pharmacotherapy#0569"],"invalid_citations":[],
       "missing_citation":false,"elapsed_ms":1233}
```

**refs 先发**，是为了压首字延迟——检索完就发引用，用户 0.3 s 内看到「找到了这几段」，不用盯着空白等第一个字。

### 引用校验

模型被要求用 `[1] [2]` 标注依据，`app/core/cite.py` 在流结束后把编号还原成 uid 并检查：

| 情况 | 返回 | 对应评测口径 |
|---|---|---|
| 编号都在 1..k 内 | `invalid_citations: []` | 正常 |
| 写了 `[4]` 但只给了 3 条 | `invalid_citations: [4]` | 引用错误 |
| 一个引用都没写 | `missing_citation: true` | 引用错误 |

「依据第 4.2.7 条」这种正文条款号不会被误判——正则只认 `[n]` / `【n】`。

## 性能

本机（Windows + Docker Desktop，DashScope 公网 API）：

**串行 vs 并发**（n=10~15，`scripts/bench.py`）

| 并发 | QPS | 首字 p50 | 首字 p95 | 总耗时 p50 | 总耗时 p95 |
|---|---|---|---|---|---|
| 1 | 0.71 | 621 ms | 1067 ms | 1363 ms | 1780 ms |
| 5 | 3.39 | 670 ms | 847 ms | 1383 ms | 1593 ms |
| 10 | 6.00 | 751 ms | 924 ms | 1456 ms | 1661 ms |

并发 10 时 QPS 是串行的 8.5 倍，而 p95 只涨了约 60 ms——**说明瓶颈在等 API，不在 CPU**。这种服务加并发几乎线性收益，直到撞上模型侧的限流。

**连接复用的收益**（`app/core/http.py`）

每次 `httpx.post()` 都新建 TCP + 重做 TLS 握手，实测：

| 方式 | 单次 embedding 耗时 |
|---|---|
| 每次新建连接 | ~1000 ms |
| 复用 `httpx.Client` | ~200 ms |

**一秒钟里有一大半花在握手，不是在算 embedding。** 改完之后 `/search` 热请求从 3.8 s 降到 197 ms。

⚠️ 一个测量陷阱：Windows 上请求 `localhost:8000` 会先试 IPv6 再回退，每次新建连接多花 2 秒（3.2 s vs 1.0 s）。压测脚本一律用 `127.0.0.1`，否则量到的全是地址解析开销。

## 快速开始

需要 Python 3.11、Docker、一个 DashScope API Key。

```bash
# 1. 起向量库
docker run -d --name pgv -p 5432:5432 \
  -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=rag \
  pgvector/pgvector:pg16

# 2. 建表
docker exec -i pgv psql -U postgres -d rag -c "
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE chunks (
  id BIGSERIAL PRIMARY KEY,
  uid TEXT, cfg TEXT NOT NULL DEFAULT 'B',
  doc_id TEXT NOT NULL, chunk_no INT NOT NULL,
  content TEXT NOT NULL, embedding vector(1024) NOT NULL,
  meta JSONB NOT NULL DEFAULT '{}'::jsonb
);
CREATE UNIQUE INDEX idx_chunks_cfg_uid ON chunks (cfg, uid);
CREATE INDEX idx_chunks_hnsw ON chunks USING hnsw (embedding vector_cosine_ops);"

# 3. 配环境变量
cp .env.example .env      # 填 EMB_API_KEY

# 4. 装依赖 + 入语料（语料获取方式见 data/raw/README.md）
python -m venv .venv && source .venv/Scripts/activate
pip install -r requirements.txt
python scripts/ingest.py --size 512 --overlap 64

# 5. 跑评测
python scripts/evaluate.py -k 1
```

## 常用命令

```bash
python scripts/ask.py "二甲双胍的起始剂量是多少" -k 3  # 问一句，流式看回答 + 引用
python scripts/search.py "二甲双胍起始剂量" -k 5        # 单条检索
python scripts/lookup.py 二甲双胍 --near 2              # 字面穷举定位（标 gold 用）
python scripts/evaluate.py -k 1                        # 跑评测
python scripts/review_gold.py --only-suspect           # 复核 gold
python scripts/review_gold.py --sample 20 --seed 16    # 生成盲测卷
python scripts/check_consistency.py                    # 填完后算一致率 + 列分歧
python scripts/ingest.py --size 256 --overlap 0 --cfg A  # 换切片参数入库，cfg 隔离

# 四组对比实验
python scripts/grid.py --split holdout                 # 只看 holdout 报数
python scripts/grid.py --split all --gold-mode overlap # 主表
python scripts/grid.py --check-gold                    # 校验 gold 跨粒度映射
python scripts/conditional_rerank.py                   # 条件重排阈值扫描

# 服务
uvicorn app.main:app --reload --port 8000              # 起服务
python scripts/smoke_api.py                            # 接口冒烟（含真流式检查）
python scripts/bench.py --n 10 --concurrency 10        # 压测
```

## 目录结构

```
app/
  core/config.py      Settings（pydantic-settings 读 .env）
  core/http.py        共享 httpx 连接池（复用连接，省掉 TLS 握手）
  core/llm.py         流式调用 qwen-plus
  core/cite.py        引用校验：[n] → uid，抓越界编号
  api/search.py       POST /search
  api/chat.py         POST /chat（SSE）
  rag/chunk.py        固定长度切片
  rag/embed.py        批量向量化，10 条一批 + 指数退避
  rag/retrieve.py     向量召回 →（可选）重排，被接口和评测共用
  rag/rerank.py       gte-rerank-v2 重排
  rag/prompt.py       拼 prompt，给片段编号
  main.py             FastAPI 入口 + /health
scripts/
  pdf2txt.py          PDF → txt（含私有区数字与异体字修复）
  ingest.py           切片 → 向量化 → 入库，支持 --cfg 隔离
  search.py           top-k 检索预览
  lookup.py           字面穷举定位（不走向量，标 gold 用）
  evaluate.py         hit@k + MRR，按问法/难度分组
  grid.py             四组切片对比实验（hit@5 / MRR@5 / p95）
  conditional_rerank.py  条件重排阈值扫描（dev 选阈值，holdout 报数）
  review_gold.py      gold 复核与盲测抽样
  smoke.py            四合一冒烟测试
  smoke_api.py        接口冒烟（含真流式检查、首字延迟）
  bench.py            并发压测，报 p50 / p95
configs/
  grid.yaml           A/B/C/D 四组配置
  grid_extra.yaml     消融对照（D- / B+）
results/
  grid.csv            主表
  grid_midpoint.csv   严格口径对照
  grid_extra.csv      消融
  conditional_rerank.csv  条件重排
  grid.md             完整分析与归因
eval/
  testset.csv         50 条评测集
  README.md           评测口径：三类无效、标注规则、指标选择
data/raw/             语料（不进 git，见该目录 README）
```

## 关键设计决策

**gold 用 `doc_id#序号` 而不是自增 id。** 自增 id 在重新入库后会全部变化，50 条 gold 会同时失效。uid 由文件名和切片位置决定，切片参数不变则 uid 稳定。

**chunks 表加 `cfg` 列隔离实验。** W2 要跑四组切片参数，如果按 doc_id 覆盖，后一组会冲掉前一组。唯一索引改成 `(cfg, uid)`，四组数据并存，检索时带 `WHERE cfg = 'A'` 过滤。

**PDF 提取必须修两处字符编码。** 语料源 PDF 由 XeTeX 生成：阿拉伯数字被编码在私有区 `U+F356–U+F35F`（无 ToUnicode 映射），汉字用康熙部首补充区异体（`常见` 写成 `常⻅`）。不修的话剂量全部丢失，而剂量正是这类问答的核心信息。详见 `scripts/pdf2txt.py`。

**检索失败不修改 gold。** 标注规则第 2 条：不能因为检索没给出来就把 gold 改成检索给的。目前有 3 题（错别字/跨章节语义错位）检索完全失败，gold 保持原样，作为缺陷样本留给 W2 分析。

**gold 必须锚定在原文位置，不能锚定在切片编号。** `#0569` 只在 512/64 这组参数下有意义；换成 256/0 后，同一个编号指向完全不同的文字，直接拿去评测会得到 hit@5 = 0.000（不是检索失败，是标签失效）。`grid.py` 把 uid 还原成字符区间 `[569×448, 569×448+512)` 再映射到目标粒度，`--check-gold` 可自检（基线参数下 50 题全部还原一致）。这是 W2 才暴露的问题，也是"改切片参数就要重标 gold"这条约束的真正解法。

**实验结论要在 holdout 上报，且必须看延迟。** 固定种子抽 15 条不参与任何调参，调参只在 35 条 dev 上做。延迟报 p95 不报均值——重排的收益是 0.03 量级、噪声以内，而 p95 从 1.2 s 涨到 2.2 s 是确定的。

**流式接口必须先发 refs 再吐字。** 首字延迟决定体感。检索完就发引用，用户 0.3 s 内看到「找到了这几段」，比盯着空白等第一个字好得多。生成器跑在线程里、用 `asyncio.Queue` 回传，才能做到真流式；直接在 async 函数里 `await` 整段生成，就成了「攒完再切」，`curl -N` 看不出逐字效果。

**共享一个 httpx.Client。** 每次新建连接要重做 TLS 握手，实测单次 embedding 从 200 ms 变成 1000 ms。这一条比任何模型选型都影响大。

## 已知限制

- **gold 已经过一轮人工盲测，但仍不完整。** 50 条初稿由「检索 top-5 + 机器判断」产生，候选池被检索结果框住，因此指标偏乐观。随机 20 条盲测的一致率只有 0.65，暴露了 3 处 gold 标错（其中 Q15 把"适应证章节"当成"作用机制"）和 1 处题目歧义，已修正 5 条。剩余 30 条尚未盲测。
- **语料是教材不是指南。** GitHub 无公开的临床指南全文（期刊版权），退而选教材。教材权威性低于指南，W2 报告需如实说明。
- **样本量不足以下强结论。** holdout 只有 15 题，1 题 = 0.067 hit@5。四组之间 0.03–0.13 的差异都在噪声内，且 dev 与 holdout 方向经常相反。要判断"哪种切片更好"，题集至少要 150 条以上，且每组重复 3 次取均值。
- **延迟包含公网 API 往返。** p95 里 embedding 与 rerank 的网络耗时占大头，本机数字不代表生产环境，不同时段重跑会有 20%–30% 波动。
- **跨章节语义错位无法靠切片解决。** 问「阿司匹林哮喘能吃吗」，答案在「镇痛药」章节而非「呼吸系统」章节。重排能救回一部分（Q44 从第 8 名到第 1 名），但这是碰运气，不是机制上的修复。

## 数据来源与合规

语料为公开发布的医学教材，获取与转换方式见 `data/raw/README.md`（原文不进仓库，避免版权再分发）。

**红线**：不使用任何来源不明的病历、处方、检查报告。"脱敏"不等于合规。

## 环境

Python 3.11 · PostgreSQL 16 + pgvector · Docker · DashScope `text-embedding-v3`
