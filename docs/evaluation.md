# 验证来源文档能否被召回

一份值班手册可能已经成功解析，但问到「夜间交接登记哪些字段？」时，排在前面的却是另一份排班表。这组评测用你标注的来源文档核对实际召回结果，帮助定位文件已入库但难以检索的问题。

## 配置有已知出处的问题

在 `config.yaml` 里启用等待索引和检索测试，选几条能从资料中找到明确依据的业务问题。将下面示例的文件名替换为目标知识库中显示的实际文档名。工作簿拆分后，应填写上传后的工作表文档名。

```yaml
upload:
  wait_until_finished: true

retrieval_test:
  enabled: true
  top_k: 5
  page_size: 5
  questions:
    - 夜间交接登记哪些字段？
    - 配件退货需要保留什么凭证？
  expected_sources:
    夜间交接登记哪些字段？:
      - 夜间交接手册.md
      - 总值班制度.docx
    配件退货需要保留什么凭证？:
      - 售后流程.md
```

每个问题可标注多份能回答它的文档，远端文件名或文档 ID 都可以，逐字匹配且区分大小写。同一知识库内有重名文档时，使用 ID 能明确区分来源。尚未标注的问题仍会执行，并保留返回的片段。

## 读懂评测结果

执行一次入库，在报告目录打开 `retrieval_report.json`。逐题结果的 `hits` 按服务端排名保留前 `k` 个分块，`first_relevant_rank` 表示第一个来自任一标注文档的分块排第几。一个文档贡献多个分块时，每个分块占一个位置。

| 汇总字段 | 含义 |
| --- | --- |
| `hit_rate_at_k` | Hit@k，前 k 个分块中出现标注来源的问题数，除以有标注的问题数。 |
| `mrr_at_k` | MRR@k，每题取第一个命中排名的倒数，再对所有有标注的问题求平均。未命中、空结果和请求失败的倒数均为 0。 |
| `failed_query_count` / `empty_query_count` | 分别统计失败请求和成功但零命中的查询，覆盖所有实际执行的问题。 |

例如三道有标注的问题中，一题在第 2 位命中，一题零结果，一题接口报错。此时 Hit@5 为 1/3，MRR@5 为 1/6。没有标注时两个指标显示为 `null`。匹配只检查文档来源；判断片段是否真正回答问题时，请查看每条记录中的 `content`。

## 平台差异

- **RAGFlow** 使用 `/api/v1/retrieval` 的有序 `data.chunks`，从 `document_keyword` 和 `document_id` 读取来源。报告保留原始响应。服务端 `page_size` 决定本页返回上限，评测较大的 k 时请同步提高它。 [RAGFlow HTTP API](https://ragflow.io/docs/http_api_reference#retrieve-chunks)
- **Dify** 沿用目标经典知识库当前检索及重排设置。报告的 `top_k` 限制展示和评分范围，库内召回上限与阈值可能使结果更少。 [Dify 检索参考](https://docs.dify.ai/en/api-reference/knowledge-bases/retrieve-chunks-from-a-knowledge-base-test-retrieval)
- **WeKnora** 使用单一知识库的混合召回，`match_count` 设置为 `top_k`。返回的 `knowledge_id` 用于识别来源文档。 [WeKnora 知识库检索](https://github.com/Tencent/WeKnora/blob/main/website-docs/04-api/02-api-knowledge.md)

三个适配器都检索目标库中可见的资料。对比配置时，固定资料版本、问题、标注与 k，并查看实际返回的分块。各平台的相似度分数来自各自的检索模型，报告保留其原值。

## 复测声音档案馆示例

[五道问题与预期文件名](../examples/chroma.yaml) 对应 [handbook](../examples/handbook/) 中的原始示例。运行这组测试会把公开样本写入 ChromaDB，向配置的嵌入接口发送正文和问题。只想了解结果，可以直接看[这次运行的 JSON 报告](retrieval-example.json)。

1. 使用仓库主分支的源码并安装 `requirements.txt` 中的依赖。若使用 v0.9.6 的下载包，请另存 [chroma.yaml](https://github.com/liuwhao/kb-builder/blob/main/examples/chroma.yaml) 到 `examples/` 下。这份配置在发布后补充。
2. 准备自托管的 ChromaDB HTTP v2 服务和一个兼容 OpenAI `/embeddings` 的接口。将 `examples/chroma.yaml` 中两处 `base_url` 和 `embedding.model` 改为实际值。使用一个空的测试集合，避免混入其他资料。配置里的端口仅为示例。
3. 如需凭据，可在当前进程的环境变量中设置 `CHROMA_API_KEY` 和 `EMBEDDING_API_KEY`。环境变量会覆盖 YAML 中的同名配置项。在项目根目录执行以下命令。

```bash
python build_kb.py --config examples/chroma.yaml --wait --retrieval-test
```

打开 `examples/.runs/chroma/reports/retrieval_report.json`。比较 `results` 里每题的 `first_relevant_rank`，再检查 `hits` 里的 `content`。例如，问监听耳机的存放位置，库存表里应有 `A003` 和「二层编辑室」。预期文件名对应命令行的默认处理结果。重命名源文件、从桌面导入或修改处理规则后，请按批次报告中的实际名称更新标注。

### 此次运行环境

- KB Builder v0.9.6，Windows，ChromaDB 1.5.9，默认租户和数据库，余弦距离。4 个源文件得到 5 个可检索片段，每个产物一段。
- [BGE small zh v1.5](https://huggingface.co/BAAI/bge-small-zh-v1.5) 的 [ONNX 量化权重](https://huggingface.co/Xenova/bge-small-zh-v1.5/tree/75c43b069aac4d136ba6bc1122f995fedcfd2781/onnx)，文件 `model_quantized.onnx`。本机测试服务用 ONNX Runtime 1.32.0 在 CPU 上逐条推理，使用同版本仓库的 `tokenizer.json`，取最后一层的首个 token 向量并做 L2 归一化，输出 512 维。问题与文档均不加前缀。测试用的模型服务和权重不随项目分发。
- 从空集合运行两次，5 道题的前 3 条结果和分数一致。首个正确来源的排名依次为 1、2、2、1、1。只取第一条时有 3 题命中，取前三条时有 5 题命中。此例用于检查来源匹配和片段内容。不同的模型版本、池化方法、服务默认前缀及库内其他文档都会影响排名。
