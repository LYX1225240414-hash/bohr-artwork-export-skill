---
name: artwork-export-preflight
description: 按案例给定的技术要求把科研图稿导出为 TIFF/PDF/EPS，再从真实文件字节回读做逐项预检，产出 preflight.json（required/measured/pass + all_pass）与 result.json。适用于"规范导出与文件检查"类案例：输入是一份要求 JSON 加一个提供 make_figure() 的作图脚本，交付物是导出的图稿文件加实测报告。
---

# 规范导出与文件检查

## 1. 这个 Skill 做什么、不做什么

做：读案例的技术要求 → 载入案例自带的作图脚本取到图稿 → 按要求设置物理尺寸/字体/线宽/透明度 → 导出目标格式 → **打开导出的文件、从字节里量出每一项指标** → 写 `preflight.json` 与 `result.json`。

不做：不重新设计科研内容，不改数据，不重绘图稿，不猜测量不到的属性。文件里读不出来的指标一律写 `measured: null` 与 `pass: null`，并在 `note` 写明原因；绝不因为"应该是对的"就写通过，也绝不声称"已在某外部软件中验证兼容"。

## 2. 运行时契约（路径不可改）

| 项目 | 值 |
|---|---|
| Skill 挂载位置 | `/skills/weekly-skill` |
| 案例输入 | `/input/case.json`、`/input/task.md`；要求 JSON 与作图脚本按案例给出，通常与 `case.json` 同目录 |
| 工作目录 | `/app/work` |
| 结果目录 | `/app/output` |
| 结果元数据 | `/app/output/result.json`，必须含 `case_id` 并满足本案例 `output_contract` 的全部字段 |
| 图稿与预检报告 | 与 `result.json` 同放 `/app/output/`（图稿用 `file_name` 指定的文件名；预检报告固定名 `preflight.json`） |
| 执行预算 | 64 次模型请求 / 900 秒 / 单次响应含推理 ≤16384 tokens |

**`case_id` 必须逐字取自 `/input/case.json` 的 `case_id`（或 `caseId`/`id`）字段，不得用目录名、挑战名或自己拼的字符串代替。** 若 `case.json` 不存在或没有该字段，写 `case_id: null` 并在 `uncertainty` 说明，不要猜。

调用方式（案例题面固定）：

```bash
python3 /skills/weekly-skill/scripts/export_artwork.py \
        <要求.json> <作图脚本.py> /app/output \
        [--case-id <逐字的 case_id>] [--result-dir /app/output] [--budget 120]
```

脚本自己会把 `result.json` 写进 `--result-dir`（默认输出目录）；目录下若存在 `/app/output`，还会再写一份到那里，两条路径内容一致。

## 3. 执行步骤

1. **读要求**：打开要求 JSON。字段名可能与下表不同（大小写、下划线、中英混写、嵌套在 `requirements` 下），脚本会做归一化；归一化没认出的键会进 `result.json.request.unused_keys`，此时应把该键的含义补进 `notes`，不要静默丢弃。
2. **定位案例图**：作图脚本由平台随案例提供，暴露 `make_figure()`（也可能叫 `make_fig`/`build_figure`/`create_figure`/`figure`），返回一个 matplotlib Figure。**必须调用它取图**，不要自己重画出图——重画出来的图不是案例派生的。
3. **应用要求**：物理尺寸（英寸）、字体族、最小线宽、透明背景。只改动这些外观量，不动数据与图形结构。
4. **导出**：TIFF 走"图自身 Agg 渲染 → 像素 → 本包 TIFF 容器"；PDF/EPS 走 matplotlib 矢量后端。导出后把生成时间戳替换为常量（等长替换，PDF 交叉引用偏移不变），使同一案例两次运行字节一致。
5. **实测**：重新打开刚写出的文件，按第 5 节逐项量取，生成 `preflight.json`。
6. **写结果**：先写一版 provisional `result.json`（`status: partial`），位图/导出完成后再写终版；任何阶段失败都要保证 `result.json` 存在，写明 `status` 与 `uncertainty`。

## 4. 要求字段契约

脚本按"规范名 ← 可识别别名"归一化。缺失时的处置写在最后一列，不得自行发明要求。

