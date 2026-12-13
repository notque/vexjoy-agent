// Run from the game project root. Keep the modeling tool outside the game's dependencies.
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, renameSync, rmSync } from "node:fs";
import { delimiter, dirname, join, resolve } from "node:path";
import { spawnSync } from "node:child_process";

export function runTool({name, version, revision, wasmHash, entryHash, files, subdir = "", legacy}) {
  const binary = name.toLowerCase();
  const home = binary.toUpperCase() + "_HOME";
  const pkg = binary + "-3d";
  const cache = resolve(".tools", `${binary}-${revision.slice(0, 12)}`);

  function compatible(root) {
    if (!root) return false;
    try {
      const manifest = JSON.parse(readFileSync(join(root, "package.json"), "utf8"));
      if (manifest.name !== pkg || manifest.version !== version) return false;
      const entry = createHash("sha256");
      for (const file of files) {
        entry.update(readFileSync(join(root, file), "utf8").replaceAll("\r\n", "\n")).update("\0");
      }
      return entry.digest("hex") === entryHash
        && createHash("sha256").update(readFileSync(join(root, "wasm", binary + ".wasm"))).digest("hex") === wasmHash;
    } catch {
      return false;
    }
  }

  function findInstall() {
    const override = process.env[home] || !legacy ? home : legacy;
    const root = process.env[override];
    if (root) {
      if (compatible(root)) return resolve(root);
      if (subdir && compatible(join(root, subdir))) return resolve(root, subdir);
      throw new Error(`${override} must point to the pinned ${name} checkout. Set ${home} or clear ${override} to provision locally.`);
    }
    const candidates = [join(cache, subdir), resolve("node_modules", pkg)];
    for (const dir of (process.env.PATH ?? "").split(delimiter).filter(Boolean)) {
      // npm on Windows installs a shim beside node_modules. POSIX links to the package entry point.
      if (process.platform === "win32") candidates.push(join(dir, "node_modules", pkg));
      else if (existsSync(join(dir, binary))) candidates.push(dirname(dirname(realpathSync(join(dir, binary)))));
    }
    return candidates.find(compatible);
  }

  function git(root, args, capture = false) {
    const result = spawnSync("git", ["-C", root, ...args], {
      stdio: capture ? ["ignore", "pipe", "inherit"] : "inherit", encoding: "utf8"
    });
    if (result.error) throw result.error;
    if (result.status !== 0) throw new Error(`git ${args[0]} failed. Use a pinned offline checkout via ${home} or retry provisioning.`);
    return result.stdout?.trim();
  }

  function provision() {
    if (existsSync(cache)) throw new Error(`The existing ${cache} failed verification. Preserve it and use a known-good ${home}.`);
    const parent = dirname(cache);
    mkdirSync(parent, { recursive: true });
    const staging = mkdtempSync(join(parent, `.${binary}-install-`));
    try {
      git(staging, ["init", "--quiet"]);
      git(staging, ["fetch", "--quiet", "--depth", "1", `https://github.com/wrong-nebula/${binary}.git`, revision]);
      git(staging, ["checkout", "--quiet", "--detach", "FETCH_HEAD"]);
      if (git(staging, ["rev-parse", "HEAD"], true) !== revision || !compatible(join(staging, subdir))) {
        throw new Error(`Downloaded ${name} revision or package failed verification.`);
      }
      try {
        renameSync(staging, cache);
      } catch (error) {
        if (!compatible(join(cache, subdir))) throw error; // A concurrent installer may have finished first.
      }
      return join(cache, subdir);
    } finally {
      // staging is the absolute, freshly allocated mkdtemp path in the project's .tools directory.
      if (dirname(staging) === parent && existsSync(staging)) rmSync(staging, { recursive: true, force: true });
    }
  }

  try {
    if (Number(process.versions.node.split(".")[0]) < 18) throw new Error(`${name} requires Node.js 18 or newer.`);
    const root = findInstall() ?? provision();
    const args = process.argv.slice(2);
    const result = spawnSync(process.execPath, [join(root, "bin", binary + ".mjs"), ...args], { stdio: "inherit" });
    if (result.error) throw result.error;
    process.exitCode = result.status ?? 1;
  } catch (error) {
    console.error(`${name} setup: ${error.message}`);
    process.exitCode = 1;
  }
}
