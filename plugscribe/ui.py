from __future__ import annotations

import html
import json
import secrets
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
    "discovered": "已发现", "waiting": "等待处理", "waiting_stable": "等待文件稳定",
    "importing": "正在导入", "imported": "已导入，等待转录", "transcribing": "正在转录",
    "exporting": "正在导出", "completed": "已完成", "no_speech": "未识别到有效语音", "failed": "失败，可重试",
}


def _device_info(source_dir: Path) -> dict[str, Any]:
    parts = source_dir.parts
    volume_name = parts[2] if len(parts) > 2 and parts[1] == "Volumes" else None
    volume_path = Path("/Volumes") / volume_name if volume_name else None
    capability_path = volume_path / "capability_02.xml" if volume_path else None
    model = manufacturer = None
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
        "connected": connected, "status": "已连接" if connected else "等待设备",
        "model": model or ("未知设备" if connected else None), "manufacturer": manufacturer,
        "volume": volume_name, "volume_path": str(volume_path) if volume_path else None,
        "source_dir": str(source_dir), "capability_path": str(capability_path) if capability_path else None,
    }


def _task_json(task: Any, *, include_preview: bool = False) -> dict[str, Any]:
    result: dict[str, Any] = {
        "id": task["id"], "filename": task["original_filename"], "source_path": task["source_path"],
        "source_size": task["source_size"], "source_mtime": task["source_mtime"],
        "discovered_at": task["discovered_at"], "imported_at": task["imported_at"],
        "started_at": task["started_at"], "completed_at": task["completed_at"],
        "duration_seconds": task["duration_seconds"], "stage": task["stage"],
        "stage_label": STAGE_LABELS.get(task["stage"], task["stage"]), "status": task["status"],
        "failed_stage": task["failed_stage"], "last_error": task["last_error"],
        "retry_count": task["retry_count"], "content_hash": task["content_hash"],
        "imported_path": task["imported_path"], "output_dir": task["output_dir"],
        "result_path": task["result_path"], "transcript_path": task["transcript_path"],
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
        return {"text": text[:1200], "text_chars": len(text), "segments": len(payload.get("segments") or []), "processing": payload.get("processing")}
    except (OSError, ValueError):
        return {"text": "", "segments": 0, "processing": None}


def _row_dict(row: Any) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def build_snapshot(config: Config, database: Database, *, runtime: dict[str, Any] | None = None) -> dict[str, Any]:
    generated_at = datetime.now().astimezone().isoformat(timespec="seconds")
    tasks = database.list_tasks(limit=200)
    files: list[dict[str, Any]] = []
    paths = list(iter_files(config.source_dir, config.extensions)) if config.source_dir.is_dir() else []
    for path in paths:
        try:
            metadata = source_metadata(path)
            task = database.task_for_source(metadata["source_path"], metadata["source_size"], metadata["source_mtime_ns"])
            observation = database.observation_for(metadata["source_path"])
            if task is not None:
                stage, stage_label, task_id = task["stage"], STAGE_LABELS.get(task["stage"], task["stage"]), task["id"]
            elif observation is not None:
                age = max(0.0, time.time() - observation["stable_since"])
                stage = "discovered" if age >= config.stable_window_seconds else "waiting_stable"
                stage_label, task_id = ("待导入" if stage == "discovered" else "等待文件稳定"), None
            else:
                stage, stage_label, task_id = "discovered", "已发现", None
            files.append({"name": path.name, "relative_path": str(path.relative_to(config.source_dir)), "path": str(path),
                          "size": metadata["source_size"], "modified": metadata["source_mtime"], "stage": stage,
                          "stage_label": stage_label, "task_id": task_id})
        except OSError:
            continue
    failed = sum(1 for task in tasks if task["status"] == "failed")
    active = sum(1 for task in tasks if task["status"] == "running" or task["stage"] == "imported")
    completed = sum(1 for task in tasks if task["stage"] in {"completed", "no_speech"})
    recent_completed_at = max(
        (str(task["completed_at"]) for task in tasks if task["completed_at"]),
        default=None,
    )
    current = next((_task_json(task) for task in tasks if task["status"] == "running"), None)
    if current and current["started_at"]:
        try:
            current["live_duration_seconds"] = round(max(0.0, (datetime.now().astimezone() - datetime.fromisoformat(current["started_at"])).total_seconds()), 1)
        except ValueError:
            current["live_duration_seconds"] = None
    latest_batch = _row_dict(database.latest_batch())
    if latest_batch:
        latest_batch["source_available"] = bool(latest_batch["source_available"])
        latest_batch["safe_eject"] = bool(
            latest_batch["source_available"]
            and not latest_batch["waiting_stable"]
            and not latest_batch["import_failed"]
        )
    return {
        "configured": True, "generated_at": generated_at, "device": _device_info(config.source_dir),
        "model": {"path": str(config.model_path), "available": config.model_path.is_file()},
        "output_dir": str(config.output_dir), "stable_window_seconds": config.stable_window_seconds,
        "runtime": runtime or {"dashboard_healthy": True, "worker_status": "unknown"},
        "scan": {"last_at": database.get_state("last_scan_at"), "last_message": database.get_state("last_scan_message"),
                 "started_at": database.get_state("scan_started_at")}, "recent_completed_at": recent_completed_at,
        "batch": latest_batch, "current_task": current,
        "settings": config.to_dict(),
        "summary": {"files": len(files), "tasks": len(tasks), "active": active, "failed": failed, "completed": completed},
        "files": files, "tasks": [_task_json(task) for task in tasks],
    }


PAGE = r'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>PlugScribe</title><style>
:root{--ink:#1f2a2a;--muted:#718080;--line:#dfe7e3;--paper:#f7faf8;--card:#fff;--green:#217a5a;--green-soft:#e7f4ed;--amber:#a66b17;--amber-soft:#fff4df;--red:#b54b47;--red-soft:#fff0ee}*{box-sizing:border-box}body{margin:0;color:var(--ink);background:var(--paper);font:14px/1.5 -apple-system,BlinkMacSystemFont,"SF Pro Text","PingFang SC",sans-serif}main{max-width:1200px;margin:0 auto;padding:28px 24px 50px}header{display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:18px}h1{margin:0 0 4px;font-size:28px;letter-spacing:-.04em}h2{margin:0;font-size:16px}.subtle,time{color:var(--muted)}button{border:1px solid var(--line);border-radius:8px;padding:8px 13px;background:var(--card);color:var(--ink);cursor:pointer;font:inherit}button:hover{border-color:#9bc7b0;background:var(--green-soft)}button.primary{background:var(--green);border-color:var(--green);color:#fff}.actions{display:flex;gap:8px;flex-wrap:wrap}.grid{display:grid;grid-template-columns:1.1fr .9fr;gap:16px}.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:18px;box-shadow:0 3px 12px #36594b0a}.device{display:flex;align-items:center;gap:14px}.dot{width:12px;height:12px;border-radius:50%;background:var(--red);box-shadow:0 0 0 5px var(--red-soft);flex:none}.dot.ok{background:var(--green);box-shadow:0 0 0 5px var(--green-soft)}.device strong{display:block;font-size:17px}.meta{margin-top:12px;display:grid;grid-template-columns:1fr 1fr;gap:10px;color:var(--muted);font-size:12px}.meta span{display:block;color:var(--ink);margin-top:2px;overflow-wrap:anywhere}.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-top:14px}.stat{padding:12px;border-radius:10px;background:#f5f8f6}.stat b{display:block;font-size:22px}.stat span{color:var(--muted);font-size:12px}section{margin-top:18px}.section-title{display:flex;justify-content:space-between;align-items:center;margin:0 0 9px}.table{overflow:auto;border:1px solid var(--line);border-radius:10px;background:var(--card)}table{width:100%;border-collapse:collapse;min-width:820px}th,td{padding:10px 12px;text-align:left;border-bottom:1px solid var(--line);vertical-align:top}th{color:var(--muted);font-size:12px;font-weight:500;background:#fbfcfb}tr:last-child td{border-bottom:0}tr.clickable{cursor:pointer}tr.clickable:hover{background:#f6fbf8}.name{font-weight:600}.path{max-width:330px;color:var(--muted);font-size:12px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.badge{display:inline-block;padding:3px 8px;border-radius:999px;background:#eef2f0;color:#52625d;font-size:12px;white-space:nowrap}.badge.green{background:var(--green-soft);color:var(--green)}.badge.amber{background:var(--amber-soft);color:var(--amber)}.badge.red{background:var(--red-soft);color:var(--red)}.empty{padding:30px;text-align:center;color:var(--muted)}#detail{display:none}#detail.visible{display:block}pre{white-space:pre-wrap;max-height:360px;overflow:auto;padding:14px;border-radius:9px;background:#f5f8f6;margin:12px 0 0;font:13px/1.7 ui-monospace,SFMono-Regular,Menlo,monospace}.error{color:var(--red);background:var(--red-soft);padding:10px 12px;border-radius:8px;margin-top:10px}.warning{color:var(--amber);background:var(--amber-soft);padding:10px 12px;border-radius:8px;margin-top:10px}.success{color:var(--green);background:var(--green-soft);padding:10px 12px;border-radius:8px;margin-top:10px}.health{display:flex;gap:14px;flex-wrap:wrap;color:var(--muted);font-size:12px}.health b{color:var(--ink)}.row-actions{display:flex;gap:5px;flex-wrap:wrap}.row-actions button{padding:5px 8px;font-size:12px}details{margin-top:18px}summary{cursor:pointer;font-weight:600}.form-grid{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:14px}.field label{display:block;color:var(--muted);font-size:12px;margin-bottom:4px}.field input{width:100%;padding:9px;border:1px solid var(--line);border-radius:8px;font:inherit}.checks{margin-top:12px}.check{padding:8px 10px;margin-top:6px;border-radius:8px;background:#f5f8f6}.check.ok{color:var(--green);background:var(--green-soft)}.check.warning{color:var(--amber);background:var(--amber-soft)}.check.error{color:var(--red);background:var(--red-soft)}#toast{position:fixed;right:18px;bottom:18px;max-width:360px;z-index:2}@media(max-width:760px){main{padding:20px 14px 40px}.grid,.form-grid{grid-template-columns:1fr}.stats{grid-template-columns:repeat(2,1fr)}header{display:block}header .actions{margin-top:12px}}
</style></head><body><main><header><div><h1>PlugScribe</h1><div class="subtle">本地录音处理状态</div></div><div class="actions"><button class="primary" id="scan">立即扫描</button><button id="retry-all">重试失败任务</button><button id="refresh">刷新</button></div></header><div id="connection"></div><div id="banner"></div><div class="grid"><div class="card" id="device-card"><div class="empty">正在读取设备状态…</div></div><div class="card"><h2>处理概览</h2><div class="stats" id="stats"></div><div class="health" id="health" style="margin-top:13px"></div></div></div><section><div class="section-title"><h2>录音文件</h2><span class="subtle">稳定窗口：<span id="stable"></span></span></div><div class="table" id="files"></div></section><section><div class="section-title"><h2>处理任务</h2><span class="subtle">点击查看转录结果</span></div><div class="table" id="tasks"></div></section><section id="detail"><div class="section-title"><h2 id="detail-title">转录结果</h2><button id="close-detail">关闭</button></div><div class="card" id="detail-body"></div></section><details><summary>设置</summary><div class="card"><div class="subtle">保存前会检查目录、FFmpeg、whisper-cli 和本地模型。应用不会上传或自动下载模型。</div><div class="form-grid"><div class="field"><label>录音来源目录</label><input id="source_dir"></div><div class="field"><label>输出目录</label><input id="output_dir"></div><div class="field"><label>本地模型路径</label><input id="model_path"></div><div class="field"><label>语言</label><input id="language"></div><div class="field"><label>扫描间隔（秒）</label><input id="scan_interval_seconds" type="number" min="1"></div><div class="field"><label>文件稳定窗口（秒）</label><input id="stable_window_seconds" type="number" min="0"></div></div><div class="actions" style="margin-top:14px"><button id="check-settings">运行预检</button><button class="primary" id="save-settings">保存设置</button></div><div class="checks" id="settings-checks"></div></div></details></main><div id="toast"></div><script>
const TOKEN='__PLUGSCRIBE_TOKEN__';const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));const size=b=>{const n=Number(b||0);if(n<1024)return n+' B';if(n<1048576)return(n/1024).toFixed(1)+' KB';if(n<1073741824)return(n/1048576).toFixed(1)+' MB';return(n/1073741824).toFixed(1)+' GB'};const badge=(label,stage)=>`<span class="badge ${stage==='completed'||stage==='no_speech'?'green':stage==='failed'?'red':stage==='transcribing'||stage==='importing'||stage==='exporting'?'amber':''}">${esc(label)}</span>`;const toast=m=>{document.querySelector('#toast').innerHTML=`<div class="success">${esc(m)}</div>`;setTimeout(()=>document.querySelector('#toast').innerHTML='',3200)};async function post(url,body={}){const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json','X-PlugScribe-Token':TOKEN},body:JSON.stringify(body)});let d={};try{d=await r.json()}catch{}if(!r.ok||d.accepted===false)throw Error(d.error||d.message||'操作失败');toast(d.message||'已提交');return d}
function disconnected(){document.querySelector('#connection').innerHTML='<div class="error">本地服务断开，正在重试；页面不会把旧状态当作实时状态。</div>';['#device-card','#stats','#files','#tasks','#health'].forEach(s=>document.querySelector(s).innerHTML='<div class="empty">等待本地服务恢复…</div>')}function render(data){document.querySelector('#connection').innerHTML='';const d=data.device;const b=data.batch;const safe=b?b.safe_eject:false;const import_status=!d.connected?'设备未连接':safe?'当前没有导入中的文件，可安全拔出':'正在确认导入状态';document.querySelector('#device-card').innerHTML=`<div class="device"><i class="dot ${d.connected?'ok':''}"></i><div><strong>${esc(d.connected?(d.manufacturer?d.manufacturer+' · '+d.model:d.model):'等待设备')}</strong><div class="subtle">${esc(d.status)} · ${esc(import_status)}</div></div></div><div class="meta"><div>挂载卷<span>${esc(d.volume||'—')}</span></div><div>来源目录<span>${esc(d.source_dir)}</span></div><div>模型<span>${esc(data.model.available?'已就绪':'未找到')}</span></div><div>输出目录<span>${esc(data.output_dir)}</span></div></div>`;const s=data.summary;document.querySelector('#stats').innerHTML=[['files','文件'],['active','处理中'],['completed','已完成'],['failed','失败']].map(([k,l])=>`<div class="stat"><b>${s[k]}</b><span>${l}</span></div>`).join('');const worker=data.runtime||{};document.querySelector('#health').innerHTML=`<span>服务 <b>正常</b></span><span>后台 worker <b>${esc(worker.worker_status||'未知')}</b></span><span>最近扫描 <b>${esc(data.scan.last_at||'尚未扫描')}</b></span>${data.current_task?`<span>当前任务 <b>${esc(data.current_task.filename)} · ${esc(data.current_task.started_at||'')}</b></span>`:''}`;document.querySelector('#stable').textContent=data.stable_window_seconds+' 秒';document.querySelector('#banner').innerHTML=data.model.available?'':'<div class="warning">未找到转录模型，扫描可以记录录音，但转录会失败。请在设置中补齐模型路径后重试。</div>';document.querySelector('#files').innerHTML=data.files.length?`<table><thead><tr><th>文件</th><th>大小</th><th>来源修改时间</th><th>状态</th></tr></thead><tbody>${data.files.map(f=>`<tr class="${f.task_id?'clickable':''}" ${f.task_id?`onclick="showTask('${f.task_id}')"`:''}><td><div class="name">${esc(f.name)}</div><div class="path">${esc(f.relative_path)}</div></td><td>${size(f.size)}</td><td>${esc(f.modified)}</td><td>${badge(f.stage_label,f.stage)}</td></tr>`).join('')}</tbody></table>`:'<div class="empty">来源目录中还没有支持的音频文件。</div>';document.querySelector('#tasks').innerHTML=data.tasks.length?`<table><thead><tr><th>录音</th><th>阶段</th><th>时间</th><th>错误 / 操作</th></tr></thead><tbody>${data.tasks.map(t=>`<tr class="clickable" onclick="showTask('${t.id}')"><td><div class="name">${esc(t.filename)}</div><div class="path">${esc(t.source_path)}</div></td><td>${badge(t.stage_label,t.stage)}<div class="subtle">${t.status==='running'?'开始于 '+esc(t.started_at||'—'):t.completed_at?'完成于 '+esc(t.completed_at):''}${t.duration_seconds!=null?' · '+Number(t.duration_seconds).toFixed(1)+' 秒':''}</div></td><td>${esc(t.imported_at||'—')}</td><td>${t.last_error?`<span class="error">${esc(t.last_error)}</span>`:'—'}<div class="subtle">重试 ${t.retry_count}</div><div class="row-actions">${t.markdown_path?`<button onclick="event.stopPropagation();openTask('${t.id}','markdown')">打开 Markdown</button>`:''}${t.output_dir?`<button onclick="event.stopPropagation();openTask('${t.id}','output')">打开目录</button>`:''}${t.status==='failed'?`<button onclick="event.stopPropagation();retryTask('${t.id}')">重试</button>`:''}</div></td></tr>`).join('')}</tbody></table>`:'<div class="empty">还没有处理任务。</div>';fillSettings(data.settings)}function fillSettings(s){if(!s)return;['source_dir','output_dir','model_path','language','scan_interval_seconds','stable_window_seconds'].forEach(k=>{const e=document.querySelector('#'+k);if(e)e.value=s[k]??''})}function settingsValues(){const s={};['source_dir','output_dir','model_path','language','scan_interval_seconds','stable_window_seconds'].forEach(k=>{const e=document.querySelector('#'+k);s[k]=e.type==='number'?Number(e.value):e.value});return s}function showChecks(result){document.querySelector('#settings-checks').innerHTML=(result.items||[]).map(i=>`<div class="check ${i.status}"><b>${esc(i.label)}</b>：${esc(i.message)}${i.next_step?`<div>${esc(i.next_step)}</div>`:''}</div>`).join('')}
async function refresh(){try{const r=await fetch('/api/status',{cache:'no-store'});if(!r.ok)throw Error('status');const d=await r.json();if(!d.configured){location.reload();return}render(d)}catch(e){disconnected()}}async function showTask(id){try{const r=await fetch('/api/task/'+encodeURIComponent(id),{cache:'no-store'});if(!r.ok)throw Error('task');const t=await r.json();const p=t.preview||{};document.querySelector('#detail').classList.add('visible');document.querySelector('#detail-title').textContent=t.filename;document.querySelector('#detail-body').innerHTML=`<div class="meta"><div>阶段<span>${esc(t.stage_label)}</span></div><div>时间段<span>${p.segments||0}</span></div><div>开始时间<span>${esc(t.started_at||'—')}</span></div><div>完成时间<span>${esc(t.completed_at||'—')}</span></div><div>原始文件<span>${esc(t.source_path)}</span></div><div>Markdown<span>${esc(t.markdown_path||'尚未生成')}</span></div></div>${t.last_error?`<div class="error">${esc(t.last_error)}</div>`:''}<pre>${esc(p.text||(t.stage==='no_speech'?'未识别到有效语音。':'暂时没有可预览的转录结果。'))}</pre>`;window.scrollTo({top:document.querySelector('#detail').offsetTop-16,behavior:'smooth'})}catch(e){disconnected()}}async function retryTask(id){try{await post('/api/actions/retry',{task_id:id})}catch(e){toast(e.message)}}async function openTask(id,kind){try{await post('/api/actions/open',{task_id:id,kind})}catch(e){toast(e.message)}}document.querySelector('#scan').addEventListener('click',()=>post('/api/actions/scan').catch(e=>toast(e.message)));document.querySelector('#retry-all').addEventListener('click',()=>post('/api/actions/retry').catch(e=>toast(e.message)));document.querySelector('#refresh').addEventListener('click',refresh);document.querySelector('#close-detail').addEventListener('click',()=>document.querySelector('#detail').classList.remove('visible'));document.querySelector('#check-settings').addEventListener('click',async()=>{try{showChecks(await (await fetch('/api/settings/preflight',{method:'POST',headers:{'Content-Type':'application/json','X-PlugScribe-Token':TOKEN},body:JSON.stringify(settingsValues())})).json())}catch(e){toast('预检失败')}});document.querySelector('#save-settings').addEventListener('click',async()=>{try{await post('/api/settings/save',settingsValues());setTimeout(()=>location.reload(),700)}catch(e){toast(e.message)}});refresh();setInterval(refresh,3000);
</script></body></html>'''


PAGE = PAGE.replace(
    '<summary>设置</summary>',
    '<summary>设置</summary><label style="display:block;margin-top:12px"><input id="login_start" type="checkbox"> 登录时启动 PlugScribe</label>',
)
PAGE = PAGE.replace(
    '<div class="form-grid"><div class="field"><label>录音来源目录</label>',
    '<div class="form-grid"><div class="field"><label>应用数据目录（由 PlugScribe 管理）</label><input id="app_data_dir" readonly></div><div class="field"><label>录音来源目录</label>',
)
PAGE = PAGE.replace(
    '</script></body></html>',
    '</script><script>const baseFillSettings=fillSettings;fillSettings=s=>{baseFillSettings(s);const e=document.querySelector("#login_start");if(e)e.checked=!!s.login_start};document.querySelector("#login_start").addEventListener("change",async e=>{try{await post("/api/settings/login-start",{enabled:e.target.checked})}catch(error){e.target.checked=!e.target.checked;toast(error.message)}});</script></body></html>',
)
PAGE = PAGE.replace(
    "· ${esc(data.current_task.started_at||'')}",
    "· ${esc(data.current_task.started_at||'')} · ${Number(data.current_task.live_duration_seconds||0).toFixed(1)} 秒",
)
PAGE = PAGE.replace(
    "<span>最近扫描 <b>${esc(data.scan.last_at||'尚未扫描')}</b></span>",
    "<span>登录启动 <b>${esc(worker.login_start_enabled?'已开启':worker.login_start_error?'失败':'未开启')}</b></span><span>最近完成 <b>${esc(data.recent_completed_at||'尚未完成')}</b></span><span>最近扫描 <b>${esc(data.scan.last_at||'尚未扫描')}</b></span>",
)
PAGE = PAGE.replace("本地服务断开，正在重试", "与本地服务断开，正在重试")
PAGE = PAGE.replace(
    "async function refresh(){try{const r=await fetch('/api/status',{cache:'no-store'});if(!r.ok)throw Error('status');const d=await r.json();if(!d.configured){location.reload();return}render(d)}catch(e){disconnected()}}",
    "let hashTaskShown=false;async function refresh(){try{const r=await fetch('/api/status',{cache:'no-store'});if(!r.ok)throw Error('status');const d=await r.json();if(!d.configured){location.reload();return}render(d);if(!hashTaskShown&&location.hash.startsWith('#task-')){hashTaskShown=true;showTask(location.hash.slice(6))}}catch(e){disconnected()}}",
)
PAGE = PAGE.replace(
    "document.querySelector('#banner').innerHTML=data.model.available?'':'<div class=\"warning\">未找到转录模型，扫描可以记录录音，但转录会失败。请在设置中补齐模型路径后重试。</div>';",
    "document.querySelector('#banner').innerHTML=(data.model.available?'':'<div class=\"warning\">未找到转录模型，扫描可以记录录音，但转录会失败。请在设置中补齐模型路径后重试。 <button type=\"button\" onclick=\"document.querySelector(&quot;details&quot;).open=true\">打开设置</button></div>')+(worker.login_start_error?'<div class=\"error\">登录启动上次加载失败：'+esc(worker.login_start_error)+'</div>':'');",
)
PAGE = PAGE.replace('<input id="source_dir">', '<div class="actions"><input id="source_dir"><button type="button" data-choose="source_dir">选择</button></div>')
PAGE = PAGE.replace('<input id="output_dir">', '<div class="actions"><input id="output_dir"><button type="button" data-choose="output_dir">选择</button></div>')
PAGE = PAGE.replace('<input id="model_path">', '<div class="actions"><input id="model_path"><button type="button" data-choose="model_path">选择文件</button></div>')
PAGE = PAGE.replace(
    "['source_dir','output_dir','model_path','language','scan_interval_seconds','stable_window_seconds']",
    "['app_data_dir','source_dir','output_dir','model_path','language','scan_interval_seconds','stable_window_seconds']",
    1,
)
PAGE = PAGE.replace(
    '</body></html>',
    '<script>document.querySelectorAll("[data-choose]").forEach(b=>b.addEventListener("click",async()=>{try{const d=await post("/api/settings/choose",{kind:b.dataset.choose});if(d.path)document.querySelector("#"+b.dataset.choose).value=d.path}catch(e){toast(e.message)}}));</script></body></html>',
)


SETUP_PAGE = r'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>设置 PlugScribe</title><style>
body{margin:0;background:#f7faf8;color:#1f2a2a;font:14px/1.5 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif}main{max-width:760px;margin:7vh auto;padding:0 20px}.card{background:white;border:1px solid #dfe7e3;border-radius:14px;padding:24px;box-shadow:0 3px 12px #36594b0a}h1{margin:0 0 5px;font-size:28px}.subtle{color:#718080}.form{display:grid;gap:13px;margin-top:22px}.field label{display:block;color:#718080;font-size:12px;margin-bottom:4px}.field input{width:100%;padding:10px;border:1px solid #dfe7e3;border-radius:8px;font:inherit;box-sizing:border-box}.actions{display:flex;gap:8px;margin-top:16px}button{border:1px solid #dfe7e3;border-radius:8px;padding:9px 14px;background:white;color:#1f2a2a;cursor:pointer;font:inherit}button.primary{background:#217a5a;color:white;border-color:#217a5a}.checks{margin-top:16px}.check{padding:9px 11px;margin-top:7px;border-radius:8px;background:#f1f5f2}.check.ok{color:#217a5a;background:#e7f4ed}.check.warning{color:#a66b17;background:#fff4df}.check.error{color:#b54b47;background:#fff0ee}.error{color:#b54b47;background:#fff0ee;padding:10px;border-radius:8px;margin-top:15px}.notice{color:#a66b17;background:#fff4df;padding:10px;border-radius:8px;margin-top:15px}</style></head><body><main><div class="card"><h1>开始使用 PlugScribe</h1><div class="subtle">插上录音设备后，PlugScribe 会等待文件稳定、导入本地并生成 Markdown。</div><div class="notice">首次保存后，来源目录中已有的 WAV、MP3、M4A 会进入首轮扫描。请确认目录内容符合预期；原始录音不会被删除。</div><div id="config-error" class="error" style="display:none"></div><div class="form"><div class="field"><label>录音来源目录（设备的录音文件夹）</label><input id="source_dir" placeholder="例如 /Volumes/IC RECORDER/RECORD"></div><div class="field"><label>输出目录</label><input id="output_dir" placeholder="例如 ~/Documents/PlugScribe"></div><div class="field"><label>本地模型路径</label><input id="model_path" placeholder="例如 ~/Models/ggml-large-v3-turbo.bin"></div><div class="field"><label>语言</label><input id="language" value="zh"></div><div class="field"><label>扫描间隔（秒）</label><input id="scan_interval_seconds" type="number" value="10" min="1"></div><div class="field"><label>文件稳定窗口（秒）</label><input id="stable_window_seconds" type="number" value="5" min="0"></div></div><div class="actions"><button id="preflight">运行预检</button><button class="primary" id="save">保存并启动</button></div><div class="checks" id="checks"></div></div></main><script>
const TOKEN='__PLUGSCRIBE_TOKEN__';const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));const values=()=>{const d={};['source_dir','output_dir','model_path','language','scan_interval_seconds','stable_window_seconds'].forEach(k=>{const e=document.querySelector('#'+k);d[k]=e.type==='number'?Number(e.value):e.value});return d};const checks=r=>{document.querySelector('#checks').innerHTML=(r.items||[]).map(i=>`<div class="check ${i.status}"><b>${esc(i.label)}</b>：${esc(i.message)}${i.next_step?`<div>${esc(i.next_step)}</div>`:''}</div>`).join('')};async function preflight(){const r=await fetch('/api/setup/preflight',{method:'POST',headers:{'Content-Type':'application/json','X-PlugScribe-Token':TOKEN},body:JSON.stringify(values())});const d=await r.json();checks(d);return d}document.querySelector('#preflight').addEventListener('click',()=>preflight());document.querySelector('#save').addEventListener('click',async()=>{const p=await preflight();if(!p.ok)return;const r=await fetch('/api/setup/save',{method:'POST',headers:{'Content-Type':'application/json','X-PlugScribe-Token':TOKEN},body:JSON.stringify(values())});const d=await r.json();if(!r.ok||!d.accepted){checks(d.preflight||d);return}document.querySelector('#checks').innerHTML='<div class="check ok">设置已保存，正在启动后台处理。</div>';setTimeout(()=>location.reload(),700)});
</script></body></html>'''


SETUP_PAGE = SETUP_PAGE.replace('<input id="source_dir" placeholder="例如 /Volumes/IC RECORDER/RECORD">', '<div style="display:flex;gap:8px"><input id="source_dir" placeholder="例如 /Volumes/IC RECORDER/RECORD"><button type="button" data-choose="source_dir">选择</button></div>')
SETUP_PAGE = SETUP_PAGE.replace('<input id="output_dir" placeholder="例如 ~/Documents/PlugScribe">', '<div style="display:flex;gap:8px"><input id="output_dir" placeholder="例如 ~/Documents/PlugScribe"><button type="button" data-choose="output_dir">选择</button></div>')
SETUP_PAGE = SETUP_PAGE.replace('<input id="model_path" placeholder="例如 ~/Models/ggml-large-v3-turbo.bin">', '<div style="display:flex;gap:8px"><input id="model_path" placeholder="例如 ~/Models/ggml-large-v3-turbo.bin"><button type="button" data-choose="model_path">选择文件</button></div>')
SETUP_PAGE = SETUP_PAGE.replace(
    '</body></html>',
    '<script>document.querySelectorAll("[data-choose]").forEach(b=>b.addEventListener("click",async()=>{const r=await fetch("/api/setup/choose",{method:"POST",headers:{"Content-Type":"application/json","X-PlugScribe-Token":TOKEN},body:JSON.stringify({kind:b.dataset.choose})});const d=await r.json();if(d.path)document.querySelector("#"+b.dataset.choose).value=d.path;else checks({items:[{status:"warning",label:d.message||"未选择目录",message:d.error||""}]})}));</script></body></html>',
)


def _markdown_for_task(task: Any) -> str:
    if not task["markdown_path"]:
        return ""
    try:
        return Path(task["markdown_path"]).read_text(encoding="utf-8")
    except OSError:
        return ""


def _render(template: str, token: str) -> str:
    return template.replace("__PLUGSCRIBE_TOKEN__", token)


def make_handler(service: Any):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, body: str | bytes, content_type: str, status: int = 200) -> None:
            data = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _json(self, value: Any, status: int = 200) -> None:
            self._send(json.dumps(value, ensure_ascii=False), "application/json; charset=utf-8", status)

        def _write_allowed(self) -> bool:
            port = self.server.server_port
            if self.headers.get("Host") not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
                return False
            origin = self.headers.get("Origin")
            if origin and origin not in {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}:
                return False
            return self.headers.get("X-PlugScribe-Token") == self.server.plugscribe_token

        def _body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            if length > 1024 * 1024:
                raise ValueError("请求过大")
            value = json.loads(self.rfile.read(length).decode("utf-8") if length else "{}")
            if not isinstance(value, dict):
                raise ValueError("请求必须是 JSON 对象")
            return value

        def do_GET(self) -> None:  # noqa: N802
            path = unquote(urlparse(self.path).path)
            if path == "/":
                template = PAGE if service.configured else SETUP_PAGE
                if not service.configured and getattr(service, "config_error", None):
                    message = html.escape(str(service.config_error))
                    template = template.replace('<div id="config-error" class="error" style="display:none"></div>', f'<div id="config-error" class="error">配置需要修正：{message}</div>')
                self._send(_render(template, self.server.plugscribe_token), "text/html; charset=utf-8")
                return
            if path == "/api/status":
                self._json(service.snapshot())
                return
            if path.startswith("/api/action/"):
                action = service.action(path.removeprefix("/api/action/"))
                self._json(action or {"error": "找不到操作"}, HTTPStatus.OK if action else HTTPStatus.NOT_FOUND)
                return
            if path.startswith("/api/task/"):
                task_id = path.removeprefix("/api/task/").removesuffix("/markdown")
                database = service.database
                task = database.task_by_id(task_id) if database else None
                if task is None:
                    self._json({"error": "找不到任务"}, HTTPStatus.NOT_FOUND)
                    return
                if path.endswith("/markdown"):
                    self._send(_markdown_for_task(task), "text/plain; charset=utf-8")
                else:
                    self._json(_task_json(task, include_preview=True))
                return
            self._send("Not found", "text/plain; charset=utf-8", HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:  # noqa: N802
            if not self._write_allowed():
                self._json({"accepted": False, "action_id": None, "task_id": None, "message": "拒绝写操作",
                            "error": "仅允许来自本地 PlugScribe 页面且带有效令牌的请求"}, HTTPStatus.FORBIDDEN)
                return
            path = unquote(urlparse(self.path).path)
            try:
                values = self._body()
                if path in {"/api/setup/preflight", "/api/settings/preflight"}:
                    self._json(service.preflight(values, preserve_existing=path == "/api/settings/preflight"))
                elif path in {"/api/setup/choose", "/api/settings/choose"}:
                    self._json(service.choose_path(str(values.get("kind") or "")))
                elif path in {"/api/setup/save", "/api/settings/save"}:
                    result = service.save_configuration(values, preserve_existing=path == "/api/settings/save")
                    self._json(result, HTTPStatus.OK if result.get("accepted") else HTTPStatus.BAD_REQUEST)
                elif path == "/api/actions/scan":
                    self._json(service.enqueue("scan"))
                elif path == "/api/actions/retry":
                    self._json(service.enqueue("retry", task_id=values.get("task_id") or None))
                elif path == "/api/actions/open":
                    kind = values.get("kind")
                    if kind not in {"markdown", "output"} or not isinstance(values.get("task_id"), str):
                        raise ValueError("打开操作参数无效")
                    result = service.open_task_path(values["task_id"], kind)
                    self._json(result, HTTPStatus.OK if result.get("accepted") else HTTPStatus.BAD_REQUEST)
                elif path == "/api/settings/login-start":
                    if not isinstance(values.get("enabled"), bool):
                        raise ValueError("登录启动开关参数无效")
                    self._json(service.login_start(values["enabled"]))
                else:
                    self._json({"accepted": False, "action_id": None, "task_id": None, "message": "找不到操作", "error": "不支持的接口"}, HTTPStatus.NOT_FOUND)
            except (ValueError, TypeError, OSError, json.JSONDecodeError) as error:
                self._json({"accepted": False, "action_id": None, "task_id": None, "message": "请求无效", "error": str(error)}, HTTPStatus.BAD_REQUEST)

        def log_message(self, format: str, *args: Any) -> None:
            return

    return Handler


def create_server(service: Any, *, host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), make_handler(service))
    server.plugscribe_token = secrets.token_urlsafe(24)
    return server


def serve(config: Config, *, config_path: str | Path = "config.json", host: str = "127.0.0.1", port: int = 8765, open_browser: bool = False) -> None:
    from .app import AppService

    service = AppService(config_path, initial_config=config)
    server = create_server(service, host=host, port=port)
    service.set_dashboard_url(f"http://{host}:{server.server_port}/")
    service.start()
    url = f"http://{host}:{server.server_port}/"
    print(f"PlugScribe 界面：{url}")
    if open_browser:
        threading.Timer(0.2, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    finally:
        server.server_close()
        service.stop()
