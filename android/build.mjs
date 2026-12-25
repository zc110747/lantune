#!/usr/bin/env node
/**
 * MusicPlayer · 安卓端「无 gradle」构建
 * ------------------------------------------------------------------
 * 本机没有装 gradle（也没有 AGP），但 Android SDK 的 build-tools 是齐的。
 * 本脚本用最原始的官方工具链直接产出可安装的 signed APK：
 *
 *   aapt2 compile → aapt2 link → javac → d8 → 重写 zip → zipalign → apksigner
 *
 * 应用只用平台 API（MediaPlayer / SAF / 平台 View），零第三方依赖，
 * 所以不需要 gradle 与 Maven 仓库，离线也能出包。
 *
 * 用法（在仓库根或 android/ 下均可）:
 *   node android/build.mjs             构建 release APK → release/android/
 *   node android/build.mjs --install   构建后 adb install -r 到已连接的手机
 *   node android/build.mjs --launch    安装后再启动 MainActivity
 *   node android/build.mjs --debug     附加 android:debuggable=true（调试用，包名不变）
 *
 * 环境（可自动探测，找不到才报错）:
 *   JAVA_HOME       JDK 17+（Android Studio 自带的 jbr 也算；脚本会自动找注册表里的 Android Studio）
 *   ANDROID_HOME    SDK 根目录（含 build-tools/、platforms/、platform-tools/；也可由 PATH 里的 adb 反推）
 *
 * 首次构建会在 android/keystore/ 生成自签密钥（不入库），之后签名保持一致，
 * 升级安装不会被系统拒绝。
 */

import fs from 'node:fs';
import path from 'node:path';
import zlib from 'node:zlib';
import crypto from 'node:crypto';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const PROJECT = JSON.parse(fs.readFileSync(path.join(HERE, 'project.json'), 'utf8'));
const BUILD = path.join(HERE, 'build');
const SRC = path.join(HERE, 'app', 'src', 'main');
const JAVA_SRC = path.join(SRC, 'java');
const RES_DIR = path.join(SRC, 'res');
const ASSETS_DIR = path.join(SRC, 'assets');
const LIBS_DIR = path.join(HERE, 'app', 'libs');
const MANIFEST = path.join(SRC, 'AndroidManifest.xml');
const KEYSTORE_DIR = path.join(HERE, 'keystore');
const KEYSTORE = path.join(KEYSTORE_DIR, 'musicplayer-release.jks');
const KEYSTORE_PROPS = path.join(KEYSTORE_DIR, 'keystore.properties');
const OUT_DIR = path.join(HERE, '..', 'release', 'android');
const APK_NAME = `${PROJECT.name}-v${PROJECT.version}.apk`;

const argv = process.argv.slice(2);
const WANT_INSTALL = argv.includes('--install') || argv.includes('--launch');
const WANT_LAUNCH = argv.includes('--launch');
const WANT_DEBUG = argv.includes('--debug');

const c = {
  dim: (s) => `\x1b[2m${s}\x1b[0m`,
  ok: (s) => `\x1b[32m${s}\x1b[0m`,
  warn: (s) => `\x1b[33m${s}\x1b[0m`,
  bad: (s) => `\x1b[31m${s}\x1b[0m`,
};

const isFile = (p) => {
  try {
    return fs.statSync(p).isFile();
  } catch {
    return false;
  }
};

function die(msg) {
  console.error(`\n${c.bad('✗')} ${msg}\n`);
  process.exit(1);
}

function run(cmd, args, opts = {}) {
  const r = spawnSync(cmd, args, { encoding: 'utf8', cwd: opts.cwd || HERE });
  const out = `${r.stdout || ''}${r.stderr || ''}`;
  if (r.status !== 0) {
    die(`命令失败（退出码 ${r.status}）：\n  ${cmd} ${args.join(' ')}\n${out.trim()}`);
  }
  return out;
}

/** aapt2 / zipalign 等原生工具拿中文绝对路径会失败，统一用相对 android/ 的正斜杠路径 */
const R = (p) => path.relative(HERE, p).split(path.sep).join('/');

