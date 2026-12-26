# -*- coding: utf-8 -*-
"""把内嵌数据注入 HTML 模板，生成可双击直接打开的 index.html（零外部依赖）。"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
tpl = (ROOT / "tools" / "index.template.html").read_text(encoding="utf-8")
payload = (ROOT / "tools" / "_data_payload.json").read_text(encoding="utf-8")
marker = "/*__RISK_DATA__*/"
assert marker in tpl, "模板里找不到数据占位符"
out = tpl.replace(marker, "window.RISK_DATA = " + payload + ";")
(ROOT / "index.html").write_text(out, encoding="utf-8")
print("生成 index.html:", (ROOT / "index.html").stat().st_size, "bytes")
print("内嵌数据:", len(payload), "bytes")
