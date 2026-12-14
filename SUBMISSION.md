# 规范导出与文件检查 —— 提交说明

## 好任务

**面向的任务**：科研图稿"预览正常、导出踩坑"的那一段——边缘文字被裁、字体没嵌入、物理尺寸与分辨率不符、压缩方式不对导致期刊投稿被退、文件体积超限。典型输入是两份材料：一份**技术要求 JSON**（`file_name`、格式、物理尺寸、dpi、颜色模式、压缩方式、字体、透明度、线宽、体积上限）和一份**平台提供的作图脚本**（暴露 `make_figure()`，返回 matplotlib Figure）。期望产出是**真正导出到磁盘的目标格式文件**（TIFF/PDF/EPS）加一份逐项实测的预检报告。

**为什么值得做**：这段工作有三个特点。一是**结果可机械核对**——分辨率写在 IFD 标签里、物理尺寸写在 MediaBox/BoundingBox 里、字体嵌没嵌写在 `/FontFile2` 里，不需要评委主观判断；二是**人和 AI 都容易"看着差不多就交"**，把"改了文件头的 dpi 标签""插值放大谎称恢复高清"当成完成；三是**失败模式昂贵**，一次退稿就要重做整图。把"导出"和"从字节回读核验"绑成一步，正好是 Agent 比裸模型强的地方。

**明确不处理**：不重绘、不重排科研内容；不做新数据分析；不调用外部渲染器或图形软件，因此**不声称"已在 Photoshop/Illustrator 中验证兼容"**；文件里读不出来的属性（例如 EPS 的 alpha 通道、已栅格化 TIFF 的线宽）一律写 `measured: null` / `pass: null`，不伪造通过。

## 好作品

入口 `SKILL.md` 是契约，脚本是内核，两者分工明确：

| 文件 | 职责 |
|---|---|
| `SKILL.md` | 路径契约（`/input/case.json`、`/app/output/result.json`、`case_id` 逐字）、要求字段表、导出规则表、13 项预检指标、`result.json` 字段表、异常处置表、资源清单、最小示例 |
| `scripts/export_artwork.py` | 入口：读要求 → 载入案例作图脚本取图 → 应用尺寸/字体/线宽/透明 → 导出 → 实测 → 写 `preflight.json` 与 `result.json` |
| `scripts/spec.py` | 要求归一化：别名、`{value,unit}` 与 `"120 mm"` 混写、px→in（需 dpi）、`maxFileSizeKb`→byte |
| `scripts/raster.py` | Figure → 8 位样本：Agg `raw` 缓冲快路径，PNG 解码为回退；RGB/Gray/CMYK/RGBA 转换 |
| `scripts/tiff_codec.py` | 手写基线 TIFF：none / LZW（TIFF early-change）/ Deflate / PackBits，压缩标签、Photometric、ExtraSamples、XResolution 全部按实测要求写入 |
| `scripts/png_codec.py` | PNG 解码（8 位、非隔行、滤镜 0–4、调色板展开） |
| `scripts/probe.py` | 打开刚写出的文件，从字节量取指标并判定 |

**主要步骤与判断规则**

1. **图必须来自案例脚本**：`importlib` 按路径载入案例 `.py`，调用 `make_figure()`；找不到工厂函数就 `status=blocked`，绝不自己重画（重画的图不是案例派生的）。
2. **位图不借外力**：TIFF 由 Figure 自己的 Agg 后端出像素，本包只负责包 TIFF 容器——不需要 Pillow、不需要 `convert`/`gs`，也就不存在"转换器挂死把 900 秒预算吃光"。
3. **先落盘再增强**：`result.json` 在导出前先写一版 provisional（`status=partial`），导出/实测后再写终版；任何阶段异常都保证 `result.json` 存在并写明 `uncertainty`。
4. **报告只写量得到的东西**：13 项检查各有固定来源（TIFF 标签 / PDF 对象 / EPS DSC 注释），量不到的判 `null` 并写 `note`；`all_pass` 只汇总 `pass` 非 null 的项。
5. **确定性**：导出后把 PDF `/CreationDate`、`/ID` 与 EPS `%%CreationDate` 等长替换为常量（PDF 交叉引用偏移不变），同一案例两次运行逐字节一致。
6. **契约字段不丢**：读 `/input/case.json` 的 `output_contract`，逐字段填；映射不到的写 `null` 并列入 `unfilled_contract_fields`，不改名、不删字段。

