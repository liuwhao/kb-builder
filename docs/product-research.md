# 从选资料到验证召回

## 八个项目怎样处理同一批资料

把《外采任务.xlsx》交给知识库前，要决定怎样拆分场次表和质检说明。手册改版后，还要确认哪些片段值得重新计算。最后，用工作人员的问法，能否找回那份手册里的原话？

| 项目和 GitHub Star | 官方文档中的具体做法 | 在 KB Builder 里怎样核对 |
| --- | --- | --- |
| [Unstructured Ingest](https://github.com/Unstructured-IO/unstructured-ingest) · 113 | 来源连接器先列出条目，可以按路径、类型或大小筛选，再下载、解析、分块。嵌入是可选步骤，目的地可选本地目录。它是这组项目中专门做批量入库的工具。[开源入库步骤](https://docs.unstructured.io/open-source/ingestion/overview) | 同一批资料先做离线打包，检查 ZIP 中的正文和来源清单，再选择知识库或向量库正式写入。可单独定位文件准备和远端解析的问题。[支持的导入方式](../README.md#选择目标) |
| [Docling](https://github.com/docling-project/docling) · 约 7.14 万 | `DoclingDocument` 分别保存文本、表格、层级和原文位置。完整模型可以序列化为 JSON，同一份文档也能导出适合阅读的 Markdown。[文档模型](https://docling-project.github.io/docling/concepts/docling_document/) · [导出格式](https://docling-project.github.io/docling/usage/supported_formats/) | 示例工作簿的「采集场次」保留行列，「质检说明」转成 Markdown。两份产物各有自己的清单记录，可以追到原文件和工作表。这里保留的是工作表级来源。[工作表处理示例](../README.md#先跑一次离线示例) |
| [Flowise](https://github.com/FlowiseAI/Flowise) · 约 5.56 万 | Document Stores 可先预览分块，再配置嵌入模型和向量库。调整切分设置后，可以在实际写入前重新看边界。[Document Stores 操作示例](https://docs.flowiseai.com/using-flowise/document-stores) | 选中工作簿，打开「直连分块预览」，在不同工作表的产物间切换。它显示 pgvector、Qdrant 路径实际要编码的片段。托管知识库的解析和分块由相应平台执行。[预览图](vector-chunks.png) |
| [CocoIndex](https://github.com/cocoindex-io/cocoindex) · 约 1.20 万 | 官方 Qdrant 示例用文件内容和处理代码判断是否重算，片段文本参与生成向量点 ID。持续同步时，修改文件只更新受影响的点，删除来源也会清除对应点。[增量更新示例](https://cocoindex.io/docs/examples/text-embedding-qdrant/) | 手动批次只包含选中的来源，未选中的手册会保留。对同一集合先原样重跑，再只改一段文字，对照报告中的新算和复用片段数。[三段文档复用测试](vector-stores.md#用三段文档验证重复入库) |
| [LlamaIndex](https://github.com/run-llama/llama_index) · 约 5.31 万 | IngestionPipeline 配置文档存储和向量存储后，用文档 ID 区分来源，比较内容哈希决定跳过还是更新。这样同一标题的修订稿可以作为既有文档的一次更新。[Document Management](https://developers.llamaindex.ai/python/framework/module_guides/loading/ingestion_pipeline/#document-management) | 对比入库变更时，分别核对目标、来源、内容和处理设置。两份内容完全一样的文件仍可来自不同部门，整理副本时由用户指定要保留的来源。[变更对比示例](source-changes.png) |
| [AnythingLLM](https://github.com/Mintplex-Labs/anything-llm) · 约 6.89 万 | 桌面应用区分当前对话附件和工作区嵌入文档。其嵌入队列按文档展示进度，离开该页后可以回来查看。[文档可见范围](https://docs.anythingllm.com/chatting-with-documents/introduction) · [队列交互说明](https://docs.anythingllm.com/changelog/v1.12.1) | 拖入资料即可本地预览，开始正式入库时才提交到选定目标。一个源文件可产生多份产物，批次历史因此可以查到单张工作表的处理结果。[结果页](batch-results.png) |
| [Cherry Studio](https://github.com/CherryHQ/cherry-studio) · 约 5.41 万 | 知识库可组合文件、目录和笔记。官方入门教程建议用一道已知答案的问题做召回测试，查看正确来源是否出现在前几条，再把库用于对话。[桌面知识库教程](https://docs.cherry-ai.com/knowledge-base/knowledge-base) | 在手册之外粘贴一条交接问答，一起保存为项目草稿。入库后用工作台「试查知识库」查这道题，可以同时核对远端来源和正文。[桌面入库](../README.md#桌面入库) |
| [Ragas](https://github.com/vibrantlabsai/ragas) · 约 1.65 万 | 基于 ID 的 Context Recall 比较命中 ID 和标注 ID，衡量期望内容找回了多少。它与需要参考答案或模型判分的评测可以分别使用。[ID-based Context Recall](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/context_recall/) | KB Builder 以文档 ID 或远端名称标注来源。Hit@k 记录前 k 段里是否出现任一正确来源，MRR@k 反映首次命中排第几。两者都能从逐题结果复算，片段是否回答了问题仍可点开原文核对。[本项目指标与算例](evaluation.md) |

Star 取自 2026-12-03 11:56–11:57 UTC（北京时间 19:56–19:57）的 GitHub REST 搜索结果。按所有者和仓库名查询，匹配完整仓库名后读取 `stargazers_count`，大于一万的数值以万为单位保留两位小数。Unstructured Ingest 使用独立入库仓库的计数。[GitHub 仓库搜索 API](https://docs.github.com/en/rest/search/search#search-repositories)

## 与原始批量上传工具更接近的项目

| 用户要完成的任务 | 参考项目 | 与 KB Builder 的交集和可借鉴之处 |
| --- | --- | --- |
| 给 RAGFlow 批量导入一个目录 | Samge0/ragflow-upload，约 500 Star | 与 KB Builder 最初的用途最接近。递归上传、触发解析、查看进度，中断后按文件记录跳过已完成项。作者还按 RAGFlow 接口版本说明适用的客户端，方便用户排查兼容性。[项目与版本说明](https://github.com/Samge0/ragflow-upload) |
| 在桌面填写参数并批量提交到 Dify | Samge0/dify-upload | 同一作者为 Dify 开发了独立客户端。指定已有知识库 ID 时，会核对索引方式和文档模式。为单份文档附加同名元数据文件，也适合按部门、产品或手册版本筛选的场景。[项目与配置约束](https://github.com/Samge0/dify-upload) |
| 从一个界面管理三个知识库平台 | 小智 Go 服务端的知识库模块 | 管理页支持 Dify、RAGFlow、WeKnora，用户可上传文件、重试同步并用问题测试召回。它服务于语音智能体，KB Builder 的工作对象是本地资料和一次入库批次。可借鉴它根据所选平台展示可上传格式的做法。[知识库模块使用说明](https://github.com/hackers365/xiaozhi-esp32-server-golang/blob/main/doc/knowledge_base.md) |

- 要看一个小工具如何接入两个产品，可读 DifyBatchFilesUploader。它用一个本地目录作为输入，分别配置 Dify 的数据集和 AnythingLLM 的工作区，各自可启用。[项目与配置示例](https://github.com/RykenSong/DifyBatchFilesUploader)
- 要处理 Excel 里的不同内容，可看 MaxKB 如何让用户选择表格或 QA 问答对，并在导入前检查、编辑分段。设备清单里的一行和问答表里的一问一答，可以采用不同的检索单元。[MaxKB 知识库手册](https://docs.fit2cloud.com/maxkb/user_manual/dataset/)

同一文件上传后，两个平台确认完成的办法不同。RAGFlow 接收一组文档 ID 发起解析，可以从文档列表查看解析状态。Dify Classic 创建文件文档后返回批次号，用它查询索引状态。KB Builder 据此把上传回执和解析结果分别记录。遇到超时，可以用报告中的标识核对远端任务。[RAGFlow 解析接口](https://ragflow.io/docs/http_api_reference#parse-documents) · [Dify 文件创建](https://docs.dify.ai/en/api-reference/documents/create-document-by-file) · [Dify 索引状态](https://docs.dify.ai/en/api-reference/documents/get-document-indexing-status)

### 用已有示例展示差异

在 KB Builder 中打开《外采任务.xlsx》，同一份工作簿里的场次表会保留为结构化表格，质检说明会生成 Markdown，空表会留下跳过原因。完成正式入库后，用带有预期来源的问题检索，打开首个命中片段核对正文。这个演示能同时检验工作表分类、来源保留与检索质量。批量评测还可报告正确来源进入前 k 个结果的比例，以及它首次出现的排名。[本地示例说明](../README.md) · [评测口径](evaluation.md)

0.9 选择了“同一批手册第二次导入”作为增量处理的场景。RAGFlow Sync 通过目录映射预演数据集同步。KB Builder 以本次手动选择的资料为范围，对比该目标上次确认入库的来源指纹和处理设置。使用直连数据库时，实际计算量取决于数据库中仍可读取的片段。用户可先原样重跑，再修改一段正文，对照两次报告里的新算数和复用数。[RAGFlow Sync 的同步规则](https://github.com/pennbay/ragflow-sync) · [直连数据库的处理规则](vector-stores.md)

## 0.6 工作台布局

调研聚焦三个高频动作：从几十份文件中找到一份并核对正文、在多个知识库之间切换、从历史批次定位失败项。下表的 Star 数取自 2026-11-30 查阅的 GitHub 仓库页面，保留 GitHub 显示的约数。功能观察来自各项目的界面组件或官方使用文档。

| 公开仓库 | 观察到的做法 | KB Builder 的实现 |
| --- | --- | --- |
| [AnythingLLM](https://github.com/Mintplex-Labs/anything-llm) · 68.8k | 文档选择器在桌面并排显示资料区域，在小屏切换视图，也会避免同一条目同时占据两边。[文档选择器源码](https://github.com/Mintplex-Labs/anything-llm/blob/master/frontend/src/components/Modals/ManageWorkspace/Documents/index.jsx) | 保留一份可搜索的本地清单。宽屏右栏只显示当前选中资料的摘录，小屏按需展开预览。两处共用同一套文档读取规则。 |
| [Open WebUI](https://github.com/open-webui/open-webui) · 160k | 知识库有独立工作区，列表将搜索、筛选与当前选中对象区分开来。[知识库界面源码](https://github.com/open-webui/open-webui/blob/main/src/lib/components/workspace/Knowledge.svelte) | 顶栏切换资料、连接、运行和历史。查找文件与阅读文件可以在同一工作区完成。 |
| [n8n](https://github.com/n8n-io/n8n) · 213k | 执行列表支持按工作流、状态和开始时间过滤，再查看单次执行；连接凭据可独立维护。[执行列表](https://docs.n8n.io/workflows/executions/all-executions/) · [凭据管理](https://docs.n8n.io/credentials/add-edit-credentials/) | 运行历史复用当前批次的详情页。已保存的连接按平台、服务地址和目标知识库识别，同一目标再次保存时更新设置。 |
| [RAGFlow](https://github.com/infiniflow/ragflow) · 94.9k | 文件管理把上传、解析和结果检查作为可分别观察的状态。[文档管理](https://ragflow.io/docs/v1.0.0/files_dataset_document_management) | 运行前先核对本机资料是否仍可读取、是否发生变化和表单是否完整。平台解析状态由正式入库及批次结果呈现。 |
| [Dify](https://github.com/langgenius/dify) · 162k | 多文档配置时可切换文件查看分块预览，抽查有限数量的片段。[分块设置与预览](https://docs.dify.ai/en/cloud/use-dify/knowledge/create-knowledge/chunking-and-cleaning-text) | 在选资料时阅读有界原文摘录，处理后预览实际产物，远端的召回片段继续放在试查窗口。每个阶段都有明确的数据来源。 |

桌面端使用项目自己的三层资料标志、莓红色和 Tk 组件。界面的主对象是一次本地入库批次，工作区保留这次任务需要的资料与动作。异步摘录、按需内容比对和批次历史可以独立使用。

## 0.5 入库与检索流程

这次调研围绕一个场景展开：运营同事把手册、表格和临时补写的问答交给知识库，开发者需要确认哪些资料成功入库，以及典型问题能找到什么。下表记录官方资料中的做法和 KB Builder 0.5 的设计决定。调研依据为产品文档和公开仓库。

| 产品 | 官方工作流 | 工作台里的决定 |
| --- | --- | --- |
| RAGFlow（开源） | 用典型问题试查，检查召回片段、来源及相关性。[检索测试](https://ragflow.io/docs/v1.0.0/retrieval_testing) | 将三种后端的试查放在连接页。保留平台排序和原始分数，支持填预期文档名或 ID，看它首次排第几。 |
| AnythingLLM（开源） | 用户可以拖入文档，选择文档用于当前对话或嵌入工作区；嵌入会改变资料的可用范围。[文档工作流](https://docs.anythingllm.com/chatting-with-documents/introduction) | 选资料时可以预览、编辑和保存草稿。提交到知识库需要显式启动正式入库。 |
| Dify Classic | 在确认分块设置时可切换文件、抽查分块效果。[分块与预览](https://docs.dify.ai/en/cloud/use-dify/knowledge/create-knowledge/chunking-and-cleaning-text) | 桌面端提供原始资料和预处理产物两个检查位置。实际分块取决于目标库配置，试查时可查看召回片段。 |
| Azure AI Search（商业服务） | 从运行历史查看批次统计、单文档错误与警告，可将执行详情下载为 CSV。[索引运行监控](https://learn.microsoft.com/en-us/azure/search/search-monitor-indexers) | 当前和历史批次共用逐项结果页。发生异常时优先显示对应来源、工作表和具体错误，可导出问题清单。 |
| Pinecone Assistant（商业服务） | 可列出文件和元数据，用文件 ID 查询单个文件的状态。[文件管理](https://docs.pinecone.io/guides/assistant/manage-files) | 资料清单展示选中的输入。批次结果关联来源、产物、远端文档 ID 和处理状态，能据此核对平台记录。 |
| Google Notebook（商业产品） | 笔记本可组合不同来源，支持粘贴并命名文本、选择要关注的来源。[来源管理](https://support.google.com/gemininotebook/answer/16215270?hl=en) | 项目草稿保存选中的资料和手写内容。重新打开会核验原文件，提示缺失或变化的条目。 |

## 演示路线

1. 点击「载入示例」，预览《外采任务.xlsx》。再粘贴一条交接问答，把这组资料保存为项目草稿。
2. 离线打包后查看批次结果，搜索「外采任务」。同一份工作簿对应多个工作表记录，选择一行即可核对处理依据和产物。
3. 连接已有知识库后，进入「试查知识库」，输入一道有已知出处的业务问题，用远端文档名填写预期来源。检查排名，再读片段正文，判断它是否支持答案。

一次查询中的来源命中排名适合排查具体问题。跨配置评测可固定问题、来源标注与 k，使用批量评测导出 Hit@k 和 MRR@k。不同服务的原始分数各有定义。[批量评测说明](evaluation.md)
