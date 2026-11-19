# Agent Tools

A collection of skills and plugins for AI coding agents.

## Interactive Screencasts

Turn a web interface into a self-running demo with a choreographed cursor, real interface interactions, and optional narration or music. The [skill](skills/record-interactive-screencasts/SKILL.md) includes a browser recording engine. Open the generated demo in desktop Chrome or Edge and grant tab capture when you want to record it. FFmpeg is optional for compressing the exported recording.

### Codex

```sh
codex plugin marketplace add smartynov/agent-tools
codex plugin add interactive-screencasts@smartynov-agent-tools
```

### Claude Code

Run these commands in a Claude Code session.

```text
/plugin marketplace add smartynov/agent-tools
/plugin install interactive-screencasts@smartynov-agent-tools
```

### Install the skill on its own

Use the skills CLI and select your agent when prompted.

```sh
npx skills add smartynov/agent-tools --skill record-interactive-screencasts
```

### Try it

> Use the Interactive Screencasts skill to make a 40-second demo of this interface. Show the dashboard, open a record, and finish with a preview and a Record video button.

## License

[MIT](LICENSE)
