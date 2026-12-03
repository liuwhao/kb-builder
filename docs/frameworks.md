# 在 LangChain 与 LlamaIndex 中读取导入产物

如果应用自己管理分块、嵌入模型和向量库，可以复用本项目清洗后的文件。先在项目根目录运行示例，生成一份带有来源清单的 ZIP。

```shell
python -m pip install -r requirements.txt
python build_kb.py --config examples/demo.yaml --bundle
```

示例包位于 `examples/.runs/reports/documents.zip`。其中 `manifest.jsonl` 的一行对应一个处理产物，记录原始相对路径、包内路径、来源类型，以及适用的原工作表名和分块策略。读取器按清单顺序逐文件读取，在内存中处理当前文件。

## LangChain

在使用 LangChain 的 Python 环境安装 `langchain-core`。每条记录转换为原生 `Document`，正文位于 `page_content`。随后可把这些对象交给应用里的文本分块器或向量存储。 [LangChain Document](https://reference.langchain.com/python/langchain-core/documents/base/Document)

```shell
python -m pip install langchain-core
```

```python
from examples.framework_documents import langchain_documents

bundle = "examples/.runs/reports/documents.zip"
for doc in langchain_documents(bundle):
    print(doc.metadata["source"], doc.metadata.get("sheet"), doc.page_content[:80])
```

## LlamaIndex

在使用 LlamaIndex 的环境安装 `llama-index-core`。读取器生成原生 `Document`，保留 `text` 和 `metadata`，可作为节点解析器或 `IngestionPipeline` 的输入。 [LlamaIndex 文档与节点](https://developers.llamaindex.ai/python/framework/module_guides/loading/documents_and_nodes/)

```shell
python -m pip install llama-index-core
```

```python
from examples.framework_documents import llamaindex_documents

bundle = "examples/.runs/reports/documents.zip"
for doc in llamaindex_documents(bundle):
    print(doc.metadata["path"], doc.text[:80])
```

## 接入其他框架

`iter_bundle_text` 只产生 `(text, metadata)`。将这两个值映射为目标框架的数据结构，即可复用同一包。以上示例只做本地读取，后续分块、向量写入与去重由接收端决定。清单里的 `chunk_method` 保留了原处理建议，示例不会执行 RAGFlow 解析器。

```python
from examples.framework_documents import iter_bundle_text

for text, metadata in iter_bundle_text("examples/.runs/reports/documents.zip"):
    print(metadata["source"], len(text))
```

| 文件 | 输出粒度 | 读取范围 |
| --- | --- | --- |
| MD、TXT | 每文件一段 | UTF-8 文本，支持 BOM。 |
| XLSX | 每工作表一段 | 以 CSV 文本保留行列，公式读取已保存的计算结果。元数据的 `sheet` 来自原工作簿，`worksheet` 为包内工作簿的页签名。 |
| DOCX | 每文件一段 | 按正文顺序读取一级段落、表格内文字。页眉、批注和嵌入对象请查看原文件。 |
| PDF | 每个有文字的页面一段 | 需安装 `pypdf`，`page` 从 1 开始。按 PDF 文字层读取；扫描页需要预先做 OCR。 |
| PPTX | 每个有文字的幻灯片一段 | 需安装 `python-pptx`，`slide` 从 1 开始。读取顶层文本框与表格，图表、图片和演讲备注需另行处理。 |

整份文件没有可读文本时，读取器会报告包内文件名，便于返回原件排查。可单独复制 [framework_documents.py](../examples/framework_documents.py) 至接收端，只安装该环境使用的框架和格式读取库。XLSX 需要 `openpyxl`，DOCX 需要 `python-docx>=1.1`。
