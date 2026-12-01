# SDK Architecture Guide

This guide explains how the Hamilton VENUS Python SDK fits together, from VENUS on the instrument PC up to AI agents, fleets of instruments and orchestration software. It also helps you choose which option to use.

Each section ends with links to the detailed documentation.

---

## 1. The big picture

```
        Your tools and workflows
 ┌────────────────────────────────────────────────────────────────────────────┐
 │ Orchestrator        AI agents and apps          Desktop apps      Your own │
 │ software ("cards")  (Claude, AI Assistant app)  (SDK Studio,      Python   │
 │                                                  Script Manager)  scripts  │
 └──────┬─────────────────────┬─────────────────────────┬──────────────┬──────┘
        │ orchestrator_client │ MCP                     │ MCP          │
        ▼                     ▼                         ▼              │
   ┌─────────────────────────────┐                                     │
   │ MCP Hub (optional)          │  one connection, many instruments   │
   │ fleet dashboard + relay     │                                     │
   └──────────────┬──────────────┘                                     │
                  ▼                                                    │
   ┌─────────────────────────────┐                                     │
   │ MCP Spoke (one per          │  every SDK command as an MCP tool   │
   │ instrument PC)              │                                     │
   └──────────────┬──────────────┘                                     │
                  ▼                                                    ▼
   ┌────────────────────────────────────────────────────────────────────────┐
   │ Hamilton VENUS Python SDK   StarClient / VantageClient                 │
   │ typed commands, compound commands, devices, validation, run log        │
   └──────────────────────────────────┬─────────────────────────────────────┘
                                      │ VENUS WebAPI (HTTP + SignalR)
                                      ▼
   ┌────────────────────────────────────────────────────────────────────────┐
   │ Hamilton VENUS  ➜  STAR or Vantage instrument (+ benchtop devices)     │
   └────────────────────────────────────────────────────────────────────────┘
```

Every option, from a three-line script to a hub with an orchestrator, ends up calling the same SDK commands. The layers above the SDK add reach (other PCs, other people, other software) and convenience. They do not add a different set of instrument features, so you can start low and move up later without relearning the commands.

---

## 2. The layers, from the bottom up

### Layer 1: VENUS

VENUS is Hamilton's instrument software. It owns the instrument: firmware communication, deck and labware definitions, liquid classes, run control, run history and the operator dialogs. It also exposes a local WebAPI. **VENUS 6.6.1 or newer** is required, running on the instrument PC.

- Everything the SDK does on a real instrument or in VENUS simulation goes through VENUS. The SDK never talks to the firmware directly.
- The SDK installs a small VENUS method structure (`setup-venus-sdk`) that VENUS runs to execute SDK commands.
- Simulation mode runs the same commands against a simulated instrument: no hardware and no deck setup needed.

