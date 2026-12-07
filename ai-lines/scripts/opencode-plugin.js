// Installed only in repositories that enable OpenCode capture.
import { spawnSync } from "node:child_process";
import { readFile } from "node:fs/promises";
import { resolve } from "node:path";

export async function aiLines({ directory }) {
  const pending = new Map();
  const key = ({ sessionID, callID }) => JSON.stringify([sessionID, callID]);
  const normalize = (text) => text.replace(/^\uFEFF/, "").replace(/\r\n/g, "\n");
  return {
    "tool.execute.before": async (input, output) => {
      if (!["write", "edit"].includes(input.tool) || !input.callID) return;
      const filePath = output.args.filePath;
      if (typeof filePath !== "string") return;
      const path = resolve(directory, filePath);
      try {
        let originalContent = "";
        try {
          originalContent = await readFile(path, "utf8");
        } catch (error) {
          if (error.code !== "ENOENT") throw error;
        }
        pending.set(key(input), { path, originalContent, expectedContent: output.args.content });
        if (pending.size > 128) pending.delete(pending.keys().next().value);
      } catch {
        // Files OpenCode cannot read supply no attribution evidence.
      }
    },
    "tool.execute.after": async (input, output) => {
      const seen = pending.get(key(input));
      if (!seen) return;
      pending.delete(key(input));
      try {
        const newContent = await readFile(seen.path, "utf8");
        const fileDiff = output.metadata?.filediff?.patch ?? output.metadata?.diff;
        if (typeof fileDiff !== "string" &&
            (input.tool !== "write" || typeof seen.expectedContent !== "string" ||
             normalize(newContent) !== normalize(seen.expectedContent))) return;
        const result = spawnSync("git", ["ai-lines", "capture", "--agent", "opencode"], {
          cwd: directory,
          input: JSON.stringify({
            cwd: directory,
            sessionID: input.sessionID,
            callID: input.callID,
            filePath: seen.path,
            originalContent: seen.originalContent,
            newContent,
            fileDiff,
          }),
          encoding: "utf8",
          timeout: 15000,
          windowsHide: true,
        });
        if (result.error || result.status !== 0) {
          console.error("ai-lines: OpenCode write could not be recorded");
        }
      } catch {
        // A missing or unreadable result supplies no attribution evidence.
      }
    },
  };
}