// --------------------------------------------------------------- 环境探测

function runQuiet(cmd, args) {
  const r = spawnSync(cmd, args, { encoding: 'utf8' });
  return r.status === 0 ? `${r.stdout || ''}` : '';
}

function hasJavac(home) {
  const exe = process.platform === 'win32' ? 'javac.exe' : 'javac';
  const java = process.platform === 'win32' ? 'java.exe' : 'java';
  return isFile(path.join(home, 'bin', exe)) && isFile(path.join(home, 'bin', java));
}

function findJavaHome() {
  const cands = [];
  if (process.env.JAVA_HOME) cands.push(process.env.JAVA_HOME);
  if (process.env.ANDROID_JAVA_HOME) cands.push(process.env.ANDROID_JAVA_HOME);
  if (process.env.ANDROID_STUDIO_HOME) cands.push(path.join(process.env.ANDROID_STUDIO_HOME, 'jbr'));
  const roots = [
    path.join(process.env.ProgramFiles || 'C:\\Program Files', 'Android', 'Android Studio', 'jbr'),
    path.join(process.env['ProgramFiles(x86)'] || 'C:\\Program Files (x86)', 'Android', 'Android Studio', 'jbr'),
    path.join(process.env.LOCALAPPDATA || '', 'Programs', 'Android Studio', 'jbr'),
    path.join(process.env.LOCALAPPDATA || '', 'Android', 'Android Studio', 'jbr'),
    '/Applications/Android Studio.app/Contents/jbr/Contents/Home',
  ];
  cands.push(...roots);
  const alive = cands.filter((d) => d && hasJavac(d));
  alive.sort((a, b) => {
    const v = (d) => {
      const m = /(?:jdk|jbr)[-_ ]?(\d+)/i.exec(path.basename(d));
      return m ? Number(m[1]) : 0;
    };
    return v(b) - v(a);
  });
  return alive[0] || null;
}

function findSdk() {
  const exe = process.platform === 'win32' ? 'adb.exe' : 'adb';
  const cands = [process.env.ANDROID_HOME, process.env.ANDROID_SDK_ROOT,
    path.join(process.env.LOCALAPPDATA || '', 'Android', 'Sdk')].filter(Boolean);

  // 由 PATH 里的 adb 反推 SDK 根目录：<sdk>/platform-tools/adb(.exe)
  const whereArgs = process.platform === 'win32' ? ['adb'] : ['adb'];
  const whereOut = runQuiet(process.platform === 'win32' ? 'where' : 'which', whereArgs);
  for (const line of whereOut.split(/\r?\n/)) {
    const p = line.trim();
    if (p && isFile(p)) {
      cands.push(path.dirname(path.dirname(p)));
    }
  }

  return cands.find((d) => isFile(path.join(d, 'platform-tools', exe))) || null;
}

function pickBuildTools(sdk) {
  const root = path.join(sdk, 'build-tools');
  let names = [];
  try {
    names = fs.readdirSync(root);
  } catch {
    die(`找不到 ${root}`);
  }
  const ver = (n) => n.split('.').map(Number);
  names = names
    .filter((n) => isFile(path.join(root, n, 'aapt2.exe')) || isFile(path.join(root, n, 'aapt2')))
    .sort((a, b) => {
      const x = ver(a);
      const y = ver(b);
      for (let i = 0; i < 3; i += 1) {
        if ((x[i] || 0) !== (y[i] || 0)) return (y[i] || 0) - (x[i] || 0);
      }
      return 0;
    });
  if (!names.length) die(`${root} 里没有可用的 build-tools`);
  return path.join(root, names[0]);
}

function pickAndroidJar(sdk) {
  const root = path.join(sdk, 'platforms');
  let names = [];
  try {
    names = fs.readdirSync(root);
  } catch {
    die(`找不到 ${root}`);
  }
  const api = (n) => {
    const m = /android-(\d+)/.exec(n);
    return m ? Number(m[1]) : -1;
  };
  names = names.filter((n) => isFile(path.join(root, n, 'android.jar'))).sort((a, b) => api(b) - api(a));
  if (!names.length) die(`${root} 里没有 android.jar`);
  return path.join(root, names[0], 'android.jar');
}

