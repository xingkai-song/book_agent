"""独立进程中的单轮 Codex SDK 调用。通过标准输入接收数据，工作目录为当次请求的空目录。"""
import json
import os
from pathlib import Path
import re
import sys
import tomllib


def _codex_options() -> tuple[str, ...]:
    # 保留本机登录。Codex 会合并用户级配置，空表无法关闭已配置的 MCP，需逐项禁用。
    home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
    config = home / "config.toml"
    servers = tomllib.loads(config.read_text()).get("mcp_servers", {}) if config.is_file() else {}
    if any(not re.fullmatch(r"[A-Za-z0-9_-]+", name) for name in servers):
        raise ValueError("无法隔离 MCP 配置")
    disabled = ("shell_tool", "unified_exec", "apps", "plugins", "hooks", "memories",
                "multi_agent", "js_repl", "remote_plugin")
    return (
        'web_search="disabled"', "notify=[]", "project_doc_max_bytes=0",
        'default_permissions="book_agent"', 'permissions.book_agent.filesystem={":workspace_roots"="read"}',
        *(f"features.{feature}=false" for feature in disabled),
        *(f"mcp_servers.{name}.enabled=false" for name in servers),
    )


def _codex(system: str, prompt: str, model: str) -> str:
    from openai_codex import ApprovalMode, Codex, CodexConfig

    with Codex(CodexConfig(cwd=os.getcwd(), config_overrides=_codex_options())) as client:
        if client.account().account is None:
            raise SystemExit(3)
        thread = client.thread_start(
            cwd=os.getcwd(), ephemeral=True, approval_mode=ApprovalMode.deny_all,
            model=model or None, base_instructions=system,
        )
        return thread.run(prompt).final_response or ""


def main() -> None:
    data = json.load(sys.stdin)
    answer = _codex(data["system"], data["prompt"], data["model"])
    json.dump(answer, sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    try:
        main()
    except ImportError:
        sys.exit(4)
    except Exception:
        # SDK 异常可能带请求正文或凭据，禁止把异常内容发回应用或浏览器。
        sys.exit(1)
