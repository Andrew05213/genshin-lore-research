import { build } from "esbuild";
import { readdir, readFile, writeFile, mkdir } from "node:fs/promises";
import path from "node:path";
await mkdir("dist", { recursive: true });
const result = await build({
  entryPoints: ["main.mjs"],
  bundle: true,
  platform: "node",
  format: "esm",
  target: "node22",
  outfile: "dist/agent.mjs",
  banner: {
    js: "import { createRequire as __createRequire } from 'node:module'; const require = __createRequire(import.meta.url);",
  },
  metafile: true,
  packages: "bundle",
});
const inputs = Object.keys(result.metafile.outputs["dist/agent.mjs"].inputs);
const notices = [];
async function scan(dir) {
  let entries;
  try {
    entries = await readdir(dir, { withFileTypes: true });
  } catch {
    return;
  }
  for (const ent of entries) {
    if (!ent.isDirectory()) continue;
    const sub = path.join(dir, ent.name);
    if (ent.name.startsWith("@")) {
      await scan(sub);
      continue;
    }
    let meta;
    try {
      meta = JSON.parse(await readFile(path.join(sub, "package.json"), "utf8"));
    } catch {
      continue;
    }
    await scan(path.join(sub, "node_modules"));
    if (!inputs.some((i) => i.startsWith(sub.split(path.sep).join("/") + "/")))
      continue;
    const files = await readdir(sub);
    const texts = await Promise.all(
      files
        .filter((f) => /^(licen[cs]e|notice)(?:[.-].*)?$/i.test(f))
        .map((f) => readFile(path.join(sub, f), "utf8")),
    );
    if (!texts.length && meta.name.startsWith("@earendil-works/pi-"))
      texts.push(await readFile("PI-LICENSE.txt", "utf8"));
    if (!texts.length && meta.name === "data-uri-to-buffer")
      texts.push(
        (await readFile(path.join(sub, "README.md"), "utf8"))
          .split("(The MIT License)")
          .at(-1),
      );
    if (
      !texts.length &&
      meta.name.startsWith("@aws-sdk/") &&
      meta.license === "Apache-2.0"
    )
      texts.push(await readFile("node_modules/@aws-sdk/core/LICENSE", "utf8"));
    if (!texts.length) throw new Error("Missing notices for " + meta.name);
    notices.push(
      `===== ${meta.name}@${meta.version} (${meta.license || "see package"}) =====\n${texts.join("\n")}`,
    );
  }
}
await scan("node_modules");
await writeFile("dist/THIRD_PARTY_NOTICES.txt", notices.join("\n\n"), "utf8");
