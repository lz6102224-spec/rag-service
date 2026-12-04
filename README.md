# rag-service

医疗用药问答的检索服务。给定一个用药问题，从医学教材语料中找出能回答它的原文片段。

> 当前阶段：**W2 完成**（四组切片对比实验 + 消融 + 条件重排）。W3 将包成带 `/search` `/chat` 的服务。

## 现状

| 模块 | 状态 | 说明 |
|---|---|---|
| 语料入库 | ✅ | 《临床药物治疗学》318,378 字，三组切片共存（A 1244 / B 711 / D 356 片） |
| 向量检索 | ✅ | pgvector + HNSW 余弦索引，DashScope `text-embedding-v3`（1024 维） |
| 重排 | ✅ | DashScope `gte-rerank-v2`，20 候选 → top-5 |
| 评测集 | ✅ | 50 题，四类问法 4:3:2:1（直接 20 / 口语 15 / 带噪 10 / 跨条款 5） |
| 基线指标 | ✅ | hit@1 = 0.580，MRR = 0.734 |
| **四组实验** | ✅ | **见下节，结论是切片粒度不是主要瓶颈** |
| HTTP 接口 | 🚧 | 仅有 `/health`，`/search` `/chat` 待做 |
| 生成层 | ⬜ | 未开始 |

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
python scripts/search.py "二甲双胍起始剂量" -k 5        # 单条检索
python scripts/lookup.py 二甲双胍 --near 2              # 字面穷举定位（标 gold 用）
python scripts/evaluate.py -k 1                        # 跑评测
python scripts/review_gold.py --only-suspect           # 复核 gold
python scripts/review_gold.py --sample 20 --seed 16    # 一致性检验（盲测）
python scripts/ingest.py --size 256 --overlap 0 --cfg A  # 换切片参数入库，cfg 隔离

# 四组对比实验
python scripts/grid.py --split holdout                 # 只看 holdout 报数
python scripts/grid.py --split all --gold-mode overlap # 主表
python scripts/grid.py --check-gold                    # 校验 gold 跨粒度映射
python scripts/conditional_rerank.py                   # 条件重排阈值扫描
```

## 目录结构

```
app/
  core/config.py      Settings（pydantic-settings 读 .env）
  rag/chunk.py        固定长度切片
  rag/embed.py        批量向量化，10 条一批 + 指数退避
  rag/rerank.py       gte-rerank-v2 重排
  main.py             FastAPI /health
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
