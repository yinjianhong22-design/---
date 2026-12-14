# pdf-extractor 项目规范（Spec）

> 本文档是 `pdf-extractor` 的 **唯一事实源（Single Source of Truth, Spec-Anchored）**，定义系统边界、配置项、HTTP API 契约、安全规则与核心行为。

## 1. 变更纪律（Spec-Anchored & Hard-Cutover）

1. **规范优先**：任何接口结构、错误码、环境变量、模板规则或拉取策略变更，必须**先更新本 `spec.md`**，再同步修改源码、`.env.example`、测试与 `api.http`。
2. **硬切清理**：不做向后兼容。需求变更后，必须同步**彻底删除**旧需求代码、旧配置项、旧依赖与旧测试，禁止保留废弃路由、双轨兼容逻辑或无用分支。
3. **契约对齐**：代码实现、`tests/` 断言与 `api.http` 示例必须与本文档逐字段保持一致。

---

## 2. 系统架构与模块职责

| 模块 | 路径 | 职责边界 |
| :--- | :--- | :--- |
| 配置加载 | `src/pdf_extractor/config.py` | 加载 `.env` 与环境变量，提供 `Settings` 模型 |
| 远程文件拉取 | `src/pdf_extractor/fetcher.py` | URL 协议/主机/私网校验、受控重定向、有界流式下载、受限本地/共享目录（`PDF_LOCAL_ROOT`）PDF 与 JSON 模板读取/解析及防路径穿越校验、文件名推导 |
| OCR 转换 | `src/pdf_extractor/ocr.py` | PyMuPDF 逐页渲染并调用远程 OCR 服务转 Markdown，多文档来源合并 |
| 模板解析校验 | `src/pdf_extractor/template.py` | 解析 `fields` 列表型与嵌套 Schema 映射型模板，规则编译、值回填、类型校验与 `DataSource` 校验 |
| LLM 语义提取 | `src/pdf_extractor/extractor.py` | 调用 OpenAI 兼容 `/v1/chat/completions` 接口提取结构化 JSON |
| HTTP 服务 | `src/pdf_extractor/api.py` | 暴露纯 JSON HTTP 接口，串联校验、拉取、OCR 与模板提取 |
| 本地流水线 & CLI | `src/pdf_extractor/pipeline.py`、`src/pdf_extractor/cli.py` | 本地批量/单任务文件路径执行入口（`single` / `batch`） |

---

## 3. 运行配置（`.env` / 环境变量）

| 环境变量 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `LLM_BASE_URL` | `https://api.deepseek.com` | OpenAI 兼容 LLM 服务地址 |
| `LLM_API_KEY` | `""` | LLM 访问密钥 |
| `LLM_MODEL` | `deepseek-flash` | 模型名称 |
| `LLM_TEMPERATURE` | `0.0` | 采样温度 |
| `LLM_TIMEOUT` | `120` | LLM 请求超时（秒） |
| `OCR_BASE_URL` | `http://192.168.51.50:8780` | 远程 OCR 服务地址（`GET /api/models`、`POST /api/ocr`） |
| `OCR_MODEL` | `paddle-v6-medium-gpu` | OCR 模型标识 |
| `OCR_DPI` | `200` | PyMuPDF 渲染 DPI |
| `OCR_TIMEOUT` | `300` | OCR 请求超时（秒） |
| `OCR_MAX_CONCURRENCY` | `6` | OCR 并发信号量上限 |
| `PDF_MAX_SIZE_MB` | `50` | 远程/本地 PDF 及 JSON 模板文件拉取体积上限（MB） |
| `PDF_FETCH_TIMEOUT` | `60` | 远程文件下载超时（秒） |
| `PDF_ALLOWED_HOSTS` | `""` | 允许拉取的主机白名单（逗号分隔，大小写不敏感；为空时不限制主机名，同时约束 PDF 与 JSON 模板） |
| `PDF_ALLOW_PRIVATE_NETWORK` | `true` | 是否允许访问私有/回环/保留网段；公网部署设为 `false` 以阻断非公网 IP |
| `PDF_LOCAL_ROOT` | `""` | 受限本地/共享目录根路径；为空时禁用本地路径仅允许 `http`/`https`，设为目录路径时允许读取该目录及子目录内的相对或绝对路径 PDF / JSON 模板 |

---

## 4. HTTP API 契约

