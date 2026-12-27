from __future__ import annotations

import html
import json
import mimetypes
import secrets
import threading
import time
import webbrowser
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from .config import Config
from .db import Database
from .device import device_info as _device_info
from .recordings import RecordingService, _audio_duration
from .references import (
    format_time_anchor,
    format_recording_permalink,
    format_recording_ref,
    is_valid_library_id,
    is_valid_recording_key,
    parse_time_anchor,
)
from .util import iter_files, source_metadata


STATIC_DIR = Path(__file__).with_name("static")
# Brand assets served from the root of the built frontend. This is an explicit
# allow list rather than a mapping of whatever happens to sit in the build
# output, and the content types are pinned because WebView2 refuses an SVG
# served with a generic type.
ROOT_STATIC_ASSETS = {
    "/favicon.ico": "image/x-icon",
    "/favicon.svg": "image/svg+xml",
    "/apple-touch-icon.png": "image/png",
    "/PlugScribe-180.png": "image/png",
    "/PlugScribe-192.png": "image/png",
    "/PlugScribe-512.png": "image/png",
}


STAGE_LABELS = {
    "discovered": "已发现", "waiting": "等待处理", "waiting_stable": "等待文件稳定",
    "importing": "正在导入", "imported": "已导入，等待转录", "transcribing": "正在转录",
    "exporting": "正在导出", "completed": "已完成", "no_speech": "未识别到有效语音", "failed": "失败，可重试",
}


def _recording_ref_fields(library_id: str | None, content_hash: str) -> dict[str, Any]:
    try:
        return {
            "recording_key": content_hash,
            "ref": format_recording_ref(library_id, content_hash) if library_id else None,
            "permalink": format_recording_permalink(library_id, content_hash) if library_id else None,
        }
    except ValueError:
        return {"recording_key": content_hash, "ref": None, "permalink": None}


def _recording_anchor_suffix(raw_query: str, duration_seconds: float | None = None) -> str:
    """Whitelist and canonicalise ?t= / ?end= values for the workbench hash."""
    query = parse_qs(raw_query, keep_blank_values=True)
    try:
        start = parse_time_anchor(query.get("t", [None])[0])
    except ValueError:
        start = None
    # Unknown duration cannot prove a time is in range: ignore the anchor.
    if start is None or duration_seconds is None or start > float(duration_seconds):
        return ""
    try:
        end = parse_time_anchor(query.get("end", [None])[0])
    except ValueError:
        end = None
    if end is not None and (end <= start or end > float(duration_seconds)):
        end = None
    suffix = f"&t={format_time_anchor(start)}"
    if end is not None:
        suffix += f"&end={format_time_anchor(end)}"
    return suffix


