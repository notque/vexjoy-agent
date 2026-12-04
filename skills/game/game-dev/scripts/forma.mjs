// Run from the game project root. Keep the modeling tool outside the game's dependencies.
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, renameSync, rmSync } from "node:fs";
import { delimiter, dirname, join, resolve } from "node:path";
import { spawnSync } from "node:child_process";

const revision = "91b530c3827dd2c85edc5704e29312062acdf361";
const wasmHash = "f95ace5dd0a468431485ab8a61cd46e5ac35e84cc1537cc8cae42f288921596d";
const entryHash = "d24703af08450b3a65fb84b42429a95b41b0a18bb13578b3c61b38571e327018";
const cache = resolve(".tools", `forma-${revision.slice(0, 12)}`);

function compatible(root) {
  if (!root) return false;
  try {
    const manifest = JSON.parse(readFileSync(join(root, "package.json"), "utf8"));
    if (manifest.name !== "forma-3d" || manifest.version !== "0.4.5") return false;
    const entry = createHash("sha256");
    for (const file of ["bin/forma.mjs", "bin/blend-bridge.mjs", "bin/forma-mcp.mjs", "lib/index.mjs", "lib/edge.mjs"]) {
      entry.update(readFileSync(join(root, file), "utf8").replaceAll("\r\n", "\n")).update("\0");
    }
    return entry.digest("hex") === entryHash
      && createHash("sha256").update(readFileSync(join(root, "wasm", "forma.wasm"))).digest("hex") === wasmHash;
  } catch {
    return false;
  }
}

function findInstall() {
  if (process.env.FORMA_HOME) {
    if (compatible(process.env.FORMA_HOME)) return resolve(process.env.FORMA_HOME);
    throw new Error("FORMA_HOME does not contain the tested Forma package. Correct it or unset it to provision locally.");
  }
  const candidates = [cache, resolve("node_modules", "forma-3d")];
  for (const dir of (process.env.PATH ?? "").split(delimiter).filter(Boolean)) {
    // npm on Windows installs a shim beside node_modules. POSIX links to bin/forma.mjs.
    if (process.platform === "win32") candidates.push(join(dir, "node_modules", "forma-3d"));
    else if (existsSync(join(dir, "forma"))) candidates.push(dirname(dirname(realpathSync(join(dir, "forma")))));
  }
  return candidates.find(compatible);
}

function git(root, args, capture = false) {
  const result = spawnSync("git", ["-C", root, ...args], {
    stdio: capture ? ["ignore", "pipe", "inherit"] : "inherit", encoding: "utf8"
  });
  if (result.error) throw result.error;
  if (result.status !== 0) throw new Error(`git ${args[0]} failed. Use a pinned offline checkout via FORMA_HOME or retry provisioning.`);
  return result.stdout?.trim();
}

function provision() {
  if (existsSync(cache)) throw new Error(`The existing ${cache} failed verification. Preserve it and use a known-good FORMA_HOME.`);
  const parent = dirname(cache);
  mkdirSync(parent, { recursive: true });
  const staging = mkdtempSync(join(parent, ".forma-install-"));
  try {
    git(staging, ["init", "--quiet"]);
    git(staging, ["fetch", "--quiet", "--depth", "1", "https://github.com/wrong-nebula/forma.git", revision]);
    git(staging, ["checkout", "--quiet", "--detach", "FETCH_HEAD"]);
    if (git(staging, ["rev-parse", "HEAD"], true) !== revision || !compatible(staging)) {
      throw new Error("Downloaded Forma revision or package failed verification.");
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
  if (Number(process.versions.node.split(".")[0]) < 18) throw new Error("Forma requires Node.js 18 or newer.");
  const root = findInstall() ?? provision();
  const args = process.argv.slice(2);
  const result = spawnSync(process.execPath, [join(root, "bin", "forma.mjs"), ...args], { stdio: "inherit" });
  if (result.error) throw result.error;
  process.exitCode = result.status ?? 1;
} catch (error) {
  console.error(`Forma setup: ${error.message}`);
  process.exitCode = 1;
}
