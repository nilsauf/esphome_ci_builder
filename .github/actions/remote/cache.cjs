'use strict';
// Use the exact bundled JavaScript from the pinned actions/cache checkout.
// The runner can switch YAMLs while the same workflow step is still running.
const fs = require('node:fs');
const path = require('node:path');
const {spawnSync} = require('node:child_process');

function entrypoint(mode) {
  const repo = path.resolve('.actions-cache');
  const dir = path.join(repo, mode);
  const manifest = fs.readFileSync(path.join(dir, 'action.yml'), 'utf8');
  const match = manifest.match(/^\s*main:\s*['"]?([.a-zA-Z0-9_/-]+)['"]?\s*(?:#.*)?$/m);
  const entry = match && path.resolve(dir, match[1]);
  if (!entry || !entry.startsWith(repo + path.sep) || !fs.existsSync(entry)) {
    throw Error('Cache action entrypoint not found');
  }
  return entry;
}

function run(mode, archive, key, prefix) {
  if (!['restore', 'save'].includes(mode) ||
      !/^esp-v3-[a-f0-9]{24}-[a-f0-9]{64}-[a-f0-9]{32}-[a-f0-9]{64}-(tools|objects)-$/.test(prefix) ||
      !key.startsWith(prefix) || !/^\d+-\d+-[a-f0-9]{16}$/.test(key.slice(prefix.length))) {
    throw Error('Unexpected cache input');
  }
  const entry = entrypoint(mode);
  const env = {...process.env, INPUT_PATH: archive, INPUT_KEY: key};
  if (mode === 'restore') {
    env['INPUT_RESTORE-KEYS'] = prefix;
    env['INPUT_FAIL-ON-CACHE-MISS'] = 'false';
    env['INPUT_LOOKUP-ONLY'] = 'false';
  }
  env.INPUT_ENABLECROSSOSARCHIVE = 'false';
  const child = spawnSync(process.execPath, [entry], {env, stdio: 'inherit', timeout: 450000, killSignal:'SIGKILL'});
  return child.status ?? 1;
}

if (require.main === module) {
  if (process.argv[2] === '--check') {
    for (const mode of ['restore', 'save']) entrypoint(mode);
    console.log('Cache entrypoints verified.');
  } else {
    process.exitCode = run(...process.argv.slice(2));
  }
}
module.exports = run;
