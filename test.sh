#!/bin/sh
set -eu
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1
python3 -c 'from pathlib import Path; compile(Path("game-share").read_bytes(), "game-share", "exec")'
python3 test_game_share_v65.py
python3 game-share --version
python3 game-share --config game-share-config.example.json validate-config
python3 game-share --config game-share-config.example.json presets minecraft
python3 game-share --config game-share-config.example.json preset valheim