**如何复用到新案例**：要求字段换名/换单位已由 `spec.py` 归一化（别名表 + 单位换算），`unused_keys` 会提示没认出的键；作图脚本换成案例给的那份即可；新增格式或指标只需在 `probe.py` 加一个量取函数并在 `evaluate()` 挂一行，其余不动。

## 好效果

**实际做过的验证**（全部在本地真跑，可复现）：

- **内核单测 `_test/test_codecs.py`**：4 种压缩（none/LZW/Deflate/PackBits）× 12 种长度 × 4 种数据形态 = **192 次压缩往返全等**；TIFF 写入→读回 6 种形态（RGB/LZW、RGB/Deflate、RGB/PackBits、RGB/none、Gray/LZW、CMYK/Deflate）**像素逐字节相同**；PNG 解码 4 种色彩类型 × 5 种滤镜 = 20 组全等；要求归一化 3 组（英寸 / 毫米 / 像素）。
- **端到端 5 个样例，每个连跑 2 次**：TIFF 600 dpi、PDF 内嵌字体、EPS 毫米单位、脏值（`"175mm"` + `"600 dpi"` 字符串 + gray + PackBits）、无契约的坏要求。
  - TIFF：3.5×2.5 in @600 dpi → **2100×1500 px**，Compression=LZW(5)、Photometric=RGB(2)、XResolution=600，**29,302 B**，墨迹占比 **0.3322**，2.5 s。
  - 脏值样例：`175 mm×120 mm` → **6.89×4.725 in、4134×2835 px**、PackBits、Gray，**186,572 B**，2.6 s。
  - PDF：MediaBox **3.5×2.5 in**（252×180 pt），实测到 **/FontFile2 内嵌字体**（DejaVuSans），0.03 s。
  - EPS：`120 mm×80 mm` → BoundingBox **4.7244×3.1496 in**，`%%DocumentFonts` 与 `/FontType` 齐，0.03 s。
  - 坏要求（无格式无文件名）：`status=blocked`、退出码 2，**`result.json` 与 `preflight.json` 仍然落盘**，`uncertainty` 写明原因。
- **两次运行产物 md5 逐字节一致**（4 个有效样例的图稿与 `preflight.json` 均相同）。
- **两条位图路径交叉验证**：Agg `raw` 快路径与"强制关闭 raw 改走 PNG 解码"的回退路径，产出 TIFF **逐字节相同**。
- **预检数字可反算**：`preflight.measured` 里每个值都能在产物里指到出处——例如 2100 px ÷ 600 ppi = 3.5 in 与要求的 3.5 in 对上；EPS 4.7244 in × 25.4 = 120.0 mm。

**已知限制（如实写）**

- 本机**没有 matplotlib 且装不上**，端到端用例由一个等价接口的替身 Figure 驱动（`_test/fake_mpl/`，只实现 `set_size_inches`/`findobj`/`savefig` 等本包真正调用的方法，并写出真实的 PNG/PDF/EPS 字节）。因此"真实 matplotlib 渲染出的图"这一层未在本机验证；内核与容器层已用真文件验证。
- **CMYK 矢量输出做不到**：matplotlib 的 PDF/EPS 后端只有 RGB，要求 CMYK 的 PDF/EPS 会如实判 `color_space=false` 并写 `uncertainty`，不伪造 CMYK 标记。CMYK 只有 TIFF 路径支持（Photometric=5）。
- **已栅格化 TIFF 的线宽无法回测**：`min_line_width` 在 TIFF 上判 `null`（像素里量不出描边宽度），只在 PDF/EPS 上给结论。
- **EPS 无 alpha 通道**：要求透明的 EPS 判 `null`。
- 要求 JSON 里出现别名表之外的键时，只能用默认值并在 `unused_keys` 里列出；此时报告是如实的，但不保证满足该键的意图。