所有请求与响应体均为 `application/json`，不接收表单上传载荷。

### 4.1 `GET /health`

返回服务健康与配置摘要（`HealthResponse`）：

```json
{
  "status": "ok",
  "ocr_ready": true,
  "ocr_base_url": "http://192.168.51.50:8780",
  "ocr_model": "paddle-v6-medium-gpu",
  "llm_base_url": "https://api.deepseek.com",
  "llm_model": "deepseek-flash"
}
```

### 4.2 `POST /api/v1/ocr`

按 PDF 地址拉取文件并执行 OCR，返回按页分段的 Markdown。

- **请求体（`OcrUrlRequest`）**：
  ```json
  {
    "url": "https://files.example.com/6.1%E5%B7%A5%E5%8F%AF%E6%89%B9%E5%A4%8D.pdf",
    "filename": "6.1工可批复.pdf"
  }
  ```
  - `url`（必填，非空字符串）：待拉取的 PDF 地址；支持 `http(s)://` URL，或在配置了 `PDF_LOCAL_ROOT` 时直接传入共享目录内的相对或绝对路径。
  - `filename`（可选）：展示及传给 OCR 引擎的文件名；缺省或为空时从 `url`（兼容 URL 路径与本地正/反斜杠路径）提取并解码文件名，仍为空则回退为 `"document.pdf"`。
- **响应体（`OcrResponse`）**：
  ```json
  {
    "url": "https://files.example.com/6.1%E5%B7%A5%E5%8F%AF%E6%89%B9%E5%A4%8D.pdf",
    "filename": "6.1工可批复.pdf",
    "markdown": "## 第 1 页\n..."
  }
  ```

### 4.3 `POST /api/v1/extract`

按一个或多个 PDF 地址拉取文件、执行 OCR、合并来源文档，并依据 `template` 地址拉取模板 JSON 完成结构化提取与校验。

- **请求体（`ExtractRequest`）**：
  ```json
  {
    "documents": [
      {
        "url": "https://oss.internal/bucket/30.pdf?sign=xxx",
        "source": "https://files.example.com/30.pdf",
        "filename": "30.pdf"
      }
    ],
    "template": "用地.json"
  }
  ```
  - `documents`（必填，至少 1 项）：
    - `url`（必填，非空字符串）：提取服务实际获取 PDF 使用的地址（支持 `http(s)://` 预签名 URL，或在配置 `PDF_LOCAL_ROOT` 时直接传共享目录内的相对/绝对路径）。
    - `source`（可选）：业务溯源地址，用于注入 `# 文档来源：<source>` 并校验 `DataSource`；缺省或为空时回退为 `url`。
    - `filename`（可选）：文件名；缺省或为空时从 `url`（兼容 URL 路径与本地正/反斜杠路径）提取并解码文件名，仍为空则回退为 `"document_{i}.pdf"`（从 `1` 计数）。
  - `template`（必填，非空字符串）：JSON 模板文件地址（仅接受字符串，不接受内联 JSON 对象）；支持 `http(s)://` URL，或在配置 `PDF_LOCAL_ROOT` 时直接传共享目录内的相对/绝对路径。
- **执行顺序（Fail-Fast）**：
  1. **先拉取并校验 `template`**：获取模板字节、UTF-8 JSON 解析并执行 `validate_template`；任一步失败均立即报错，不触发任何 PDF 下载与 OCR。
  2. 依次对 `documents` 执行获取 -> OCR -> 汇总 `(source, markdown)`。
  3. 合并文档 Markdown 并调用 LLM 提取、校验与回填模板字段。
- **响应体（`ExtractResponse`）**：
  ```json
  {
    "filenames": ["30.pdf"],
    "sources": ["https://files.example.com/30.pdf"],
    "template_name": "项目基本情况报告",
    "markdown": "# 文档来源：https://files.example.com/30.pdf\n\n## 第 1 页\n...",
    "data": {},
    "warnings": []
  }
  ```

### 4.4 `POST /api/v1/extract-from-markdown`

跳过 PDF 下载与 OCR，直接基于已有 Markdown 和 `template` 地址拉取的模板调试提取规则。

- **请求体（`ExtractFromMarkdownRequest`）**：`{ "markdown": str, "template": str }`（`template` 规则同 `4.3`）
- **响应体（`ExtractResponse`）**：`filenames` 与 `sources` 均为空列表 `[]`，其余同 `4.3`。

