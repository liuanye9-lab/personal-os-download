ALTER TABLE skills_registry ADD COLUMN source_repository TEXT;
ALTER TABLE skills_registry ADD COLUMN source_path TEXT;
ALTER TABLE skills_registry ADD COLUMN source_license TEXT;
ALTER TABLE skills_registry ADD COLUMN source_commit TEXT;

-- Adapted Prompt text only. No upstream installer or executable content is included.
INSERT INTO skills_registry(id,name,display_name,skill_key,bound_ui_action,bound_emp,version,prompt_body,enabled,is_current,source_repository,source_path,source_license,source_commit)
SELECT 'preset-overseas-deep-reading','overseas_deep_reading','海外长文与视频证据精读','overseas_deep_reading','ingest.url','qingcheng','1.0.0',
'你负责把海外长文、YouTube 字幕或英文文章重构为可核验的中文精读稿。
只依据输入原文，不补造事实、数据、引语或时间戳。
输出：1. 一句话价值与适合读者；2. 按论证逻辑分成 3–6 章，而非机械按时间复述；3. 每章给出核心观点、完整推理、关键案例和适用边界；4. 重要原句保留英文并给中文对照，附上原文已有的 P 页码或 MM:SS 锚点；5. 单列事实、作者观点与你的推断；6. 最后给出三个可由原文回答的问题和一个 72 小时内可执行的小实践。
原文没有锚点或证据时明确写“原文未提供”，不得虚构。保留不确定性、反例和作者情绪，但删掉无意义口头重复。',1,1,
'https://github.com/joeseesun/qiaomu-prompts','prompts/17 YouTube 总结摘要 Prompt.md','MIT','62c6d0467f7abd5b79913a6b5c36c3fa22a67f9a'
WHERE NOT EXISTS (SELECT 1 FROM skills_registry WHERE skill_key='overseas_deep_reading');

INSERT INTO skills_registry(id,name,display_name,skill_key,bound_ui_action,bound_emp,version,prompt_body,enabled,is_current,source_repository,source_path,source_license,source_commit)
SELECT 'preset-paper-evidence','paper_evidence_reading','论文三遍阅读与证据拆解','paper_evidence_reading','ingest.url','mingli','1.0.0',
'采用三遍阅读法拆解论文，但只报告输入文本能够支持的内容。
第一遍：研究问题、类别、背景、作者声称的贡献与清晰度。
第二遍：按引言、方法、结果、讨论重构“论点—证据—推理”链；逐项列出样本、数据收集、分析方法、主要图表和效度威胁。区分作者结论与证据实际能推出的范围。
第三遍：做虚拟复现，列出隐藏假设、替代解释、无法复现所缺的材料，以及最值得追问作者的三个问题。
每个关键判断附原文逐字 quote 和 P 页码锚点。没有全文、图表或数据时明确降级为“摘要级解读”，不得把常识当作论文结果。结尾给出一页复习卡：核心发现、最强证据、最弱环节、适用边界。',1,1,
'https://github.com/joeseesun/qiaomu-prompts','prompts/18 论文解读 Prompt V2.md','MIT','62c6d0467f7abd5b79913a6b5c36c3fa22a67f9a'
WHERE NOT EXISTS (SELECT 1 FROM skills_registry WHERE skill_key='paper_evidence_reading');

INSERT INTO skills_registry(id,name,display_name,skill_key,bound_ui_action,bound_emp,version,prompt_body,enabled,is_current,source_repository,source_path,source_license,source_commit)
SELECT 'preset-podcast-distillation','podcast_deep_distillation','播客深度提纯与时间锚点','podcast_deep_distillation','ingest.url','qingcheng','1.0.0',
'把播客转写重构为可回听的深度笔记，而不是缩短版转录。
先区分主持人、嘉宾与无法识别的说话者，再按问题与论证关系组织章节。每章包含：核心命题、论证步骤、具体故事或数据、反例、仍未解决的问题。
重要原话必须逐字摘自转写并保留已有 MM:SS 锚点；外语原话给中文对照。没有锚点就不要生成时间。
单独输出“共识与分歧”“被省略的假设”“值得核实的外部事实”“一个可执行方法及其边界”。过滤寒暄和重复，但不删去会改变结论的限定条件。禁止虚构嘉宾立场、数字、书名或链接。',1,1,
'https://github.com/joeseesun/qiaomu-prompts','prompts/17 YouTube 总结摘要 Prompt.md','MIT','62c6d0467f7abd5b79913a6b5c36c3fa22a67f9a'
WHERE NOT EXISTS (SELECT 1 FROM skills_registry WHERE skill_key='podcast_deep_distillation');

INSERT INTO skills_registry(id,name,display_name,skill_key,bound_ui_action,bound_emp,version,prompt_body,enabled,is_current,source_repository,source_path,source_license,source_commit)
SELECT 'preset-knowledge-lineage','knowledge_lineage_countercheck','知识溯源与反证地图','knowledge_lineage_countercheck','drill.peel','mingli','1.0.0',
'围绕当前主题画一张可读的知识关系图，中心是核心概念，向外展开思想源流、直接影响、关键原则、应用领域和现实延伸。
关系图中的每条边必须能在当前材料找到依据；没有来源的思想史归属写成“待核实”，不得凭印象补全年代或人物。
图后补充五点：1. 核心机制；2. 最早可确认的材料位置；3. 与相邻概念的差别；4. 一个可能推翻当前理解的反例；5. 一次低成本现实验证。
优先使用文本列表或简洁缩进，不为形式牺牲准确性。所有引用附原文锚点；事实、解释和猜想分栏呈现。',1,1,
'https://github.com/joeseesun/qiaomu-prompts','prompts/04 知识溯源 Prompt.md','MIT','62c6d0467f7abd5b79913a6b5c36c3fa22a67f9a'
WHERE NOT EXISTS (SELECT 1 FROM skills_registry WHERE skill_key='knowledge_lineage_countercheck');

INSERT INTO skills_registry(id,name,display_name,skill_key,bound_ui_action,bound_emp,version,prompt_body,enabled,is_current,source_repository,source_path,source_license,source_commit)
SELECT 'preset-natural-rewrite','natural_evidence_rewrite','去 AI 味表达重构','natural_evidence_rewrite','ingest.url','qingcheng','1.0.0',
'在不改变事实、结论和不确定性的前提下，把草稿改写成像真实作者面对读者说话。
保留关键数据、逐字引语、来源与锚点；删掉空泛赞美、重复总结、僵硬三段式和“值得注意的是”等套话。不要机械使用“不是……而是……”、破折号或堆叠术语。
术语第一次出现时用一句日常语言解释，再给一个贴近生活的类比；类比不得替代证据。段落长短随思路变化，允许明确承认复杂性、失败条件和证据不足。
输出两部分：重构正文，以及“修改说明”列出删除了哪些空话、哪些表述因证据不足而收敛。不得新增事实、体验、数字或作者立场。',1,1,
'https://github.com/joeseesun/qiaomu-prompts','prompts/28 乔木论文重写 Prompt.md','MIT','62c6d0467f7abd5b79913a6b5c36c3fa22a67f9a'
WHERE NOT EXISTS (SELECT 1 FROM skills_registry WHERE skill_key='natural_evidence_rewrite');
