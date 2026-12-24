// zikr for OpenCode 2. install.py fills in the two paths and copies this file
// into OpenCode's plugins folder.
import { execFile } from "node:child_process"

const PYTHON = "__PYTHON__"
const SCRIPT = "__SCRIPT__"
const cues = new Map()

const check = () =>
  new Promise((resolve) => {
    execFile(PYTHON, [SCRIPT, "hook"], { timeout: 10000, windowsHide: true, encoding: "utf8" }, (error, stdout) =>
      resolve(error ? "" : stdout.trim()),
    )
  })

export default {
  id: "zikr",
  setup: async (ctx) => {
    // Once per message the user sends.
    await ctx.session.hook("prompt", async (event) => {
      const cue = await check()
      if (cue) cues.set(event.sessionID, cue)
      else cues.delete(event.sessionID)
    })
    // Attach it to the latest user message for the model only; it is not saved.
    await ctx.session.hook("context", (event) => {
      const text = cues.get(event.sessionID)
      if (!text) return
      const user = [...event.messages].reverse().find((message) => message.role === "user")
      if (user && !user.content.some((part) => part.text === text)) user.content.push({ type: "text", text })
    })
  },
}