// --------------------------------------------------------------- 自签密钥

function readProperties(file) {
  const map = {};
  for (const line of fs.readFileSync(file, 'utf8').split(/\r?\n/)) {
    const t = line.trim();
    if (!t || t.startsWith('#')) continue;
    const i = t.indexOf('=');
    if (i > 0) map[t.slice(0, i).trim()] = t.slice(i + 1).trim();
  }
  return map;
}

function ensureKeystore(javaHome) {
  if (isFile(KEYSTORE) && isFile(KEYSTORE_PROPS)) {
    const props = readProperties(KEYSTORE_PROPS);
    if (props.storeFile && props.keyAlias && props.storePassword) {
      const storePath = path.isAbsolute(props.storeFile)
        ? props.storeFile
        : path.join(HERE, props.storeFile);
      if (isFile(storePath)) return props;
    }
  }

  fs.mkdirSync(KEYSTORE_DIR, { recursive: true });
  const password = crypto.randomBytes(18).toString('hex');
  const keytool = path.join(javaHome, 'bin', process.platform === 'win32' ? 'keytool.exe' : 'keytool');
  console.log(`  ${c.dim('·')} 生成自签密钥 ${c.dim('keystore/musicplayer-release.jks')}`);
  run(keytool, [
    '-genkeypair', '-noprompt',
    '-keystore', R(KEYSTORE),
    '-storetype', 'PKCS12',
    '-storepass', password,
    '-keypass', password,
    '-alias', 'musicplayer',
    '-keyalg', 'RSA', '-keysize', '2048', '-validity', '10000',
    '-dname', 'CN=MusicPlayer, OU=MusicPlayer, O=MusicPlayer, L=Shanghai, ST=Shanghai, C=CN',
  ]);
  fs.writeFileSync(KEYSTORE_PROPS, [
    '# 本地自签密钥配置（由 android/build.mjs 首次构建时生成，不入库）',
    'storeFile=keystore/musicplayer-release.jks',
    `storePassword=${password}`,
    'keyAlias=musicplayer',
    `keyPassword=${password}`,
    '',
  ].join('\n'), 'utf8');
  return readProperties(KEYSTORE_PROPS);
}

// --------------------------------------------------------------- zip 工具

const CRC_TABLE = (() => {
  const t = new Int32Array(256);
  for (let n = 0; n < 256; n += 1) {
    let v = n;
    for (let k = 0; k < 8; k += 1) v = v & 1 ? 0xEDB88320 ^ (v >>> 1) : v >>> 1;
    t[n] = v;
  }
  return t;
})();

function crc32(buf) {
  let v = -1;
  for (let i = 0; i < buf.length; i += 1) v = CRC_TABLE[(v ^ buf[i]) & 0xFF] ^ (v >>> 8);
  return (v ^ -1) >>> 0;
}

