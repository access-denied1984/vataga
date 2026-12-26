#!/usr/bin/env bash
# The parts of the new app: install the locked packages, check the types, build the stories, run them in a browser.
# CI and the machine check both call this file.
set -euo pipefail

if ! command -v node >/dev/null 2>&1; then
    echo "Node 24 is needed for the story tests: node not found" >&2
    exit 1
fi

cd "$(dirname "${BASH_SOURCE[0]}")"
npm ci
npx playwright install ${GITHUB_ACTIONS:+--with-deps} chromium
npm run types
npm run test-storybook
