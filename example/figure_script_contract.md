# 案例作图脚本的接口（由平台提供，不由本包提供）

案例目录里会有一个 `.py`，暴露下列任一个函数，返回 matplotlib `Figure`：

```python
make_figure()   # 首选
make_fig() / build_figure() / create_figure() / figure()
```

`export_artwork.py` 用 `importlib` 按文件路径载入它（同目录兄弟模块可正常 import），
然后只调用返回对象的公开方法：`set_size_inches`、`findobj()` 上的
`set_fontfamily` / `get_linewidth` / `set_linewidth`、`patch.set_alpha`、
`savefig(path, format=...)`。不读取 Figure 内部结构，因此对其版本差异不敏感。

本包不复制、不改写、不重画案例脚本；图稿必须由它派生。
