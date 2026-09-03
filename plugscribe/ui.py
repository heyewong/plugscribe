from __future__ import annotations

import json
import threading
import time
import webbrowser
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse
from xml.etree import ElementTree

from .config import Config
from .db import Database
from .util import iter_files, source_metadata


STAGE_LABELS = {
    "discovered": "已发现",
    "waiting": "等待处理",
    "importing": "正在导入",
    "imported": "已导入，等待转录",
    "transcribing": "正在转录",
    "exporting": "正在导出",
    "completed": "已完成",
    "no_speech": "未识别到有效语音",
    "failed": "失败，可重试",
}


def _device_info(source_dir: Path) -> dict[str, Any]:
    parts = source_dir.parts
    volume_name = parts[2] if len(parts) > 2 and parts[1] == "Volumes" else None
    volume_path = Path("/Volumes") / volume_name if volume_name else None
    capability_path = volume_path / "capability_02.xml" if volume_path else None
    model = None
    manufacturer = None
    if capability_path and capability_path.is_file():
        try:
            root = ElementTree.parse(capability_path).getroot()
            for element in root.iter():
                tag = element.tag.rsplit("}", 1)[-1]
                if tag == "Model" and element.text:
                    model = element.text.strip()
                elif tag == "Manufacturer" and element.text:
                    manufacturer = element.text.strip()
        except (OSError, ElementTree.ParseError):
            pass
    connected = source_dir.is_dir()
    return {
        "connected": connected,
        "status": "已连接" if connected else "等待设备",
        "model": model or ("未知设备" if connected else None),
        "manufacturer": manufacturer,
        "volume": volume_name,
        "volume_path": str(volume_path) if volume_path else None,
        "source_dir": str(source_dir),
        "capability_path": str(capability_path) if capability_path else None,
    }


def _task_json(task: Any, *, include_preview: bool = False) -> dict[str, Any]:
    result: dict[str, Any] = {
        "id": task["id"],
        "filename": task["original_filename"],
        "source_path": task["source_path"],
        "source_size": task["source_size"],
        "source_mtime": task["source_mtime"],
        "discovered_at": task["discovered_at"],
        "imported_at": task["imported_at"],
        "stage": task["stage"],
        "stage_label": STAGE_LABELS.get(task["stage"], task["stage"]),
        "status": task["status"],
        "failed_stage": task["failed_stage"],
        "last_error": task["last_error"],
        "retry_count": task["retry_count"],
        "content_hash": task["content_hash"],
        "imported_path": task["imported_path"],
        "output_dir": task["output_dir"],
        "result_path": task["result_path"],
        "transcript_path": task["transcript_path"],
        "markdown_path": task["markdown_path"],
    }
    if include_preview:
        result["preview"] = _read_transcript_preview(task)
    return result


def _read_transcript_preview(task: Any) -> dict[str, Any]:
    if not task["result_path"]:
        return {"text": "", "segments": 0, "processing": None}
    try:
        with Path(task["result_path"]).open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
        text = str(payload.get("text") or "")
        return {
            "text": text[:1200],
            "text_chars": len(text),
            "segments": len(payload.get("segments") or []),
            "processing": payload.get("processing"),
        }
    except (OSError, ValueError):
        return {"text": "", "segments": 0, "processing": None}


