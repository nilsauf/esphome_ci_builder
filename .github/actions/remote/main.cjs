'use strict';
// Run as a JS action so the official cache entrypoints have their normal
// Actions runtime environment. No credentials are passed into build containers.
const {spawnSync} = require('node:child_process');
const path = require('node:path');
const runner = path.resolve(__dirname, '../../../runner.py');
const child = spawnSync('/usr/bin/python3', [runner], {
  stdio: 'inherit',
  env: {...process.env, ESP_ACTION_NODE: process.execPath}
});
process.exitCode = child.status ?? 1;