function writeZip(outPath, entries) {
  const locals = [];
  const centrals = [];
  let offset = 0;

  for (const e of entries) {
    const nameBuf = Buffer.from(e.name, 'utf8');
    const raw = e.data;
    const stored = !!e.store;
    const body = stored ? raw : zlib.deflateRawSync(raw, { level: 6 });
    const crc = crc32(raw);

    const lh = Buffer.alloc(30);
    lh.writeUInt32LE(0x04034b50, 0);
    lh.writeUInt16LE(20, 4);
    lh.writeUInt16LE(0, 6);
    lh.writeUInt16LE(stored ? 0 : 8, 8);
    lh.writeUInt16LE(0, 10);
    lh.writeUInt16LE(0x0021, 12);
    lh.writeUInt32LE(crc, 14);
    lh.writeUInt32LE(body.length, 18);
    lh.writeUInt32LE(raw.length, 22);
    lh.writeUInt16LE(nameBuf.length, 26);
    lh.writeUInt16LE(0, 28);
    locals.push(lh, nameBuf, body);

    const ch = Buffer.alloc(46);
    ch.writeUInt32LE(0x02014b50, 0);
    ch.writeUInt16LE(20, 4);
    ch.writeUInt16LE(20, 6);
    ch.writeUInt16LE(0, 8);
    ch.writeUInt16LE(stored ? 0 : 8, 10);
    ch.writeUInt16LE(0, 12);
    ch.writeUInt16LE(0x0021, 14);
    ch.writeUInt32LE(crc, 16);
    ch.writeUInt32LE(body.length, 20);
    ch.writeUInt32LE(raw.length, 24);
    ch.writeUInt16LE(nameBuf.length, 28);
    ch.writeUInt32LE(0, 38);
    ch.writeUInt32LE(offset, 42);
    centrals.push(ch, nameBuf);

    offset += lh.length + nameBuf.length + body.length;
  }

  const cd = Buffer.concat(centrals);
  const eocd = Buffer.alloc(22);
  eocd.writeUInt32LE(0x06054b50, 0);
  eocd.writeUInt16LE(entries.length, 8);
  eocd.writeUInt16LE(entries.length, 10);
  eocd.writeUInt32LE(cd.length, 12);
  eocd.writeUInt32LE(offset, 16);

  fs.writeFileSync(outPath, Buffer.concat([...locals, cd, eocd]));
}

function readZipEntries(file) {
  const buf = fs.readFileSync(file);
  let eocd = -1;
  for (let i = buf.length - 22; i >= Math.max(0, buf.length - 65558); i -= 1) {
    if (buf.readUInt32LE(i) === 0x06054b50) {
      eocd = i;
      break;
    }
  }
  if (eocd < 0) die('base.apk 不是有效 zip（找不到 EOCD）');
  const count = buf.readUInt16LE(eocd + 10);
  let p = buf.readUInt32LE(eocd + 16);
  const out = [];
  for (let i = 0; i < count; i += 1) {
    if (buf.readUInt32LE(p) !== 0x02014b50) die('base.apk 中央目录损坏');
    const method = buf.readUInt16LE(p + 10);
    const compSize = buf.readUInt32LE(p + 20);
    const nameLen = buf.readUInt16LE(p + 28);
    const extraLen = buf.readUInt16LE(p + 30);
    const commentLen = buf.readUInt16LE(p + 32);
    const localOff = buf.readUInt32LE(p + 42);
    const name = buf.toString('utf8', p + 46, p + 46 + nameLen);
    const lNameLen = buf.readUInt16LE(localOff + 26);
    const lExtraLen = buf.readUInt16LE(localOff + 28);
    const start = localOff + 30 + lNameLen + lExtraLen;
    const body = buf.subarray(start, start + compSize);
    out.push({ name, data: method === 0 ? Buffer.from(body) : zlib.inflateRawSync(body) });
    p += 46 + nameLen + extraLen + commentLen;
  }
  return out;
}

function walkSources(dir, ext, out = []) {
  for (const n of fs.readdirSync(dir)) {
    const p = path.join(dir, n);
    if (fs.statSync(p).isDirectory()) walkSources(p, ext, out);
    else if (n.endsWith(ext)) out.push(p);
  }
  return out;
}

// --------------------------------------------------------------- 主流程

console.log(`\nMusicPlayer · 安卓端构建 ${c.warn('manual / 无 gradle')}   ${new Date().toISOString().slice(0, 19).replace('T', ' ')}`);

const JAVA_HOME = findJavaHome();
if (!JAVA_HOME) {
  die('找不到 JDK（需要 17 或更高）。\n  设 JAVA_HOME 指向 JDK，或安装 Android Studio（脚本会自动用它的 jbr）。');
}
const SDK = findSdk();
if (!SDK) {
  die('找不到 Android SDK。\n  设 ANDROID_HOME 指向 SDK 根目录（需含 build-tools / platforms / platform-tools）。');
}
const BT = pickBuildTools(SDK);
const ANDROID_JAR = pickAndroidJar(SDK);
const EXE = process.platform === 'win32' ? '.exe' : '';
const AAPT2 = path.join(BT, 'aapt2' + EXE);
const ZIPALIGN = path.join(BT, 'zipalign' + EXE);
const D8_JAR = path.join(BT, 'lib', 'd8.jar');
const APKSIGNER_JAR = path.join(BT, 'lib', 'apksigner.jar');
const JAVA = path.join(JAVA_HOME, 'bin', process.platform === 'win32' ? 'java.exe' : 'java');
const JAVAC = path.join(JAVA_HOME, 'bin', process.platform === 'win32' ? 'javac.exe' : 'javac');
const JAR = path.join(JAVA_HOME, 'bin', process.platform === 'win32' ? 'jar.exe' : 'jar');