| 规范名 | 类型 | 单位 | 含义 | 可识别别名（不区分大小写与下划线） | 缺失时 |
|---|---|---|---|---|---|
| `file_name` | string | — | 导出文件名（含扩展名），决定落盘名与格式 | file_name / fileName / outputFileName / targetFileName / outputFile | 用 `artwork.<格式>`，并写 `notes` |
| `format` | enum | — | `tiff` \| `pdf` \| `eps` | format / fileFormat / fileType / targetFormat / exportFormat | 用 `file_name` 扩展名推断；都推断不出 → `status=blocked` |
| `width_in` | number | 英寸 | 版面物理宽 | width_in / width / physicalWidth / figWidth | 沿用案例图自带尺寸，并在 `checks` 里不出该项 |
| `height_in` | number | 英寸 | 版面物理高 | height_in / height / physicalHeight / figHeight | 同上 |
| `dpi` | integer | ppi | 输出分辨率 | dpi / resolution / ppi / outputDpi | TIFF 默认 300；PDF/EPS 只影响内嵌位图 |
| `color_space` | enum | — | `rgb` \| `gray` \| `cmyk` | color_space / colourSpace / colorMode / colourMode / mode | 按 `rgb` 导出，`preflight` 里如实记录实测 |
| `compression` | enum | — | TIFF 压缩：`none` \| `lzw` \| `deflate` \| `packbits` | compression / compressionType / compress | TIFF 默认 `lzw` |
| `font_family` | string | — | 字体族名 | font_family / font / fontName / fontFace / typeface | 保留案例图自带字体 |
| `font_embed` | bool | — | 是否要求字体嵌入 | font_embed / embedFonts / embedAllFonts / fontEmbedding | 未知则不判该项（`pass: null`） |
| `transparency` | bool | — | 是否要求透明背景/alpha | transparency / transparent / alpha | 未知则按不透明导出 |
| `min_line_width` | number | pt | 允许的最小线宽 | minLineWidth / lineWidthMin / lineWidth / minStrokeWidth | 不强制抬线宽 |
| `max_bytes` | integer | byte | 文件体积上限 | maxFileSize / maxBytes / fileSizeLimit；`maxFileSizeKb` 会乘 1024 | 不判体积 |
| `size_tol_in` | number | 英寸 | 物理尺寸容差（默认 0.02） | sizeTolerance | 0.02 |

长度支持带单位字符串（`"120 mm"`、`"3.5 in"`、`"1200 px"`，px 需 dpi）与 `{value, unit}` 结构；mm/cm/pt/px 都会换算成英寸。

## 5. 导出规则

| 目标 | 做法 | 必须成立的属性 |
|---|---|---|
| TIFF | `fig.savefig(format='raw')` 取 Agg RGBA 缓冲（无则回退 `format='png'` 再解码）→ 按 `color_space` 转 RGB/Gray/CMYK（透明则保留 alpha）→ 本包 `tiff_codec.write_tiff` 写单条带基线 TIFF | ImageWidth/ImageLength、BitsPerSample=8、Compression 标签与要求一致、PhotometricInterpretation 与色彩模式一致、XResolution/YResolution=dpi、ResolutionUnit=2(inch)、Software、SampleFormat=1；透明时 ExtraSamples=2 |
| PDF | `fig.savefig(format='pdf')`，不带 `bbox_inches='tight'`（会改变物理尺寸） | MediaBox 的宽高（pt/72）等于要求的物理尺寸；字体以 `/FontFile*` 内嵌；必要时写 `/SMask` 或 `/Group << /Transparency >>` |
| EPS | `fig.savefig(format='eps')` | `%!PS-Adobe-3.0 EPSF-3.0` 头；`%%BoundingBox`/`%%HiResBoundingBox` 等于物理尺寸；`%%DocumentFonts` + `/FontType`；结尾 `showpage` |

**不要引入任何外部渲染器、shell 命令或需要 Pillow 的路径。** 位图只来自图自身的 Agg 后端，因此不存在"转换器挂死吃光预算"的风险；实测整包单案例 0.2–3 秒。

## 6. 预检指标体系（`preflight.json`）

结构：`{file, format, all_pass, checks:[{id, required, measured, unit, pass, rule, note?}], measured, measured_source, notes, uncertainty}`。
`all_pass` = 所有 `pass` 非 null 的条目全为 true。`pass: null` 表示该指标在该格式下无法从文件读数，不计入 `all_pass`，但必须留在报告里。

