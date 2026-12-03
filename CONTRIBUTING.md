# 参与 KB Builder / Contributing to KB Builder

## 报告问题

在 GitHub 的 Issues 页选择「运行问题 / Bug report」。请说明使用的入口、实际运行的版本，以及问题发生在扫描、预处理、上传、索引还是检索阶段。桌面用户可以引用单条报告中的工作表名、状态和错误，CLI 用户可以提供退出码和最小复现命令。

优先使用仓库的「声音档案馆」示例或自制的最小文件。公开提交前，请移除密钥、数据库密码、本机用户名、客户数据与检索正文中的敏感内容。完整的 `.env`、项目草稿和批次报告通常包含超出复现所需的信息。[公开示例](examples/handbook/)

## 修改和验证

在项目根目录使用 Python 3.10 或以上版本。要验证一项改动，可以从受影响的测试开始，再运行完整测试。

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests -p test_preprocess.py -v
python -m unittest discover -s tests -v
python build_kb.py --config examples/demo.yaml --bundle
```

桌面测试需要 Tk 和可用显示设备。无桌面的 Linux 环境若已安装 Xvfb，可使用 `xvfb-run -a python -m unittest discover -s tests -v`。真实向量库测试按环境变量启用，需要专用的临时测试库。测试会创建和清理集合。[CI 配置](.github/workflows/check.yml) · [向量库测试方法](docs/vector-stores.md#用三段文档验证重复入库)

| 改动 | 建议核对的行为 |
| --- | --- |
| 文档预处理 | 生成的正文、来源路径、Excel 工作表名及跳过原因 |
| 平台或数据库适配 | 首次导入、重复执行、远端拒绝或中断时的状态，以及检索结果中的来源 |
| 桌面交互 | 说明操作路径与窗口尺寸，使用示例资料截取相关区域 |

提 PR 时写清楚原来的行为、修改后的行为和实际运行的验证。提议支持新平台时，可在「功能或平台建议 / Feature or integration」中给出官方接口链接，并写明希望导出文档、上传解析、查询状态还是执行检索。

## For English-speaking contributors

Use the bug-report form with a reproducible command or desktop click sequence, the relevant versions, and the expected and observed result. A synthetic file and a single redacted report row usually provide enough context. Keep credentials and private document content out of public issues and PRs.

Run the commands above from the repository root. The first test command targets document preparation. Pick the relevant test module for your change. GUI tests use a real Tk display, with Xvfb available as an option on headless Linux. Optional database tests create and remove collections in a dedicated test database.

For a new integration, link the provider’s official API and name the operations you need. A bundle reader, a managed indexing adapter, and a direct vector-store writer exercise different parts of the pipeline. In a PR, describe the behavior and the verification you actually performed. [English project guide](README.en.md)