for (const [name, p] of [['aapt2', AAPT2], ['zipalign', ZIPALIGN], ['d8.jar', D8_JAR], ['apksigner.jar', APKSIGNER_JAR]]) {
  if (!isFile(p)) die(`找不到 ${name}：${p}（build-tools 不完整）`);
}

console.log(`  ${c.dim('·')} JDK      ${JAVA_HOME}`);
console.log(`  ${c.dim('·')} SDK      ${SDK}`);
console.log(`  ${c.dim('·')} 工具链   ${path.basename(BT)}`);

const keystoreProps = ensureKeystore(JAVA_HOME);

// 0) 清理中间目录
fs.rmSync(BUILD, { recursive: true, force: true });
for (const d of ['gen', 'classes', 'dex', 'tmp']) fs.mkdirSync(path.join(BUILD, d), { recursive: true });

// 1) 清单：为 --debug 追加 debuggable
const manifestOut = path.join(BUILD, 'AndroidManifest.xml');
let manifestSrc = fs.readFileSync(MANIFEST, 'utf8');
if (WANT_DEBUG) {
  manifestSrc = manifestSrc.replace(/<application\b/, '<application\n        android:debuggable="true"');
}
fs.writeFileSync(manifestOut, manifestSrc, 'utf8');

// 2) 资源
const resZip = path.join(BUILD, 'tmp', 'res.zip');
run(AAPT2, ['compile', '--dir', R(RES_DIR), '-o', R(resZip)]);
console.log(`  ${c.dim('·')} aapt2     compile 完成`);

// 3) link：产出 base.apk（含 res / 二进制清单）+ R.java（本项目无 assets，有则自动带上）
const baseApk = path.join(BUILD, 'tmp', 'base.apk');
const linkArgs = [
  'link', '-o', R(baseApk),
  '-I', ANDROID_JAR,
  '--manifest', R(manifestOut),
  '-R', R(resZip),
  '--java', R(path.join(BUILD, 'gen')),
  '--min-sdk-version', String(PROJECT.minSdk),
  '--target-sdk-version', String(PROJECT.targetSdk),
  '--version-code', String(PROJECT.versionCode),
  '--version-name', PROJECT.version,
  '--auto-add-overlay',
];
if (fs.existsSync(ASSETS_DIR)) linkArgs.push('-A', R(ASSETS_DIR));
run(AAPT2, linkArgs);
console.log(`  ${c.dim('·')} aapt2     link 完成 ${c.dim(`(${(fs.statSync(baseApk).size / 1048576).toFixed(2)} MB)`)}`);

// 4) javac：--release 17（JDK 9+ 不接受 -bootclasspath，android.jar 只能上 classpath）
const javaFiles = walkSources(JAVA_SRC, '.java');
const rJava = walkSources(path.join(BUILD, 'gen'), '.java');
const libJars = fs.existsSync(LIBS_DIR)
  ? fs.readdirSync(LIBS_DIR).filter((n) => n.endsWith('.jar')).sort().map((n) => path.join(LIBS_DIR, n))
  : [];
