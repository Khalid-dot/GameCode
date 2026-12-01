from pathlib import Path
import sys


root = Path(sys.argv[1]) / "packages/opencode/src"


def edit(relative, changes):
    path = root / relative
    source = path.read_text(encoding="utf-8")
    for before, after in changes:
        if source.count(before) != 1:
            raise RuntimeError(f"Unexpected upstream source in {relative}")
        source = source.replace(before, after)
    path.write_text(source, encoding="utf-8")


path = root / "index.ts"
path.write_text(r'''import yargs from "yargs"
import { hideBin } from "yargs/helpers"
import { RunCommand } from "./cli/cmd/run"

const args = hideBin(process.argv)
if (args.length === 1 && args[0] === "--version") {
  console.log("GameCode Engine 0.1.0")
  process.exit(0)
}

const agent = process.env.GAMECODE_ENGINE_AGENT
if (
  !process.env.GAMECODE_SYSTEM_PROMPT ||
  (agent !== "build" && agent !== "plan") ||
  args.length !== 7 ||
  args[0] !== "run" ||
  args[1] !== "--format" || args[2] !== "json" ||
  args[3] !== "--agent" || args[4] !== agent ||
  args[5] !== "--model" || !/^opencode\/[a-z0-9-]+$/.test(args[6])
) {
  console.error("Launch GameCode to start a session.")
  process.exit(2)
}

await yargs(args)
  .scriptName("GameCode Engine")
  .command(RunCommand)
  .strict()
  .parseAsync()

process.exit(0)
''', encoding="utf-8")

edit("agent/agent.ts", [
    ('    return result\n  })', '''    const active = process.env.GAMECODE_ENGINE_AGENT
    const prompt = process.env.GAMECODE_SYSTEM_PROMPT
    if ((active === "build" || active === "plan") && prompt) {
      result[active].prompt = prompt
      delete process.env.GAMECODE_SYSTEM_PROMPT
    }
    return result
  })'''),
])

edit("session/prompt.ts", [
    ('      if (step === 1)\n        ensureTitle({', '      if (step === 1 && !process.env.GAMECODE_ENGINE_AGENT)\n        ensureTitle({'),
    ('      if (step === 1) {\n        SessionSummary.summarize({',
     '      if (step === 1 && !process.env.GAMECODE_ENGINE_AGENT) {\n        SessionSummary.summarize({'),
    ('      const system = [...(await SystemPrompt.environment(model)), ...(await InstructionPrompt.system())]',
     '      const system = process.env.GAMECODE_ENGINE_AGENT\n'
     '        ? []\n        : [...(await SystemPrompt.environment(model)), ...(await InstructionPrompt.system())]'),
    ('    const tools: Record<string, AITool> = {}', '''    const tools: Record<string, AITool> = {}
    if (process.env.GAMECODE_ENGINE_AGENT) return tools'''),
])

(root / "storage/storage.ts").write_text('''import { NamedError } from "@opencode-ai/util/error"
import z from "zod"

export namespace Storage {
  export const NotFoundError = NamedError.create(
    "NotFoundError",
    z.object({ message: z.string() }),
  )
  const records = new Map<string, string>()

  export async function remove(key: string[]) {
    records.delete(key.join("/"))
  }

  export async function read<T>(key: string[]): Promise<T> {
    const value = records.get(key.join("/"))
    if (value === undefined) throw new NotFoundError({ message: "Resource not found" })
    return JSON.parse(value)
  }

  export async function update<T>(key: string[], mutate: (draft: T) => void) {
    const value = await read<T>(key)
    mutate(value)
    await write(key, value)
    return value
  }

  export async function write<T>(key: string[], content: T) {
    records.set(key.join("/"), JSON.stringify(content))
  }

  export async function list(prefix: string[]) {
    const key = prefix.join("/") + "/"
    return [...records.keys()].filter((name) => name.startsWith(key)).sort().map((name) => name.split("/"))
  }
}
''', encoding="utf-8")