def build_snapshot(config: Config, database: Database) -> dict[str, Any]:
    generated_at = datetime.now().astimezone().isoformat(timespec="seconds")
    tasks = database.list_tasks(limit=200)
    files: list[dict[str, Any]] = []
    paths = list(iter_files(config.source_dir, config.extensions)) if config.source_dir.is_dir() else []
    for path in paths:
        try:
            metadata = source_metadata(path)
            task = database.task_for_source(
                metadata["source_path"], metadata["source_size"], metadata["source_mtime_ns"]
            )
            observation = database.observation_for(metadata["source_path"])
            if task is not None:
                stage = task["stage"]
                stage_label = STAGE_LABELS.get(stage, stage)
                task_id = task["id"]
            elif observation is not None:
                age = max(0.0, time.time() - observation["stable_since"])
                stage = "discovered" if age >= config.stable_window_seconds else "waiting_stable"
                stage_label = "待导入" if stage == "discovered" else "等待文件稳定"
                task_id = None
            else:
                stage = "discovered"
                stage_label = "已发现"
                task_id = None
            files.append(
                {
                    "name": path.name,
                    "relative_path": str(path.relative_to(config.source_dir)),
                    "path": str(path),
                    "size": metadata["source_size"],
                    "modified": metadata["source_mtime"],
                    "stage": stage,
                    "stage_label": stage_label,
                    "task_id": task_id,
                }
            )
        except OSError:
            continue
    failed = sum(1 for task in tasks if task["status"] == "failed")
    active = sum(1 for task in tasks if task["status"] == "running")
    completed = sum(1 for task in tasks if task["stage"] in {"completed", "no_speech"})
    return {
        "generated_at": generated_at,
        "device": _device_info(config.source_dir),
        "model": {"path": str(config.model_path), "available": config.model_path.is_file()},
        "output_dir": str(config.output_dir),
        "stable_window_seconds": config.stable_window_seconds,
        "summary": {
            "files": len(files),
            "tasks": len(tasks),
            "active": active,
            "failed": failed,
            "completed": completed,
        },
        "files": files,
        "tasks": [_task_json(task) for task in tasks],
    }


