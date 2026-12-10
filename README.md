# 八年级 STEM 练习题库

面向人教版八年级数学、物理和生物。按教材小节预习知识点和实验，完成练习后查看教材依据与错题的前置知识。

## 快速启动

需要 Python 3.10+，以及 Node.js 20.19 或更新的 20.x 版本、或 Node.js 22.12+。
在项目根目录运行以下 PowerShell 命令。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd --prefix frontend ci
.\.venv\Scripts\python.exe scripts\start_local.py
```

打开 [练习页面](http://127.0.0.1:5173/) 或 [API 文档](http://127.0.0.1:8000/docs)。
Vite 将 API 请求代理到 8000 端口的 FastAPI。首次启动时，脚本会在本机生成
`data/grade8.db`。按 Ctrl+C 可同时结束两个服务。

## 项目结构

| 路径 | 用途 |
|---|---|
| `frontend/` | React 和 Tailwind CSS 练习页面，使用 KaTeX 渲染公式 |
| `backend/main.py` | FastAPI 教材目录、知识卡片、练习与判分接口 |
| `scripts/build_db.py` | 下载固定版本的原始数据并构建 SQLite |
| `scripts/start_local.py` | 初始化题库并启动前后端 |
| `render.yaml` | 免费 Render Web Service 的构建和运行配置 |

## 线上部署

`render.yaml` 定义了 Render 免费 Python 服务。构建时运行建库脚本，FastAPI 启动后通过
`/api/catalog` 检查题库可用性。将 GitHub 仓库变量 `VITE_API_BASE_URL` 设为该服务的
HTTPS 地址，再运行 `Deploy frontend to GitHub Pages` 工作流。工作流使用 Pages 的项目路径构建前端。

## API

CORS 默认允许本机前端端口。可通过环境变量 `GRADE8_CORS_ORIGINS` 添加其他来源，以逗号分隔。

| 接口 | 返回内容 |
|---|---|
| `GET /api/catalog` | 学科、册别、章、节与各节题量。章级题计入该章下各小节。 |
| `GET /api/section/{section_id}` | 概念和实验卡片。缺失的字段以 `null` 或空列表表示。 |
| `GET /api/quiz/{section_id}` | 教材练习与 K12-Bench 的题干、题型和选项。 |
| `POST /api/submit` | 判分、标准答案和图谱依据。答错时返回一到两跳的前置概念。 |

选择题提交形如 `{"question_id":"bench:97","selected_options":["A"]}` 的 JSON。
多选按选项集合判分。文字题使用 `response_text` 提交，与参考答案做规范化文本匹配。
部分图谱练习要求看图选答，公开图谱只提供文字描述，这类题以文字题形式返回。
`evidence` 优先使用分学科图谱保存的关系证据。若图谱只提供概念定义，依据条目标记为
`concept_definition`。教材练习附带的解析通过 `explanation` 返回。

## 构建与查看题库

脚本从 [K12-KGraph 固定版本](https://huggingface.co/datasets/lhpku20010120/K12-KGraph/tree/d8522c2b336ee435aa51daa39ca0dd736f56fa53)
下载全局图谱、分学科图谱和 K12-Bench JSONL，缓存到 `.cache/huggingface/`。
数据采用 [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/) 许可。

单独建库时运行以下命令。有完整缓存时可加 `--offline`。
建库通过 SQLite 完整性和外键检查后才替换已有数据库。

```powershell
.\.venv\Scripts\python.exe scripts\build_db.py
```

| 教材 | 章节 | 册内概念 | K12-Bench 题目 |
|---|---:|---:|---:|
| 数学 | 10 | 153 | 501 |
| 物理 | 12 | 233 | 921 |
| 生物 | 4 | 245 | 776 |

查询概念的直接前置知识时，将 `:concept_id` 绑定为目标节点 ID。
`nodes.book_id` 为空时，概念属于六册教材之外，仍可通过 `concept_locations` 查询原教材出处。

```sql
SELECT n.id, n.name, n.book_id
FROM edges AS e
JOIN nodes AS n ON n.id = e.source_id
WHERE e.relation = 'prerequisites_for' AND e.target_id = :concept_id
ORDER BY n.name, n.id;
```
