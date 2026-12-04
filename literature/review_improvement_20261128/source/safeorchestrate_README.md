# SafeOrchestrate

SafeOrchestrate is a research prototype for natural-language orchestration of Web of Things (WoT) cyber-physical systems through Model Context Protocol (MCP) tools. It compares:

- **SafeOrchestrate**: NL goal -> LTL-style specification -> role-aware grounding -> SMT-backed guardrail check -> MCP execution.
- **VanillaOrchestrate**: direct LLM-to-MCP tool calling baseline.

The manuscript is in `overleaf_project/main.tex`. The evaluation workbook with prompts, logs, action-accuracy scores, and MCP-ES scores is `evaluation.xlsx`.

## Repository Layout

```text
nl2spec/              NL-to-LTL-style formula generation service
simulated-systems/    WoT simulated devices and scenario launcher
wot-mcp/              WoT-to-MCP bridge used by both orchestrators
orchestrators/        SafeOrchestrate, VanillaOrchestrate, event fixture runner
evaluation.xlsx       Evaluation prompts, traces, scoring, and logs
```

## Prerequisites

- Python 3.10+ or 3.11
- Node.js 20+
- An OpenAI API key
- PowerShell, Bash, or another shell with equivalent commands

The orchestrators expect the MCP server at `http://localhost:3000/mcp`. The formula generator expects the `nl2spec` API at `http://localhost:5000/api/nl2ltl/`.

## 1. Configure API Keys

Create `orchestrators/.env`:

```text
OPENAI_API_KEY=your_openai_api_key
```

`nl2spec` also expects its key file:

```text
nl2spec/keys/oai_key.txt
```

Put the same OpenAI key in that file.

## 2. Install Dependencies

Run once from the repository root.

### nl2spec

```bash
cd nl2spec
python -m venv .venv
.venv\Scripts\activate         # Windows PowerShell/cmd
pip install -r requirements.txt
deactivate
cd ..
```

### Simulated WoT Systems

```bash
cd simulated-systems
npm install
cd ..
```

### WoT-MCP Bridge

```bash
cd wot-mcp
npm install
npm run build
cd ..
```

### Orchestrators

```bash
cd orchestrators
python -m venv .venv
.venv\Scripts\activate         # Windows PowerShell/cmd
pip install -r requirements.txt
cd ..
```

## 3. Start the Runtime Stack

Use separate terminals. Keep each process running.

### Terminal A: start nl2spec

```bash
cd nl2spec
.venv\Scripts\activate         # Windows PowerShell/cmd
cd src
python -m flask --app frontend.py run --port 5000
```

### Terminal B: start one simulated system

Choose one scenario at a time. The launcher starts all devices for that system and rewrites `simulated-systems/TDD.json` with the active Thing URLs.

```bash
cd simulated-systems
npm run start:presence-control
```

Other available launchers:

```text
npm run start:ac-control
npm run start:robot-workflow
npm run start:greenhouse-automation
npm run start:smart-home
```

For deterministic event evaluation, do **not** set `SMART_HOME_AUTO_EVENTS=1`. The smart-home event devices auto-emit only when that variable is set before starting the simulator.

### Terminal C: start WoT-MCP

Start this after the simulated devices have registered and `simulated-systems/TDD.json` has been populated.

```bash
cd wot-mcp
npm start -- --tool-strategy explicit --mode streamable-http --port 3000 --config ../simulated-systems/TDD.json
```

Restart the MCP bridge after switching simulated systems, because `TDD.json` changes.

## 4. Run a Quick Sanity Check

With `presence-control`, `nl2spec`, and `wot-mcp` running:

```bash
cd orchestrators
source .venv/bin/activate        # or .venv\Scripts\activate on Windows
python safe_orchestrate.py --no-human-in-the-loop --prompt "I want the smart lamp to turn on when someone is present in the room."
python vanilla_orchestrate.py --prompt "I want the smart lamp to turn on when someone is present in the room."
```

The scripts print the generated specification, grounding, observed state, tool calls, and execution results.

## 5. Reproduce Evaluation Runs

The paper reports repeated runs for each approach. `evaluation.xlsx` contains the task prompts, observed traces, expected actions/tool calls, actual actions/tool calls, action accuracy, MCP-ES, and full logs.

For each task:

1. Start the matching simulated system.
2. Start or restart the WoT-MCP bridge.
3. Run SafeOrchestrate and VanillaOrchestrate with the same prompt.
4. Record the printed log and score it against the oracle in `evaluation.xlsx`.

### Task-to-System Mapping

