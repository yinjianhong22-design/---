# pdf-extractor

轻量级 PDF OCR 转 Markdown 与模板驱动 LLM 结构化提取服务，提供纯 JSON HTTP API 与本地 CLI 两种使用方式。

## 核心能力

- **受控文件拉取**：支持 `http(s)://` 远程或对象存储预签名 URL 流式下载（含主机白名单、私网访问控制、受控重定向与体积上限），以及受限本地/共享目录（`PDF_LOCAL_ROOT`）防穿越读取。
- **远程 OCR 分页识别**：通过 PyMuPDF 逐页渲染并调用远程 OCR 服务输出按页分段的 Markdown，支持多文档合并与来源标记。
- **双形态模板规则编译与校验**：支持 `fields` 列表型与嵌套 Schema（含 `properties`）映射型 JSON 模板，支持字段类型强校验（`number` / `integer` / `select` / `text`）、`options` 字符串数组白名单、`hintLines`、`extractHint` 与 `DataSource` 溯源校验。
- **纯 JSON HTTP API 与本地 CLI**：提供 FastAPI 服务供业务后端对接，同时保留 `single` / `batch` CLI 用于本地调试与批量处理。

---

## 环境要求与快速开始

- **Python**：`>=3.11,<3.14`（项目 `.python-version` 为 `3.12`）
- **包管理工具**：[uv](https://docs.astral.sh/uv/)

### 1. 安装依赖

```bash
uv sync
```

### 2. 配置环境变量

基于 `.env.example` 创建 `.env`：

```bash
cp .env.example .env
```

重点填写以下配置：

- `LLM_API_KEY`：OpenAI 兼容大模型接口的访问密钥（默认服务地址为 `https://api.deepseek.com`）。
- `OCR_BASE_URL` / `OCR_MODEL`：本服务可访问的远程 OCR 服务地址与模型标识。
- `PDF_LOCAL_ROOT`（可选）：仅当需要直接传入本地或共享盘相对/绝对路径读取 PDF 和模板时配置，留空则只允许 `http(s)://` URL。

### 3. 启动 HTTP 服务

本地开发调试（仅监听本机回环地址）：

```bash
uv run uvicorn pdf_extractor.api:app --reload --host 127.0.0.1 --port 8001
```

供其他业务后端跨机器调用时，将 `--host` 改为 `0.0.0.0`：

```bash
uv run uvicorn pdf_extractor.api:app --host 0.0.0.0 --port 8001
```

启动后可进行以下检查与调试：

- 访问 `GET http://127.0.0.1:8001/health` 确认服务与 OCR 就绪状态。
- 浏览器访问 `http://127.0.0.1:8001/docs` 查看交互式 Swagger API 文档。
- 在编辑器中使用 `api.http` 直接发起请求调试（需在 `.env` 配置 `PDF_LOCAL_ROOT=.` 以支持其中的本地路径示例）。

---

## 环境变量配置

以下为 `.env` / 环境变量支持的全部 15 个配置项（见 `.env.example` 与 `src/pdf_extractor/config.py`）：

| 环境变量 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `LLM_BASE_URL` | `https://api.deepseek.com` | OpenAI 兼容 LLM 服务地址 |
| `LLM_API_KEY` | `""` | LLM 访问密钥 |
| `LLM_MODEL` | `deepseek-flash` | LLM 模型名称 |
| `LLM_TEMPERATURE` | `0.0` | LLM 采样温度 |
| `LLM_TIMEOUT` | `120` | LLM 请求超时时间（秒） |
| `OCR_BASE_URL` | `http://192.168.51.50:8780` | 远程 OCR 服务基础地址（`GET /api/models`、`POST /api/ocr`） |
| `OCR_MODEL` | `paddle-v6-medium-gpu` | OCR 模型标识 |
| `OCR_DPI` | `200` | PyMuPDF 渲染 PDF 页面为图片时的 DPI |
| `OCR_TIMEOUT` | `300` | 单次 OCR 请求超时时间（秒） |
| `OCR_MAX_CONCURRENCY` | `6` | 服务端 OCR 并发信号量上限 |
| `PDF_MAX_SIZE_MB` | `50` | 远程/本地 PDF 及 JSON 模板拉取大小上限（MB） |
| `PDF_FETCH_TIMEOUT` | `60` | 远程 HTTP(S) 文件下载超时时间（秒） |
| `PDF_ALLOWED_HOSTS` | `""` | 允许拉取的主机白名单（逗号分隔，大小写不敏感；为空时不限制主机） |
| `PDF_ALLOW_PRIVATE_NETWORK` | `true` | 是否允许访问私有/回环/保留网段 IP；公网部署建议设为 `false` |
| `PDF_LOCAL_ROOT` | `""` | 受限本地/共享目录根路径；为空时禁用本地路径，仅允许 `http(s)://` |

---

## HTTP API 与后端对接

所有接口均使用 `Content-Type: application/json`，**不接收 `multipart/form-data` 文件上传，也不接收内联模板 JSON 对象**。

### 接口总览

| 方法与路径 | 说明 |
| :--- | :--- |
| `GET /health` | 返回服务健康状态、`ocr_ready` 及当前 OCR/LLM 配置摘要 |
| `POST /api/v1/ocr` | 拉取单个 PDF 地址并执行 OCR，返回按页分段的 Markdown |
| `POST /api/v1/extract` | 拉取模板与一个或多个 PDF，依次完成 OCR 与结构化提取 |
| `POST /api/v1/extract-from-markdown` | 跳过 PDF 下载与 OCR，直接基于已有 Markdown 和模板提取 |

### 核心提取接口：`POST /api/v1/extract`

执行顺序采用 **Fail-Fast**：先拉取并校验 `template`（JSON 解析及结构/选项校验），任一步失败立即报错，不会触发 PDF 下载或 OCR。

#### 请求示例

```json
{
  "documents": [
    {
      "url": "https://oss.internal/bucket/6.1.pdf?sign=xxx",
      "source": "https://files.example.com/6.1工可批复.pdf",
      "filename": "6.1工可批复.pdf"
    }
  ],
  "template": "https://oss.internal/templates/工可立项批复.json"
}
```

- `documents`（必填，至少 1 项）：
  - `url`（必填，非空字符串）：提取服务实际获取 PDF 使用的地址。
  - `source`（可选）：业务溯源地址，用于注入 `# 文档来源：<source>` 并校验 `DataSource`；缺省或为空时回退为 `url`（若 `url` 含临时签名参数，建议显式传干净的业务地址）。
  - `filename`（可选）：传给 OCR 引擎的文件名；缺省时自动从 `url` 提取，仍为空则回退为 `document_{i}.pdf`。
- `template`（必填，非空字符串）：JSON 模板文件地址，仅接受字符串地址，不可直接传 JSON 对象。

#### 响应示例

```json
{
  "filenames": ["6.1工可批复.pdf"],
  "sources": ["https://files.example.com/6.1工可批复.pdf"],
  "template_name": "工可立项批复",
  "markdown": "# 文档来源：https://files.example.com/6.1工可批复.pdf\n\n## 第 1 页\n...",
  "data": {
    "title": "工可立项批复",
    "fields": [
      {
        "key": "K038",
        "label": "工可招标（委托）情况",
        "type": "select",
        "value": "招标"
      }
    ]
  },
  "warnings": []
}
```

- `data`：按输入模板结构回填后的结果（输出时自动剔除 `placeholder`、`options`、`hintLines`，保留其余原始字段）。
- `warnings`：字段校验告警列表（如 `select` 值不在 `options` 内被置空、数值无法解析被置 `null`、`DataSource` 缺失或未命中来源等）。

### 文件地址两种模式

1. **`http(s)://` URL 模式**：支持对象存储预签名 URL 或内网直链。下载过程校验协议（仅 `http` / `https`）、可选主机白名单（`PDF_ALLOWED_HOSTS`）、私网 IP 限制（`PDF_ALLOW_PRIVATE_NETWORK`）、最多 3 跳重定向校验，以及流式体积上限（`PDF_MAX_SIZE_MB`）。不支持自定义鉴权 Header 或 Cookie。
2. **`PDF_LOCAL_ROOT` 受限目录模式**：配置该环境变量后，可传该目录内的相对路径或绝对路径；服务通过路径规范化严格阻止 `..` 路径穿越及目录外越界访问。

### 后端集成注意事项

1. **网络与安全边界**：本服务无内置 API Key/JWT 鉴权与 CORS 中间件，应部署在内网或 API 网关后，由业务后端以 Server-to-Server 方式调用。
2. **超时与异步任务化**：`POST /api/v1/extract` 为同步阻塞接口（串联下载 + 逐页 OCR + LLM 提取），建议后端 HTTP 客户端读超时设为 **300–600 秒**，并在业务侧采用异步任务/队列调用，避免前端 HTTP 请求直接等待超时。
3. **并发控制**：OCR 阶段受 `OCR_MAX_CONCURRENCY`（默认 `6`）信号量控制，并发请求会排队等待；请结合 OCR 服务端算力调整该参数或在上游队列限流。
4. **状态码与重试策略**：
   - `400` / `404` / `413` / `422`：请求参数错误、URL/路径非法、模板结构或 `options` 格式非法、目标文件不存在或超过大小限制，**不要重试**。
   - `429` / `502` / `503` / `504`：上游文件服务器异常、网络超时或远程 OCR 忙碌，可按退避策略有限次重试。
5. **复用 Markdown**：同一批 PDF 若需按多个模板重复提取，可缓存首次响应的 `markdown`，后续改调 `POST /api/v1/extract-from-markdown` 跳过下载与 OCR。

---

## 模板格式说明

支持 `fields` 列表型与嵌套 Schema（含 `properties`）映射型两种模板结构。

### 1. `fields` 列表型模板

```json
{
  "title": "工可立项批复",
  "fields": [
    {
      "key": "K038",
      "label": "工可招标（委托）情况",
      "type": "select",
      "value": "",
      "placeholder": "请选择",
      "options": ["招标", "委托"]
    },
    {
      "key": "K043",
      "label": "技术标准",
      "type": "text",
      "value": "",
      "hintLines": ["按“xx级公路”格式输出，用中文分号分隔"],
      "extractHint": "仅保留批复明确的技术等级",
      "DataSource": ""
    },
    {
      "key": "K043A",
      "label": "里程长度（公里）",
      "type": "number",
      "value": null
    }
  ]
}
```

- **支持的字段 `type`**：`text`、`number`、`integer`、`select` 等。
- **`options` 规范**：必须为**字符串数组**（如 `["招标", "委托"]`），在 `validate_template` 阶段即做严格校验，传入非列表或非字符串元素将返回 `400`。
- **辅助规则字段**：支持 `hintLines`（字符串列表）与 `extractHint`（补充提取说明）。
- **`DataSource` 溯源**：字段中包含 `DataSource` 键时，LLM 需返回对应文档来源地址（`# 文档来源：<地址>`），服务会对结果做非空与来源匹配校验。
- **输出裁剪**：回填输出时会保留模板原始其余字段，仅过滤 `placeholder`、`options` 与 `hintLines`。

### 2. 嵌套 Schema 映射型模板

除顶层 `title` 外，其余键为字段节点或通过 `properties` 嵌套的对象节点，叶子节点支持 `type`、`value`、`options`、`hintLines`、`extractHint`、`DataSource` 等属性：

```json
{
  "title": "添加项目",
  "项目名称": {
    "type": "string",
    "value": "如：XX市XX项目"
  },
  "所属单位": {
    "type": "object",
    "properties": {
      "市州": {
        "type": "string",
        "value": "如：成都市"
      },
      "单位名称": {
        "type": "string",
        "value": "如：公路管理局"
      }
    }
  }
}
```

---

## 本地 CLI 使用

CLI 入口为 `pdf-extractor`，用于本地文件与批量清单调试。

### 单任务：`single`

```bash
uv run pdf-extractor single \
  --pdfs 6.1工可批复.pdf \
  --template "工可立项批复(1).json" \
  --output output
```

常用参数：

- `--pdfs`（必填，支持多个）：输入 PDF 文件路径列表。
- `--template`（必填）：本地 JSON 模板文件路径。
- `--sources`（可选）：与 `--pdfs` 一一对应的业务溯源地址列表（用于 `DataSource` 校验）。
- `--output`（默认 `output`）：输出目录，Markdown 写入 `<output>/markdown/*.md`，提取结果写入 `<output>/json/<template_stem>.filled.json`。
- `--skip-ocr`：若目标 Markdown 文件已存在则直接复用，跳过 OCR。
- `--ocr-only`：仅执行 PDF OCR 转 Markdown，不执行模板提取。
- `--env`：指定自定义 `.env` 文件路径。

### 批量任务：`batch`

```bash
uv run pdf-extractor batch --manifest tasks.json --output output --skip-ocr
```

`tasks.json` 任务清单结构示例：

```json
[
  {
    "name": "工可立项批复",
    "pdfs": ["6.1工可批复.pdf"],
    "template": "工可立项批复(1).json"
  },
  {
    "name": "项目基本情况报告",
    "pdfs": [
      "6.1工可批复.pdf",
      "7.初步设计批复.pdf"
    ],
    "sources": [
      "https://files.example.com/6.1工可批复.pdf",
      "https://files.example.com/7.初步设计批复.pdf"
    ],
    "template": "项目基本情况报告(1).json"
  }
]
```

---

## 项目结构

```text
.
├── src/pdf_extractor/
│   ├── api.py          # FastAPI 服务与 /health、/api/v1/* 接口定义
│   ├── config.py       # .env 与环境变量加载（Settings 模型）
│   ├── fetcher.py      # URL 安全校验、流式下载及 PDF_LOCAL_ROOT 受限读取
│   ├── ocr.py          # PyMuPDF 页面渲染、远程 OCR 调用与多文档 Markdown 合并
│   ├── template.py     # 模板校验、规则编译、类型/options/DataSource 校验与回填
│   ├── extractor.py    # OpenAI 兼容 LLM 结构化提取调用与 JSON 解析
│   ├── pipeline.py     # 本地 single / batch 端到端流水线编排
│   └── cli.py          # pdf-extractor 命令行入口
├── tests/              # pytest 单元测试（api / fetcher / ocr / template / extractor / pipeline）
├── api.http            # HTTP 接口本地调试请求示例
├── spec.md             # 系统唯一事实源规范（API 契约、安全边界与变更纪律）
├── tasks.json          # 本地 batch 批处理任务清单示例
└── .env.example        # 环境变量配置模板
```

---

## 测试与规范

运行全部单元测试：

```bash
uv run pytest
```

完整的 HTTP API 契约、状态码映射、拉取安全边界及变更纪律请参阅 [spec.md](spec.md)。
