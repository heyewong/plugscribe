from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import Config, write_example
from .app import run_app
from .benchmark import markdown_report, run_benchmark
from .lock import SingleInstanceLock
from .pipeline import Pipeline
from .ui import serve


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="plugscribe",
        description="PlugScribe：可靠导入录音并用本地 Whisper 生成带时间戳的 Markdown。",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    init = subparsers.add_parser("init", help="生成示例配置文件")
    init.add_argument("config", type=Path, help="配置文件路径")

    for name, help_text in (
        ("run", "持续扫描来源目录并处理队列"),
        ("scan", "扫描一次来源目录并处理发现的录音"),
        ("status", "查看任务阶段和错误"),
    ):
        command = subparsers.add_parser(name, help=help_text)
        if name != "status":
            command.add_argument("--config", required=True, type=Path)
        else:
            command.add_argument("--config", required=True, type=Path)
        if name == "scan":
            command.add_argument(
                "--file",
                type=Path,
                help="只处理来源目录中的一个音频文件；不填写则扫描全部文件",
            )

    retry = subparsers.add_parser("retry", help="重试失败任务")
    retry.add_argument("--config", required=True, type=Path)
    retry.add_argument("task_id", nargs="?", help="任务 ID；省略则重试全部失败任务")

    ui = subparsers.add_parser("ui", help="启动本地状态界面")
    ui.add_argument("--config", required=True, type=Path)
    ui.add_argument("--host", default="127.0.0.1")
    ui.add_argument("--port", default=8765, type=int)
    ui.add_argument("--open", action="store_true", help="启动后尝试打开浏览器")

    app = subparsers.add_parser("app", help="启动后台处理和本地操作界面（M2 Beta）")
    app.add_argument("--config", required=True, type=Path)
    app.add_argument("--host", default="127.0.0.1")
    app.add_argument("--port", default=8765, type=int)
    app.add_argument("--open", action="store_true", help="启动后尝试打开浏览器")

    windows_backend = subparsers.add_parser("windows-backend", help=argparse.SUPPRESS)
    windows_backend.add_argument("--config", required=True, type=Path)
    windows_backend.add_argument("--host", default="127.0.0.1")
    windows_backend.add_argument("--port", default=0, type=int)
    windows_backend.add_argument("--auth-token", required=True)

    benchmark = subparsers.add_parser("benchmark", help="用 TXT/SRT 基准分析转录文字与分段")
    benchmark.add_argument("--audio", required=True, type=Path)
    benchmark.add_argument("--hypothesis", required=True, type=Path, help="PlugScribe transcript.json")
    benchmark.add_argument("--reference-txt", required=True, type=Path)
    benchmark.add_argument("--reference-srt", required=True, type=Path)
    benchmark.add_argument("--output", required=True, type=Path, help="输出报告 JSON 路径")
    return parser


def _pipeline(config_path: Path) -> Pipeline:
    return Pipeline(Config.load(config_path))


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "init":
        path = write_example(args.config)
        print(f"已写入示例配置：{path}")
        return 0
    if args.command == "app":
        try:
            run_app(args.config, host=args.host, port=args.port, open_browser=args.open)
        except KeyboardInterrupt:
            print("\n已停止。")
        except (ValueError, OSError, RuntimeError) as error:
            print(f"错误：{error}", file=sys.stderr)
            return 1
        return 0
    if args.command == "windows-backend":
        from .windows_backend import main as windows_backend_main
        return windows_backend_main([
            "--config", str(args.config), "--host", args.host,
            "--port", str(args.port), "--auth-token", args.auth_token,
        ])
    if args.command == "benchmark":
        try:
            report = run_benchmark(args.audio, args.hypothesis, args.reference_txt, args.reference_srt)
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            markdown_path = args.output.with_suffix(".md")
            markdown_path.write_text(markdown_report(report), encoding="utf-8")
            print(json.dumps({
                "json": str(args.output),
                "markdown": str(markdown_path),
                "engine": report["processing"].get("engine"),
                "content_cer": report["text"]["content_only"]["cer"],
                "segment_count": report["segmentation"]["hypothesis_segments"],
            }, ensure_ascii=False, indent=2))
            return 0
        except (OSError, ValueError, json.JSONDecodeError) as error:
            print(f"错误：{error}", file=sys.stderr)
            return 1
    try:
        pipeline = _pipeline(args.config)
        if args.command == "ui":
            serve(pipeline.config, config_path=args.config, host=args.host, port=args.port, open_browser=args.open)
            return 0
        with SingleInstanceLock(pipeline.config.app_data_dir / "worker.lock"):
            if args.command == "run":
                print(f"开始监视：{pipeline.config.source_dir}")
                print("按 Ctrl-C 停止；设备未连接时会保持等待。")
                pipeline.run_forever()
            elif args.command == "scan":
                print(json.dumps(pipeline.scan_once(args.file), ensure_ascii=False, indent=2))
            elif args.command == "retry":
                ids = pipeline.retry(args.task_id)
                print(f"已处理重试任务：{len(ids)}")
                for task_id in ids:
                    print(task_id)
            elif args.command == "status":
                tasks = pipeline.db.list_tasks()
                if not tasks:
                    print("暂无任务。")
                for task in tasks:
                    error = f"；错误：{task['last_error']}" if task["last_error"] else ""
                    print(
                        f"{task['id']}  {task['status']}/{task['stage']}  "
                        f"{task['original_filename']}  重试 {task['retry_count']}{error}"
                    )
    except KeyboardInterrupt:
        print("\n已停止。")
        return 0
    except (ValueError, OSError, RuntimeError, KeyError) as error:
        print(f"错误：{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
