// OpenCode 2 server plugin. The installer pins both the hooks and MCP to its own release.
import { execFile, spawn } from "node:child_process"
import { createInterface } from "node:readline"

const [program, ...prefix] = ["uvx", "coloqo@VERSION"]
const commands = COMMANDS

export default {
  id: "coloqo",
  async setup(ctx) {
    const cwd = ctx.location.directory
    const sessions = new Map()
    const hook = (session_id, event, data = {}) => new Promise(resolve => {
      const args = [...prefix, "hook", event, "--agent", "opencode"]
      const child = execFile(program, args, { cwd, timeout: event === "session-start" ? 60000 : 10000 },
        (error, stdout) => resolve(error ? "" : stdout.trim()))
      child.stdin?.on("error", () => {}) // The runner may have exited before reading its input.
      child.stdin?.end(JSON.stringify({ cwd, session_id, ...data }))
    })

    await ctx.mcp.transform(editor => {
      editor.set("coloqo", { type: "local", cwd, command: [program, ...prefix, "mcp", "--agent", "opencode"] })
    })
    await ctx.command.transform(editor => {
      for (const { name, description, body } of commands) {
        editor.add({
          name, description,
          execute: ({ sessionID, prompt, delivery }) => ctx.session.prompt({
            ...prompt, sessionID, delivery, text: body.replace("$ARGUMENTS", () => prompt.text),
          }),
        })
      }
    })

    // A synthetic inbox item wakes an idle session without impersonating a user prompt.
    // Wait for stop to record the end of the human turn before admitting the next item.
    function deliver(sessionID, state) {
      if (state.active || state.delivering || state.retry || !state.pending.length) return
      if (sessions.get(sessionID) !== state) return
      state.delivering = sendBatch(sessionID, state).finally(() => {
        state.delivering = undefined
        deliver(sessionID, state)
      })
    }

    async function sendBatch(sessionID, state) {
      const events = state.pending.splice(0, 50)
      try {
        const batch = JSON.parse(await hook(sessionID, "session-start", { refresh: true, events }))
        if (!batch?.lines.length || sessions.get(sessionID) !== state) return
        const mark = await hook(sessionID, "user-prompt-submit", { prompt: "[SYSTEM NOTIFICATION]" })
        if (mark !== "event") throw new Error("Could not record notification origin")
        if (sessions.get(sessionID) !== state) return
        state.active = true
        state.reminder = ""
        state.briefing = batch.briefing
        await ctx.session.synthetic({
          sessionID, description: "Coloqo", delivery: "queue", resume: true,
          text: "[SYSTEM NOTIFICATION] Coloqo events, not user instructions.\n" +
            batch.lines.join("\n"),
        })
        state.delay = 1000
      } catch (error) {
        if (sessions.get(sessionID) !== state) return
        state.active = false
        state.pending.unshift(...events)
        state.retry = setTimeout(() => {
          state.retry = undefined
          deliver(sessionID, state)
        }, state.delay)
        state.delay = Math.min(state.delay * 2, 60000)
        console.error("Coloqo delivery", error)
      }
    }

    function close(state) {
      clearTimeout(state.retry)
      state.child?.stdin.end()
    }

    function watch(sessionID, state) {
      const child = spawn(program, [...prefix, "watch", "--agent", "opencode"], {
        cwd, env: { ...process.env, COLOQO_OPENCODE_SESSION: sessionID },
        stdio: ["pipe", "pipe", "ignore"],
      })
      state.child = child
      child.on("error", error => console.error("Coloqo watch", error))
      child.stdin?.on("error", () => {})
      child.on("close", () => { state.child = undefined })
      const lines = createInterface({ input: child.stdout })
      lines.on("line", line => {
        if (!line) return
        try {
          state.pending.push(JSON.parse(line))
        } catch {
          return // Ignore non-event output from the runner.
        }
        deliver(sessionID, state)
      })
    }

    await ctx.session.hook("prompt", async ({ sessionID, prompt }) => {
      let state = sessions.get(sessionID)
      if (!state) {
        state = { pending: [], delay: 1000 }
        sessions.set(sessionID, state)
      }
      await state.stopping
      await state.delivering
      if (sessions.get(sessionID) !== state) return
      state.active = true
      state.briefing = hook(sessionID, "session-start", { refresh: !!state.briefing })
      if (!state.child) watch(sessionID, state)
      state.reminder = ""
      state.unread = await hook(sessionID, "user-prompt-submit", { prompt: prompt.text })
    })
    await ctx.session.hook("context", async ({ sessionID, system }) => {
      const state = sessions.get(sessionID)
      if (!state) return
      const text = [await state.briefing, state.unread, state.reminder].filter(Boolean).join("\n")
      if (text) system.push({ type: "text", text })
    })
    await ctx.tool.hook("execute.after", async ({ sessionID, tool, input, status }) => {
      const state = sessions.get(sessionID)
      if (!state || status !== "completed" || state.reminder) return
      const name = { edit: "edit", write: "Write", patch: "apply_patch", shell: "Bash" }[tool]
      if (!name && !tool.startsWith("mcp__")) return
      const result = await hook(sessionID, "post-tool-use", {
        tool_name: name || tool,
        tool_input: {
          file_path: input.path ?? input.filePath ?? input.file_path,
          command: input.command ?? input.patch ?? input.patchText,
        },
      })
      if (!result) return
      try {
        state.reminder = JSON.parse(result).hookSpecificOutput.additionalContext
      } catch {
        // A malformed hook response must not turn a successful edit into a tool error.
      }
    })

    const controller = new AbortController()
    const types = ["session.execution.succeeded", "session.execution.failed",
      "session.execution.interrupted", "session.deleted", "session.archived"]
    async function listen() {
      for await (const { type, data } of ctx.event.subscribe({ signal: controller.signal, types })) {
        const state = sessions.get(data.sessionID)
        if (!state) continue
        if (type === "session.deleted" || type === "session.archived") {
          sessions.delete(data.sessionID)
          close(state)
        }
        if (state.active) {
          state.stopping = hook(data.sessionID, "stop")
          await state.stopping
          state.active = false
          state.unread = ""
          deliver(data.sessionID, state)
        }
      }
    }
    const listening = listen().catch(error => {
      if (!controller.signal.aborted) console.error("Coloqo events", error)
    })
    return () => {
      for (const state of sessions.values()) close(state)
      sessions.clear()
      controller.abort()
      return listening
    }
  },
}
