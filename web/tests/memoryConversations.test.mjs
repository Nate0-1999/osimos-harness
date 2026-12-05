import assert from 'node:assert/strict'
import test from 'node:test'
import { conversationLabel, timeLabel } from '../src/memoryConversations.ts'

/** A-057 / SD-171 require a recognizable session name even before a prompt is stored. */
test('conversation labels show the project and prompt or date, keeping identifiers out of the label', () => {
  const session = {
    host: 'codex', session_id: 'opaque-session', thread_id: 'opaque-thread',
    project: '/work/repo', first_prompt: 'What is the river note?', last_activity: '2026-12-05T16:12:00Z',
  }
  assert.equal(conversationLabel(session), 'Codex · repo · What is the river note?')
  assert.equal(conversationLabel({ ...session, host: 'claude-code', first_prompt: null }),
    `Claude Code · repo · ${timeLabel(session.last_activity)}`)
})
