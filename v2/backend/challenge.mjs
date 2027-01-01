import { Codex } from '@openai/codex-sdk'
import { readFile } from 'node:fs/promises'
import { text } from 'node:stream/consumers'

const { prompt, overrides } = JSON.parse(await text(process.stdin))
const outputSchema = JSON.parse(await readFile(new URL('./review.schema.json', import.meta.url), 'utf8'))
const client = new Codex({ codexPathOverride: process.argv[2], configOverrides: overrides })
const thread = client.startThread({
  workingDirectory: process.cwd(),
  skipGitRepoCheck: true,
  sandboxMode: 'read-only',
  approvalPolicy: 'never',
  webSearchMode: 'disabled',
  networkAccessEnabled: false,
})
const result = await thread.run(prompt, { outputSchema })
process.stdout.write(result.finalResponse)
