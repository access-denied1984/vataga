"""A shared RunSpec builder for the agent tests."""
from vataga.agents import protocol


def spec(**more):
    base = dict(kind="role", role="worker", model="p:m", effort="high", endpoint=protocol.Endpoint("http://x/v1", "/k/file"),
                folder="/w", tmpdir="/t", prompt="go", resume="s0", verdicts=("done", "split"), result_schema={"required": ["summary"]},
                permission="write", hooks=(protocol.HookEntry("h", "before_tool", "shell", "gate", 5),), gate_data={"test_runs": {}},
                tool_env={"A": "b"}, tools=("browser",), mcp_servers={"browser": protocol.McpServer("srv", ("--x",))},
                client={"binary": "c"}, title="T", question_reply="no", result_retries=1)
    return protocol.RunSpec(**{**base, **more})
