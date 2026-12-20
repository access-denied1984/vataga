# vataga

A Hermes desktop plugin: the engine's own page in one tab, the Telegram buttons of the engine's questions, and the command gate of the engine's runs.

- `dashboard/` - the backend in the Hermes gateway. It calls `vataga engine endpoint`. Route: `GET /page` (see `dashboard/plugin_api.py`).
- `desktop/plugin.js` - the window: a sidebar entry and the page embedded in a frame.

`vataga install` links this folder into `~/.hermes/plugins/` and every profile, like the other plugins, and runs `vataga engine setup --host hermes` (it enables this plugin in every profile of `agents.hermes.profiles` with `hermes -p <profile> plugins enable vataga`, refuses an `agents.hook_wait` at or above a profile's `plugins.hook_callback_timeout`, and writes `telegram.via = "hermes"` into the machine's `engine.toml` only when that key is not set there).

With `telegram.via = "hermes"` the gateway loads `register(ctx)`, which adds a Telegram handler for the `sp:` buttons of the engine's questions; it forwards each tap to the local API (`POST /api/answer-tap`).

## The command gate (`gate.py`)

A Hermes session of a vataga run is one with a map file `~/.local/state/vataga/hermes-sessions/<session id>` (`{"socket", "hook_wait", "env_names", "plugin": 1}`, written by the vataga adapter, which owns the socket `<run home>/adapter.sock`). Every other session, the owner's own chat included, is left alone. For a mapped session `register(ctx)` adds:

- `pre_tool_call`: asks the adapter (`before_tool`, the map file's `hook_wait` seconds at most); a deny, a timeout or any failure answers `{"action": "block", "message"}`.
- `transform_tool_result`: asks `after_tool`; a text answer replaces the result, any failure replaces it with `blocked: hook failed`.
- `subagent_start`: copies the parent's map file to the child's session id, so a subagent is gated too.
- the session env: the first time a mapped session is seen, `ctx.register_session_env(env_names, resolver)`; the resolver asks `env`. The registration is released once the map file is gone.

The ids, argument names and behaviours it relies on are recorded from the real client in `tests/data/hermes_plugin_recorded.txt` (made by `tests/data/hermes_recorder/record.py`). The file uses the standard library only.

## Tests

```bash
python -m pytest -q plugins/vataga/tests
```
