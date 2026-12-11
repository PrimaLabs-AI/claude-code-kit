# PrimaLabs kit for Claude Code

Run Claude Code on open models served by PrimaLabs, switch back to Claude any time, and see what each query costs.

Five small files. Standard tools only: bash, curl, python3 (3.9+). Mac or Linux.

| File | What it does |
|---|---|
| `claude-prima.sh` | Adds a `claude-prima` command to your shell. It starts Claude Code on PrimaLabs; plain `claude` stays on Anthropic. |
| `primalabs.settings.json` | Claude Code settings for PrimaLabs: base URL, which PrimaLabs model sits in each `/model` slot, and the status line. No key inside. Loaded only by `claude-prima`, never merged into your own `~/.claude/settings.json`. |
| `prima-claude` | Setup check and launcher: tests your key and model, then starts Claude Code on PrimaLabs. |
| `prima_metrics.py` | The status line and the report: cost per query, cache hit, speed, and what the same tokens would cost on Claude. |
| `prima-report` | Prints a per-query table after a session. |

## Install

1. Get an API key at dashboard.primalabs.ai.
2. Install the kit:

```bash
git clone https://github.com/PrimaLabs-AI/claude-code-kit.git && cd claude-code-kit
mkdir -p ~/.primalabs && cp prima-claude prima-report prima_metrics.py claude-prima.sh primalabs.settings.json ~/.primalabs/ && chmod +x ~/.primalabs/prima-claude ~/.primalabs/prima-report
echo 'source ~/.primalabs/claude-prima.sh' >> ~/.zshrc && source ~/.zshrc
```

Use `~/.bashrc` instead if you use bash.

3. Store the key. On a Mac, in Keychain (paste the key when asked):

```bash
security add-generic-password -a "$USER" -s primalabs-api-key -w
```

On Linux, or for one terminal only: `export PRIMALABS_API_KEY=<your key>`.

4. Check it works:

```bash
~/.primalabs/prima-claude --check
```

## Use it

| Want | Do |
|---|---|
| Claude Code on PrimaLabs | `claude-prima` |
| A specific PrimaLabs model | `claude-prima --model primalabs-ai/<model id>` |
| Another model mid-session | `/model`, then pick a row marked (PrimaLabs) |
| Back to Claude | `/exit`, then `claude` |
| Both at once | Two terminal tabs |
| A team default | Share `primalabs.settings.json`; each person keeps their own key |

The status line shows the model, cost per query and in total, the same tokens priced on Claude Opus 5.5, cache hit and speed. After a session, run `~/.primalabs/prima-report` from the same folder for a per-query table. To compare with another Claude model: `PRIMA_BASELINE=sonnet-5-5 claude-prima`.

## What the numbers mean

- **Cost**: your token counts times the prices from `/v1/models`. The dashboard is the billing record.
- **Same tokens on Claude**: Claude list prices applied to the same token counts. An estimate: tokenizers differ, and another model may take a different number of turns.
- **Cache hit**: cached input as a share of all input in the session. Switching models starts a fresh cache.
- **Speed (tok/s)**: output tokens divided by the time from your prompt to the end of the reply, as Claude Code logs it. It includes the wait for the first token, so it reads lower than raw decode speed.
- The kit reads Claude Code's local session logs. Their format can change between Claude Code versions; if an update breaks the numbers, update the kit.

## What it touches

- Your key is read from `PRIMALABS_API_KEY` or Keychain and passed to the Claude Code process only. It is never written to a file.
- Network calls go only to `api.primalabs.ai` (prices from `/v1/models`, a test request in `--check`, and Claude Code's own requests).
- The metrics scripts read Claude Code's local session logs and the price cache in `~/.cache/primalabs`. Nothing is uploaded.

## Uninstall

```bash
rm -rf ~/.primalabs ~/.cache/primalabs
security delete-generic-password -a "$USER" -s primalabs-api-key
```

Then remove the `source ~/.primalabs/claude-prima.sh` line from `~/.zshrc`.

## Help

support@primalabs.ai