const javacClasspath = [ANDROID_JAR, ...libJars].join(path.delimiter);
const javac = spawnSync(JAVAC, [
  '-J-Duser.language=en', '-J-Duser.country=US',
  '-encoding', 'UTF-8', '--release', '17', '-classpath', javacClasspath,
  '-d', path.join(BUILD, 'classes'), ...javaFiles, ...rJava,
], { encoding: 'utf8', cwd: HERE });
if (javac.status !== 0) {
  die(`javac 失败：\n${javac.stdout || ''}${javac.stderr || ''}`);
}
const javacNotes = `${javac.stdout || ''}${javac.stderr || ''}`.trim();
console.log(`  ${c.dim('·')} javac     ${javaFiles.length + rJava.length} 个源文件${javacNotes ? c.warn('（有提示）') : ''}`);
if (javacNotes) {
  console.log(javacNotes.split(/\r?\n/).map((l) => `      ${c.dim(l)}`).join('\n'));
}

// 5) d8：直接调 jar + 主类（.bat 在 Git Bash 里既跑不起来也会吞输出；d8.jar 又没有 Main-Class）
const classesJar = path.join(BUILD, 'tmp', 'classes.jar');
run(JAR, ['--create', '--file', R(classesJar), '-C', R(path.join(BUILD, 'classes')), '.']);
run(JAVA, ['-cp', D8_JAR, 'com.android.tools.r8.D8',
  '--release', '--min-api', String(PROJECT.minSdk),
  '--lib', ANDROID_JAR, '--output', R(path.join(BUILD, 'dex')), R(classesJar), ...libJars.map(R)]);
console.log(`  ${c.dim('·')} d8        classes.dex ${c.dim(`${(fs.statSync(path.join(BUILD, 'dex', 'classes.dex')).size / 1024).toFixed(1)} KB`)}`);

// 6) 打包：把 dex 塞进 base.apk，resources.arsc 保持不压缩
const STORE = ['.arsc'];
/**
 * Windows 版 aapt2 用 -A 收 assets 时会把子目录用反斜杠拼进条目名（assets\www\index.html），
 * 而 AssetManager 只按 / 查找 —— 装到手机上就是资源找不到。这里统一换回 / 并断言。
 */
const rawEntries = readZipEntries(baseApk).map((e) => ({
  name: e.name.replace(/\\/g, '/'),
  data: e.data,
  store: STORE.some((x) => e.name.endsWith(x)),
}));
rawEntries.push({
  name: 'classes.dex',
  data: fs.readFileSync(path.join(BUILD, 'dex', 'classes.dex')),
  store: false,
});

{
  const names = rawEntries.map((e) => e.name);
  const bad = names.filter((n) => n.includes('\\'));
  if (bad.length) die(`条目名仍有反斜杠：${bad.join(', ')}`);
  const dup = [...new Set(names.filter((n, i) => names.indexOf(n) !== i))];
  if (dup.length) die(`条目名重复：${dup.join(', ')}`);
  for (const need of ['AndroidManifest.xml', 'resources.arsc', 'classes.dex']) {
    if (!names.includes(need)) die(`打包缺文件：${need}`);
  }
}

const unaligned = path.join(BUILD, 'tmp', 'unaligned.apk');
writeZip(unaligned, rawEntries);

// 7) 对齐 + 签名
const aligned = path.join(BUILD, 'tmp', 'aligned.apk');
run(ZIPALIGN, ['-f', '-p', '4', R(unaligned), R(aligned)]);
run(ZIPALIGN, ['-c', '-p', '4', R(aligned)]);

fs.mkdirSync(OUT_DIR, { recursive: true });
const apkPath = path.join(OUT_DIR, APK_NAME);
const storePath = path.isAbsolute(keystoreProps.storeFile)
  ? keystoreProps.storeFile
  : path.join(HERE, keystoreProps.storeFile);
run(JAVA, ['-jar', APKSIGNER_JAR, 'sign',
  '--ks', storePath, '--ks-key-alias', keystoreProps.keyAlias,
  '--ks-pass', `pass:${keystoreProps.storePassword}`,
  '--key-pass', `pass:${keystoreProps.keyPassword}`,
  '--min-sdk-version', String(PROJECT.minSdk),
  '--v1-signing-enabled', 'true', '--v2-signing-enabled', 'true', '--v4-signing-enabled', 'false',
  '--out', R(apkPath), R(aligned)]);
