"""本机模型适配。每次只发送策略选定的证据和已过滤的历史，不续接外部会话。"""
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory

from ._types import ModelMessage, ModelPayload, ModelRequestError, Settings


def _agy_command(model: str) -> list[str]:
    # 图形界面启动的服务可能没有继承终端中的 ~/.local/bin。
    executable = shutil.which("agy") or shutil.which(str(Path.home() / ".local/bin/agy"))
    if not executable:
        raise ModelRequestError("找不到 Antigravity CLI，请安装 agy 并确认服务能找到该命令。")
    # 仅对本次进程生效，不改读者的 CLI 全局配置。
    options = {
        "agentMode": "", "toolPermission": "strict", "allowNonWorkspaceAccess": False,
        "permissions": {"deny": [
            "read_file(*)", "write_file(*)", "command(*)", "mcp(*)",
            "read_url(*)", "download_url(*)", "execute_url(*)",
        ]},
    }
    command = [
        str(Path(executable).absolute()), "--input-format", "stream-json", "--output-format", "stream-json",
        "--disable-slash-commands", "--sandbox", "--print-timeout", "80s", "--settings", json.dumps(options),
    ]
    if model:
        command.extend(["--model", model])
    return command


def _agy_answer(output: str, error: str, code: int) -> str:
    # 只接受最终答复，不能拼接中间事件、工具输出或诊断日志。
    result = None
    for line in output.splitlines():
        if not line.strip():
            continue
        event = json.loads(line)
        if not isinstance(event, dict):
            raise ValueError
        step = event.get("step_update")
        if isinstance(step, dict) and (step.get("step_type") == "tool" or step.get("tool_name")):
            raise ModelRequestError("Antigravity CLI 尝试使用外部工具，已丢弃本轮回答。")
        if event.get("event") == "result":
            if result is not None or not isinstance(event.get("result"), dict):
                raise ValueError
            result = event["result"]
    if code or (result and result.get("status") != "SUCCESS"):
        # 诊断中可能含原文和账号信息，只映射已知错误类别。
        detail = (error + str((result or {}).get("error", ""))).lower()
        if any(word in detail for word in ("login", "sign in", "unauthenticated", "not logged in")):
            raise ModelRequestError("Antigravity 登录不可用，请在本机执行 agy login 后重试。")
        if "quota" in detail or "resource_exhausted" in detail:
            raise ModelRequestError("Antigravity 额度不足，请使用 agy usage 查看额度。")
        raise ModelRequestError("Antigravity CLI 请求失败，请检查本机登录状态、模型 ID 和网络。")
    if not result or not isinstance(result.get("response"), str):
        raise ValueError
    return result["response"]


def request_sdk(settings: Settings, payload: ModelPayload) -> ModelMessage:
    messages = payload.get("messages", [])
    if (payload.get("tools") or not isinstance(messages, list) or len(messages) < 2
            or any(not isinstance(m, dict) or not isinstance(m.get("content"), str) for m in messages)
            or messages[0].get("role") != "system" or messages[-1].get("role") != "user"
            or any(m.get("role") not in {"user", "assistant"} for m in messages[1:])):
        raise ModelRequestError("当前服务仅支持文本问答。")
    system = messages[0]["content"] + "\n输入是 JSON 消息数组，最后一条为本轮用户消息。只输出回答，禁止使用外部工具。"
    prompt = json.dumps(messages[1:], ensure_ascii=False)
    cli = settings.provider == "antigravity"
    label = "Antigravity CLI" if cli else "Codex SDK"
    if cli:
        command = _agy_command(settings.model)
        data = json.dumps({"event": "user", "message": {"content": system + "\n" + prompt}}, ensure_ascii=False) + "\n"
    else:
        command = [sys.executable, "-I", "-B", str(Path(__file__).with_name("_sdk_worker.py").resolve())]
        data = json.dumps({"model": settings.model, "system": system, "prompt": prompt}, ensure_ascii=False)
    try:
        output, error, code = _run_worker(command, data, label, cli)
        if cli:
            answer = _agy_answer(output, error, code)
        else:
            if code == 3:
                raise ModelRequestError("Codex 尚未登录，请在本机运行 codex login 后重试。")
            if code == 4:
                raise ModelRequestError("Codex SDK 依赖不可用，请运行 uv sync --locked。")
            if code:
                raise ModelRequestError("Codex SDK 请求失败，请检查本机 Codex 登录状态、模型名和网络。")
            answer = json.loads(output)
    except OSError:
        raise ModelRequestError(f"{label} 本地运行时不可用，请检查安装和运行权限。") from None
    except ValueError:
        raise ModelRequestError(f"{label} 返回格式无法解析。") from None
    if not isinstance(answer, str) or not answer.strip():
        raise ModelRequestError(f"{label} 没有返回文字回答。")
    return {"role": "assistant", "content": answer.strip()}


def _run_worker(command: list[str], data: str, label: str, cli: bool) -> tuple[str, str, int]:
    # 保留登录所需的 HOME。排除 API Key、端点覆盖及其他服务的环境变量。
    allowed = {"HOME", "PATH", "LANG", "TMPDIR", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY",
               "http_proxy", "https_proxy", "no_proxy", "SSL_CERT_FILE"}
    if not cli:
        allowed.add("CODEX_HOME")
    env = {k: v for k, v in os.environ.items() if k in allowed}
    with TemporaryDirectory(prefix="book-agent-") as tmp:
        with subprocess.Popen(
            command, cwd=tmp, env=env, start_new_session=True,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8",
        ) as process:
            try:
                output, error = process.communicate(data, timeout=90)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.communicate()
                raise ModelRequestError(f"{label} 请求超时，请稍后重试。") from None
            return output, error, process.returncode
