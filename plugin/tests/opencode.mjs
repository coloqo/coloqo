// Exercise the installed plugin without a model, a network connection or a real uvx.
import assert from "node:assert/strict"
import childProcess from "node:child_process"
import { syncBuiltinESMExports } from "node:module"
import { PassThrough } from "node:stream"
import { pathToFileURL } from "node:url"
import { setImmediate } from "node:timers/promises"

const watches = new Map()
const calls = []
childProcess.spawn = (_, args, { env }) => {
  assert.deepEqual(args.slice(1), ["watch", "--agent", "opencode"])
  const child = new PassThrough()
  child.stdout = new PassThrough()
  child.stdin = new PassThrough()
  watches.set(env.COLOQO_OPENCODE_SESSION, child)
  return child
}
childProcess.execFile = (_, args, options, done) => {
  const stdin = new PassThrough()
  stdin.on("data", bytes => {
    const data = JSON.parse(bytes)
    calls.push([args[2], data])
    const briefing = (data.refresh ? "Updated " : "Briefing ") + data.session_id
    if (data.events) {
      done(null, JSON.stringify({ briefing, lines: data.events.map(event => event.text) }))
    } else if (data.prompt === "[SYSTEM NOTIFICATION]") {
      done(null, "event")
    } else {
      done(null, args[2] === "session-start" ? briefing : "")
    }
  })
  return { stdin }
}
syncBuiltinESMExports()

const { default: plugin } = await import(pathToFileURL(process.argv[2]))
const hooks = {}
const commands = {}
const messages = []
const events = new PassThrough({ objectMode: true })
const cleanup = await plugin.setup({
  location: { directory: process.cwd() },
  mcp: { transform: fn => fn({ set: (name, server) => {
    assert.equal(name, "coloqo")
    assert.deepEqual(server.command.slice(2), ["mcp", "--agent", "opencode"])
  } }) },
  command: { transform: fn => fn({ add: cmd => { commands[cmd.name] = cmd } }) },
  session: {
    hook: (name, fn) => { hooks[name] = fn },
    prompt: item => messages.push(item),
    synthetic: item => messages.push(item),
  },
  tool: { hook: (name, fn) => { hooks[name] = fn } },
  event: { subscribe: ({ signal }) => {
    signal.addEventListener("abort", () => events.end())
    return events
  } },
})

const sessionID = "ses_one"
await commands["coloqo-focus"].execute({ sessionID, prompt: { text: "mine" } })
assert.match(messages.pop().text, /focus to: mine/)
await hooks.prompt({ sessionID, prompt: { text: "Hello" } })
await hooks.prompt({ sessionID: "ses_two", prompt: { text: "Hi" } })
const system = []
await hooks.context({ sessionID, system })
assert.deepEqual(system, [{ type: "text", text: "Briefing ses_one" }])
await hooks["execute.after"]({ sessionID, status: "completed", tool: "edit", input: { path: "x" } })
assert.equal(calls.at(-1)[1].tool_input.file_path, "x")

const watch = watches.get(sessionID)
function emit(text) {
  watch.stdout.write(JSON.stringify({ text }) + "\n")
}
emit("Coloqo: T-1")
emit("Coloqo: T-2")
await setImmediate()
assert.equal(messages.length, 0)
events.write({ type: "session.execution.succeeded", data: { sessionID } })
await setImmediate()
assert.equal(messages.length, 1)
assert.equal(messages[0].sessionID, sessionID)
assert.equal(messages[0].resume, true)
assert.match(messages[0].text, /T-1\nColoqo: T-2/)
assert.equal(calls.at(-3)[0], "stop")
assert.equal(calls.at(-1)[1].prompt, "[SYSTEM NOTIFICATION]")
events.write({ type: "session.execution.succeeded", data: { sessionID } })
await setImmediate()
await hooks.prompt({ sessionID, prompt: { text: "Next" } })
const next = []
await hooks.context({ sessionID, system: next })
assert.deepEqual(next, [{ type: "text", text: "Updated ses_one" }])
events.write({ type: "session.execution.succeeded", data: { sessionID } })
await setImmediate()

// Reject once. The retry must contain the same event, even without a new SSE frame.
let retry
globalThis.setTimeout = fn => { retry = fn; return 1 }
const send = messages.push.bind(messages)
messages.push = () => { throw new Error("offline") }
emit("Coloqo: T-3")
await setImmediate()
messages.push = send
retry()
await setImmediate()
assert.match(messages.at(-1).text, /T-3/)
events.write({ type: "session.archived", data: { sessionID } })
await setImmediate()
assert.ok(watch.stdin.writableEnded)
assert.ok(!watches.get("ses_two").stdin.writableEnded)
await cleanup()
assert.ok(watches.get("ses_two").stdin.writableEnded)
