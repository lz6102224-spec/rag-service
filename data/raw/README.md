# data/raw —— 语料说明

## 当前语料

**《临床药物治疗学》**，318,378 字，711 片（512 字切 / 64 重叠）。

## 为什么不把原文提交进仓库

教材内容有版权，推到公开仓库属于再分发。所以这里只保留**获取方式和转换脚本**，任何人 clone 后都能复现出完全相同的语料。

## 复现步骤

```bash
# 1. 下载 PDF（约 1.8 MB，336 页）
curl -L -o /tmp/pharma.pdf \
  https://github.com/scienceasdf/medical-books/releases/download/v0.11/pharmacotherapeutics.pdf

# 2. 转成纯文本（自动修复私有区数字、康熙部首异体字、页眉页脚）
python scripts/pdf2txt.py /tmp/pharma.pdf --skip-first 6 --outdir data/raw

# 3. 重命名
mv data/raw/pharma.txt data/raw/pharmacotherapy.txt

# 4. 入库
python scripts/ingest.py --size 512 --overlap 64
```

转换后应得到 **318,378 字 / 4,117 段**，切片后 **711 片**。数字对不上说明脚本或参数变了，先查清楚再往下走——gold 是按 uid 标的，片数一变全部失效。

## 关于这份 PDF 的两个坑

原始 PDF 由 XeTeX 生成，直接 `pdftotext` 或 pymupdf 提取会得到两份废文本：

1. **所有阿拉伯数字消失**。字体 `LatinModernMath` 把 0–9 编码在私有区 U+E000–U+F8FF，没有 ToUnicode 映射。实测映射为 U+F356–U+F35F → `0`–`9`。不修的话「每日30mg」会变成「每日 mg」，剂量题全部作废。
2. **汉字是康熙部首异体**。`常见` 写成 `常⻅`、`长期` 写成 `⻓期`，NFKC 对「康熙部首补充区」(U+2E80–U+2EFF) 无效，必须手工映射 26 个字符。

`scripts/pdf2txt.py` 里两个都处理了，注释有说明。

## 数据合规

- 只使用公开发布的医学教材/规范
- **任何来源不明的病历、处方、检查报告，一条都不许进来**，脱敏了也不行
- `data/_discarded/` 里是三份 AI 生成的指南摘要（共 68 片），信息量不足已弃用，不进 git