PAGE = r'''<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>PlugScribe</title>
<style>
:root{--ink:#1f2a2a;--muted:#718080;--line:#dfe7e3;--paper:#f7faf8;--card:#fff;--green:#217a5a;--green-soft:#e7f4ed;--amber:#a66b17;--amber-soft:#fff4df;--red:#b54b47;--red-soft:#fff0ee}
*{box-sizing:border-box}body{margin:0;color:var(--ink);background:var(--paper);font:14px/1.5 -apple-system,BlinkMacSystemFont,"SF Pro Text","PingFang SC",sans-serif}
main{max-width:1180px;margin:0 auto;padding:30px 28px 50px}header{display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:24px}h1{margin:0 0 4px;font-size:28px;letter-spacing:-.04em}h2{margin:0;font-size:16px}.subtle,time{color:var(--muted)}
button{border:1px solid var(--line);border-radius:8px;padding:8px 13px;background:var(--card);color:var(--ink);cursor:pointer;font:inherit}button:hover{border-color:#9bc7b0;background:var(--green-soft)}
.grid{display:grid;grid-template-columns:1.1fr .9fr;gap:16px}.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:18px;box-shadow:0 3px 12px #36594b0a}.device{display:flex;align-items:center;gap:14px}.dot{width:12px;height:12px;border-radius:50%;background:var(--red);box-shadow:0 0 0 5px var(--red-soft);flex:none}.dot.ok{background:var(--green);box-shadow:0 0 0 5px var(--green-soft)}
.device strong{display:block;font-size:17px}.meta{margin-top:12px;display:grid;grid-template-columns:1fr 1fr;gap:10px;color:var(--muted);font-size:12px}.meta span{display:block;color:var(--ink);margin-top:2px;overflow-wrap:anywhere}.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-top:16px}.stat{padding:12px;border-radius:10px;background:#f5f8f6}.stat b{display:block;font-size:22px}.stat span{color:var(--muted);font-size:12px}
section{margin-top:18px}.section-title{display:flex;justify-content:space-between;align-items:center;margin:0 0 9px}.table{overflow:auto;border:1px solid var(--line);border-radius:10px;background:var(--card)}table{width:100%;border-collapse:collapse;min-width:720px}th,td{padding:11px 13px;text-align:left;border-bottom:1px solid var(--line);vertical-align:top}th{color:var(--muted);font-size:12px;font-weight:500;background:#fbfcfb}tr:last-child td{border-bottom:0}tr.clickable{cursor:pointer}tr.clickable:hover{background:#f6fbf8}.name{font-weight:600}.path{max-width:360px;color:var(--muted);font-size:12px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.badge{display:inline-block;padding:3px 8px;border-radius:999px;background:#eef2f0;color:#52625d;font-size:12px;white-space:nowrap}.badge.green{background:var(--green-soft);color:var(--green)}.badge.amber{background:var(--amber-soft);color:var(--amber)}.badge.red{background:var(--red-soft);color:var(--red)}.empty{padding:30px;text-align:center;color:var(--muted)}#detail{display:none}#detail.visible{display:block}pre{white-space:pre-wrap;max-height:360px;overflow:auto;padding:14px;border-radius:9px;background:#f5f8f6;margin:12px 0 0;font:13px/1.7 ui-monospace,SFMono-Regular,Menlo,monospace}.error{color:var(--red);background:var(--red-soft);padding:10px 12px;border-radius:8px;margin-top:10px}
@media(max-width:760px){main{padding:20px 14px 40px}.grid{grid-template-columns:1fr}.stats{grid-template-columns:repeat(2,1fr)}header{display:block}header button{margin-top:12px}}
</style></head>
<body><main>
<header><div><h1>PlugScribe</h1><div class="subtle">本地录音处理状态</div></div><button id="refresh">立即刷新</button></header>
<div class="grid"><div class="card" id="device-card"><div class="empty">正在读取设备状态…</div></div><div class="card"><h2>处理概览</h2><div class="stats" id="stats"></div><div class="subtle" id="updated" style="margin-top:12px"></div></div></div>
<section><div class="section-title"><h2>录音文件</h2><span class="subtle">稳定窗口：<span id="stable"></span></span></div><div class="table" id="files"></div></section>
<section><div class="section-title"><h2>处理任务</h2><span class="subtle">点击查看结果</span></div><div class="table" id="tasks"></div></section>
<section id="detail"><div class="section-title"><h2 id="detail-title">转录结果</h2><button id="close-detail">关闭</button></div><div class="card" id="detail-body"></div></section>
</main><script>
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const size=b=>{const n=Number(b||0);if(n<1024)return n+' B';if(n<1048576)return(n/1024).toFixed(1)+' KB';if(n<1073741824)return(n/1048576).toFixed(1)+' MB';return(n/1073741824).toFixed(1)+' GB'};
const badge=(label,stage)=>`<span class="badge ${stage==='completed'||stage==='no_speech'?'green':stage==='failed'?'red':stage==='transcribing'||stage==='importing'||stage==='exporting'?'amber':''}">${esc(label)}</span>`;
function render(data){const d=data.device;document.querySelector('#device-card').innerHTML=`<div class="device"><i class="dot ${d.connected?'ok':''}"></i><div><strong>${esc(d.connected?(d.manufacturer?d.manufacturer+' · '+d.model:d.model):'等待设备')}</strong><div class="subtle">${esc(d.status)}</div></div></div><div class="meta"><div>挂载卷<span>${esc(d.volume||'—')}</span></div><div>来源目录<span>${esc(d.source_dir)}</span></div><div>模型<span>${esc(data.model.available?'已就绪':'未找到')}</span></div><div>输出目录<span>${esc(data.output_dir)}</span></div></div>`;const s=data.summary;document.querySelector('#stats').innerHTML=[['files','文件'],['active','处理中'],['completed','已完成'],['failed','失败']].map(([k,l])=>`<div class="stat"><b>${s[k]}</b><span>${l}</span></div>`).join('');document.querySelector('#updated').textContent='最后刷新：'+data.generated_at;document.querySelector('#stable').textContent=data.stable_window_seconds+' 秒';document.querySelector('#files').innerHTML=data.files.length?`<table><thead><tr><th>文件</th><th>大小</th><th>来源修改时间</th><th>状态</th></tr></thead><tbody>${data.files.map(f=>`<tr class="${f.task_id?'clickable':''}" ${f.task_id?`onclick="showTask('${f.task_id}')"`:''}><td><div class="name">${esc(f.name)}</div><div class="path">${esc(f.relative_path)}</div></td><td>${size(f.size)}</td><td>${esc(f.modified)}</td><td>${badge(f.stage_label,f.stage)}</td></tr>`).join('')}</tbody></table>`:'<div class="empty">来源目录中还没有支持的音频文件。</div>';document.querySelector('#tasks').innerHTML=data.tasks.length?`<table><thead><tr><th>录音</th><th>阶段</th><th>导入时间</th><th>错误 / 重试</th></tr></thead><tbody>${data.tasks.map(t=>`<tr class="clickable" onclick="showTask('${t.id}')"><td><div class="name">${esc(t.filename)}</div><div class="path">${esc(t.source_path)}</div></td><td>${badge(t.stage_label,t.stage)}</td><td>${esc(t.imported_at||'—')}</td><td>${t.last_error?`<span class="error">${esc(t.last_error)}</span>`:'—'}<div class="subtle">重试 ${t.retry_count}</div></td></tr>`).join('')}</tbody></table>`:'<div class="empty">还没有处理任务。</div>'}
async function refresh(){const r=await fetch('/api/status',{cache:'no-store'});render(await r.json())}async function showTask(id){const r=await fetch('/api/task/'+encodeURIComponent(id),{cache:'no-store'});const t=await r.json();document.querySelector('#detail').classList.add('visible');document.querySelector('#detail-title').textContent=t.filename;const p=t.preview||{};document.querySelector('#detail-body').innerHTML=`<div class="meta"><div>阶段<span>${esc(t.stage_label)}</span></div><div>时间段<span>${p.segments||0}</span></div><div>原始文件<span>${esc(t.source_path)}</span></div><div>Markdown<span>${esc(t.markdown_path||'尚未生成')}</span></div></div>${t.last_error?`<div class="error">${esc(t.last_error)}</div>`:''}<pre>${esc(p.text||(t.stage==='no_speech'?'未识别到有效语音。':'暂时没有可预览的转录结果。'))}</pre>`;window.scrollTo({top:document.querySelector('#detail').offsetTop-16,behavior:'smooth'})}document.querySelector('#refresh').addEventListener('click',refresh);document.querySelector('#close-detail').addEventListener('click',()=>document.querySelector('#detail').classList.remove('visible'));refresh();setInterval(refresh,3000);
</script></body></html>'''