console.log(`  ${c.dim('·')} apksigner 完成 ${c.dim(path.basename(apkPath))}`);

// 8) 自证：签名 + 包信息
const certOut = run(JAVA, ['-jar', APKSIGNER_JAR, 'verify', '--print-certs', R(apkPath)]);
const sha256 = (/SHA-256 digest:\s*([0-9a-f]+)/i.exec(certOut) || [])[1] || null;
const badging = run(AAPT2, ['dump', 'badging', R(apkPath)]);
const pick = (re) => (re.exec(badging) || [])[1] || null;
const perms = [...badging.matchAll(/uses-permission: name='([^']+)'/g)].map((m) => m[1]);

const info = {
  name: PROJECT.name,
  version: PROJECT.version,
  versionCode: PROJECT.versionCode,
  platform: 'android',
  buildType: WANT_DEBUG ? 'debug' : 'release',
  builder: 'manual: aapt2 + javac + d8 + zipalign + apksigner（无 gradle）',
  applicationId: PROJECT.applicationId,
  minSdk: PROJECT.minSdk,
  targetSdk: PROJECT.targetSdk,
  apk: { file: APK_NAME, bytes: fs.statSync(apkPath).size },
  signature: { verified: sha256 !== null, sha256 },
  badging: {
    packageName: pick(/package: name='([^']+)'/),
    versionCode: pick(/versionCode='([^']+)'/),
    versionName: pick(/versionName='([^']+)'/),
    minSdk: Number(pick(/sdkVersion:'(\d+)'/)),
    targetSdk: Number(pick(/targetSdkVersion:'(\d+)'/)),
    permissions: perms,
    label: pick(/application-label:'([^']+)'/),
  },
  toolchain: { jdk: path.basename(JAVA_HOME), buildTools: path.basename(BT) },
  builtAt: new Date().toISOString(),
};
fs.writeFileSync(path.join(OUT_DIR, 'build-info.json'), `${JSON.stringify(info, null, 2)}\n`, 'utf8');

console.log(`\n  ${c.ok('完成')}  ${APK_NAME}  ${c.dim(`${(info.apk.bytes / 1048576).toFixed(2)} MB`)}`);
console.log(`  包名    ${info.badging.packageName}  v${info.badging.versionName} (${info.badging.versionCode})`);
console.log(`  签名    ${sha256 ? `${sha256.slice(0, 16)}…` : c.bad('未验证')}`);
console.log(`  产物    ${apkPath}`);

// 9) 可选：直接推到手机
if (WANT_INSTALL) {
  const adb = path.join(SDK, 'platform-tools', process.platform === 'win32' ? 'adb.exe' : 'adb');
  console.log(`\n  ${c.dim('$')} adb install -r ${APK_NAME}`);
  const r = spawnSync(adb, ['install', '-r', apkPath], { encoding: 'utf8' });
  const out = `${r.stdout || ''}${r.stderr || ''}`.trim();
  if (r.status !== 0 || /Failure/.test(out)) {
    console.log(`  ${c.bad('✗')} 安装失败：\n${out}`);
    if (/INSTALL_FAILED_UPDATE_INCOMPATIBLE/.test(out)) {
      console.log(`\n  ${c.warn('签名和手机上的旧版不一致')}：旧包是另一份 keystore 签的，需先卸载旧包。`);
    }
    process.exit(1);
  }
  console.log(`  ${c.ok('·')} 已安装到手机  ${c.dim(out.split(/\r?\n/).pop() || '')}`);

  if (WANT_LAUNCH) {
    const launch = spawnSync(adb, ['shell', 'am', 'start', '-n', `${PROJECT.applicationId}/.MainActivity`], { encoding: 'utf8' });
    const launchOut = `${launch.stdout || ''}${launch.stderr || ''}`.trim();
    if (launch.status !== 0 || /Error/.test(launchOut)) {
      console.log(`  ${c.warn('·')} 启动失败：${launchOut}`);
    } else {
      console.log(`  ${c.ok('·')} 已启动 ${PROJECT.applicationId}/.MainActivity`);
    }
  }
}

console.log('');
