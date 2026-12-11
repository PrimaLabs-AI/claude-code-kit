# PrimaLabs for Claude Code. Source this from ~/.zshrc or ~/.bashrc:
#   source ~/.primalabs/claude-prima.sh
#
#   claude-prima            Claude Code on PrimaLabs (settings in ~/.primalabs/primalabs.settings.json)
#   claude-prima --model primalabs-ai/DeepSeek-V4.1-Flash-1017    start on another PrimaLabs model
#   claude                  unchanged: your normal Claude Code on Anthropic models
#
# The key comes from PRIMALABS_API_KEY or the macOS Keychain item "primalabs-api-key".
# It is passed to that one claude process only and never written to a file.
claude-prima() {
  local key="${PRIMALABS_API_KEY:-}"
  if [ -z "$key" ] && command -v security >/dev/null 2>&1; then
    key="$(security find-generic-password -a "$USER" -s primalabs-api-key -w 2>/dev/null)"
  fi
  if [ -z "$key" ]; then
    echo "No PrimaLabs API key. Store it once: security add-generic-password -a \"\$USER\" -s primalabs-api-key -w" >&2
    return 1
  fi
  # Refresh model prices for the status line (keeps the last copy if this fails).
  local cache="$HOME/.cache/primalabs"
  mkdir -p "$cache"
  if curl -sSf -o "$cache/models.json.tmp" https://api.primalabs.ai/v1/models -H "Authorization: Bearer $key"; then
    mv "$cache/models.json.tmp" "$cache/models.json"
  else
    rm -f "$cache/models.json.tmp"
    echo "Warning: could not refresh PrimaLabs prices; status line uses the last copy." >&2
  fi
  env -u ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN="$key" \
    claude --settings "$HOME/.primalabs/primalabs.settings.json" "$@"
}
