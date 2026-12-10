# PDF OCR + 模板驱动语义提取工具设计文档

## 1. 目标与背景
构建一个轻量、可复用的自动化程序 `pdf-extractor`，用于将工程批复类扫描 PDF 文档通过开源 OCR 转为 Markdown，再将业务 JSON 表单模板作为提取规则喂给大模型，按语义提取并校验回填各字段的 `value`。

## 2. 技术选型与部署一致性
- **Python 环境**：Python 3.12（通过 `.python-version` + `uv` 管理，避免高版本 Python 缺失预编译 wheel）。
- **OCR 引擎**：`PyMuPDF`（`fitz`）+ `RapidOCR`（`onnxruntime` CPU 推理）。若页面已有足够原生可选文本则直接提取，否则渲染为 PNG bytes 送入 `RapidOCR`。
- **语义模型与接口**：统一采用 OpenAI 兼容 `/v1/chat/completions` 接口（`openai` SDK）。测试期与 8 核 32G 服务器本地部署期均可使用 `qwen2.5:7b`（Ollama 默认 `http://localhost:11434/v1`），仅通过 `.env` 切换云端或本地服务，代码零改动。

## 3. 核心数据流
1. **阶段一（OCR → Markdown）**：`ocr.py` 将 PDF 按页识别输出为 `output/markdown/<pdf_stem>.md`，支持通过 `--skip-ocr` 复用已有 Markdown 反复调试提取规则，或 `--ocr-only` 仅执行识别。
2. **阶段二（模板驱动提取与校验）**：`template.py` 解析输入 JSON 模板中的 `title`、每个字段的 `key`/`label`/`type`/`options`/`hintLines` 及可选的 `extractHint`，编译成结构化提取规则；`extractor.py` 调用 LLM 返回 `{key: value}` JSON；`template.py` 根据 `type`（`number`、`select`、`text`）与 `options` 白名单执行后置校验并回填至模板副本，输出到 `output/json/<template_stem>.filled.json`，绝不覆盖原始模板。

## 4. 扩展方式
后续新增或调整提取规则时，仅需新增/修改对应 JSON 模板文件（或在字段中补充 `extractHint`）及 `tasks.json` 映射清单，无需修改核心提取代码。
