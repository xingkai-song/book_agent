# 任务跟踪

- 每个功能使用一个目录 `.scratch/<feature-slug>/`。
- 规格保存为 `.scratch/<feature-slug>/spec.md`。
- 每张工单单独保存为 `.scratch/<feature-slug>/issues/<NN>-<slug>.md`，从 `01` 编号。
- 在工单顶部用 `Status:` 记录状态，取值见 `triage-labels.md`。
- 评论和讨论记录追加到工单末尾的 `## Comments`。
- 发布规格或工单时按上述路径写入，按需创建目录。读取工单时使用给定路径，或在对应功能目录按编号查找。