| id | required | measured 的来源 | 判定规则 |
|---|---|---|---|
| `file_exists` | true | 磁盘 | `file_name` 指定的文件存在 |
| `format_signature` | 格式名 | 头 16 字节 | TIFF `II*\0`/`MM\0*`；PDF `%PDF-`；EPS `%!PS-Adobe` |
| `readable_structure` | true | 解析结果 | TIFF：IFD 可解、单条带可解压、字节数 = 宽×高×通道；PDF：≥1 个 `/Type /Page` 且有 `/MediaBox`；EPS：有 `showpage` 且有 BoundingBox |
| `physical_size` | `{width_in,height_in}` | TIFF 宽/XResolution；PDF MediaBox/72；EPS BoundingBox/72 | 与要求在 `size_tol_in`（默认 0.02 in）内 |
| `dpi` | 要求 dpi | TIFF XResolution/YResolution（含 ResolutionUnit 换算） | 与要求相差 ≤0.5 |
| `raster_grid` | 期望像素宽 | PDF/EPS 内嵌位图宽（若有） | 无内嵌位图时 `pass: true` 并注明"矢量输出保物理尺寸" |
| `color_space` | 要求色彩 | TIFF Photometric；PDF `/DeviceRGB`/`/DeviceCMYK`/`/DeviceGray`；EPS `setrgbcolor`/`setcmykcolor`/`setgray` | 归一化后相等；纯矢量且无颜色算子的 EPS 可判 null |
| `compression` | 要求压缩 | TIFF Compression 标签 | 相等（`zip`/`adobe_deflate` 视作 `deflate`） |
| `font_embedding` | 要求 bool | PDF `/FontFile2`、`/FontFile3`、`/FontFile` 计数；EPS `/FontType` | 要求 true 时文件内必须存在字体程序 |
| `transparency` | 要求 bool | TIFF ExtraSamples；PDF `/SMask`/`/Group`/`/CA` | 相等；EPS 无 alpha 通道 → `pass: null` 并注明 |
| `min_line_width` | 要求 pt | PDF `… w` 算子最小值；EPS `… setlinewidth` 最小值 | 最小描边宽 ≥ 要求值；TIFF 已栅格化 → `pass: null` |
| `file_size` | `max_bytes` | 文件大小 | ≤ 上限 |
| `content_not_blank` | 见 rule | TIFF：解码像素后非白像素占比（>40 万像素时按步长抽样）；PDF/EPS：`vector_objects` 计数 | TIFF 墨迹占比 ≥0.0005（默认）；矢量 ≥1 个绘图算子 |

`measured` 里同时给出便于核对的原始量：`width_px`、`height_px`、`physical_width_in`、`physical_height_in`、`dpi`、`color_space`、`compression`、`file_bytes`、`ink_fraction`、`fonts`、`line_widths`、`media_width_pt`、`page_count`。

## 7. `result.json` 字段契约

先按本案例 `/input/case.json` 的 `output_contract` 逐字段填；字段名逐字保留，值来自下列同名映射或 `case.json` 的同名字段。映射不到的字段写 `null` 并列入 `unfilled_contract_fields`，不要删字段、不要改名。

| 字段 | 类型 | 含义 |
|---|---|---|
| `case_id` | string \| null | **逐字**取自 `/input/case.json`；缺失为 null |
| `status` | enum | `ok`（全部可测项通过）\| `partial`（产物齐全但有项未通过/不可测）\| `blocked`（图稿未产出） |
| `all_pass` | bool | 与 `preflight.json` 的 `all_pass` 一致 |
| `artifacts` | array<object> | `{path, role: artwork\|preflight, format, file_name, bytes, md5}` |
| `checks` | array<object> | 与 `preflight.json.checks` 同一份内容 |
| `failed_checks` | array<string> | `pass == false` 的 id 列表 |
| `measured` | object | 第 6 节的实测原始量 |
| `request` | object | 归一化后的要求（含 `used_keys`/`unused_keys`），便于核对"改动来自哪一条要求" |
| `applied` | object | 实际施加的外观改动：`size_in`、`font_family`、`font_artists`、`min_line_width`、`linewidths_raised`、`transparent_patch` |
| `engine` | object | `factory`（用例脚本的哪个函数取图）、`export`（写出时的事实：压缩码、photometric、通道数、dpi）、`bitmap_wrapper`、`external_converter: null` |
| `notes` | array<string> | 由缺失/推断产生的说明 |
| `uncertainty` | array<string> | 失败原因或不可测项，`blocked` 时至少一条 |
| `elapsed_s` | number | 端到端耗时 |

## 8. 异常处置

