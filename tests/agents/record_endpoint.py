"""Records tests/agents/data/endpoint_recorded.txt: what a fake model server that requires a key receives from the real clients when
the adapter gives them the endpoint (url and key file of the run).

    python -m tests.agents.record_endpoint

Hermes runs with a temporary `HOME`/`HERMES_HOME` whose profile holds no key at all; Codex with a temporary `CODEX_HOME`. The key is
synthetic. For each client the server's `Authorization` headers are written for a run that has the key (`Bearer <key>`) and one that has
none (answered 401, so the run fails).
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).parent
DATA = HERE / "data"
KEY = "synthetic-endpoint-key"
COMMAND = "python -m tests.agents.record_endpoint  # adapter -> the real client; the model server answers 401 without `Bearer <key>`"
GOOD = json.dumps({"verdict": "done", "data": {"summary": "all done"}})


def headers(server) -> list:
    return sorted({("Bearer " + KEY) if h == f"Bearer {KEY}" else ("none" if h is None else "other") for h in server.auth})


def codex_case(with_key: bool) -> dict:
    from tests.agents.fake_responses import FakeResponses
    from tests.agents.specs import spec
    from vataga.agents import codex, protocol
    home, work, run = (Path(tempfile.mkdtemp(prefix=name)) for name in ("codexhome", "work", "run"))
    (home / "config.toml").write_text("suppress_unstable_features_warning = true\n")
    key = run / "key"
    key.write_text(KEY)
    os.environ.update(CODEX_HOME=str(home))
    with FakeResponses([{"text": GOOD}] * 3, key=KEY) as server:
        endpoint = protocol.Endpoint(server.url, str(key) if with_key else None)
        outcome = codex.run(run, spec(folder=str(work), tmpdir=str(work), hooks=(), tools=(), mcp_servers={}, resume=None, endpoint=endpoint,
                                      model="m", client={"write_mode": "workspace-write"}, title="Recorded"), {"hidden": [], "secret_env": {}})
        return {"verdict": outcome["verdict"], "authorization": headers(server)}


def hermes_case(with_key: bool) -> dict:
    from tests.agents import record_hermes
    from tests.agents.fake_chat import FakeChat
    from tests.agents.specs import spec
    with FakeChat([{"text": GOOD}] * 3, key=KEY) as server:
        box = record_hermes.Sandbox(server.url)
        try:
            for folder in (box.hermes, box.hermes / "profiles" / "work"):       # the profiles hold no key
                text = (folder / "config.yaml").read_text().replace("  api_key: synthetic-key\n", "")
                (folder / "config.yaml").write_text(text)
            from vataga.agents import hermes, protocol
            work, run = Path(tempfile.mkdtemp(prefix="work", dir=box.root)), Path(tempfile.mkdtemp(prefix="run", dir=box.root))
            key = box.root / "key"
            key.write_text(KEY)
            endpoint = protocol.Endpoint(server.url, str(key) if with_key else None)
            outcome = hermes.run(run, spec(folder=str(work), tmpdir=str(work), hooks=(), tools=(), mcp_servers={}, resume=None, endpoint=endpoint,
                                           model="fake", client={"profile": "work"}, title="Recorded"), {"hidden": [], "secret_env": {}})
            return {"verdict": outcome["verdict"], "authorization": headers(server)}
        finally:
            box.close()


def main() -> None:
    sys.path.insert(0, str(HERE.parent.parent))
    version = {name: subprocess.run([name, "--version"], capture_output=True, text=True).stdout.splitlines()[0] for name in ("codex", "hermes")}
    lines = [f"codex: {version['codex']}", f"hermes: {version['hermes']}", f"command: {COMMAND}", ""]
    for client, case in (("codex", codex_case), ("hermes", hermes_case)):
        for with_key in (True, False):
            lines.append(f"{client} key_file={'given' if with_key else 'absent'}: {json.dumps(case(with_key))}")
    (DATA / "endpoint_recorded.txt").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
