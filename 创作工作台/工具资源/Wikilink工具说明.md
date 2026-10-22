# Wikilink 查询工具

从仓库根目录运行 `./wiki`。所有命令只读文件，不修改设定、不生成缓存索引，也不需要启动 Obsidian。它提供正向链接、反向链接，以及文件、标题、段落块的定位和原文读取。每次启动重新读取磁盘，不会使用过期索引。

## Python 虚拟环境

本地已经创建 `.venv`，使用 Python 3.12.3。重建方式：

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-wikilink.txt
```

`./wiki` 会调用本仓库的 `.venv/bin/python`。也可以先 `source .venv/bin/activate`，或者直接运行：

```bash
.venv/bin/python 创作工作台/工具资源/wikilink_cli.py --help
```

虚拟环境和 Python 字节码已在 `.gitignore` 中排除；依赖版本保存在根目录的 `requirements-wikilink.txt`，不提交整个环境。Python 官方说明：虚拟环境可以直接通过其解释器使用，不必激活，环境应在新机器上重新创建。[venv 文档](https://docs.python.org/3.12/library/venv.html)

## 路径与定位约定

- 查询根目录默认是运行命令时的 `.`。从其他目录调用脚本时，用 `--root /root/projects/zhuohua` 明确指定；不会偷偷切到脚本所在目录。
- `[[设定/人物/温乐瑶/温乐瑶]]` 从查询根目录解析，可带 `.md`。`[[温乐瑶]]` 只会查根目录中的同名文件，不全库猜测，不按源文件目录补全。
- `[[路径#标题]]` 定位该标题及全部子节，止于下一个同级或更高层级标题。`[[路径#上级标题#子标题]]` 可缩小范围。重复标题明确报错，不默认选第一个。标题比较忽略大小写与多余空白，保留标点；使用标题文字，不使用 GitHub 的连字符 slug。
- `[[路径#^block-id]]` 定位段落或列表项；独立一行的 `^block-id` 关联前面的完整段落、列表、引用或表格。块 ID 使用英文字母、数字和 `-`，大小写敏感。重复 ID 报错。
- `[[#标题]]`、`[[#^block-id]]` 是同页锚点，需要提供 `--source`；扫描文件时自动以该文件作为源文件。这不改变其他路径的根目录解析规则。
- `[[路径|别名]]`、`![[路径]]` 与表格中的 `[[路径\|别名]]` 都受支持。别名仅用于显示，不是另一个文件名。附件须带扩展名；可定位附件和查询其反向链接，不能读取其内部标题或二进制正文。
- 正文中的 Wikilink 使用实际文件名，不做 URL 解码。`../` 和绝对链接路径不被接受；`--root` 可以使用绝对路径。
- 行号、列号从 1 开始；列按 Unicode 字符计数。`line_end` 包含末行，链接的 `end_column` 不包含结束位置。`read` 返回磁盘原文，保留 Markdown、迁移标记、换行和块 ID。

## 常用命令

当前工作范围为新目录。原 v3.0 目录及同名入口文件已按2026年10月15日版本独立归档，和 `历史归档/`、`history/` 一并排除出当前设定的反向查询与链接检查；历史资料按需单独查阅，不同步维护旧导航。

```bash
# 查找路径，再使用完整路径定位
./wiki files '率土经纬仪'
./wiki resolve '[[设定/大型装置与遗址/率土经纬仪#舆地更新与公开官道图]]' --json

# 列出标题、块 ID 和行段
./wiki outline '设定/大型装置与遗址/率土经纬仪'

# 读取标题及其子节原文；直接输出正文，便于重定向
./wiki read '设定/大型装置与遗址/率土经纬仪#舆地更新与公开官道图'

# 没有块 ID 的段落：读取指定行所在的段落或列表项
./wiki read '设定/大型装置与遗址/率土经纬仪' --line 22 --json

# 正向：本文件中每一次链接出现的位置及目标
./wiki links '首页' --json

# 正向也可只查看一个标题或块中的链接
./wiki links '设定/大型装置与遗址/率土经纬仪#关联查阅' --snippets --json

# 反向：所有指向该文件的链接，包括指向其标题和块的链接
./wiki backlinks '设定/大型装置与遗址/率土经纬仪' --exclude 历史归档 --exclude history --exclude 灼华_新版总设定与故事线大纲_v3.0 --exclude 灼华_新版总设定与故事线大纲_v3.0.md --snippets --json

# 精确反向：只找指向该标题的链接，不把整文件引用当作标题引用
./wiki backlinks '设定/大型装置与遗址/率土经纬仪#舆地更新与公开官道图' --exclude 历史归档 --exclude history --exclude 灼华_新版总设定与故事线大纲_v3.0 --exclude 灼华_新版总设定与故事线大纲_v3.0.md --snippets --json

# 同页锚点需要明确源文件
./wiki resolve '[[#关联查阅]]' --source '设定/大型装置与遗址/率土经纬仪' --json

# 链接完整性检查
./wiki check --exclude 历史归档 --exclude history --exclude 灼华_新版总设定与故事线大纲_v3.0 --exclude 灼华_新版总设定与故事线大纲_v3.0.md --json
```

`links`、`backlinks` 保留重复引用，附上源文件、行号、列号、原始链接、别名、嵌入状态和目标行段。加 `--snippets` 会带上引用处的原文片段；要读取目标正文，再将目标路径和锚点交给 `read`。

不加 `--exclude` 时扫描根目录下所有非隐藏 Markdown 文件，包括历史归档；默认跳过隐藏目录（如 `.git`、`.venv`、`.obsidian`）、`__pycache__` 和符号链接。`--exclude` 可重复，按根目录相对路径、目录前缀或通配模式筛选扫描范围。排除扫描不会禁止显式 `read`/`resolve` 到该路径，也不会使指向该路径的链接失效。

失效链接仍出现在正向查询中，`target` 为 `null`，`error` 给出原因。文件级反向查询也保留指向本文件失效标题的引用；精确标题/块反向查询只返回成功定位到该片段的引用。

## 代码调用和 JSON

CLI 的 JSON 成功结果为 `{"root": "绝对查询根目录", "command": "命令", "result": ...}`。失败时为 `{"error": {"code": "错误类别", "message": "说明"}}`。

退出码：成功 `0`；`check` 发现未解析链接 `1`；查询目标无效、参数或读取错误 `2`。`links` 中存在失效链接时仍返回 `0`，调用者应检查每条结果的 `error`。命令参数语法错误由 argparse 输出到 stderr。

也可以直接使用 Python API。调用前把工具目录加入 Python 搜索路径，例如从仓库根目录：

```bash
PYTHONPATH=创作工作台/工具资源 .venv/bin/python - <<'PY'
from wikilinks import Vault

vault = Vault('.', exclude=('历史归档', 'history'))
location = vault.resolve('设定/大型装置与遗址/率土经纬仪#舆地更新与公开官道图')
print(location.record())
print(vault.read('设定/大型装置与遗址/率土经纬仪#舆地更新与公开官道图')['text'])
print(vault.backlinks('设定/大型装置与遗址/率土经纬仪', snippets=True))
PY
```

同一个 `Vault` 对象缓存已读文件；编辑文件后重新创建对象。CLI 每次启动新建对象。

## 支持范围和参考

这是本项目的查询工具，不承诺复刻 Obsidian 的全部解析行为。目前只建立 Wikilink 图，不纳入普通 Markdown 超链接、未链接的文字提及、frontmatter aliases、Canvas 和插件生成的内容。代码块、行内代码、HTML 注释、Obsidian `%%` 注释及 YAML frontmatter 不作为正文链接。无块 ID 的段落可按行号读取，但不会自动插入 ID；行号会随正文编辑变化。

参考了以下项目的接口与定位思路，没有复制其实现：

- [obsidiantools](https://github.com/mfarragher/obsidiantools)：正向/反向索引与文件级查询。其主要面向最短路径链接；本工具采用明确的根目录路径，并保留每次出现的行列位置。
- [obsidian-ask-any-ai 的 linkResolver.ts](https://github.com/ibatura/obsidian-ask-any-ai/blob/main/src/core/linkResolver.ts)：按标题层级逐步缩小区间，以及按块 ID 提取内容。它使用 Obsidian 的 metadataCache；本工具自行解析磁盘文件。
- [Obsidian 官方链接语法](https://help.obsidian.md/links)：标题、子标题、块 ID、显示别名和嵌入的语法依据。
- [markdown-it-py](https://github.com/executablebooks/markdown-it-py)：实际使用的 Markdown 解析依赖，提供标题、段落、列表、引用和表格的边界。

测试：

```bash
.venv/bin/python -m unittest discover -s 创作工作台/工具资源/wikilinks/tests -v
.venv/bin/python -m pip check
```
