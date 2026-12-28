import assert from 'node:assert/strict';
import { execFileSync, spawnSync } from 'node:child_process';
import { cpSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync, symlinkSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { applyChanges, validate, checkoutGuard, settings, testEnv } from './sync-context.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const skill = 'skills/aepisode-context/SKILL.md';
const script = 'scripts/ai-context.mjs';
const suite = 'scripts/ai-context.test.mjs';
const read = file => readFileSync(file, 'utf8');
function put(file, data) {
  mkdirSync(dirname(file), { recursive: true });
  writeFileSync(file, data);
}
function fixture(t) {
  const dir = mkdtempSync(join(tmpdir(), 'aepisode-context-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const home = join(dir, 'context');
  for (const path of [skill, script, suite, 'sync-context.mjs', 'manifest.json', 'targets.json']) {
    cpSync(join(here, path), join(home, path));
  }
  return { dir, home };
}
function install(root, home, mirror = true) {
  for (const file of [script, suite]) put(join(root, file), read(join(home, file)));
  put(join(root, '.agents', skill), read(join(home, skill)));
  if (mirror) put(join(root, '.claude', skill), read(join(home, skill)));
}

test('canonical lookup suite in a temporary checkout', t => {
  t.diagnostic(validate());
});

test('local sync lifecycle, protected targets and conflicts', t => {
  const { dir, home } = fixture(t);
  // A candidate version need not be registered in the real manifest yet.
  put(join(home, skill), read(join(home, skill)) + '\nfixture baseline\n');
  const configs = JSON.parse(read(join(home, 'targets.json')));
  const paths = {};
  const env = testEnv(process.env);
  const git = (root, ...args) => execFileSync('git', ['-c', 'core.hooksPath=' + join(dir, 'no-hooks'),
    '-c', 'commit.gpgsign=false', '-c', 'core.autocrlf=false', '-c', 'user.name=Fixture',
    '-c', 'user.email=test@example.invalid', ...args], { cwd: root, env, stdio: 'pipe' });
  function run(status, ...args) {
    const r = spawnSync(process.execPath, ['sync-context.mjs', ...args], { cwd: home, env, encoding: 'utf8' });
    assert.equal(r.status, status, r.stdout + r.stderr);
    return r.stdout + r.stderr;
  }
  for (const [name, config] of Object.entries(configs)) {
    const root = paths[name] = join(dir, name);
    install(root, home, name !== 'ios');
    git(root, 'init', '-b', 'fixture');
    git(root, 'remote', 'add', 'origin', 'git@github.com:' + config.repository + '.git');
    if (name === 'ios') {
      const file = join(root, '.claude/skills');
      mkdirSync(dirname(file));
      if (process.platform === 'win32') {
        git(root, 'config', 'core.symlinks', 'false');
        put(file, '../.agents/skills');
        const hash = git(root, 'hash-object', '-w', '.claude/skills').toString().trim();
        git(root, 'update-index', '--add', '--cacheinfo', '120000,' + hash + ',.claude/skills');
      } else symlinkSync('../.agents/skills', file);
    }
    git(root, 'add', '.');
    git(root, 'commit', '-m', 'fixture');
  }
  put(join(home, 'paths.local.json'), JSON.stringify(paths));
  const manifest = join(home, 'manifest.json');
  const versions = [run(0, '--fingerprint').trim()];
  put(manifest, JSON.stringify({ versions }));
  run(0, '--check');
  run(2, '--target', 'unknown');
  const original = read(join(home, skill));
  put(join(home, skill), original + '\nrevision\n');

  run(2, '--apply');
  versions.push(run(0, '--fingerprint').trim());
  put(manifest, JSON.stringify({ versions }));
  assert.match(run(0), /--dry-run 5 changes/);
  run(1, '--check');
  const branchGuard = checkoutGuard(paths.be);
  git(paths.be, 'branch', '-m', 'develop');
  assert.throws(() => branchGuard.verify(), /HEAD/);
  assert.match(run(2, '--apply'), /브랜치/);
  git(paths.be, 'branch', '-m', 'feature');
  const headGuard = checkoutGuard(paths.be);
  git(paths.be, 'commit', '--allow-empty', '-m', 'head changed');
  assert.throws(() => headGuard.verify(), /HEAD/);
  const local = join(paths.android, script);
  const saved = read(local);
  put(local, 'local edit');
  assert.match(run(2, '--apply'), /CONFLICT/);
  assert.equal(read(join(paths.be, '.agents', skill)), original);
  assert.equal(read(local), 'local edit');
  git(paths.android, 'commit', '-am', 'independent edit');
  assert.match(run(2, '--apply'), /CONFLICT/);
  put(local, saved);
  git(paths.android, 'commit', '-am', 'restore fixture');
  run(0, '--apply', '--target', 'ios');
  assert.equal(read(join(paths.be, '.agents', skill)), original);
  run(0, '--check', '--target', 'ios');
  assert.match(run(0, '--apply'), /# pass [1-9]/);
  for (const root of [paths.be, paths.android]) {
    assert.equal(read(join(root, '.claude', skill)), read(join(home, skill)));
  }
  assert.match(run(0, '--apply'), /0 changes/);
  run(0, '--check');
  const androidSkill = join(paths.android, '.agents', skill);
  put(androidSkill, read(androidSkill).replaceAll('\n', '\r\n'));
  run(0, '--check');
  const link = join(paths.ios, '.claude/skills');
  if (process.platform === 'win32') put(link, '../wrong');
  else {
    rmSync(link);
    symlinkSync('../wrong', link);
  }
  assert.match(run(2, '--dry-run', '--target', 'ios'), /링크/);
  git(paths.be, 'remote', 'set-url', 'origin', 'https://github.com/other/wrong.git');
  assert.match(run(2, '--check'), /origin/);
});

test('failed write restores all original bytes', t => {
  const { dir } = fixture(t);
  const changes = ['one','two'].map(relative => {
    const file = join(dir, relative);
    const before = Buffer.from(relative + '\r\n');
    put(file, before);
    return { root: dir, relative, file, before, after: Buffer.from('new') };
  });
  assert.throws(() => applyChanges(changes, (file, data) => {
    writeFileSync(file, data);
    if (file === changes[1].file) throw Error('simulated');
  }), /simulated/);
  for (const e of changes) assert.deepEqual(readFileSync(e.file), e.before);
});

test('rollback preserves concurrent edits and identifies the affected path', t => {
  const { dir } = fixture(t);
  const changes = ['one', 'two'].map(relative => {
    const file = join(dir, relative);
    put(file, 'old');
    return { root: dir, relative, file, before: Buffer.from('old'), after: Buffer.from('new') };
  });
  assert.throws(() => applyChanges(changes, (file, data) => {
    writeFileSync(file, data);
    if (file === changes[1].file) {
      put(changes[0].file, 'editor');
      throw Error('simulated');
    }
  }), /수동 복구 필요: .*one/);
  assert.equal(read(changes[0].file), 'editor');
  assert.equal(read(changes[1].file), 'old');
});

test('configuration rejects invalid versions, repositories and duplicate paths', t => {
  const { dir, home } = fixture(t);
  const targets = JSON.parse(read(join(home, 'targets.json')));
  const paths = { be: dir, android: dir };
  const hash = 'a'.repeat(64);
  for (const versions of [undefined, hash, [], [hash, hash], ['invalid']]) {
    assert.throws(() => settings(targets, paths, { versions }, ['be']), /manifest/);
  }
  const manifest = { versions: [hash] };
  assert.throws(() => settings(targets, paths, manifest, ['be', 'android']), /중복 경로/);
  assert.throws(() => settings(targets, paths, manifest, ['ios']), /절대 경로/);
  targets.be.repository = targets.android.repository;
  assert.throws(() => settings(targets, paths, manifest, ['be']), /targets/);
});

test('validation subprocess receives only runtime variables', () => {
  assert.deepEqual(testEnv({ Path: 'bin', TMP: 'tmp', GITHUB_TOKEN: 'fake',
    OPENAI_API_KEY: 'fake', NODE_OPTIONS: 'fake', NODE_TEST_CONTEXT: 'fake' }),
  { Path: 'bin', TMP: 'tmp' });
});