def _task_json(task: Any, *, include_preview: bool = False, library_id: str | None = None) -> dict[str, Any]:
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
        "markdown_path": task["markdown_path"], "txt_path": task["txt_path"], "srt_path": task["srt_path"],
    }
    result.update(_recording_ref_fields(library_id, str(task["content_hash"] or "")))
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
    library_id = database.get_state("library_id")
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
    current = next((_task_json(task, library_id=library_id) for task in tasks if task["status"] == "running"), None)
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
    model_label = "本机 Whisper"
    if config.transcription_provider == "minimax":
        model_label = (
            "私有 stt-hub（WhisperX）"
            if config.minimax_endpoint_profile == "stt-hub"
            else "MiniMax 官方 API"
        )
    return {
        "configured": True, "generated_at": generated_at, "library_id": library_id,
        "device": _device_info(config.source_dir),
        "model": {
            "provider": config.transcription_provider,
            "label": model_label,
            "profile": config.minimax_endpoint_profile if config.transcription_provider == "minimax" else None,
            "path": str(config.model_path),
            "available": (
                (
                    (config.stt_hub_api_key_file if config.minimax_endpoint_profile == "stt-hub" else config.minimax_api_key_file)
                    and (config.stt_hub_api_key_file if config.minimax_endpoint_profile == "stt-hub" else config.minimax_api_key_file).is_file()
                )
                if config.transcription_provider == "minimax"
                else config.model_path.is_file()
            ),
            "supports_speakers": config.transcription_provider == "minimax",
        },
        "output_dir": str(config.output_dir), "stable_window_seconds": config.stable_window_seconds,
        "runtime": runtime or {"dashboard_healthy": True, "worker_status": "unknown"},
        "scan": {"last_at": database.get_state("last_scan_at"), "last_message": database.get_state("last_scan_message"),
                 "started_at": database.get_state("scan_started_at")}, "recent_completed_at": recent_completed_at,
        "batch": latest_batch, "current_task": current,
        "settings": config.to_dict(),
        "summary": {"files": len(files), "tasks": len(tasks), "active": active, "failed": failed, "completed": completed},
        "files": files, "tasks": [_task_json(task, library_id=library_id) for task in tasks],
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


# Keep the older template above available for easy rollback while the product
# UI uses this less technical, result-first layout.
PAGE = r'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>PlugScribe</title><style>
:root{--ink:#21302c;--muted:#71807b;--line:#dce7e1;--paper:#f5f8f6;--card:#fff;--green:#257354;--green-soft:#e7f4ed;--amber:#a76c17;--amber-soft:#fff4df;--red:#b24b47;--red-soft:#fff0ee}*{box-sizing:border-box}body{margin:0;background:var(--paper);color:var(--ink);font:15px/1.55 -apple-system,BlinkMacSystemFont,"SF Pro Text","PingFang SC",sans-serif}main{max-width:1080px;margin:0 auto;padding:34px 22px 60px}header{display:flex;align-items:flex-start;justify-content:space-between;gap:20px;margin-bottom:26px}h1{margin:0;font-size:30px;letter-spacing:-.04em}h2{margin:0;font-size:17px}.subtle{color:var(--muted)}button{border:1px solid var(--line);border-radius:9px;padding:8px 13px;background:var(--card);color:var(--ink);font:inherit;cursor:pointer}button:hover{border-color:#9bc7b0;background:var(--green-soft)}button.primary{background:var(--green);border-color:var(--green);color:#fff}.actions{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.hero{display:grid;grid-template-columns:1.1fr .9fr;gap:15px}.card{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:19px;box-shadow:0 4px 16px #3057460b}.device{display:flex;align-items:center;gap:13px}.dot{width:12px;height:12px;border-radius:50%;background:var(--red);box-shadow:0 0 0 5px var(--red-soft);flex:none}.dot.ok{background:var(--green);box-shadow:0 0 0 5px var(--green-soft)}.device strong{display:block;font-size:18px}.device .subtle{margin-top:2px}.device-actions{margin-top:17px}.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:9px;margin-top:15px}.stat{padding:12px;border-radius:11px;background:#f3f7f4}.stat b{display:block;font-size:23px}.stat span{font-size:12px;color:var(--muted)}.progress{margin-top:15px;padding-top:13px;border-top:1px solid var(--line)}section{margin-top:26px}.section-title{display:flex;justify-content:space-between;align-items:center;gap:10px;margin-bottom:10px}.list{display:grid;gap:9px}.item{display:flex;justify-content:space-between;align-items:center;gap:15px;background:var(--card);border:1px solid var(--line);border-radius:12px;padding:13px 15px;cursor:pointer}.item:hover{background:#fbfefc;border-color:#acd2bc}.item-main{min-width:0}.name{font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.item-sub{color:var(--muted);font-size:13px;margin-top:2px}.item-actions{display:flex;align-items:center;gap:7px;flex-wrap:wrap;justify-content:flex-end}.item-actions button{padding:5px 9px;font-size:12px}.badge{display:inline-block;white-space:nowrap;padding:3px 8px;border-radius:999px;background:#eef2f0;color:#52625d;font-size:12px}.badge.green{background:var(--green-soft);color:var(--green)}.badge.amber{background:var(--amber-soft);color:var(--amber)}.badge.red{background:var(--red-soft);color:var(--red)}.empty{padding:28px;text-align:center;color:var(--muted);background:var(--card);border:1px dashed var(--line);border-radius:12px}.banner{margin-top:14px}.warning,.error,.success{padding:10px 12px;border-radius:9px}.warning{color:var(--amber);background:var(--amber-soft)}.error{color:var(--red);background:var(--red-soft)}.success{color:var(--green);background:var(--green-soft)}#detail{display:none}#detail.visible{display:block}.detail-card{margin-top:10px}.detail-meta{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:13px}.pill{padding:5px 9px;border-radius:8px;background:#f3f7f4;color:#53635d;font-size:13px}.artifact{display:flex;gap:7px;flex-wrap:wrap;margin-top:13px}pre{white-space:pre-wrap;max-height:420px;overflow:auto;margin:14px 0 0;padding:15px;border-radius:10px;background:#f3f7f4;font:14px/1.75 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif}details{margin-top:26px}summary{cursor:pointer;font-weight:600}.settings{margin-top:12px}.form-grid{display:grid;grid-template-columns:1fr 1fr;gap:13px;margin-top:16px}.field label{display:block;color:var(--muted);font-size:12px;margin-bottom:5px}.field input,.field select{width:100%;padding:9px 10px;border:1px solid var(--line);border-radius:8px;background:#fff;color:var(--ink);font:inherit}.field input:focus,.field select:focus{outline:2px solid #bde0c9;border-color:#74b68e}.full{grid-column:1/-1}.choice-row{display:flex;gap:8px;flex-wrap:wrap}.choice{display:flex;align-items:center;gap:6px;padding:8px 10px;border-radius:8px;background:#f3f7f4;font-size:13px}.choice input{width:auto}.help{font-size:12px;color:var(--muted);margin-top:5px}.checks{margin-top:14px}.check{padding:9px 11px;margin-top:7px;border-radius:8px;background:#f3f7f4}.check.ok{color:var(--green);background:var(--green-soft)}.check.warning{color:var(--amber);background:var(--amber-soft)}.check.error{color:var(--red);background:var(--red-soft)}#toast{position:fixed;right:18px;bottom:18px;max-width:360px;z-index:3}@media(max-width:720px){main{padding:24px 14px 45px}header,.hero{display:block}header .actions{margin-top:13px}.hero>div+div{margin-top:12px}.form-grid{grid-template-columns:1fr}.full{grid-column:auto}.stats{grid-template-columns:repeat(2,1fr)}.item{align-items:flex-start;display:block}.item-actions{justify-content:flex-start;margin-top:9px}}
</style></head><body><main><header><div><h1>把录音变成可用稿件</h1><div class="subtle">插入录音笔后，文件会自动导入并处理。</div></div><div class="actions"><button class="primary" id="scan">立即扫描</button><button id="retry-all">重试失败</button><button id="refresh">刷新</button></div></header><div id="connection"></div><div id="banner" class="banner"></div><div class="hero"><div class="card" id="device-card"><div class="empty">正在读取设备…</div></div><div class="card"><h2>处理概览</h2><div class="stats" id="stats"></div><div class="progress" id="progress"></div></div></div><section><div class="section-title"><h2>录音文件</h2><span class="subtle" id="file-hint"></span></div><div class="list" id="files"></div></section><section><div class="section-title"><h2>处理任务</h2><span class="subtle">点开即可查看稿件</span></div><div class="list" id="tasks"></div></section><section id="detail"><div class="section-title"><h2 id="detail-title">转录结果</h2><button id="close-detail">关闭</button></div><div class="card detail-card" id="detail-body"></div></section><details><summary>设置转录工具和输出格式</summary><div class="card settings"><div class="subtle">选择本机 Whisper 或 MiniMax，并决定生成哪些文件。API Key 只从本机文件读取，不会写入配置。</div><div class="form-grid"><div class="field"><label>转录工具</label><select id="transcription_provider"><option value="local">本机 Whisper</option><option value="minimax">MiniMax 云端</option></select><div class="help" id="provider-help"></div></div><div class="field"><label>语言</label><input id="language"></div><div class="field local-only"><label>本地模型</label><div class="actions"><input id="model_path"><button type="button" data-choose="model_path">选择文件</button></div></div><div class="field minimax-only"><label>MiniMax API Key 文件</label><div class="actions"><input id="minimax_api_key_file"><button type="button" data-choose="minimax_api_key_file">选择文件</button></div></div><div class="field minimax-only"><label>MiniMax 模型</label><input id="minimax_model"></div><div class="field minimax-only"><label>长录音分段（秒）</label><input id="minimax_chunk_seconds" type="number" min="30" max="480"><div class="help">单段不超过 480 秒，适配接口上限。</div></div><div class="field full"><label>输出格式</label><div class="choice-row"><label class="choice"><input id="format_markdown" type="checkbox"> Markdown</label><label class="choice"><input id="format_txt" type="checkbox"> TXT</label><label class="choice"><input id="format_srt" type="checkbox"> SRT 字幕</label></div></div><div class="field full"><label>内容选项</label><div class="choice-row"><label class="choice"><input id="include_timestamps" type="checkbox"> 显示时间戳</label><label class="choice"><input id="include_speakers" type="checkbox"> 显示说话人</label></div><div class="help">说话人识别需要选择 MiniMax；SRT 始终保留字幕时间轴。</div></div><div class="field"><label>录音来源目录</label><div class="actions"><input id="source_dir"><button type="button" data-choose="source_dir">选择</button></div></div><div class="field"><label>输出目录</label><div class="actions"><input id="output_dir"><button type="button" data-choose="output_dir">选择</button></div></div></div><details><summary>高级设置</summary><div class="form-grid"><div class="field"><label>应用数据目录</label><input id="app_data_dir" readonly></div><div class="field"><label>扫描间隔（秒）</label><input id="scan_interval_seconds" type="number" min="1"></div><div class="field"><label>文件稳定窗口（秒）</label><input id="stable_window_seconds" type="number" min="0"></div><div class="field full"><label class="choice"><input id="login_start" type="checkbox"> 登录时启动 PlugScribe</label></div></div></details><div class="actions" style="margin-top:16px"><button id="check-settings">运行预检</button><button class="primary" id="save-settings">保存设置</button></div><div class="checks" id="settings-checks"></div></div></details></main><div id="toast"></div><script>
const TOKEN='__PLUGSCRIBE_TOKEN__';const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));const size=b=>{const n=Number(b||0);if(n<1024)return n+' B';if(n<1048576)return(n/1024).toFixed(1)+' KB';if(n<1073741824)return(n/1048576).toFixed(1)+' MB';return(n/1073741824).toFixed(1)+' GB'};const badge=(label,stage)=>`<span class="badge ${stage==='completed'||stage==='no_speech'?'green':stage==='failed'?'red':stage==='transcribing'||stage==='importing'||stage==='exporting'?'amber':''}">${esc(label)}</span>`;const toast=m=>{document.querySelector('#toast').innerHTML=`<div class="success">${esc(m)}</div>`;setTimeout(()=>document.querySelector('#toast').innerHTML='',3200)};async function post(url,body={}){const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json','X-PlugScribe-Token':TOKEN},body:JSON.stringify(body)});let d={};try{d=await r.json()}catch{}if(!r.ok||d.accepted===false)throw Error(d.error||d.message||'操作失败');toast(d.message||'已提交');return d}
function disconnected(){document.querySelector('#connection').innerHTML='<div class="error">与本地服务断开，正在重试。</div>';['#device-card','#stats','#files','#tasks','#progress'].forEach(s=>document.querySelector(s).innerHTML='<div class="empty">等待本地服务恢复…</div>')}function providerChanged(){const p=document.querySelector('#transcription_provider').value;document.querySelectorAll('.local-only').forEach(e=>e.style.display=p==='local'?'block':'none');document.querySelectorAll('.minimax-only').forEach(e=>e.style.display=p==='minimax'?'block':'none');document.querySelector('#provider-help').textContent=p==='minimax'?'MiniMax 支持长录音分段和多人说话人信息。':'音频留在本机，使用已安装的 whisper.cpp。'}function render(data){document.querySelector('#connection').innerHTML='';const d=data.device||{};const b=data.batch;const safe=b?b.safe_eject:false;const eject=!d.connected?'设备未连接':safe?'没有待导入文件，可以安全拔出':'仍在导入，请稍候';document.querySelector('#device-card').innerHTML=`<div class="device"><i class="dot ${d.connected?'ok':''}"></i><div><strong>${esc(d.connected?(d.manufacturer?d.manufacturer+' · '+d.model:d.model):'等待录音设备')}</strong><div class="subtle">${esc(d.connected?'已连接 · '+eject:'插入录音笔后会自动识别')}</div></div></div><div class="actions device-actions"><button id="eject" ${d.connected&&safe?'':'disabled'}>${d.connected&&safe?'安全弹出提示':'等待导入完成'}</button><span class="subtle">当前转录：${esc(data.model.label)}${data.model.supports_speakers?' · 支持说话人':''}</span></div>`;document.querySelector('#eject').addEventListener('click',()=>toast('请在 Finder 中弹出录音设备'));const s=data.summary||{};document.querySelector('#stats').innerHTML=[['active','处理中'],['completed','已完成'],['files','设备文件'],['failed','需处理']].map(([k,l])=>`<div class="stat"><b>${s[k]||0}</b><span>${l}</span></div>`).join('');const current=data.current_task;document.querySelector('#progress').innerHTML=current?`<div><b>正在处理</b>　${esc(current.filename)}</div><div class="subtle">${esc(current.stage_label||'处理中')}</div>`:'<span class="subtle">现在没有正在处理的录音。</span>';document.querySelector('#file-hint').textContent=(data.files||[]).length?'设备上的文件':'设备目录为空';const available=data.model.available;document.querySelector('#banner').innerHTML=available?'':`<div class="warning">${esc(data.model.provider==='minimax'?'MiniMax API Key 尚未就绪，请打开设置补齐。':'本机 Whisper 模型尚未就绪，请打开设置补齐。')} <button type="button" onclick="document.querySelector('body>main>details').open=true">打开设置</button></div>`;document.querySelector('#files').innerHTML=data.files&&data.files.length?data.files.map(f=>`<div class="item" ${f.task_id?`onclick="showTask('${f.task_id}')"`:''}><div class="item-main"><div class="name">${esc(f.name)}</div><div class="item-sub">${size(f.size)} · ${esc(f.stage_label)}</div></div><div class="item-actions">${badge(f.stage_label,f.stage)}</div></div>`).join(''):'<div class="empty">来源目录中还没有支持的音频文件。</div>';document.querySelector('#tasks').innerHTML=data.tasks&&data.tasks.length?data.tasks.map(t=>`<div class="item" onclick="showTask('${t.id}')"><div class="item-main"><div class="name">${esc(t.filename)}</div><div class="item-sub">${esc(t.stage_label)}${t.duration_seconds!=null?' · 音频 '+Number(t.duration_seconds).toFixed(0)+' 秒':''}</div></div><div class="item-actions">${badge(t.stage_label,t.stage)}${t.status==='failed'?`<button onclick="event.stopPropagation();retryTask('${t.id}')">重试</button>`:''}</div></div>`).join(''):'<div class="empty">还没有处理任务。</div>';fillSettings(data.settings)}function fillSettings(s){if(!s)return;['source_dir','output_dir','app_data_dir','model_path','language','minimax_api_key_file','minimax_model','minimax_chunk_seconds','scan_interval_seconds','stable_window_seconds'].forEach(k=>{const e=document.querySelector('#'+k);if(e)e.value=s[k]??''});document.querySelector('#transcription_provider').value=s.transcription_provider||'local';['markdown','txt','srt'].forEach(k=>{const e=document.querySelector('#format_'+k);if(e)e.checked=(s.output_formats||[]).includes(k)});['include_timestamps','include_speakers','login_start'].forEach(k=>{const e=document.querySelector('#'+k);if(e)e.checked=!!s[k]});providerChanged()}function settingsValues(){const s={};['source_dir','output_dir','app_data_dir','model_path','language','minimax_api_key_file','minimax_model','minimax_chunk_seconds','scan_interval_seconds','stable_window_seconds'].forEach(k=>{const e=document.querySelector('#'+k);if(e)s[k]=e.type==='number'?Number(e.value):e.value});s.transcription_provider=document.querySelector('#transcription_provider').value;s.output_formats=['markdown','txt','srt'].filter(k=>document.querySelector('#format_'+k).checked);s.include_timestamps=document.querySelector('#include_timestamps').checked;s.include_speakers=document.querySelector('#include_speakers').checked;return s}function showChecks(result){document.querySelector('#settings-checks').innerHTML=(result.items||[]).map(i=>`<div class="check ${i.status}"><b>${esc(i.label)}</b>：${esc(i.message)}${i.next_step?`<div>${esc(i.next_step)}</div>`:''}</div>`).join('')}
async function refresh(){try{const r=await fetch('/api/status',{cache:'no-store'});if(!r.ok)throw Error('status');const d=await r.json();if(!d.configured){location.reload();return}render(d)}catch(e){disconnected()}}async function showTask(id){try{const r=await fetch('/api/task/'+encodeURIComponent(id),{cache:'no-store'});if(!r.ok)throw Error('task');const t=await r.json();const p=t.preview||{};document.querySelector('#detail').classList.add('visible');document.querySelector('#detail-title').textContent=t.filename;const buttons=[['markdown','Markdown',t.markdown_path],['txt','TXT',t.txt_path],['srt','SRT',t.srt_path],['output','打开输出目录',t.output_dir]].filter(x=>x[2]).map(x=>`<button onclick="openTask('${t.id}','${x[0]}')">${x[0]==='output'?x[1]:'打开 '+x[1]}</button>`).join('');const proc=p.processing||{};document.querySelector('#detail-body').innerHTML=`<div class="detail-meta">${badge(t.stage_label,t.stage)}<span class="pill">${p.segments||0} 个片段</span><span class="pill">${p.text_chars||0} 字</span><span class="pill">${esc(proc.engine||'—')}</span>${proc.n_speakers?`<span class="pill">${proc.n_speakers} 位说话人</span>`:''}</div><div class="artifact">${buttons||'<span class="subtle">结果文件尚未生成</span>'}</div>${t.last_error?`<div class="error" style="margin-top:13px">${esc(t.last_error)}</div>`:''}<pre>${esc(p.text||(t.stage==='no_speech'?'未识别到有效语音。':'暂时没有可预览的转录结果。'))}</pre><details><summary>技术信息</summary><div class="item-sub" style="margin-top:10px">工具：${esc(proc.provider||proc.engine||'—')} · 模型：${esc(proc.model||'—')}<br>来源：${esc(t.source_path||'—')}<br>导入副本：${esc(t.imported_path||'—')}<br>输出目录：${esc(t.output_dir||'—')}<br>开始：${esc(t.started_at||'—')} · 完成：${esc(t.completed_at||'—')} · 重试：${t.retry_count||0}</div></details>`;window.scrollTo({top:document.querySelector('#detail').offsetTop-16,behavior:'smooth'})}catch(e){toast('读取结果失败')}}async function retryTask(id){try{await post('/api/actions/retry',{task_id:id})}catch(e){toast(e.message)}}async function openTask(id,kind){try{await post('/api/actions/open',{task_id:id,kind})}catch(e){toast(e.message)}}document.querySelector('#scan').addEventListener('click',()=>post('/api/actions/scan').catch(e=>toast(e.message)));document.querySelector('#retry-all').addEventListener('click',()=>post('/api/actions/retry').catch(e=>toast(e.message)));document.querySelector('#refresh').addEventListener('click',refresh);document.querySelector('#close-detail').addEventListener('click',()=>document.querySelector('#detail').classList.remove('visible'));document.querySelector('#transcription_provider').addEventListener('change',providerChanged);document.querySelector('#check-settings').addEventListener('click',async()=>{try{showChecks(await (await fetch('/api/settings/preflight',{method:'POST',headers:{'Content-Type':'application/json','X-PlugScribe-Token':TOKEN},body:JSON.stringify(settingsValues())})).json())}catch(e){toast('预检失败')}});document.querySelector('#save-settings').addEventListener('click',async()=>{try{await post('/api/settings/save',settingsValues());if(document.querySelector('#login_start').checked!==undefined)await post('/api/settings/login-start',{enabled:document.querySelector('#login_start').checked});setTimeout(()=>location.reload(),700)}catch(e){toast(e.message)}});document.querySelectorAll('[data-choose]').forEach(b=>b.addEventListener('click',async()=>{try{const d=await post('/api/settings/choose',{kind:b.dataset.choose});if(d.path)document.querySelector('#'+b.dataset.choose).value=d.path}catch(e){toast(e.message)}}));refresh();setInterval(refresh,3000);
</script></body></html>'''

PAGE = PAGE.replace("const TOKEN='__PLUGSCRIBE_TOKEN__';", "const TOKEN='__PLUGSCRIBE_TOKEN__';let settingsDirty=false;")
# The internal ``minimax`` adapter can target either the official MiniMax API
# or the private stt-hub route.  Show those as one mutually exclusive service
# choice instead of presenting them as two simultaneous selections.
PAGE = PAGE.replace(
    '<label>转录工具</label><select id="transcription_provider"><option value="local">本机 Whisper</option><option value="minimax">MiniMax 云端</option></select>',
    '<label>转录服务</label><select id="transcription_provider"><option value="local">本机 Whisper</option><option value="minimax">MiniMax 官方 API</option><option value="stt-hub">私有 stt-hub（WhisperX）</option></select>',
)
PAGE = PAGE.replace(
    '选择本机 Whisper 或 MiniMax，并决定生成哪些文件。API Key 只从本机文件读取，不会写入配置。',
    '选择一个转录服务，并决定生成哪些文件。API Key 只从本机文件读取，不会写入配置。',
)
PAGE = PAGE.replace(";fillSettings(data.settings)}function fillSettings", ";if(!settingsDirty)fillSettings(data.settings)}function fillSettings")
PAGE = PAGE.replace(
    "document.querySelector('#transcription_provider').addEventListener('change',providerChanged);",
    "document.querySelector('#transcription_provider').addEventListener('change',()=>{providerChanged();settingsDirty=true});",
)
PAGE = PAGE.replace(
    "if(d.path)document.querySelector('#'+b.dataset.choose).value=d.path",
    "if(d.path){document.querySelector('#'+b.dataset.choose).value=d.path;settingsDirty=true}",
)
PAGE = PAGE.replace(
    ";refresh();setInterval(refresh,3000);",
    ";document.querySelectorAll('details input,details select').forEach(e=>e.addEventListener('input',()=>settingsDirty=true));refresh();setInterval(refresh,3000);",
)
PAGE = PAGE.replace(
    '<div class="field minimax-only"><label>长录音分段（秒）</label><input id="minimax_chunk_seconds" type="number" min="30" max="480"><div class="help">单段不超过 480 秒，适配接口上限。</div></div>',
    '<div class="field minimax-only"><label>长录音分段（秒）</label><input id="minimax_chunk_seconds" type="number" min="30" max="480"><div class="help">单段不超过 480 秒，适配接口上限。</div></div><div class="field minimax-only"><label>分段方式</label><select id="minimax_chunking"><option value="silence">静音感知（推荐）</option><option value="fixed">固定时长</option></select><div class="help">优先在自然停顿处切开，并保留少量上下文重叠。</div></div><div class="field minimax-only"><label>上下文重叠（秒）</label><input id="minimax_overlap_seconds" type="number" min="0" max="10"><div class="help">防止一句话刚好落在边界被截断。</div></div><div class="field minimax-only"><label>静音阈值（dB）</label><input id="minimax_silence_threshold_db" type="number" min="-60" max="-10"><div class="help">背景噪声较大时可适当调低。</div></div><div class="field minimax-only"><label>最短静音（秒）</label><input id="minimax_silence_duration" type="number" min="0.1" max="5" step="0.05"><div class="help">只有持续到这个时长才作为候选切点。</div></div>',
)
PAGE = PAGE.replace(
    "'minimax_model','minimax_chunk_seconds','scan_interval_seconds'",
    "'minimax_model','minimax_chunk_seconds','minimax_chunking','minimax_overlap_seconds','minimax_silence_threshold_db','minimax_silence_duration','scan_interval_seconds'",
)

# Keep the endpoint visible as an advanced diagnostic field. The service is
# selected by the single ``transcription_provider`` control above.
PAGE = PAGE.replace(
    '<div class="field minimax-only"><label>MiniMax API Key 文件</label>',
    '<div class="field minimax-only"><label>服务地址（高级）</label><input id="minimax_endpoint"><div class="help">服务已由上面的“转录服务”唯一确定；通常不需要修改地址。</div></div><div class="field minimax-only"><label>API Key 文件</label>',
)
PAGE = PAGE.replace(
    "['source_dir','output_dir','app_data_dir','model_path','language','minimax_api_key_file','minimax_model'",
    "['source_dir','output_dir','app_data_dir','model_path','language','minimax_endpoint','minimax_api_key_file','stt_hub_api_key_file','minimax_model'",
)
PAGE = PAGE.replace(
    "document.querySelector('#transcription_provider').addEventListener('change',()=>{providerChanged();settingsDirty=true});",
    "document.querySelector('#transcription_provider').addEventListener('change',()=>{providerChanged();const p=document.querySelector('#transcription_provider').value;const defaults={minimax:'https://api.minimaxi.com/v1/speech_to_text','stt-hub':'http://localhost:8188/v1/speech_to_text'};if(defaults[p])document.querySelector('#minimax_endpoint').value=defaults[p];settingsDirty=true});",
)
PAGE = PAGE.replace(
    "function providerChanged(){const p=document.querySelector('#transcription_provider').value;document.querySelectorAll('.local-only').forEach(e=>e.style.display=p==='local'?'block':'none');document.querySelectorAll('.minimax-only').forEach(e=>e.style.display=p==='minimax'?'block':'none');document.querySelector('#provider-help').textContent=p==='minimax'?'MiniMax 支持长录音分段和多人说话人信息。':'音频留在本机，使用已安装的 whisper.cpp。'}",
    "function providerChanged(){const p=document.querySelector('#transcription_provider').value;const remote=p!=='local';document.querySelectorAll('.local-only').forEach(e=>e.style.display=p==='local'?'block':'none');document.querySelectorAll('.minimax-only').forEach(e=>e.style.display=remote?'block':'none');document.querySelector('#provider-help').textContent=p==='local'?'音频留在本机，使用已安装的 whisper.cpp。':p==='stt-hub'?'使用私有 stt-hub 远程服务，实际后端为 WhisperX。':'使用 MiniMax 官方语音识别 API。'}",
)
PAGE = PAGE.replace(
    "document.querySelector('#transcription_provider').value=s.transcription_provider||'local';",
    "document.querySelector('#transcription_provider').value=s.transcription_provider==='minimax'?(s.minimax_endpoint_profile||'minimax'):s.transcription_provider||'local';",
)
PAGE = PAGE.replace(
    "s.transcription_provider=document.querySelector('#transcription_provider').value;s.output_formats=",
    "const selectedProvider=document.querySelector('#transcription_provider').value;s.transcription_provider=selectedProvider==='stt-hub'?'minimax':selectedProvider;s.minimax_endpoint_profile=selectedProvider==='stt-hub'?'stt-hub':'minimax';s.output_formats=",
)

# Settings are grouped by user intent. Long-recording controls are moved into
# the existing advanced disclosure so they are collapsed on first view.
PAGE = PAGE.replace(
    '<div class="form-grid"><div class="field"><label>转录服务</label>',
    '<div class="form-grid"><div class="field full settings-heading"><strong>转录服务</strong><span>选择一个实际使用的后端，以下只显示该服务需要的配置。</span></div><div class="field"><label>转录服务</label>',
)
PAGE = PAGE.replace(
    '<div class="field full"><label>输出格式</label>',
    '<div class="field full settings-heading"><strong>输出与内容</strong><span>选择要生成的文件及稿件中要显示的信息。</span></div><div class="field full"><label>输出格式</label>',
)
PAGE = PAGE.replace(
    '<div class="field"><label>录音来源目录</label>',
    '<div class="field full settings-heading"><strong>文件位置</strong><span>来源目录和导出目录属于应用级设置。</span></div><div class="field"><label>录音来源目录</label>',
)
for fragment in (
    '<div class="field minimax-only"><label>长录音分段（秒）</label><input id="minimax_chunk_seconds" type="number" min="30" max="480"><div class="help">单段不超过 480 秒，适配接口上限。</div></div>',
    '<div class="field minimax-only"><label>分段方式</label><select id="minimax_chunking"><option value="silence">静音感知（推荐）</option><option value="fixed">固定时长</option></select><div class="help">优先在自然停顿处切开，并保留少量上下文重叠。</div></div>',
    '<div class="field minimax-only"><label>上下文重叠（秒）</label><input id="minimax_overlap_seconds" type="number" min="0" max="10"><div class="help">防止一句话刚好落在边界被截断。</div></div>',
    '<div class="field minimax-only"><label>静音阈值（dB）</label><input id="minimax_silence_threshold_db" type="number" min="-60" max="-10"><div class="help">背景噪声较大时可适当调低。</div></div>',
    '<div class="field minimax-only"><label>最短静音（秒）</label><input id="minimax_silence_duration" type="number" min="0.1" max="5" step="0.05"><div class="help">只有持续到这个时长才作为候选切点。</div></div>',
):
    PAGE = PAGE.replace(fragment, '')
PAGE = PAGE.replace(
    '<div class="field full"><label class="choice"><input id="login_start" type="checkbox"> 登录时启动 PlugScribe</label></div></div></details><div class="actions" style="margin-top:16px">',
    '<div class="field full"><label class="choice"><input id="login_start" type="checkbox"> 登录时启动 PlugScribe</label></div></div><div class="form-grid"><div class="field full settings-heading"><strong>长录音处理</strong><span>与服务身份分开管理；仅云端转录会使用这些分段参数。</span></div><div class="field"><label>分段方式</label><select id="minimax_chunking"><option value="silence">静音感知（推荐）</option><option value="fixed">固定时长</option></select><div class="help">优先在自然停顿处切开，并保留少量上下文重叠。</div></div><div class="field"><label>单段时长（秒）</label><input id="minimax_chunk_seconds" type="number" min="30" max="480"><div class="help">云端接口的长录音切片长度。</div></div><div class="field"><label>上下文重叠（秒）</label><input id="minimax_overlap_seconds" type="number" min="0" max="10"><div class="help">防止一句话刚好落在边界被截断。</div></div><div class="field"><label>静音阈值（dB）</label><input id="minimax_silence_threshold_db" type="number" min="-60" max="-10"><div class="help">背景噪声较大时可适当调低。</div></div><div class="field"><label>最短静音（秒）</label><input id="minimax_silence_duration" type="number" min="0.1" max="5" step="0.05"><div class="help">只有持续到这个时长才作为候选切点。</div></div></div></details><div class="actions" style="margin-top:16px">',
)
PAGE = PAGE.replace(
    '.help{font-size:12px;color:var(--muted);margin-top:5px}',
    '.settings-heading{grid-column:1/-1;padding:5px 0 2px;border-top:1px solid var(--line);margin-top:4px}.settings-heading strong{display:block;font-size:14px}.settings-heading span{display:block;color:var(--muted);font-size:12px;margin-top:2px}.help{font-size:12px;color:var(--muted);margin-top:5px}',
)
PAGE = PAGE.replace('<label>MiniMax 模型</label>', '<label>服务模型</label>')
PAGE = PAGE.replace(
    "${t.status==='failed'?`<button onclick=\"event.stopPropagation();retryTask('${t.id}')\">重试</button>`:''}",
    "${t.status==='failed'?`<button onclick=\"event.stopPropagation();retryTask('${t.id}')\">重试</button>`:''}${t.status==='succeeded'&&['completed','no_speech'].includes(t.stage)?`<button onclick=\"event.stopPropagation();retranscribeTask('${t.id}')\">重新转录</button>`:''}",
)
PAGE = PAGE.replace(
    "const proc=p.processing||{};document.querySelector('#detail-body').innerHTML=",
    "const retranscribeButton=t.status==='succeeded'&&['completed','no_speech'].includes(t.stage)?`<button onclick=\"retranscribeTask('${t.id}')\">重新转录</button>`:'';const proc=p.processing||{};document.querySelector('#detail-body').innerHTML=",
)
PAGE = PAGE.replace(
    "<div class=\"artifact\">${buttons||'<span class=\"subtle\">结果文件尚未生成</span>'}</div>",
    "<div class=\"artifact\">${retranscribeButton}${buttons||'<span class=\"subtle\">结果文件尚未生成</span>'}</div>",
)
PAGE = PAGE.replace(
    "async function retryTask(id){try{await post('/api/actions/retry',{task_id:id})}catch(e){toast(e.message)}}",
    "async function retryTask(id){try{await post('/api/actions/retry',{task_id:id})}catch(e){toast(e.message)}}async function retranscribeTask(id){if(!confirm('将使用当前转录设置重新处理这条录音，确认继续吗？'))return;try{await post('/api/actions/retranscribe',{task_id:id})}catch(e){toast(e.message)}}",
)

# The long-recording knobs are provider-specific. Keep application-level
# settings in their own disclosure, then show exactly one provider's tuning
# panel beneath the selected service. Both provider panels stay collapsed by
# default so the first-run screen remains approachable.
_page_advanced_start = PAGE.find(
    '<details><summary>高级设置</summary><div class="form-grid"><div class="field"><label>应用数据目录</label>'
)
_page_actions_start = PAGE.find('<div class="actions" style="margin-top:16px">', _page_advanced_start)
if _page_advanced_start >= 0 and _page_actions_start > _page_advanced_start:
    PAGE = PAGE[:_page_advanced_start] + '''<details><summary>应用高级设置</summary><div class="form-grid"><div class="field"><label>应用数据目录</label><input id="app_data_dir" readonly></div><div class="field"><label>扫描间隔（秒）</label><input id="scan_interval_seconds" type="number" min="1"></div><div class="field"><label>文件稳定窗口（秒）</label><input id="stable_window_seconds" type="number" min="0"></div><div class="field full"><label class="choice"><input id="login_start" type="checkbox"> 登录时启动 PlugScribe</label></div></div></details><div class="field full settings-heading"><strong>服务高级设置</strong><span>分段策略属于具体转录服务；切换服务后只显示该服务的参数。</span></div><details class="provider-advanced provider-minimax"><summary>MiniMax 官方 API：长录音处理</summary><div class="form-grid"><div class="field"><label>分段方式</label><select id="minimax_chunking"><option value="silence">静音感知（推荐）</option><option value="fixed">固定时长</option></select><div class="help">根据实验，MiniMax 官方 API 推荐在自然停顿处切分。</div></div><div class="field"><label>单段时长（秒）</label><input id="minimax_chunk_seconds" type="number" min="30" max="480"><div class="help">当前默认 240 秒，给说话人识别更长的连续上下文。</div></div><div class="field"><label>上下文重叠（秒）</label><input id="minimax_overlap_seconds" type="number" min="0" max="10"><div class="help">当前默认 8 秒，用于保护边界语句。</div></div><div class="field"><label>静音阈值（dB）</label><input id="minimax_silence_threshold_db" type="number" min="-60" max="-10"><div class="help">背景噪声较大时可适当调低。</div></div><div class="field"><label>最短静音（秒）</label><input id="minimax_silence_duration" type="number" min="0.1" max="5" step="0.05"><div class="help">只有持续到这个时长才作为候选切点。</div></div></div></details><details class="provider-advanced provider-stt-hub"><summary>私有 stt-hub（WhisperX）：长录音处理</summary><div class="form-grid"><div class="field"><label>分段方式</label><select id="stt_hub_chunking"><option value="silence">静音感知（推荐）</option><option value="fixed">固定时长</option></select><div class="help">根据实验，stt-hub 当前推荐静音感知切分。</div></div><div class="field"><label>单段时长（秒）</label><input id="stt_hub_chunk_seconds" type="number" min="30" max="480"><div class="help">当前默认 120 秒，避免 WhisperX 私有服务长请求超时。</div></div><div class="field"><label>上下文重叠（秒）</label><input id="stt_hub_overlap_seconds" type="number" min="0" max="10"><div class="help">当前默认 2 秒；更大的重叠在本次音频上反而降低文字质量。</div></div><div class="field"><label>静音阈值（dB）</label><input id="stt_hub_silence_threshold_db" type="number" min="-60" max="-10"><div class="help">背景噪声较大时可适当调低。</div></div><div class="field"><label>最短静音（秒）</label><input id="stt_hub_silence_duration" type="number" min="0.1" max="5" step="0.05"><div class="help">只有持续到这个时长才作为候选切点。</div></div></div></details>''' + PAGE[_page_actions_start:]

# Keep the service selector, its credentials/model, and its provider-specific
# tuning together. Application-wide output, file, and worker settings follow
# this block so changing a provider never requires searching around the card.
_page_provider_start = PAGE.find('<div class="field full settings-heading"><strong>服务高级设置</strong>')
_page_provider_end = PAGE.find('</details>', PAGE.find('provider-stt-hub', _page_provider_start))
_page_output_start = PAGE.find('<div class="field full settings-heading"><strong>输出与内容</strong>')
if _page_provider_start >= 0 and _page_provider_end > _page_provider_start and _page_output_start > 0:
    _page_provider_end += len('</details>')
    _page_provider_block = PAGE[_page_provider_start:_page_provider_end]
    PAGE = PAGE[:_page_provider_start] + PAGE[_page_provider_end:]
    _page_output_start = PAGE.find('<div class="field full settings-heading"><strong>输出与内容</strong>')
    PAGE = PAGE[:_page_output_start] + '<div class="provider-settings" style="grid-column:1/-1">' + _page_provider_block + '</div>' + PAGE[_page_output_start:]

_provider_fields = "'minimax_endpoint','minimax_api_key_file','minimax_model','minimax_chunk_seconds','minimax_chunking','minimax_overlap_seconds','minimax_silence_threshold_db','minimax_silence_duration','scan_interval_seconds','stable_window_seconds'"
_provider_fields_with_hub = "'minimax_endpoint','minimax_api_key_file','stt_hub_api_key_file','minimax_model','minimax_chunk_seconds','minimax_chunking','minimax_overlap_seconds','minimax_silence_threshold_db','minimax_silence_duration','stt_hub_chunk_seconds','stt_hub_chunking','stt_hub_overlap_seconds','stt_hub_silence_threshold_db','stt_hub_silence_duration','scan_interval_seconds','stable_window_seconds'"
PAGE = PAGE.replace(_provider_fields, _provider_fields_with_hub)
PAGE = PAGE.replace(
    "function providerChanged(){const p=document.querySelector('#transcription_provider').value;const remote=p!=='local';document.querySelectorAll('.local-only').forEach(e=>e.style.display=p==='local'?'block':'none');document.querySelectorAll('.minimax-only').forEach(e=>e.style.display=remote?'block':'none');document.querySelector('#provider-help').textContent=p==='local'?'音频留在本机，使用已安装的 whisper.cpp。':p==='stt-hub'?'使用私有 stt-hub 远程服务，实际后端为 WhisperX。':'使用 MiniMax 官方语音识别 API。'}",
    "function providerChanged(){const p=document.querySelector('#transcription_provider').value;const remote=p!=='local';document.querySelectorAll('.local-only').forEach(e=>e.style.display=p==='local'?'block':'none');document.querySelectorAll('.minimax-only').forEach(e=>e.style.display=remote?'block':'none');document.querySelectorAll('.provider-advanced').forEach(e=>e.style.display=e.classList.contains('provider-'+p)?'block':'none');document.querySelector('#provider-help').textContent=p==='local'?'音频留在本机，使用已安装的 whisper.cpp。':p==='stt-hub'?'使用私有 stt-hub 远程服务，实际后端为 WhisperX。':'使用 MiniMax 官方语音识别 API。'}",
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


SETUP_PAGE = r'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>开始使用 PlugScribe</title><style>
body{margin:0;background:#f5f8f6;color:#21302c;font:15px/1.55 -apple-system,BlinkMacSystemFont,"SF Pro Text","PingFang SC",sans-serif}main{max-width:760px;margin:6vh auto;padding:0 18px}.card{background:#fff;border:1px solid #dce7e1;border-radius:16px;padding:25px;box-shadow:0 4px 16px #3057460b}h1{margin:0 0 5px;font-size:29px;letter-spacing:-.04em}.subtle,.help{color:#71807b}.form-grid{display:grid;grid-template-columns:1fr 1fr;gap:13px;margin-top:21px}.field label{display:block;color:#71807b;font-size:12px;margin-bottom:5px}.field input,.field select{width:100%;padding:9px 10px;border:1px solid #dce7e1;border-radius:8px;background:#fff;color:#21302c;font:inherit;box-sizing:border-box}.full{grid-column:1/-1}.actions{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.actions input{flex:1}.choice-row{display:flex;gap:8px;flex-wrap:wrap}.choice{display:flex;align-items:center;gap:6px;padding:8px 10px;border-radius:8px;background:#f3f7f4;font-size:13px}.choice input{width:auto}.help{font-size:12px;margin-top:5px}.notice{color:#a76c17;background:#fff4df;padding:10px 12px;border-radius:9px;margin-top:16px}.checks{margin-top:15px}.check{padding:9px 11px;margin-top:7px;border-radius:8px;background:#f3f7f4}.check.ok{color:#257354;background:#e7f4ed}.check.warning{color:#a76c17;background:#fff4df}.check.error{color:#b24b47;background:#fff0ee}button{border:1px solid #dce7e1;border-radius:9px;padding:9px 14px;background:#fff;color:#21302c;font:inherit;cursor:pointer}button.primary{background:#257354;border-color:#257354;color:#fff}@media(max-width:650px){.form-grid{grid-template-columns:1fr}.full{grid-column:auto}}
</style></head><body><main><div class="card"><h1>开始使用 PlugScribe</h1><div class="subtle">插入录音笔后，文件会自动导入，并按你的设置生成稿件。</div><div class="notice">原始录音不会删除。MiniMax 模式会把长录音切成小段上传，以适配接口限制。</div><div class="form-grid"><div class="field"><label>转录工具</label><select id="transcription_provider"><option value="local">本机 Whisper</option><option value="minimax">MiniMax 云端</option></select><div id="provider-help" class="help"></div></div><div class="field"><label>语言</label><input id="language" value="zh"></div><div class="field full"><label>录音来源目录</label><div class="actions"><input id="source_dir" placeholder="例如 /Volumes/REC_SDCARD/PRIVATE/SONY/REC_FILE"><button type="button" data-choose="source_dir">选择</button></div></div><div class="field"><label>输出目录</label><div class="actions"><input id="output_dir" placeholder="例如 ~/Documents/PlugScribe"><button type="button" data-choose="output_dir">选择</button></div></div><div class="field local-only"><label>本地模型路径</label><div class="actions"><input id="model_path" placeholder="例如 ~/Models/ggml-large-v3-turbo.bin"><button type="button" data-choose="model_path">选择文件</button></div></div><div class="field minimax-only"><label>MiniMax API Key 文件</label><div class="actions"><input id="minimax_api_key_file" placeholder="例如 ~/Downloads/credentials/minimax-api.txt"><button type="button" data-choose="minimax_api_key_file">选择文件</button></div></div><div class="field minimax-only"><label>MiniMax 模型</label><input id="minimax_model" value="asr-1.0"></div><div class="field minimax-only"><label>长录音分段（秒）</label><input id="minimax_chunk_seconds" type="number" min="30" max="480" value="450"></div><div class="field full"><label>输出格式</label><div class="choice-row"><label class="choice"><input id="format_markdown" type="checkbox" checked> Markdown</label><label class="choice"><input id="format_txt" type="checkbox" checked> TXT</label><label class="choice"><input id="format_srt" type="checkbox" checked> SRT 字幕</label></div></div><div class="field full"><label>内容选项</label><div class="choice-row"><label class="choice"><input id="include_timestamps" type="checkbox" checked> 显示时间戳</label><label class="choice"><input id="include_speakers" type="checkbox" checked> 显示说话人</label></div></div><div class="field"><label>扫描间隔（秒）</label><input id="scan_interval_seconds" type="number" min="1" value="10"></div><div class="field"><label>文件稳定窗口（秒）</label><input id="stable_window_seconds" type="number" min="0" value="5"></div></div><div class="actions" style="margin-top:20px"><button id="preflight">运行预检</button><button class="primary" id="save">保存并启动</button></div><div class="checks" id="checks"></div></div></main><script>
const TOKEN='__PLUGSCRIBE_TOKEN__';const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));const providerChanged=()=>{const p=document.querySelector('#transcription_provider').value;document.querySelectorAll('.local-only').forEach(e=>e.style.display=p==='local'?'block':'none');document.querySelectorAll('.minimax-only').forEach(e=>e.style.display=p==='minimax'?'block':'none');document.querySelector('#provider-help').textContent=p==='minimax'?'支持长录音分段和多人说话人信息。':'音频留在本机，使用 whisper.cpp。'};const values=()=>{const d={};['source_dir','output_dir','model_path','language','minimax_api_key_file','minimax_model','minimax_chunk_seconds','scan_interval_seconds','stable_window_seconds'].forEach(k=>{const e=document.querySelector('#'+k);if(e)d[k]=e.type==='number'?Number(e.value):e.value});d.transcription_provider=document.querySelector('#transcription_provider').value;d.output_formats=['markdown','txt','srt'].filter(k=>document.querySelector('#format_'+k).checked);d.include_timestamps=document.querySelector('#include_timestamps').checked;d.include_speakers=document.querySelector('#include_speakers').checked;return d};const checks=r=>{document.querySelector('#checks').innerHTML=(r.items||[]).map(i=>`<div class="check ${i.status}"><b>${esc(i.label)}</b>：${esc(i.message)}${i.next_step?`<div>${esc(i.next_step)}</div>`:''}</div>`).join('')};async function preflight(){const r=await fetch('/api/setup/preflight',{method:'POST',headers:{'Content-Type':'application/json','X-PlugScribe-Token':TOKEN},body:JSON.stringify(values())});const d=await r.json();checks(d);return d}providerChanged();document.querySelector('#transcription_provider').addEventListener('change',providerChanged);document.querySelector('#preflight').addEventListener('click',()=>preflight());document.querySelector('#save').addEventListener('click',async()=>{const p=await preflight();if(!p.ok)return;const r=await fetch('/api/setup/save',{method:'POST',headers:{'Content-Type':'application/json','X-PlugScribe-Token':TOKEN},body:JSON.stringify(values())});const d=await r.json();if(!r.ok||!d.accepted){checks(d.preflight||d);return}document.querySelector('#checks').innerHTML='<div class="check ok">设置已保存，正在启动后台处理。</div>';setTimeout(()=>location.reload(),700)});document.querySelectorAll('[data-choose]').forEach(b=>b.addEventListener('click',async()=>{const r=await fetch('/api/setup/choose',{method:'POST',headers:{'Content-Type':'application/json','X-PlugScribe-Token':TOKEN},body:JSON.stringify({kind:b.dataset.choose})});const d=await r.json();if(d.path)document.querySelector('#'+b.dataset.choose).value=d.path;else checks({items:[{status:'warning',label:d.message||'未选择',message:d.error||''}]})}));
</script></body></html>'''

SETUP_PAGE = SETUP_PAGE.replace(
    '<div class="field minimax-only"><label>长录音分段（秒）</label><input id="minimax_chunk_seconds" type="number" min="30" max="480" value="450"></div>',
    '<div class="field minimax-only"><label>长录音分段（秒）</label><input id="minimax_chunk_seconds" type="number" min="30" max="480" value="120"></div><div class="field minimax-only"><label>分段方式</label><select id="minimax_chunking"><option value="silence">静音感知（推荐）</option><option value="fixed">固定时长</option></select></div><div class="field minimax-only"><label>上下文重叠（秒）</label><input id="minimax_overlap_seconds" type="number" min="0" max="10" value="2"></div><div class="field minimax-only"><label>静音阈值（dB）</label><input id="minimax_silence_threshold_db" type="number" min="-60" max="-10" value="-35"></div><div class="field minimax-only"><label>最短静音（秒）</label><input id="minimax_silence_duration" type="number" min="0.1" max="5" step="0.05" value="0.45"></div>',
)
SETUP_PAGE = SETUP_PAGE.replace(
    "'minimax_api_key_file','minimax_model','minimax_chunk_seconds','scan_interval_seconds'",
    "'minimax_api_key_file','minimax_model','minimax_chunk_seconds','minimax_chunking','minimax_overlap_seconds','minimax_silence_threshold_db','minimax_silence_duration','scan_interval_seconds'",
)
SETUP_PAGE = SETUP_PAGE.replace(
    '<label>转录工具</label><select id="transcription_provider"><option value="local">本机 Whisper</option><option value="minimax">MiniMax 云端</option></select>',
    '<label>转录服务</label><select id="transcription_provider"><option value="local">本机 Whisper</option><option value="minimax">MiniMax 官方 API</option><option value="stt-hub">私有 stt-hub（WhisperX）</option></select>',
)
SETUP_PAGE = SETUP_PAGE.replace(
    '<div class="notice">原始录音不会删除。MiniMax 模式会把长录音切成小段上传，以适配接口限制。</div>',
    '<div class="notice">原始录音不会删除。云端服务会把长录音切成小段上传，以适配接口限制。</div>',
)
SETUP_PAGE = SETUP_PAGE.replace(
    '<div class="field minimax-only"><label>MiniMax API Key 文件</label>',
    '<div class="field minimax-only"><label>服务地址</label><input id="minimax_endpoint" placeholder="官方或私有服务地址"><div class="help">选择服务后会填入默认地址。</div></div><div class="field minimax-only"><label>API Key 文件</label>',
)
SETUP_PAGE = SETUP_PAGE.replace('<label>MiniMax 模型</label>', '<label>服务模型</label>')
SETUP_PAGE = SETUP_PAGE.replace(
    "'minimax_api_key_file','minimax_model','minimax_chunk_seconds'",
    "'minimax_endpoint','minimax_api_key_file','minimax_model','minimax_chunk_seconds'",
)
SETUP_PAGE = SETUP_PAGE.replace(
    "const providerChanged=()=>{const p=document.querySelector('#transcription_provider').value;document.querySelectorAll('.local-only').forEach(e=>e.style.display=p==='local'?'block':'none');document.querySelectorAll('.minimax-only').forEach(e=>e.style.display=p==='minimax'?'block':'none');document.querySelector('#provider-help').textContent=p==='minimax'?'支持长录音分段和多人说话人信息。':'音频留在本机，使用 whisper.cpp。'}",
    "const providerChanged=()=>{const p=document.querySelector('#transcription_provider').value;const remote=p!=='local';document.querySelectorAll('.local-only').forEach(e=>e.style.display=p==='local'?'block':'none');document.querySelectorAll('.minimax-only').forEach(e=>e.style.display=remote?'block':'none');document.querySelector('#provider-help').textContent=p==='local'?'音频留在本机，使用 whisper.cpp。':p==='stt-hub'?'使用私有 stt-hub 远程服务，实际后端为 WhisperX。':'使用 MiniMax 官方语音识别 API。'}",
)
SETUP_PAGE = SETUP_PAGE.replace(
    "d.transcription_provider=document.querySelector('#transcription_provider').value;d.output_formats=",
    "const selectedProvider=document.querySelector('#transcription_provider').value;d.transcription_provider=selectedProvider==='stt-hub'?'minimax':selectedProvider;d.minimax_endpoint_profile=selectedProvider==='stt-hub'?'stt-hub':'minimax';d.minimax_endpoint=d.minimax_endpoint||(selectedProvider==='stt-hub'?'http://localhost:8188/v1/speech_to_text':'https://api.minimaxi.com/v1/speech_to_text');d.output_formats=",
)
SETUP_PAGE = SETUP_PAGE.replace(
    "document.querySelector('#transcription_provider').addEventListener('change',providerChanged);",
    "document.querySelector('#transcription_provider').addEventListener('change',()=>{providerChanged();const p=document.querySelector('#transcription_provider').value;const defaults={minimax:'https://api.minimaxi.com/v1/speech_to_text','stt-hub':'http://localhost:8188/v1/speech_to_text'};if(defaults[p])document.querySelector('#minimax_endpoint').value=defaults[p]});",
)
for fragment in (
    '<div class="field minimax-only"><label>长录音分段（秒）</label><input id="minimax_chunk_seconds" type="number" min="30" max="480" value="120"></div>',
    '<div class="field minimax-only"><label>分段方式</label><select id="minimax_chunking"><option value="silence">静音感知（推荐）</option><option value="fixed">固定时长</option></select></div>',
    '<div class="field minimax-only"><label>上下文重叠（秒）</label><input id="minimax_overlap_seconds" type="number" min="0" max="10" value="2"></div>',
    '<div class="field minimax-only"><label>静音阈值（dB）</label><input id="minimax_silence_threshold_db" type="number" min="-60" max="-10" value="-35"></div>',
    '<div class="field minimax-only"><label>最短静音（秒）</label><input id="minimax_silence_duration" type="number" min="0.1" max="5" step="0.05" value="0.45"></div>',
):
    SETUP_PAGE = SETUP_PAGE.replace(fragment, '')
SETUP_PAGE = SETUP_PAGE.replace(
    '<div class="field"><label>文件稳定窗口（秒）</label><input id="stable_window_seconds" type="number" min="0" value="5"></div></div><div class="actions" style="margin-top:20px">',
    '<div class="field"><label>文件稳定窗口（秒）</label><input id="stable_window_seconds" type="number" value="5" min="0"></div></div><details style="margin-top:22px"><summary>高级设置</summary><div class="form-grid"><div class="field"><label>单段时长（秒）</label><input id="minimax_chunk_seconds" type="number" min="30" max="480" value="120"></div><div class="field"><label>分段方式</label><select id="minimax_chunking"><option value="silence">静音感知（推荐）</option><option value="fixed">固定时长</option></select></div><div class="field"><label>上下文重叠（秒）</label><input id="minimax_overlap_seconds" type="number" min="0" max="10" value="2"></div><div class="field"><label>静音阈值（dB）</label><input id="minimax_silence_threshold_db" type="number" min="-60" max="-10" value="-35"></div><div class="field"><label>最短静音（秒）</label><input id="minimax_silence_duration" type="number" min="0.1" max="5" step="0.05" value="0.45"></div></div></details><div class="actions" style="margin-top:20px">',
)

# The setup page uses the same provider-scoped advanced controls as the main
# settings page, without exposing an unlabeled global chunking section.
_setup_advanced_start = SETUP_PAGE.find('<details style="margin-top:22px"><summary>高级设置</summary>')
_setup_actions_start = SETUP_PAGE.find('<div class="actions" style="margin-top:20px">', _setup_advanced_start)
if _setup_advanced_start >= 0 and _setup_actions_start > _setup_advanced_start:
    SETUP_PAGE = SETUP_PAGE[:_setup_advanced_start] + '''<div class="field full settings-heading"><strong>服务高级设置</strong><span>分段策略属于具体转录服务；切换服务后只显示该服务的参数。</span></div><details class="provider-advanced provider-minimax" style="margin-top:12px"><summary>MiniMax 官方 API：长录音处理</summary><div class="form-grid"><div class="field"><label>分段方式</label><select id="minimax_chunking"><option value="silence">静音感知（推荐）</option><option value="fixed">固定时长</option></select></div><div class="field"><label>单段时长（秒）</label><input id="minimax_chunk_seconds" type="number" min="30" max="480" value="240"></div><div class="field"><label>上下文重叠（秒）</label><input id="minimax_overlap_seconds" type="number" min="0" max="10" value="8"></div><div class="field"><label>静音阈值（dB）</label><input id="minimax_silence_threshold_db" type="number" min="-60" max="-10" value="-35"></div><div class="field"><label>最短静音（秒）</label><input id="minimax_silence_duration" type="number" min="0.1" max="5" step="0.05" value="0.45"></div></div></details><details class="provider-advanced provider-stt-hub" style="margin-top:12px"><summary>私有 stt-hub（WhisperX）：长录音处理</summary><div class="form-grid"><div class="field"><label>分段方式</label><select id="stt_hub_chunking"><option value="silence">静音感知（推荐）</option><option value="fixed">固定时长</option></select></div><div class="field"><label>单段时长（秒）</label><input id="stt_hub_chunk_seconds" type="number" min="30" max="480" value="120"></div><div class="field"><label>上下文重叠（秒）</label><input id="stt_hub_overlap_seconds" type="number" min="0" max="10" value="2"></div><div class="field"><label>静音阈值（dB）</label><input id="stt_hub_silence_threshold_db" type="number" min="-60" max="-10" value="-35"></div><div class="field"><label>最短静音（秒）</label><input id="stt_hub_silence_duration" type="number" min="0.1" max="5" step="0.05" value="0.45"></div></div></details>''' + SETUP_PAGE[_setup_actions_start:]
SETUP_PAGE = SETUP_PAGE.replace(_provider_fields, _provider_fields_with_hub)
SETUP_PAGE = SETUP_PAGE.replace(
    "const providerChanged=()=>{const p=document.querySelector('#transcription_provider').value;const remote=p!=='local';document.querySelectorAll('.local-only').forEach(e=>e.style.display=p==='local'?'block':'none');document.querySelectorAll('.minimax-only').forEach(e=>e.style.display=remote?'block':'none');document.querySelector('#provider-help').textContent=p==='local'?'音频留在本机，使用 whisper.cpp。':p==='stt-hub'?'使用私有 stt-hub 远程服务，实际后端为 WhisperX。':'使用 MiniMax 官方语音识别 API。'}",
    "const providerChanged=()=>{const p=document.querySelector('#transcription_provider').value;const remote=p!=='local';document.querySelectorAll('.local-only').forEach(e=>e.style.display=p==='local'?'block':'none');document.querySelectorAll('.minimax-only').forEach(e=>e.style.display=remote?'block':'none');document.querySelectorAll('.provider-advanced').forEach(e=>e.style.display=e.classList.contains('provider-'+p)?'block':'none');document.querySelector('#provider-help').textContent=p==='local'?'音频留在本机，使用 whisper.cpp。':p==='stt-hub'?'使用私有 stt-hub 远程服务，实际后端为 WhisperX。':'使用 MiniMax 官方语音识别 API。'}",
)


_setup_provider_start = SETUP_PAGE.find('<div class="field full settings-heading"><strong>服务高级设置</strong>')
_setup_provider_end = SETUP_PAGE.find('</details>', SETUP_PAGE.find('provider-stt-hub', _setup_provider_start))
_setup_output_start = SETUP_PAGE.find('<div class="field full"><label>输出格式</label>')
if _setup_provider_start >= 0 and _setup_provider_end > _setup_provider_start and _setup_output_start > 0:
    _setup_provider_end += len('</details>')
    _setup_provider_block = SETUP_PAGE[_setup_provider_start:_setup_provider_end]
    SETUP_PAGE = SETUP_PAGE[:_setup_provider_start] + SETUP_PAGE[_setup_provider_end:]
    _setup_output_start = SETUP_PAGE.find('<div class="field full"><label>输出格式</label>')
    SETUP_PAGE = SETUP_PAGE[:_setup_output_start] + '<div class="provider-settings" style="grid-column:1/-1">' + _setup_provider_block + '</div>' + SETUP_PAGE[_setup_output_start:]


for _page_name, _language_field, _global_marker in (
    ('PAGE', '<div class="field"><label>语言</label><input id="language"></div>', '<div class="field full settings-heading"><strong>输出与内容</strong>'),
    ('SETUP_PAGE', '<div class="field"><label>语言</label><input id="language" value="zh"></div>', '<div class="field full"><label>输出格式</label>'),
):
    _page = globals()[_page_name]
    if _language_field in _page:
        _page = _page.replace(_language_field, '', 1)
        _global_marker_start = _page.find(_global_marker)
        if _global_marker_start >= 0:
            _page = _page[:_global_marker_start] + _language_field + _page[_global_marker_start:]
    globals()[_page_name] = _page


SETUP_PAGE = SETUP_PAGE.replace(
    '.help{font-size:12px;margin-top:5px}',
    '.settings-heading{grid-column:1/-1;padding:5px 0 2px;border-top:1px solid #dce7e1;margin-top:4px}.settings-heading strong{display:block;font-size:14px}.settings-heading span{display:block;color:#71807b;font-size:12px;margin-top:2px}.help{font-size:12px;margin-top:5px}',
)


_balance_link = '<div class="minimax-official-only" style="display:none;margin-top:8px"><a id="minimax-balance-link" href="https://platform.minimaxi.com/user-center/payment/balance" target="_blank" rel="noreferrer">查看 API 余额（MiniMax 控制台）</a><div class="help">这是标准 API Key 的账户余额入口，不是 Token Plan 套餐额度。</div></div>'
for _page_name in ("PAGE", "SETUP_PAGE"):
    _page = globals()[_page_name]
    _page = _page.replace(
        '<div class="field minimax-only"><label>API Key 文件</label><div class="actions"><input id="minimax_api_key_file">',
        '<div class="field minimax-only"><label>服务 API Key / Token 文件</label><div class="actions"><input id="minimax_api_key_file">',
    )
    _page = _page.replace(
        '<div class="field minimax-only"><label>API Key 文件</label><div class="actions"><input id="minimax_api_key_file" placeholder="例如 ~/Downloads/credentials/minimax-api.txt">',
        '<div class="field minimax-only"><label>服务 API Key / Token 文件</label><div class="actions"><input id="minimax_api_key_file" placeholder="例如 ~/Downloads/credentials/minimax-api.txt">',
    )
    _page = _page.replace(
        '<button type="button" data-choose="minimax_api_key_file">选择文件</button></div></div>',
        '<button type="button" data-choose="minimax_api_key_file">选择文件</button></div>' + _balance_link + '</div>',
    )
    _hub_key_field = (
        '<div class="field stt-hub-only"><label>stt-hub Token 文件</label><div class="actions"><input id="stt_hub_api_key_file"><button type="button" data-choose="stt_hub_api_key_file">选择文件</button></div><div class="help">仅私有 stt-hub 使用；与 MiniMax API Key 分开保存。</div></div>'
        if _page_name == "PAGE"
        else '<div class="field stt-hub-only"><label>stt-hub Token 文件</label><div class="actions"><input id="stt_hub_api_key_file" placeholder="例如 ~/Library/Application Support/PlugScribe/stt-hub.token"><button type="button" data-choose="stt_hub_api_key_file">选择文件</button></div><div class="help">仅私有 stt-hub 使用；与 MiniMax API Key 分开保存。</div></div>'
    )
    _page = _page.replace(
        '<div class="field minimax-only"><label>服务模型</label>',
        _hub_key_field + '<div class="field minimax-only"><label>服务模型</label>',
        1,
    )
    _page = _page.replace(
        "document.querySelectorAll('.provider-advanced').forEach(e=>e.style.display=e.classList.contains('provider-'+p)?'block':'none');document.querySelector('#provider-help')",
        "document.querySelectorAll('.provider-advanced').forEach(e=>e.style.display=e.classList.contains('provider-'+p)?'block':'none');document.querySelectorAll('.stt-hub-only').forEach(e=>e.style.display=p==='stt-hub'?'block':'none');document.querySelectorAll('.minimax-official-only').forEach(e=>e.style.display=p==='minimax'?'block':'none');document.querySelector('#provider-help')",
    )
    globals()[_page_name] = _page


def _markdown_for_task(task: Any) -> str:
    if not task["markdown_path"]:
        return ""
    try:
        return Path(task["markdown_path"]).read_text(encoding="utf-8")
    except OSError:
        return ""


def _render(template: str, token: str) -> str:
    return template.replace("__PLUGSCRIBE_TOKEN__", token)


def _static_file(path: str) -> tuple[bytes, str] | None:
    """Read one built frontend asset without allowing path traversal."""
    try:
        candidate = (STATIC_DIR / path.lstrip("/")).resolve()
        candidate.relative_to(STATIC_DIR.resolve())
    except (OSError, ValueError):
        return None
    if not candidate.is_file():
        return None
    content_type = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
    if content_type.startswith("text/") or content_type in {"application/javascript", "application/json"}:
        content_type += "; charset=utf-8"
    try:
        return candidate.read_bytes(), content_type
    except OSError:
        return None


# Keep the first-run credential field distinct from the private stt-hub token.
# The key is sent only to the Keychain endpoint, never in setup/preflight/save.
_legacy_key_field = SETUP_PAGE[SETUP_PAGE.index('<div class="field minimax-only"><label>服务 API Key / Token 文件</label>'):SETUP_PAGE.index('<div class="field stt-hub-only">')]
SETUP_PAGE = SETUP_PAGE.replace(
    _legacy_key_field,
    '<div class="field minimax-official-only"><label>MiniMax API Key</label>'
    '<input id="minimax_api_key" type="password" autocomplete="new-password" placeholder="输入后保存到 PlugScribe 钥匙串">'
    '<div class="help">仅保存在这台 Mac 的 PlugScribe 钥匙串中。</div></div>',
    1,
)
SETUP_PAGE = SETUP_PAGE.replace(
    'id="model_path" placeholder="例如 ~/Models/ggml-large-v3-turbo.bin"',
    'id="model_path" value="~/Models/ggml-base.bin"',
    1,
)
SETUP_PAGE = SETUP_PAGE.replace(
    '<button type="button" data-choose="model_path">选择文件</button></div></div>',
    '<button type="button" data-choose="model_path">选择文件</button>'
    '<button type="button" id="install-local-model">安装模型</button></div>'
    '<div class="help">约 142 MiB；下载后自动校验。</div></div>',
    1,
)
SETUP_PAGE = SETUP_PAGE.replace("'minimax_api_key_file',", "", 1)
SETUP_PAGE = SETUP_PAGE.replace(
    '<div class="field minimax-official-only">',
    '<span id="minimax-balance-link" hidden><a href="https://platform.minimaxi.com/user-center/payment/balance">MiniMax 余额</a></span><div class="field minimax-official-only">',
    1,
)
SETUP_PAGE = SETUP_PAGE.replace(
    "const p=await preflight();if(!p.ok)return;const r=await fetch('/api/setup/save'",
    "const key=document.querySelector('#minimax_api_key');"
    "if(document.querySelector('#transcription_provider').value==='minimax'&&key&&key.value){"
    "try{const kr=await fetch('/api/settings/minimax-credentials',{method:'POST',headers:{'Content-Type':'application/json','X-PlugScribe-Token':TOKEN},body:JSON.stringify({api_key:key.value})});"
    "const kd=await kr.json();if(!kr.ok||!kd.accepted)throw Error(kd.error||'API Key 保存失败');key.value=''}"
    "catch(e){checks({items:[{status:'error',label:'MiniMax API Key',message:e.message||'保存失败'}]});return}}"
    "const p=await preflight();if(!p.ok)return;const r=await fetch('/api/setup/save'",
    1,
)
SETUP_PAGE = SETUP_PAGE.replace(
    '</script></body></html>',
    "document.querySelector('#install-local-model').addEventListener('click',async()=>{"
    "const button=document.querySelector('#install-local-model');button.disabled=true;button.textContent='下载中…';"
    "try{const r=await fetch('/api/local-runtime/install',{method:'POST',headers:{'Content-Type':'application/json','X-PlugScribe-Token':TOKEN},body:JSON.stringify({model_path:document.querySelector('#model_path').value})});"
    "const d=await r.json();if(!r.ok||!d.accepted)throw Error(d.error||d.message||'模型安装失败');"
    "checks({items:[{status:'ok',label:'本机模型',message:'模型已安装并校验'}]})}"
    "catch(e){checks({items:[{status:'error',label:'本机模型',message:e.message||'下载失败，请重试'}]})}"
    "finally{button.disabled=false;button.textContent='安装模型'}});</script></body></html>",
    1,
)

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

        def _redirect(self, location: str, status: int = 302) -> None:
            self.send_response(status)
            self.send_header("Location", location)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _library_mismatch(self, requested_library_id: str, current_library_id: str) -> None:
            self._json({
                "error": "library_not_on_this_node",
                "requested_library_id": requested_library_id,
                "current_library_id": current_library_id,
            }, 421)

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

        def _shutdown_after_stop(self) -> None:
            """Wait outside the request thread, then stop serve_forever."""
            def waiter() -> None:
                while True:
                    service.stop(timeout=0.5)
                    status = getattr(service, "worker_status", "stopped")
                    if status not in {"starting", "running", "stopping"}:
                        break
                # BaseServer.shutdown must run from a different thread than
                # serve_forever; this watcher is deliberately that thread.
                self.server.shutdown()

            threading.Thread(target=waiter, name="plugscribe-exit", daemon=True).start()

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = unquote(parsed.path)
            if path in ROOT_STATIC_ASSETS:
                asset = _static_file(path)
                if asset is None:
                    self._send("Not found", "text/plain; charset=utf-8", HTTPStatus.NOT_FOUND)
                else:
                    self._send(asset[0], ROOT_STATIC_ASSETS[path])
                return
            if path.startswith("/assets/"):
                asset = _static_file(path)
                if asset is None:
                    self._send("Not found", "text/plain; charset=utf-8", HTTPStatus.NOT_FOUND)
                else:
                    self._send(asset[0], asset[1])
                return
            if path in {"/", "/settings"}:
                built_index = STATIC_DIR / "index.html"
                if built_index.is_file():
                    template = built_index.read_text(encoding="utf-8")
                else:
                    template = PAGE if service.configured else SETUP_PAGE
                if not service.configured and getattr(service, "config_error", None):
                    message = html.escape(str(service.config_error))
                    template = template.replace('<div id="config-error" class="error" style="display:none"></div>', f'<div id="config-error" class="error">配置需要修正：{message}</div>')
                self._send(_render(template, self.server.plugscribe_token), "text/html; charset=utf-8")
                return
            if path.startswith("/v/"):
                parts = path.split("/")
                if len(parts) == 5 and parts[1] == "v" and parts[3] == "r":
                    requested_library_id, recording_key = parts[2], parts[4]
                    database = service.database
                    current_library_id = database.get_state("library_id") if database else None
                    if database is None or not is_valid_library_id(requested_library_id) or not is_valid_recording_key(recording_key):
                        self._send("Not found", "text/plain; charset=utf-8", HTTPStatus.NOT_FOUND)
                        return
                    if requested_library_id != current_library_id:
                        self._library_mismatch(requested_library_id, str(current_library_id or ""))
                        return
                    task = database.task_by_hash(recording_key)
                    if task is None:
                        self._send("Not found", "text/plain; charset=utf-8", HTTPStatus.NOT_FOUND)
                        return
                    suffix = _recording_anchor_suffix(parsed.query, _audio_duration(task["imported_path"]))
                    self._redirect(f"/#recording={requested_library_id}:{recording_key}{suffix}")
                    return
                self._send("Not found", "text/plain; charset=utf-8", HTTPStatus.NOT_FOUND)
                return
            if path == "/api/status":
                self._json(service.snapshot())
                return
            if path == "/api/v1/libraries":
                database = service.database
                current_library_id = database.get_state("library_id") if database else None
                items = []
                if database is not None and current_library_id:
                    items.append({
                        "library_id": current_library_id,
                        "display_name": "PlugScribe 录音库",
                        "recording_count": database.recording_count(),
                    })
                self._json({"items": items, "current_library_id": current_library_id})
                return
            if path.startswith("/api/v1/libraries/"):
                parts = path.removeprefix("/api/v1/libraries/").split("/")
                database = service.database
                current_library_id = database.get_state("library_id") if database else None
                if len(parts) == 2 and parts[1] == "recordings":
                    requested_library_id = parts[0]
                    if not is_valid_library_id(requested_library_id):
                        self._json({"error": "找不到录音"}, HTTPStatus.NOT_FOUND)
                        return
                    if requested_library_id != current_library_id:
                        self._library_mismatch(requested_library_id, str(current_library_id or ""))
                        return
                    query = parse_qs(parsed.query)
                    try:
                        limit = int(query.get("limit", ["10"])[0])
                        offset = int(query.get("offset", ["0"])[0])
                        result = RecordingService(database).search(
                            library_id=requested_library_id,
                            query=query.get("q", query.get("query", [None]))[0],
                            date_from=query.get("date_from", [None])[0],
                            date_to=query.get("date_to", [None])[0],
                            limit=limit,
                            offset=offset,
                        )
                    except (TypeError, ValueError) as error:
                        self._json({"error": str(error)}, HTTPStatus.BAD_REQUEST)
                        return
                    self._json(result)
                    return
                if len(parts) == 3 and parts[1] == "recordings":
                    requested_library_id, recording_key = parts[0], parts[2]
                    if not is_valid_library_id(requested_library_id) or not is_valid_recording_key(recording_key):
                        self._json({"error": "找不到录音"}, HTTPStatus.NOT_FOUND)
                        return
                    if requested_library_id != current_library_id:
                        self._library_mismatch(requested_library_id, str(current_library_id or ""))
                        return
                    task = database.task_by_hash(recording_key) if database else None
                    recording = service.recording(task["id"]) if task is not None else None
                    self._json(recording or {"error": "找不到录音"}, HTTPStatus.OK if recording else HTTPStatus.NOT_FOUND)
                    return
                self._json({"error": "找不到录音"}, HTTPStatus.NOT_FOUND)
                return
            if path == "/api/recordings":
                query = parse_qs(parsed.query)
                try:
                    limit = int(query.get("limit", ["100"])[0])
                    offset = int(query.get("offset", ["0"])[0])
                except ValueError:
                    self._json({"error": "分页参数无效"}, HTTPStatus.BAD_REQUEST)
                    return
                self._json(service.recordings(
                    query=query.get("query", [None])[0],
                    status=query.get("status", [None])[0],
                    limit=limit,
                    offset=offset,
                ))
                return
            if path.startswith("/api/recordings/by-key/"):
                recording_key = path.removeprefix("/api/recordings/by-key/")
                if "/" in recording_key or not is_valid_recording_key(recording_key):
                    self._json({"error": "找不到录音"}, HTTPStatus.NOT_FOUND)
                    return
                database = service.database
                current_library_id = database.get_state("library_id") if database else None
                query = parse_qs(parsed.query)
                requested_library_id = (query.get("library_id") or [None])[0]
                if requested_library_id is not None:
                    if not is_valid_library_id(requested_library_id):
                        self._json({"error": "找不到录音"}, HTTPStatus.NOT_FOUND)
                        return
                    if requested_library_id != current_library_id:
                        self._library_mismatch(requested_library_id, str(current_library_id or ""))
                        return
                task = database.task_by_hash(recording_key) if database else None
                if task is None:
                    self._json({"error": "找不到录音"}, HTTPStatus.NOT_FOUND)
                    return
                recording = service.recording(task["id"])
                self._json(recording or {"error": "找不到录音"}, HTTPStatus.OK if recording else HTTPStatus.NOT_FOUND)
                return
            if path.startswith("/api/recordings/"):
                recording_id = path.removeprefix("/api/recordings/")
                if "/" not in recording_id:
                    recording = service.recording(recording_id)
                    self._json(recording or {"error": "找不到录音"}, HTTPStatus.OK if recording else HTTPStatus.NOT_FOUND)
                    return
            if path == "/api/settings":
                self._json(service.public_settings())
                return
            if path == "/api/runtime":
                self._json(service.runtime())
                return
            if path == "/api/update":
                self._json(service.update_status())
                return
            if path == "/api/diarization":
                self._json(service.diarization_status())
                return
            if path == "/api/voiceprints":
                self._json(service.voiceprint_status())
                return
            if path == "/api/local-runtime":
                self._json(service.local_runtime_status())
                return
            if path == "/api/devices":
                self._json({"items": service.devices()})
                return
            if path == "/api/volumes/candidates":
                self._json(service.volume_candidates())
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
                    self._json(_task_json(task, include_preview=True, library_id=database.get_state("library_id") if database else None))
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
                if path == "/api/lifecycle/exit":
                    confirm = values.get("confirm", False)
                    if not isinstance(confirm, bool):
                        raise ValueError("退出确认参数无效")
                    result = service.request_exit(confirm=confirm)
                    self._json(result, HTTPStatus.OK if result.get("accepted") else HTTPStatus.CONFLICT)
                    if result.get("accepted"):
                        self._shutdown_after_stop()
                elif path in {"/api/setup/preflight", "/api/settings/preflight"}:
                    self._json(service.preflight(values, preserve_existing=path == "/api/settings/preflight"))
                elif path in {"/api/setup/choose", "/api/settings/choose"}:
                    self._json(service.choose_path(str(values.get("kind") or "")))
                elif path in {"/api/setup/save", "/api/settings/save"}:
                    result = service.save_configuration(values, preserve_existing=path == "/api/settings/save")
                    self._json(result, HTTPStatus.OK if result.get("accepted") else HTTPStatus.BAD_REQUEST)
                elif path == "/api/actions/scan":
                    self._json(service.enqueue("scan"))
                elif path == "/api/actions/update-check":
                    self._json(service.update_status(force=True))
                elif path == "/api/actions/update-prepare":
                    result = service.update_prepare()
                    self._json(result, HTTPStatus.OK if result.get("accepted") else HTTPStatus.CONFLICT)
                elif path == "/api/actions/update-install":
                    result = service.update_install(force=True)
                    self._json(result, HTTPStatus.OK if result.get("accepted") else HTTPStatus.CONFLICT)
                elif path == "/api/actions/update-launch":
                    result = service.update_launch()
                    self._json(result, HTTPStatus.OK if result.get("accepted") else HTTPStatus.CONFLICT)
                elif path == "/api/actions/update-channel":
                    result = service.set_update_channel(str(values.get("channel") or ""))
                    self._json(result, HTTPStatus.OK if result.get("accepted") else HTTPStatus.BAD_REQUEST)
                elif path == "/api/actions/dismiss-announcement":
                    result = service.dismiss_announcement(str(values.get("id") or ""))
                    self._json(result, HTTPStatus.OK)
                elif path == "/api/actions/retry":
                    self._json(service.enqueue("retry", task_id=values.get("task_id") or None))
                elif path == "/api/actions/retranscribe":
                    self._json(service.enqueue("retranscribe", task_id=values.get("task_id") or None))
                elif path == "/api/actions/open":
                    kind = values.get("kind")
                    if kind not in {"markdown", "txt", "srt", "output"} or not isinstance(values.get("task_id"), str):
                        raise ValueError("打开操作参数无效")
                    result = service.open_task_path(values["task_id"], kind)
                    self._json(result, HTTPStatus.OK if result.get("accepted") else HTTPStatus.BAD_REQUEST)
                elif path == "/api/settings/login-start":
                    if not isinstance(values.get("enabled"), bool):
                        raise ValueError("登录启动开关参数无效")
                    self._json(service.login_start(values["enabled"]))
                elif path == "/api/settings/authorize-volume":
                    if not isinstance(values.get("root"), str) or not values["root"].strip():
                        raise ValueError("设备路径参数无效")
                    result = service.authorize_volume(values["root"])
                    self._json(result, HTTPStatus.OK if result.get("accepted") else HTTPStatus.BAD_REQUEST)
                elif path == "/api/settings/ui-language":
                    self._json(service.set_ui_language(str(values.get("ui_language") or "")))
                elif path == "/api/settings/title-provider":
                    result = service.save_title_provider(values)
                    self._json(result, HTTPStatus.OK if result.get("accepted") else HTTPStatus.BAD_REQUEST)
                elif path == "/api/settings/minimax-credentials":
                    result = service.save_minimax_credentials(values)
                    self._json(result, HTTPStatus.OK if result.get("accepted") else HTTPStatus.BAD_REQUEST)
                elif path == "/api/settings/stt-hub-credentials":
                    result = service.save_stt_hub_credentials(values)
                    self._json(result, HTTPStatus.OK if result.get("accepted") else HTTPStatus.BAD_REQUEST)
                elif path == "/api/settings/minimax-credentials/check":
                    self._json(service.check_minimax_credentials(values))
                elif path == "/api/diarization/install":
                    self._json(service.install_diarization_models())
                elif path == "/api/voiceprints/remove":
                    if not isinstance(values.get("profile_id"), str):
                        raise ValueError("声纹档案参数无效")
                    self._json(service.remove_voiceprint(values["profile_id"]))
                elif path.startswith("/api/recordings/") and path.endswith("/voiceprint"):
                    recording_id = path.removeprefix("/api/recordings/").removesuffix("/voiceprint")
                    if not recording_id or "/" in recording_id or not isinstance(values.get("speaker"), str):
                        raise ValueError("说话人参数无效")
                    self._json(service.enroll_recording_voiceprint(recording_id, values["speaker"]))
                elif path == "/api/local-runtime/install":
                    requested_path = values.get("model_path")
                    result = service.install_local_model(requested_path if requested_path is not None else None)
                    self._json(result, HTTPStatus.OK if result.get("accepted") else HTTPStatus.BAD_REQUEST)
                elif path == "/api/settings/title-provider/check":
                    self._json(service.check_title_provider(values))
                elif path.startswith("/api/recordings/") and path.endswith("/title/generate"):
                    recording_id = path.removeprefix("/api/recordings/").removesuffix("/title/generate")
                    if not recording_id or "/" in recording_id:
                        raise ValueError("录音参数无效")
                    self._json(service.request_title(recording_id, force=bool(values.get("replace_manual"))))
                else:
                    self._json({"accepted": False, "action_id": None, "task_id": None, "message": "找不到操作", "error": "不支持的接口"}, HTTPStatus.NOT_FOUND)
            except (KeyError, ValueError, TypeError, OSError, json.JSONDecodeError) as error:
                self._json({"accepted": False, "action_id": None, "task_id": None, "message": "请求无效", "error": str(error)}, HTTPStatus.BAD_REQUEST)

        def do_PATCH(self) -> None:  # noqa: N802
            if not self._write_allowed():
                self._json({"accepted": False, "message": "拒绝写操作", "error": "仅允许本地页面写入"}, HTTPStatus.FORBIDDEN)
                return
            path = unquote(urlparse(self.path).path)
            try:
                values = self._body()
                if path == "/api/settings":
                    result = service.save_configuration(values, preserve_existing=True)
                    self._json(result, HTTPStatus.OK if result.get("accepted") else HTTPStatus.BAD_REQUEST)
                    return
                if path.startswith("/api/recordings/") and path.endswith("/title"):
                    recording_id = path.removeprefix("/api/recordings/").removesuffix("/title")
                    title = values.get("title")
                    if not recording_id or "/" in recording_id or not isinstance(title, str):
                        raise ValueError("标题参数无效")
                    self._json(service.set_manual_title(recording_id, title))
                    return
                if path.startswith("/api/recordings/") and path.endswith("/speaker"):
                    recording_id = path.removeprefix("/api/recordings/").removesuffix("/speaker")
                    if not recording_id or "/" in recording_id or not isinstance(values.get("speaker"), str):
                        raise ValueError("说话人参数无效")
                    self._json(service.edit_recording_speaker(recording_id, values))
                    return
                self._json({"accepted": False, "message": "找不到操作", "error": "不支持的接口"}, HTTPStatus.NOT_FOUND)
            except (KeyError, ValueError, TypeError, OSError, json.JSONDecodeError) as error:
                self._json({"accepted": False, "message": "请求无效", "error": str(error)}, HTTPStatus.BAD_REQUEST)

        def log_message(self, format: str, *args: Any) -> None:
            return

    return Handler


def create_server(service: Any, *, host: str = "127.0.0.1", port: int = 8765,
                  token: str | None = None) -> ThreadingHTTPServer:
    """Create the loopback API server.

    Native shells provide the token out-of-band so a second process cannot
    accidentally create a server with a different write credential.
    """
    server = ThreadingHTTPServer((host, port), make_handler(service))
    if token is not None and (not isinstance(token, str) or len(token) < 24):
        raise ValueError("显式 PlugScribe 令牌必须至少 24 个字符")
    server.plugscribe_token = token or secrets.token_urlsafe(24)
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