| 情形 | 处置 |
|---|---|
| 要求 JSON 读不出/无格式且 `file_name` 无已知扩展名 | `status=blocked`，`uncertainty` 写明；`result.json` 与 `preflight.json` 仍然落盘 |
| 要求缺 `file_name` | 用 `artwork.<格式>`，`notes` 记一条，继续导出 |
| 作图脚本没有 `make_figure()` 系列函数 | `status=blocked`，`engine.factory=null`，不要自己造图 |
| 作图脚本导入失败（缺库） | `blocked`，`uncertainty` 记异常类型与原句；**不要**改写成"已导出" |
| TIFF 压缩方式不被本包支持 | 自动降级 `deflate` 并在 `engine.export.fallback_reason` 记原因，`preflight.compression` 如实记录实测（会判 false） |
| 要求 CMYK 的 PDF/EPS | matplotlib 矢量后端无 CMYK 输出能力，导出 RGB 并在 `checks.color_space` 记 false + `uncertainty` 说明；不要伪造 CMYK 标记 |
| 体积超限 | 不改 dpi、不降采样（会改变要求的分辨率），在 `checks.file_size` 记 false 并说明 |
| 位图/导出超预算 | `--budget` 默认 120 s，超出即停在当前阶段并写 `partial`；已落盘的产物保持有效 |

## 9. 资源清单

| 文件 | 作用 | 依赖 |
|---|---|---|
| `scripts/export_artwork.py` | 入口：读要求 → 取图 → 应用 → 导出 → 实测 → 写报告 | 标准库 |
| `scripts/spec.py` | 要求归一化（别名、单位换算、类型清洗） | 标准库 |
| `scripts/raster.py` | Figure → 8 位样本（Agg raw 快路径，PNG 回退），RGB/Gray/CMYK/RGBA 转换 | 标准库 + 图对象方法 |
| `scripts/tiff_codec.py` | 手写 TIFF 容器（none/lzw/deflate/packbits）与读取 | 标准库 `zlib/struct` |
| `scripts/png_codec.py` | PNG 解码（8 位、非隔行、滤镜 0–4） | 标准库 `zlib/struct` |
| `scripts/probe.py` | 从真实文件字节量取指标并判定 | 标准库 `re/os` + 上面两个 codec |

依赖：**只用 Python 标准库**；matplotlib 由案例自带的作图脚本提供（本 Skill 不 import 它，只调用 Figure 的方法），Pillow/ImageMagick/Ghostscript 一律不需要。退出码：`0` = `result.json` 已写（含检查未通过），`2` = 图稿未能产出。

## 10. 最小示例

要求文件 `req.json`：

```json
{"file_name": "fig1.tif", "format": "TIFF",
 "width": {"value": 3.5, "unit": "in"}, "height": {"value": 2.5, "unit": "in"},
 "dpi": 600, "color_space": "RGB", "compression": "LZW", "min_line_width": 0.75}
```

案例作图脚本 `fig.py`（平台提供，示意）：

```python
import matplotlib.pyplot as plt
def make_figure():
    fig, ax = plt.subplots(figsize=(6.4, 4.8))
    ax.plot([0, 1, 2, 3], [0.2, 0.9, 0.4, 0.7])
    return fig
```

执行与输出：

```bash
python3 /skills/weekly-skill/scripts/export_artwork.py req.json fig.py /app/output
# {"ok": true, "status": "ok", "file": "/app/output/fig1.tif", "all_pass": true,
#  "failed_checks": [], "result_json": "/app/output/result.json", "elapsed_s": 2.5}
```

`preflight.json` 片段：

```json
{"file": "fig1.tif", "format": "tiff", "all_pass": true,
 "checks": [
   {"id": "physical_size", "required": {"width_in": 3.5, "height_in": 2.5},
    "measured": {"width_in": 3.5, "height_in": 2.5}, "unit": "inch", "pass": true},
   {"id": "dpi", "required": 600, "measured": 600.0, "unit": "ppi", "pass": true},
   {"id": "compression", "required": "lzw", "measured": "lzw", "unit": "name", "pass": true},
   {"id": "content_not_blank", "required": ">= 0.0005 ink", "measured": 0.1858,
    "unit": "fraction", "pass": true}]}
```

## 11. 判定标准（自查口径）

- 交付：`file_name` 指定的图稿 + `preflight.json` + `result.json` 三件齐全，路径在 `/app/output/`。
- 真实性：`preflight.measured` 每一项都能在产物里指到出处（TIFF 标签/PDF 对象/EPS DSC）；指不到的写 null。
- 完整性：`output_contract` 字段一个不缺；缺的进 `unfilled_contract_fields`。
- 可复现：同一要求 + 同一案例图，两次运行 `md5` 逐字节一致。
- 稳定：不联网、不起子进程、不依赖第三方库，单案例 <5 秒，远低于 900 秒预算。