---

## 5. 远程文件拉取与安全边界（`fetcher.py`）

1. **协议与主机校验（HTTP/HTTPS 模式）**：
   - 仅允许 `http` 与 `https` 协议，且 URL 必须包含有效主机名；所有其他 URI scheme（如 `file://`、`ftp://`）均拒绝并返回 `400`（识别至少 2 字母的 `<scheme>://`，避免误判 Windows 盘符）。
   - 若配置了 `PDF_ALLOWED_HOSTS`，目标主机名（小写）必须在白名单内。
   - 若 `PDF_ALLOW_PRIVATE_NETWORK=false`，禁止直接访问非公网 IP，且对域名进行 DNS 解析后校验全部返回 IP 必须满足 `ipaddress.ip_address(...).is_global`。
2. **受限本地/共享目录（`PDF_LOCAL_ROOT`）**：
   - 未配置 `PDF_LOCAL_ROOT` 时传入本地路径直接返回 `400`。
   - 配置 `PDF_LOCAL_ROOT` 后，通过 `resolve()` 与 `is_relative_to(root)` 严格校验目标路径必须位于 `PDF_LOCAL_ROOT` 目录内，阻断 `..` 路径穿越与目录外绝对路径（`400`）。
   - 若配置的 `PDF_LOCAL_ROOT` 目录本身不存在则返回 `500`；目标文件不存在或不是普通文件则返回 `404`。
   - 同样执行空文件校验（`400`）与 `PDF_MAX_SIZE_MB` 上限校验（`413`）。
3. **受控重定向**：
   - 禁用客户端盲目自动重定向；仅处理 `301`、`302`、`303`、`307`、`308`（最多 `3` 跳），且每一跳的目标地址均须重新通过完整的协议/主机/私网校验。
4. **有界流式下载**：
   - 使用流式读取：先预检 `Content-Length`（若存在且超过 `PDF_MAX_SIZE_MB` 立即拒绝），并在逐块接收过程中累计字节数，超限立即中断。
   - 禁止空文件（0 字节）。
5. **错误码映射**：

| HTTP 状态码 | 触发场景 |
| :--- | :--- |
| `400` | URL 语法或非 `http(s)` URI scheme 非法、未配置 `PDF_LOCAL_ROOT` 传入本地路径、路径穿越或越界 `PDF_LOCAL_ROOT`、主机不在白名单、`PDF_ALLOW_PRIVATE_NETWORK=false` 时命中非公网 IP、拉取/读取结果为空字节、PDF 内容缺少 `%PDF-` 头或无法解析、JSON 模板 UTF-8 解码/JSON 语法或模板结构非法 |
| `404` | 已配置 `PDF_LOCAL_ROOT` 但目标本地 PDF 或 JSON 模板文件不存在或不是普通文件 |
| `413` | 响应 `Content-Length`、流式字节数或本地文件大小超过 `PDF_MAX_SIZE_MB`，或远程 OCR 返回 `413` |
| `422` | 请求 JSON 缺失必填字段或类型不符合 Pydantic 模型（如 `documents` 为空数组、`template` 传入非字符串） |
| `500` | 配置的 `PDF_LOCAL_ROOT` 目录不存在或不可用 |
| `502` | 上游文件服务器返回 4xx/5xx、重定向超过上限或缺少 `Location`、DNS 解析失败/网络连接错误、远程 OCR 不可用或返回非透传错误 |
| `504` | 远程 PDF 下载超时，或远程 OCR 返回 `504` |
| 透传状态码 | 远程 OCR 返回 `{400, 413, 415, 429, 502, 503, 504}` 时按原状态码透传 |

---

## 6. 模板与本地 CLI 规范

1. **模板格式**：支持 `fields` 列表型与嵌套 Schema（含 `properties`）映射型；支持 `type`（`number` / `select` / `text` 等）、`options` 白名单、`hintLines`、`extractHint` 与 `DataSource` 溯源校验。输出 JSON 仅过滤 `placeholder`、`options`、`hintLines`，保留其余模板字段。
2. **本地 CLI**：保留 `pdf-extractor single --pdfs ... --template ... [--sources ...]` 与 `pdf-extractor batch --manifest tasks.json` 用于本地文件与批量调试，不承担 HTTP 文件上传职责。