def _markdown_for_task(task: Any) -> str:
    if not task["markdown_path"]:
        return ""
    try:
        return Path(task["markdown_path"]).read_text(encoding="utf-8")
    except OSError:
        return ""


def make_handler(config: Config, database: Database):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, body: str | bytes, content_type: str, status: int = 200) -> None:
            data = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802
            path = unquote(urlparse(self.path).path)
            if path == "/":
                self._send(PAGE, "text/html; charset=utf-8")
                return
            if path == "/api/status":
                self._send(json.dumps(build_snapshot(config, database), ensure_ascii=False), "application/json; charset=utf-8")
                return
            if path.startswith("/api/task/"):
                task_id = path.removeprefix("/api/task/").removesuffix("/markdown")
                task = database.task_by_id(task_id)
                if task is None:
                    self._send(json.dumps({"error": "找不到任务"}, ensure_ascii=False), "application/json; charset=utf-8", HTTPStatus.NOT_FOUND)
                    return
                if path.endswith("/markdown"):
                    self._send(_markdown_for_task(task), "text/plain; charset=utf-8")
                    return
                self._send(json.dumps(_task_json(task, include_preview=True), ensure_ascii=False), "application/json; charset=utf-8")
                return
            self._send("Not found", "text/plain; charset=utf-8", HTTPStatus.NOT_FOUND)

        def log_message(self, format: str, *args: Any) -> None:
            return

    return Handler


def serve(config: Config, *, host: str = "127.0.0.1", port: int = 8765, open_browser: bool = False) -> None:
    database = Database(config.app_data_dir / "plugscribe.sqlite3")
    server = ThreadingHTTPServer((host, port), make_handler(config, database))
    url = f"http://{host}:{server.server_port}/"
    print(f"PlugScribe 界面：{url}")
    print("界面只读取状态；后台转录请另行运行 plugscribe run。按 Ctrl-C 停止。")
    if open_browser:
        threading.Timer(0.2, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    finally:
        server.server_close()
