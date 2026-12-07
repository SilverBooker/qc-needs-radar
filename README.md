# QC Needs Radar — 量化小论坛「需求广场助手」

基于量化小讲堂官方 `qc` 命令行（[quantclass.cn/mcp](https://www.quantclass.cn/mcp)）做的一个本地小工具，把 `bbs.quantclass.cn/needs` 做成了可交互面板。

- **不用额外配大模型 API Key**：查重对比、整理需求草稿、归纳选题思路直接复用你当前正在聊天的 AI 客户端
- **不用装 Node.js**：前端界面已预先打包成单个 HTML 文件随仓库附带，本机有 **Python 3.10+** 和官方 **`qc`** 就能直接跑
- **内嵌面板 + 本地网页双模**：在 **ZCode / Antigravity / Claude / Cursor / VS Code / ChatGPT** 里直接以原生 MCP App 卡片或侧边栏打开；用 **WorkBuddy / Claude Code / Codex** 的同学（或者想切宽屏操作时）点一下右上角「网页打开」或调 `open_web_workbench` 就能在浏览器打开同款页面，两边实时共用同一份本地 SQLite 数据

---

## 主要功能

### 1. 热门需求（近期窗口 + 全站直搜）
- 拉取近期公开需求（30~90 条窗口）缓存到本地，支持按板块（`A股 / 通用`、`B圈 / 合约现货`、`其他`）、关键词、排序以及「只看未 `+1`」秒筛；并已前向兼容预埋需求广场 **来源（重点置顶 `邢不行` / `big bro` / `版主` / `个人`）、葫芦奖励、成果状态** 筛选栏（严格遵守官方规范不爬网页，待 `qc` CLI 后续版本透传对应字段后自动点亮）。
- 搜索框回车或点 **「搜全站」** 可直连论坛云端搜全站历史需求（也支持输入 `#128` 按编号直达），云端搜索结果独立展示，不会把近期采样窗口的计数搞乱。
- 点标题直接看完整描述；点 `+1` 前强制弹窗确认，避免误触。

### 2. 找选题（需求热度 × 精华帖供给对照）
- 想写分享帖或做工具但没定方向时，输入一个关键词（比如 `反T`、`滑点`、`选币`、`实盘`、`ETF`）。
- 工具一边查需求广场里相关需求的 `+1` 票数，一边查论坛标题带这个词的精华帖篇数和最近发布时间（若命中超过单页上限，会如实标出 `30+` 等截断状态，不虚报假数字），方便一眼看出哪些问题问的人多、专帖还比较少。

### 3. 提需求前先查重
- 把粗略想法填进去，先自动拆出量化同义词搜一遍云端与本地需求，用 **标题加权 BM25F + 量化领域词匹配 + 跨市场防串台过滤**（避免搜币圈滑点把 A 股模拟柜台排上来）筛出真正相关的旧需求，并支持点击「最近查过」随时切回历史记录。
- 已有同类需求的直接点 `+1` 帮老需求攒票；确实没有的，在右侧把背景、具体想法、使用场景补齐，选定核实后的板块弹窗确认提交（提交后进入待审核状态）。

---

## 一句话让 AI 帮你装好

> 前提：已经按 [quantclass.cn/mcp](https://www.quantclass.cn/mcp) 装好并登录了 `qc`，电脑上有 Python 3.10+。

把下面这段话直接发给 **ZCode / WorkBuddy / Cursor / Claude / Codex / Antigravity**：

```text
帮我安装并配置 qc-needs-radar（量化小论坛需求广场助手）：
1. 检查本机 `qc --version` 和 `python3 --version`（Windows 用 `python --version`）；
2. 进入 `qc-needs-radar` 目录（若从 Git 安装先 clone），用 `uv sync`（没装 uv 就建虚拟环境 `.venv` 并执行 `pip install -e .`）装好依赖；
3. 把它加进我当前客户端的 MCP 配置里，启动命令指向虚拟环境里的 `qc-needs-radar`（Windows 是 `.venv\Scripts\qc-needs-radar.exe`），并在 env 里填好本机 `QC_BIN` 绝对路径，别覆盖我原有的 quantclass 等配置；同时把 `skills/needs-radar-workflow.md` 装进客户端的 skills 目录（如支持）；
4. 配好后新开会话调一下 `open_needs_radar`；如果当前客户端不支持 MCP App 内嵌面板，顺手调 `open_web_workbench` 在浏览器打开网页版。
```

### 手动配置示例

**Claude / Cursor / Antigravity 等（`mcpServers` 格式）：**

```json
{
  "mcpServers": {
    "qc-needs-radar": {
      "command": "/你的路径/qc-needs-radar/.venv/bin/qc-needs-radar",
      "env": {
        "QC_BIN": "/你的路径/qc"
      }
    }
  }
}
```

**ZCode（`~/.zcode/cli/config.json` 的 `mcp.servers` 格式）：**

```json
{
  "mcp": {
    "servers": {
      "qc-needs-radar": {
        "type": "stdio",
        "command": "/你的路径/qc-needs-radar/.venv/bin/qc-needs-radar",
        "args": [],
        "env": {
          "QC_BIN": "/你的路径/qc",
          "PYTHONUTF8": "1"
        },
        "timeoutMs": 180000
      }
    }
  }
}
```

### 只想单独开网页版看看

```bash
cd qc-needs-radar
uv run qc-needs-radar --web-only
```

---

## 说明与边界

- 所有论坛读写全部走你本机已登录的官方 `qc bbs --json`，不读取账号密码与登录凭据。
- 严格遵守官方分页规范（单页最多 30 条，近期窗口最多拉 3 页 90 条），不做全站遍历，也不推算全站总量。
- `+1`、取消 `+1`、发新需求、编辑和删除全部默认拦截预览，必须手动确认才会执行。
- 本地数据库默认存在 `~/.quantclass_mcp/needs_radar/needs_radar.db`（Windows 在用户主目录 `.quantclass_mcp` 下），网页版仅监听本机 `127.0.0.1` 并带进程级随机令牌校验。

---

## 本地开发与测试

```bash
cd qc-needs-radar
uv sync --extra dev
uv run pytest -v

# 仅修改前端界面源码时才需要 Node.js 重新构建单文件 HTML
cd web && npm install && npm run build
```
