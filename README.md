# rag-service

医疗用药问答的检索服务。给定一个用药问题，从医学教材语料中找出能回答它的原文片段。

> 当前阶段：**W1 完成**（语料 + 50 条评测集 + 基线指标）。W2 将对比四组切片策略。

## 现状

| 模块 | 状态 | 说明 |
|---|---|---|
| 语料入库 | ✅ | 《临床药物治疗学》318,378 字 → 711 片（512 字切 / 64 重叠） |
| 向量检索 | ✅ | pgvector + HNSW 余弦索引，DashScope `text-embedding-v3`（1024 维） |
| 评测集 | ✅ | 50 题，四类问法 4:3:2:1（直接 20 / 口语 15 / 带噪 10 / 跨条款 5） |
| 基线指标 | ✅ | hit@1 = 0.580，MRR = 0.734 |
| HTTP 接口 | 🚧 | 仅有 `/health`，`/search` 待做 |
| 生成层 | ⬜ | 未开始 |

## 评测结果

50 题，cfg=default，711 片：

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
  uid TEXT, cfg TEXT NOT NULL DEFAULT 'default',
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
python scripts/evaluate.py -k 1                        # 跑评测
python scripts/review_gold.py --only-suspect           # 复核 gold
python scripts/review_gold.py --sample 20              # 一致性检验（盲测）
python scripts/ingest.py --size 256 --overlap 0 --cfg A  # W2 实验用，cfg 隔离
```

## 目录结构

```
app/
  core/config.py      Settings（pydantic-settings 读 .env）
  rag/chunk.py        固定长度切片
  rag/embed.py        批量向量化，10 条一批 + 指数退避
  main.py             FastAPI /health
scripts/
  pdf2txt.py          PDF → txt（含私有区数字与异体字修复）
  ingest.py           切片 → 向量化 → 入库，支持 --cfg 隔离
  search.py           top-k 检索预览
  evaluate.py         hit@k + MRR，按问法/难度分组
  review_gold.py      gold 复核与盲测抽样
  smoke.py            四合一冒烟测试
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

## 已知限制

- **gold 已经过一轮人工盲测，但仍不完整。** 50 条初稿由「检索 top-5 + 机器判断」产生，候选池被检索结果框住，因此指标偏乐观。随机 20 条盲测的一致率只有 0.65，暴露了 3 处 gold 标错（其中 Q15 把"适应证章节"当成"作用机制"）和 1 处题目歧义，已修正 5 条。剩余 30 条尚未盲测。
- **语料是教材不是指南。** GitHub 无公开的临床指南全文（期刊版权），退而选教材。教材权威性低于指南，W2 报告需如实说明。
- **`easy` 组 hit@1 低于 `medium`。** 剂量类问题的答案常被切在相邻片，正确片排第二、相邻错误片排第一。这是切片策略问题，待 W2 验证。
- **跨章节语义错位无法靠切片解决。** 问「阿司匹林哮喘能吃吗」，答案在「镇痛药」章节而非「呼吸系统」章节，向量检索匹配不了这种组织方式错位。

## 数据来源与合规

语料为公开发布的医学教材，获取与转换方式见 `data/raw/README.md`（原文不进仓库，避免版权再分发）。

**红线**：不使用任何来源不明的病历、处方、检查报告。"脱敏"不等于合规。

## 环境

Python 3.11 · PostgreSQL 16 + pgvector · Docker · DashScope `text-embedding-v3`
