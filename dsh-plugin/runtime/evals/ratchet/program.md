# brain_search 三文件棘轮边界

EVAL_FROZEN_SHA256: 98a1b1a858f2bdc9058120d598d44d188760fc33007616d6e101fe966be328dc

## 冻结与可变边界

- `eval_frozen.py` 是唯一评测入口：冻结合成用例、逐查询基线名次、MRR 聚合和零退化判定。优化器不得读取 `private_holdout`，不得修改本文件或确定性断言。
- `target_ranker.py` 是唯一允许候选修改的纯参数/评分文件；不得加入 import、文件/网络 I/O、Provider、数据库或系统调用。生产 `BrainSearch.recall` 只消费其稳定排序结果。
- `program.md` 固定预算与验收边界。两个保护文件使用规范化 SHA-256 交叉校验；仅修改哈希声明不算合法优化。

## 固定预算与验收

- 单次最多 12 个小步、60 秒；每个候选在临时目录复制体内由 `python -I` 独立子进程运行，单次 5 秒超时，禁止 shell。
- 仅当 MRR **严格提升** 且每个冻结查询相对基线都 **零名次退化** 时保留候选。
- 优化器只返回 Unified Git Diff、基线/候选指标和审计摘要；不得直接改仓库、自动提交、自动合并或自动上线。
- 最终 Diff 必须由人类通过 PR 审阅；真实线上效果仍需运行 Personal OS 全量 `scripts/verify.sh`。
- 本脚手架不使用合成模型轨迹，也不把合成评测样本写回人类锚定池。
