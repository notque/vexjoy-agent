// Run from the game project root. Keep the modeling tool outside the game's dependencies.
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, renameSync, rmSync } from "node:fs";
import { delimiter, dirname, join, resolve } from "node:path";
import { spawnSync } from "node:child_process";

const revision = "837361a985f43249777c91a2c88776344735c15d";
const wasmHash = "575dfd323c19b9a2ab8e6ad1bf5505b688a8775fb408783ad15245a5c30cb485";
const entryHash = "b1b6a53e3aa6b7ac4555fda4e03011ab6bfffab384030b64f9b25d125bc6c2cf";
const cache = resolve(".tools", `sculta-${revision.slice(0, 12)}`);

function compatible(root) {
  if (!root) return false;
  try {
    const manifest = JSON.parse(readFileSync(join(root, "package.json"), "utf8"));
    if (manifest.name !== "sculta-3d" || manifest.version !== "0.4.6") return false;
    const entry = createHash("sha256");
    for (const file of ["bin/sculta.mjs", "bin/blend-bridge.mjs", "bin/sculta-mcp.mjs", "lib/index.mjs", "lib/edge.mjs"]) {
      entry.update(readFileSync(join(root, file), "utf8").replaceAll("\r\n", "\n")).update("\0");
    }
    return entry.digest("hex") === entryHash
      && createHash("sha256").update(readFileSync(join(root, "wasm", "sculta.wasm"))).digest("hex") === wasmHash;
  } catch {
    return false;
  }
}

function findInstall() {
  // Keep the legacy setting for projects whose checkout was upgraded in place.
  const override = process.env.SCULTA_HOME ? "SCULTA_HOME" : "FORMA_HOME";
  const root = process.env[override];
  if (root) {
    if (compatible(root)) return resolve(root);
    throw new Error(`${override} must point to the pinned Sculta checkout. Set SCULTA_HOME or clear ${override} to provision locally.`);
  }
  const candidates = [cache, resolve("node_modules", "sculta-3d")];
  for (const dir of (process.env.PATH ?? "").split(delimiter).filter(Boolean)) {
    // npm on Windows installs a shim beside node_modules. POSIX links to bin/sculta.mjs.
    if (process.platform === "win32") candidates.push(join(dir, "node_modules", "sculta-3d"));
    else if (existsSync(join(dir, "sculta"))) candidates.push(dirname(dirname(realpathSync(join(dir, "sculta")))));
  }
  return candidates.find(compatible);
}

function git(root, args, capture = false) {
  const result = spawnSync("git", ["-C", root, ...args], {
    stdio: capture ? ["ignore", "pipe", "inherit"] : "inherit", encoding: "utf8"
  });
  if (result.error) throw result.error;
  if (result.status !== 0) throw new Error(`git ${args[0]} failed. Use a pinned offline checkout via SCULTA_HOME or retry provisioning.`);
  return result.stdout?.trim();
}

function provision() {
  if (existsSync(cache)) throw new Error(`The existing ${cache} failed verification. Preserve it and use a known-good SCULTA_HOME.`);
  const parent = dirname(cache);
  mkdirSync(parent, { recursive: true });
  const staging = mkdtempSync(join(parent, ".sculta-install-"));
  try {
    git(staging, ["init", "--quiet"]);
    git(staging, ["fetch", "--quiet", "--depth", "1", "https://github.com/wrong-nebula/sculta.git", revision]);
    git(staging, ["checkout", "--quiet", "--detach", "FETCH_HEAD"]);
    if (git(staging, ["rev-parse", "HEAD"], true) !== revision || !compatible(staging)) {
      throw new Error("Downloaded Sculta revision or package failed verification.");
    }
    try {
      renameSync(staging, cache);
    } catch (error) {
      if (!compatible(cache)) throw error; // A concurrent installer may have finished first.
    }
    return cache;
  } finally {
    // staging is the absolute, freshly allocated mkdtemp path in the project's .tools directory.
    if (dirname(staging) === parent && existsSync(staging)) rmSync(staging, { recursive: true, force: true });
  }
}

try {
  if (Number(process.versions.node.split(".")[0]) < 18) throw new Error("Sculta requires Node.js 18 or newer.");
  const root = findInstall() ?? provision();
  const args = process.argv.slice(2);
  const result = spawnSync(process.execPath, [join(root, "bin", "sculta.mjs"), ...args], { stdio: "inherit" });
  if (result.error) throw result.error;
  process.exitCode = result.status ?? 1;
} catch (error) {
  console.error(`Sculta setup: ${error.message}`);
  process.exitCode = 1;
}
