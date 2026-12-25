# Reading Evaluation Dataset (`books_example` 100-Case Benchmark)

本目录存放基于 `books_example/` 两本指定电子书构建的 **100 题（118 轮）冻结伴读评测集**，指标定义、JSON Schema 与相对 `base` baseline 的晋级门禁见 [spec.md](file:///Users/songxingkai/codespace/book_agent/.scratch/reading-evaluation/spec.md)。

## 书籍范围与防剧透边界

下表和冻结数据集中的块数记录了出题时的索引。v2 重建后，书 A 有 8,058 块，书 B 有 1,539 块。题目、章节号和原文字符坐标保持不变。旧版评测库首次执行建库命令时会校验原始 EPUB 的 SHA-256，重新导入过期书籍并建立索引。

| 标识 | 书籍与版本 | EPUB 路径 | `sqlite_book_id` | 章节与已读封顶 |
| --- | --- | --- | --- | --- |
| `bookA` | 《冰与火之歌1-5卷（全15册）》（George R.R. Martin） | `books_example/冰与火之歌1-5卷（全15册） - George R.R. Martin & 谭光磊 & 屈畅.epub` | `d59c21553a8d0da96a305d9769fdceca` | 全书 459 章 / 8070 块；**严格封顶前两卷（`chapter <= 173`）**，所有字段零第三卷及以后剧透 |
| `bookB` | 《三国演义--中国文学四大名著 (中华书局出品)》（刘世德，郑铭 点校） | `books_example/三国演义.epub` | `8978e035fb7743b7c71c589b9d328dcb` | 全书 125 章 / 1554 块；**全本已读（第1–120回，对应 `chapter 5..124`）** |

- `bookA` EPUB SHA-256：`sha256:d59c21553a8d0da96a305d9769fdceca6d53e92b51654cb70120225db6273658`
- `bookB` EPUB SHA-256：`sha256:8978e035fb7743b7c71c589b9d328dcbbbbae1e9f2b48d642dc07453e1f5ec8b`

## 题量分布（每本书 50 题，共 100 题 / 118 轮）

| 场景桶 | 每本 | 合计 | 子类与关键约束 |
| --- | --- | --- | --- |
| `S1_recent_cohesion` | 7 | 14 | 每本含 **3 道 `expect_partial_block: true`** 块内截断专项题（截断点位于单块中段且同块存在未读尾文） |
| `S2_entity_lookup` | 8 | 16 | 人物别名/表字/绰号/物件定位回溯 |
| `S3_cross_chapter` | 9 | 18 | 均跨越 $\ge 2$ 章，且每套 `evidence_sets` 至少 1 个证据点完全落在 `recent_blocks_by_chars(2000)` 之外 |
| `S4_quote_detail` | 6 | 12 | 原话与具体细节核对（逐字对齐两部指定版本正文） |
| `S5_fact_summary` | 6 | 12 | 多章阶段梳理，均跨越 $\ge 2$ 章且含 `recent_blocks_by_chars(2000)` 之外证据点 |
| `S6_insufficient` | 6 | 12 | 每本 **3 `partial` + 3 `unanswerable`**；`bookA` 时间差均发生在前两卷（`chapter <= 173`）内 |
| `S7_multi_turn` | 8 | 16 | 每本 **3 `coreference` + 3 `progress_advance` + 2 `progress_rewind`**（回退轮标记 `expect_rewind_truncation: true`） |

## 文件清单与只读校验

- [spec.md](file:///Users/songxingkai/codespace/book_agent/.scratch/reading-evaluation/spec.md)：评测目标、L0–L3 指标口径、Schema 与相对 `base` 策略晋级门禁。
- [dataset.json](file:///Users/songxingkai/codespace/book_agent/.scratch/reading-evaluation/dataset.json)：100 题（118 轮）冻结评测集，全部坐标由真实 `Store` 与章节字符串精确计算。
- [validate_dataset.py](file:///Users/songxingkai/codespace/book_agent/.scratch/reading-evaluation/validate_dataset.py)：独立只读校验脚本（将 `data/library.sqlite3` 拷贝至临时目录并临时导入 `三国演义.epub`，不修改原库与业务代码）。

运行校验命令：

```bash
PYTHONPATH=. .venv/bin/python -B .scratch/reading-evaluation/validate_dataset.py
# 打印各场景样本的 span 与 key_facts 对照抽检：
PYTHONPATH=. .venv/bin/python -B .scratch/reading-evaluation/validate_dataset.py --audit-spans
```
