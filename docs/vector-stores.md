# 直接写入 PostgreSQL 或 Qdrant

已有 PostgreSQL 或 Qdrant 服务时，可以在同一个工作台完成入库。文档正文在本机提取，按段落或换行优先切分，每段最多 1,200 字符，重叠 120 字符。每批最多 16 段发送到你填写的嵌入服务。数据库保存片段正文、来源标识和返回的向量，提问时用同一模型对问题编码，按余弦相似度找回原文。

## 在工作台填写连接

选中「PostgreSQL / pgvector」后，点击「分项填写…」，依次输入主机、端口、数据库、用户名并选择 SSL 模式，工具会生成连接地址。如果运维已经给了你不带密码的连接地址，也可以直接粘贴。密码单独填写在「数据库密码」框。

| 设置 | PostgreSQL 示例 | Qdrant 示例 |
| --- | --- | --- |
| 存储地址 | `postgresql://kb_user@localhost:5432/mydb` | `http://localhost:6333` |
| 存储凭据 | 在独立密码框填写数据库密码 | 在 API Key 框填写，仅在服务要求时填写 |
| 集合名 | `handbook` | `handbook` |
| 嵌入服务地址 | `http://localhost:11434/v1` | 同左 |
| 模型 | `bge-m3` | 同左 |

1. PostgreSQL 需要在目标数据库安装、启用 `vector` 扩展。已有服务器扩展文件时，数据库管理员可在目标库执行 `CREATE EXTENSION IF NOT EXISTS vector;`。远程连接可在地址后附加 `?sslmode=verify-full`，并按服务商要求配置受信任证书。首次写入会建立 `kb_builder.collections` 和 `kb_builder.chunks`。首次建模式、建表需要相应权限，以后导入使用已有表。集合名是应用数据，支持一个数据库内的多个知识库。[pgvector 安装与启用](https://github.com/pgvector/pgvector#getting-started)
2. 使用 Qdrant 时，为这批资料填一个新集合名，或选用本工具先前创建且使用同一模型的集合。首次入库会按实际维度创建命名向量。已有应用使用的其他集合可继续独立管理。[Qdrant 集合和向量配置](https://qdrant.tech/documentation/manage-data/collections/)
3. 选择一个提供 OpenAI 兼容 `/embeddings` 接口的服务，填入实际部署的嵌入模型名。表中的本机示例适用于已运行 Ollama 并执行过 `ollama pull bge-m3` 的机器。使用远端服务时，请核对允许接收文档片段和查询问题的地址。嵌入服务密钥与数据库凭据分别填写。[Ollama 兼容接口](https://docs.ollama.com/api/openai-compatibility) · [BGE-M3 模型](https://ollama.com/library/bge-m3)
4. 「测试存储连接」只读探测数据库。「测试嵌入」向模型发送一段固定短文本，成功后显示向量维度。在「资料工作区」添加文件或粘贴正文，再到「运行批次」选择正式入库。回到「平台连接 → 试查知识库」输入问题，核对返回的来源、片段和分数。

## 命令行批量运行

复制 `config.yaml.example` 为 `config.yaml`，编辑其中的 `pgvector` 或 `qdrant` 部分和 `embedding` 部分。存储密码或密钥可用 `PGVECTOR_API_KEY` 或 `QDRANT_API_KEY` 传入。远端嵌入服务的密钥使用 `EMBEDDING_API_KEY`。来源目录沿用 `paths.input_dir`。

```bash
python build_kb.py --config config.yaml --provider pgvector --retrieval-test
```

将 `pgvector` 换成 `qdrant` 即可选择另一个目标。同一来源、同一工作表再次入库时，工作台会在该集合中查询这份文档当前已发布的片段。在相同嵌入接口和模型下，正文完全一致的片段可以复用原向量，即使它在文档中的顺序发生变化。缺失或改变的片段重新计算，然后按本次顺序发布整份文档。移动来源、文件或工作表改名会产生新的文档身份。可用 `--rebuild` 强制重新嵌入所选资料，例如嵌入服务在相同名称下更新了模型权重时。

批次结果、HTML、Excel 和 JSON 都显示成功入库片段中的新算数和复用数。两者之和等于这些文档本次发布的片段总数。一次片段复用可以省去对应的嵌入计算，查询、读取旧向量和发布新的文档仍会访问存储。一次只选择少数文件时，其余来源仍保留。若一个工作表已经改名或移除，请另外核对旧工作表对应的目标文档。

### 用三段文档验证重复入库

同一份 Markdown 切分为三个片段。0.9.1 在本机 PostgreSQL 18.6 / pgvector 0.8.6 和 Qdrant 1.16.2 中分别运行六轮，用本地嵌入测试服务记录每次提交的文本，再核对 JSON 报告和检索到的全部片段。两种数据库得到相同结果。

| 对同一来源执行的操作 | 新算片段 | 复用片段 |
| --- | ---: | ---: |
| 第一次导入 | 3 | 0 |
| 替换第一段中间的一个字，片段边界保持一致 | 1 | 2 |
| 原样再次导入 | 0 | 3 |
| 使用 `--rebuild` 重跑 | 3 | 0 |
| 将改过的字还原到第一版 | 1 | 2 |
| 缩短正文，只保留第一段；检索结果仅剩这一段 | 0 | 1 |

设置 `KB_TEST_PGVECTOR_URL` 或 `KB_TEST_QDRANT_URL` 指向临时测试库，再运行 `python -m unittest discover -s tests -p test_vector_incremental_cli.py` 即可复现。测试会创建并清理自己的随机集合。这里测量的是片段计算次数，改动位置或片段边界不同会得到不同的复用数。[端到端测试](../tests/test_vector_incremental_cli.py)

## 存储行为与排查

- **查看模型兼容性。** 集合绑定嵌入接口地址、模型名和维度。更换模型或地址时，请使用一个新集合重新导入。试查也会检查兼容性。
- **准备扫描件。** 支持带文字层的 PDF、Word、幻灯片、表格及文本。扫描 PDF 或纯图片需先做 OCR。每个预处理产物的读取上限为 32 MiB，正文上限为 200 万字符，片段数乘模型维度最多 400 万；达到上限时按章节拆分再导入。
- **更新时服务中断。** PostgreSQL 在同一事务里替换一份文档。Qdrant 先写新片段，再发布该文档的当前版本。试查只返回已发布版本。连接在发布或清理期间中断，或多个独立进程同时更新同一份文档时，可能留有未引用的点，占用存储空间。直接通过 Qdrant API 开发其他读取器时，应读取文档记录的当前 `revision` 并用它核对片段。
- **PostgreSQL 检索变慢。** 默认使用精确余弦检索，较大的集合可按实际维度建立 HNSW 索引。文档提供可执行的 SQL、执行计划检查和召回取舍。[按集合配置索引](pgvector-index.md)

此前另在 PostgreSQL 18.6 / pgvector 0.8.6 和 Qdrant 1.20.2 上做过模型检索验证。使用 384 维 all-MiniLM-L6-v2 模型导入两篇英文资料，连续导入两轮并用改写后的问题检索，两套数据库均将预期原文排在第一。业务语料的召回效果可以用自己的标注问题度量。[检索评测](evaluation.md)
