# close_claw

Filesystem-backed MVP for the AI development control system described in:

- `.kiro/specs/ai-dev-control-system`
- `close_claw.md`
- `PHASE1_PRACTICE_GUIDE.md`

Current implemented chain:

`Steward -> Architect -> ContractPreflight -> Architect Gate -> Tester -> Tester Gate -> Executor -> ImplementationPreflight -> ExecutorHarness -> Validator -> Promotion`

Core runtime entry points:

- `src/close_claw/pipeline.py`: end-to-end orchestration
- `src/close_claw/control_layer.py`: Steward, Gate flow, retry/dead-letter control plane
- `src/close_claw/executor_harness.py`: isolated sandbox execution
- `src/close_claw/promotion_layer.py`: canonical workspace apply and rollback handling

## Docker Validation

Build and run the full test suite in Docker only:

```powershell
docker compose up --build --abort-on-container-exit --exit-code-from test
```

Or use the already-built image directly:

```powershell
docker run --rm -v "C:\Users\YRQ\Documents\Playground\close_claw:/app" -w /app close_claw-test:latest pytest
```

The repository is intended to be validated in containers rather than on the host runtime.

## CLI Usage

The package now exposes a `close-claw` CLI.

The default live model backend is `glm-5` because it is currently the most reliable
choice for containerized verification with the configured Zhipu key. `glm-5.1` can
still be requested explicitly with `--glm-model glm-5.1`.

Run a task end to end:

```powershell
docker run --rm -it -v "C:\Users\YRQ\Documents\Playground\close_claw:/app" -w /app close_claw-test:latest `
  close-claw run `
  --workspace-root /app/runtime `
  --task "Build payment service" `
  --backend glm `
  --success-criteria "tests pass" `
  --key-constraints "python only" `
  --key-constraints "docker validation only" `
  --architect-gate-command "/approve architect approved" `
  --tester-gate-command "/approve tester approved" `
  --output json
```

Launch the interactive terminal control console for manual review:

```powershell
docker run --rm -it -e ZHIPUAI_API_KEY -v "C:\Users\YRQ\Documents\Playground\close_claw:/app" -w /app close_claw-test:latest `
  sh -lc "python -m pip install -e .[dev] >/tmp/close_claw_pip.log && `
  close-claw ui `
  --workspace-root /app/runtime/manual_ui"
```

The interactive console now launches as a full-screen Textual TUI with:

- left sidebar for session context, mascot, and stage checklist
- central intake form, gate briefing, diff, and summary views
- right sidebar for artifacts and recent events
- bottom command bar for natural-language review or `/approve` style commands
- runtime language switch with `F2`
- quit after the run with `q`

Then it will walk you through the `Architect Gate` and `Tester Gate` with:

- structured gate briefings
- live run HUD with stage states
- recommended review questions
- natural-language inquiry support
- `/approve`, `/reject`, `/edit`, `/diff`, and `/help`
- local inspection commands: `/status`, `/brief`, `/history`, `/artifacts`

Smoke-test the configured GLM backend directly:

```powershell
docker run --rm -it -e ZHIPUAI_API_KEY -v "C:\Users\YRQ\Documents\Playground\close_claw:/app" -w /app close_claw-test:latest `
  close-claw llm-smoke `
  --backend glm `
  --prompt "请只返回一句中文，表示 GLM 联通测试已通过。" `
  --output json
```

Inspect a persisted run:

```powershell
docker run --rm -it -v "C:\Users\YRQ\Documents\Playground\close_claw:/app" -w /app close_claw-test:latest `
  close-claw show-run `
  --workspace-root /app/runtime `
  --run-id run-xxxxxxxx `
  --output pretty
```

For retry scenarios or more complex scripted approvals, pass gate inputs as JSON:

```json
{
  "architect_gate": [["/approve architect approved"]],
  "tester_gate": [["/reject add more executable tests"], ["/approve tester approved"]]
}
```