Learn more: [Getting Started](../examples/getting_started.md), [Authentication](../authentication.md), [Configuration](../configuration.md), [Installation](../../README.md#installation).

### Layer 2: The VENUS Python SDK (`hamilton_venus`)

The SDK is a Python library. `StarClient` (STAR) and `VantageClient` (Vantage) give you a typed method for every instrument operation: liquid handling, tips, transport, deck and labware, devices and diagnostics.

- **Basic commands** are one action each (`aspirate`, `dispense`, `tip_pickup`, `iswap_move_labware`...).
- **Compound commands** wrap a whole job in one call, with tip handling and batching built in: [add reagent, copy plate, hit picking, pool, replicate, serial dilution](../examples/compound_commands/README.md).
- **Standalone devices** (Heater Cooler, Inheco TEC and ODTC, tilt module, media fill) work alongside the instrument.
- **Safety and diagnostics:** error profiles and operator escalation, simulated error injection, a structured run log, and a script validator.
- Runs on the instrument PC, in Python 3.12 or newer.

```python
from hamilton_venus import StarClient

with StarClient(simulate=True) as star:
    star.instrument_init()
```

Learn more: [Documentation index](../README.md), [StarClient reference](../star_commands.md), [VantageClient reference](../vantage_commands.md), [Common Patterns](../examples/common_patterns.md), [Error Handling](../error_handling.md).

### Layer 3: The MCP spoke

The spoke (`hamilton-venus-mcp`) is a server that wraps the SDK in the **Model Context Protocol (MCP)**, an open standard that AI tools and other software use to call functions.

- Every SDK command is available as a tool, found automatically as the SDK grows.
- It adds a **session** that stays open between calls, a command journal, and **Stop / Resume / Resume From** recovery when a step fails.
- It can run a whole validated Python script, track a run, and show it to people (progress, prompts, a run summary).
- It reaches VENUS' own controls (pause, abort, run history) even for methods it did not start.
- Two ways to run it: **locally over stdio** (an AI app starts it on the instrument PC) or **on the network over HTTP** (a long-running process other PCs can reach, protected by a bearer token).

Learn more: [MCP Guide](../tools/mcp-guide.md), [Spoke README](../../tools/mcp_server/README.md), [MCP error monitoring](../tools/mcp-error-monitoring.md).

### Layer 4: The MCP hub

The hub (`hamilton-venus-mcp-hub`) is one MCP endpoint in front of many spokes, one per instrument PC. It needs Python only: no VENUS and no SDK on the hub PC.

- Call one instrument (`call_tool_on`) or all of them (`broadcast_tool_call`) through a single connection.
- A **fleet dashboard** shows each instrument's state, consumables, holds and pending operator prompts. Operators answer script errors from a browser.
- Failure isolation: an offline instrument fails only its own calls.

Learn more: [MCP Guide, Mode C](../tools/mcp-guide.md), [Hub README](../../tools/hamilton_venus_mcp_hub/README.md).

### Layer 5: The orchestrator client

`orchestrator_client` is a small, standard-library-only Python package for workflow engines that run each step as its own script (a "card"). A card calls a spoke or hub, does one thing and exits. The instrument session stays open on the spoke between cards.

- Typed `Instrument` methods mirror the SDK, so a card reads like an ordinary SDK script.
- **A held step pauses the workflow in place.** The card's call returns only once someone resumes it, so the workflow needs no error branches.
- `Instrument.local()` starts a private localhost-only spoke when the orchestrator runs on the instrument PC.
- Example cards are provided in the hub package's `examples` folder.

Learn more: [MCP Guide, Mode D](../tools/mcp-guide.md), [Orchestrator client](../../tools/orchestrator_client/).

---

## 3. Which option should I use?

| If you want to... | Use | Runs on | Layer |
|---|---|---|---|
| Write, version and run Python protocols yourself | **Python SDK** | Instrument PC | 2 |
| Run and monitor existing scripts from a window, with Simulate / Live toggle, pause and error prompts | **Script Manager** | Instrument PC | 2 + 3 |
| Build a protocol by dragging command cards, then export it as a script | **SDK Studio** | Instrument PC | 3 |
| Describe the task in plain language and have an AI run it, with approvals before real moves | **AI Assistant app** or **Claude Code / Claude Desktop with the Hamilton plugin** | Instrument PC | 3 |
| Let an AI or another system reach an instrument from a different PC | **Network spoke** | Instrument PC, used from anywhere | 3 |
| Manage several instruments, see them in one dashboard, answer errors from a browser | **MCP hub** | Any PC | 4 |
| Drive instruments from workflow or scheduling software, one step at a time | **Orchestrator client** (against a spoke or hub) | Orchestrator PC | 5 |

### Quick guidance

- **One instrument, one person, you write code:** the Python SDK.
- **One instrument, you prefer clicking to coding:** SDK Studio, then export a script when the flow is final.
- **One instrument, you prefer asking:** the AI Assistant app, or Claude with the Hamilton plugin.
- **Existing workflow software controls the lab:** a network spoke and the orchestrator client. This is the lowest-latency orchestration path. Use `Instrument.local()` if the software runs on the instrument PC.
- **More than one instrument:** add the hub for one connection, one dashboard and operator prompts in a browser.

---

## 4. Summary of each option

### Python SDK
Write ordinary Python and call `StarClient` or `VantageClient`. You have the most control: your own loops, files, data handling and libraries. Best for protocols that are developed, tested and kept in source control. Start in simulation, then go live by removing `simulate=True`.
**Docs:** [Getting Started](../examples/getting_started.md), [Common Patterns](../examples/common_patterns.md), [Liquid Handling](../examples/liquid_handling.md), [Compound Commands](../examples/compound_commands/README.md), [End-to-End Workflows](../examples/advanced/end_to_end_workflows.md), and the `example_scripts` folder of this repository.

### Script Manager (desktop app)
Keeps shortcuts to your Python scripts and runs them from one window, with no changes to the scripts. Follow a run line by line, pause it, answer prompts and errors, and review consumables, sample tracking and a run summary. Best for operators who run approved scripts day to day.
**Docs:** [Script Manager](<../tools/script-manager.md>), [Log Viewer](<../tools/log-viewer.md>).

### SDK Studio (desktop app)
A drag-and-drop canvas of command cards, with variables, loops, conditions and a 3D deck view. Run all of a flow or any part of it, save flows, and export or import Python scripts. Best for developing a method without writing code, and for getting from an idea to a working script quickly. It runs through the MCP spoke.
**Docs:** [SDK Studio](<../tools/sdk-studio.md>).

### AI assistants (Claude Code, Claude Desktop, AI Assistant app)
An AI agent connects to the local spoke. It uses the Hamilton skills (liquid handling rules, labware compatibility, deck geometry, and more) and asks you before any real hardware moves. The **AI Assistant app** is a dedicated, locked-down chat app that shows simulation/live, deck layout and approvals as cards. Best for interactive work, prototyping, and turning a conversation into a reusable script.
**Docs:** [AI Assistants](../tools/ai-assistants.md), [AI Assistant app](<../tools/ai-assistant-app.md>).

### MCP spoke
The foundation of everything above Layer 2. Choose how to use it:

| Way of working | Best for |
|---|---|
| **Interactive session**, one command at a time | Exploring, short tasks, step-by-step control, recovery in place |
| **Whole-script run** (validated script runs on the spoke) | Long or loop-heavy protocols: no per-step network round trips |
| **Standalone devices** | Benchtop devices used without a session |
| **VENUS maintenance and control** | Daily/weekly maintenance, and pause/abort of any VENUS run |

Run it **locally over stdio** for one person on the instrument PC, or on the **network over HTTP** with a bearer token for anything off the PC.
**Docs:** [MCP Guide](../tools/mcp-guide.md), [Spoke README](../../tools/mcp_server/README.md).

### MCP hub
A single connection and dashboard for a fleet. Choose it when you have several instruments, want operators to answer errors from a browser, or need fleet-wide views such as consumable levels. It adds a network hop per call, so a tight step-by-step loop on one instrument is faster direct to the spoke.
**Docs:** [MCP Guide, Mode C](../tools/mcp-guide.md), [Hub README](../../tools/hamilton_venus_mcp_hub/README.md).

### Orchestrator client
For software that schedules and sequences work. Each step is a short script that uses the same typed command names as the SDK. Held steps pause the workflow and resume on request, and notifications (webhook or long-poll) tell your system when an instrument needs attention.
**Docs:** [MCP Guide, Mode D](../tools/mcp-guide.md), [MCP error monitoring](../tools/mcp-error-monitoring.md).

---

## 5. Things that apply to every option

- **Simulate first.** Every option can run in VENUS simulation, and every command behaves the same way. Test there, then go live.
- **Error handling.** Use the SDK's [error profiles](../error_handling.md) and [error simulation](../examples/error_simulation.md) to test recovery before a real run.
- **Run logs.** Every run produces a structured log you can open in the [Log Viewer](<../tools/log-viewer.md>).
- **Security.** On a network, always set a bearer token on spokes and the hub, and keep the dashboard on a trusted network. See the safety section of the [MCP Guide](../tools/mcp-guide.md).
- **Installation.** One installer sets up everything: [Installation](../../README.md#installation).
- **Command reference.** The same command names appear at every layer: [StarClient](../star_commands.md), [VantageClient](../vantage_commands.md).