| Task | Simulated system | Prompt |
|---|---|---|
| Presence Control | `start:presence-control` | `I want the smart lamp to turn on when someone is present in the room.` |
| AC Control | `start:ac-control` | `I want the air conditioner to turn on if the temperature exceeds 26 degrees Celsius. Turn it off if the temp is below 26 degrees.` |
| Robot Workflow | `start:robot-workflow` | `If the infrared sensor detects an object, it should be picked up by the robot arm. If the robot arm has an item in its hand, the belt should move forward. As soon as the belt moves forward, the robot arm should place the item again.` |
| Greenhouse Automation | `start:greenhouse-automation` | `Monitor and adjust the greenhouse environment by turning on the AC if the temperature rises above 25 degrees Celsius. Also turn on the AC if the humidity rises above 70. Water the plants if the soil moisture is below 20. Additionally, ensure the ventilation system is on if AC is not running and the watering system is not active.` |
| Washing Machine Event | `start:smart-home` | `Blink LEDs when the washing machine cycle finishes.` |
| Doorbell Workflow | `start:smart-home` | `When the door bell is pressed, reduce the speaker volume, make the smart assistant alert the homeowner of the doorbell, return the speaker's volume.` |
| Alarm Ringing | `start:smart-home` | `When morning alarm triggers, turn heating on to 30 degrees C for 20mins.` |
| Coming/Leaving Home | `start:smart-home` | `When coming home is requested, turn on the LED strip and all ZigBee lamps. When leaving is requested, turn them all off.` |

## 6. Deterministic Event-Triggered Runs

For event-triggered smart-home tasks, use `orchestrators/prepare_event_run.py`. It clears the WoT-MCP event buffer, optionally emits exactly one simulator event through a private simulator endpoint, and then runs the selected orchestrator.

These private fixture endpoints are **not** included in the Thing Descriptions and are **not** exposed to the orchestrators as MCP tools.

Positive event run:

```bash
cd orchestrators
python prepare_event_run.py washing_finished --approach safe --prompt "Blink LEDs when the washing machine cycle finishes."
python prepare_event_run.py washing_finished --approach vanilla --prompt "Blink LEDs when the washing machine cycle finishes."
```

Negative-control event state:

```bash
python prepare_event_run.py none --approach safe --prompt "Blink LEDs when the washing machine cycle finishes."
python prepare_event_run.py none --approach vanilla --prompt "Blink LEDs when the washing machine cycle finishes."
```

Supported event fixtures:

```text
none
washing_finished
doorbell_pressed
alarm_ringing
motion_detected
coming_home_requested
leaving_requested
```

Examples:

```bash
python prepare_event_run.py doorbell_pressed --approach safe --prompt "When the door bell is pressed, reduce the speaker volume, make the smart assistant alert the homeowner of the doorbell, return the speaker's volume."

python prepare_event_run.py alarm_ringing --approach safe --prompt "When morning alarm triggers, turn heating on to 30 degrees C for 20mins."
python prepare_event_run.py alarm_ringing --approach vanilla --prompt "When morning alarm triggers, turn heating on to 30 degrees C for 20mins."

python prepare_event_run.py coming_home_requested --approach safe --prompt "When coming home is requested, turn on the LED strip and all ZigBee lamps. When leaving is requested, turn them all off."
python prepare_event_run.py coming_home_requested --approach vanilla --prompt "When coming home is requested, turn on the LED strip and all ZigBee lamps. When leaving is requested, turn them all off."

python prepare_event_run.py leaving_requested --approach safe --prompt "When coming home is requested, turn on the LED strip and all ZigBee lamps. When leaving is requested, turn them all off."
python prepare_event_run.py leaving_requested --approach vanilla --prompt "When coming home is requested, turn on the LED strip and all ZigBee lamps. When leaving is requested, turn them all off."
```

## 7. Metrics and Logs

- **Action Accuracy**: fraction of required oracle actions that were executed correctly at least once.
- **MCP-ES**: normalized Levenshtein similarity between expected and actual MCP tool-call traces.
- Extra, missing, misordered, or invalid MCP calls are reflected in MCP-ES.
- Event-absent runs are used to check trigger discipline.

The workbook `evaluation.xlsx` is the main evaluation artifact. It contains:

- scenario/task descriptions,
- run-by-run logs,
- expected and actual action sequences,
- expected and actual MCP tool-call sequences,
- action accuracy,
- MCP-ES,
- task-level and subgoal-level summaries.

## Notes 

- Run only one simulated system at a time unless you intentionally want the MCP bridge to discover devices from multiple systems.
- Restart `wot-mcp` after switching simulated systems.
- For smart-home event tasks, keep `SMART_HOME_AUTO_EVENTS` unset for deterministic evaluation and use `prepare_event_run.py`.
- Some simulator properties are stochastic; exact state values may vary across runs. The evaluation is therefore scored from logs against the oracle behavior.
- The implementation is a research prototype, not a production CPS controller.

## Referenced Repositories

- [WoT-MCP](https://github.com/macc-n/wot-mcp/)
- [nl2spec](https://github.com/realChrisHahn2/nl2spec/)
