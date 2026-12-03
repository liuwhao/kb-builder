# 源码发行与 Windows 依赖

KB Builder 的 GitHub 首发提供项目源码、Windows 源码启动脚本和离线浏览器演示。仓库的 MIT 许可证适用于原创代码。运行桌面程序时，Python 及依赖由使用者在本机安装，各自沿用上游条款。RAGFlow、Dify、WeKnora、PostgreSQL 和 Qdrant 通过网络连接，项目源码包中没有这五种服务端。[项目许可证](../LICENSE)

## 0.9.1 单文件 EXE 的本地审查

本次审查针对一个特定的 Windows x64 构建，SHA-256 为 `3d5129683e56bc7c0cbec40c1dbc727c9f6c94c43e7812f426e35c29c90d6e30`。单文件 EXE 留作本机验证。以下材料记录该构建的依赖和来源。

| 本地附件 | 内容 |
| --- | --- |
| `kb-builder-v0.9.1-third-party-notices.zip` | 原始许可证、上游 NOTICE、CPython 的 Windows 附加条款、库内声明和 Pillow 的软件物料清单。`inventory.json` 列出 EXE 实际收录的 Python 模块和原生二进制，并记录每个二进制与构建输入比对后的 SHA-256。 |
| `kb-builder-v0.9.1-third-party-sources.zip` | 包含 psycopg、psycopg-c 3.3.9 的源码发行包及同标签的二进制构建脚本，tqdm 4.70.1 与 certifi 2026.11.20 的源码，GNU libiconv 1.19、libxml2 2.11.9、libxslt 1.1.45 和 zlib 1.4。清单另列出 lxml 6.2.0 的源码地址及摘要。 |

每份附件带有逐文件 SHA-256。上游 wheel 的许可目录可能同时记录可选功能和其他平台。实测该 Windows Pillow 的 libimagequant、FriBiDi 功能均未启用。NumPy 的 wheel 声明单独说明了 OpenBLAS、LAPACK 和 GCC 运行库例外。PyInstaller 引导程序使用其打包例外。[PyInstaller 许可证](https://pyinstaller.org/en/stable/license.html)

此构建使用 FreeType Project 的字体软件。This software is based in part on the work of the Independent JPEG Group. Pillow 随附的 TIFF 代码包括由加利福尼亚大学伯克利分校开发的软件。原始版权声明保存在 Pillow 的 LICENSE 中。[FreeType 项目许可证](https://freetype.org/license.html)

### 再次发布单文件版前

- **微软运行库。** 该 EXE 含 CPython 的 VC 运行库、NumPy/pandas wheel 内的 MSVCP，以及打包工具从另一套本机运行环境搜集的 UCRT 和 API-set DLL。若重发，需确认这些文件的来源及微软适用的再分发条款，或重新构建依赖操作系统提供的 UCRT 的版本。[微软 VC 运行库分发说明](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files) · [微软 UCRT 部署说明](https://learn.microsoft.com/en-us/cpp/windows/universal-crt-deployment)
- **lxml 资源。** 该 EXE 确实收录了 `RNG2Schtrn.xsl`、`XSD2Schtrn.xsl`。lxml 将这两份转换样式表列为未声明许可。两份源码材料中的 lxml 上游链接用于核查，附件没有另行分发这些样式表。未来二进制发行可排除未用的 Schematron 资源并复验 Word、PPTX、Excel 等实际入口，或取得相应授权。[lxml 原始说明](https://github.com/lxml/lxml/blob/lxml-6.2.0/LICENSES.txt)
- **库的对应源码与替换。** psycopg 及其二进制扩展标注 LGPL-3.0-only；lxml 的 Windows 扩展静态使用 libiconv。EXE 收录的原生模块与构建输入按字节匹配。上游给出了 psycopg-binary 构建方式及 lxml 的 Windows 配方。公开组合二进制前，需验证用户能够在适用条款下使用修改后的库并重新组合程序，包括替换静态链接的 libiconv、重建 lxml 扩展，再运行 PyInstaller。当前材料尚未验证完整的本机构建及重新链接过程。[psycopg 构建工作流](https://github.com/psycopg/psycopg/blob/3.3.9/.github/workflows/packages-bin.yml) · [lxml 构建工作流](https://github.com/lxml/lxml/blob/lxml-6.2.0/.github/workflows/wheels.yml) · [GNU LGPL 3](https://www.gnu.org/licenses/lgpl-3.0.html) · [GNU LGPL 2.1](https://www.gnu.org/licenses/old-licenses/lgpl-2.1.html)
- **MPL 涵盖的文件。** tqdm 的 LICENCE 分列不同贡献的条款；certifi 的 CA 证书集合标注 MPL-2.0。附件保留原文并提供对应版本源码。发布包含这些文件的二进制时，应告知接收者从哪里取得源码。[Mozilla MPL 2.0](https://www.mozilla.org/en-US/MPL/2.0/)

## 在原构建环境复核

使用原构建虚拟环境，将 `--build` 指向与 EXE 对应、包含 `PKG-00.toc` 和 `PYZ-00.pyz` 的目录。脚本比对 EXE 哈希、归档目录、内嵌 PYZ 和原生文件。首次执行通过 HTTPS 获取锁定的上游材料；本地缓存齐备后可离线重复执行。

```powershell
.\.venv\Scripts\python.exe scripts\collect_third_party.py --exe .\dist\v0.9.1\ragflow-kb-builder.exe --build .\build\ragflow_kb_builder --cache .\build\notice-inputs --out .\dist\v0.9.1
```
