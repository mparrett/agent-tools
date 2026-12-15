import { expect, mock, test } from 'claude-code/testing'
import type { On } from 'claude-code'

import { anchorHref, asOfLabel, attachments, badgeMode, colorSlots, badgeText, frontierView, touchesWorkstream } from './model'

// Trimmed from a real `workstream frontier --json`: only the fields the pane reads.
const FRONTIER = JSON.stringify({
  workstream: { id: 'abc123def4567890', name: 'demo', title: 'A demo', state: 'open' },
  as_of: '2026-11-11T00:48:09Z (16:48 -08:00)',
  loose_ends: ['5d5c9a2e (canonical) has no recorded frontier'],
  anchors: [{ ref: 'gh:o/r#7', status: 'open', liveness: { kind: 'pr' } }],
  sessions: [{ id: '5d5c9a2e-6027-4916-bd97-eebadc8905d2', role: 'canonical', live: true }],
  recommendation: { action: 'fresh', why: ['canonical session 5d5c9a2e is live'] },
  options: {
    default: 'message',
    default_why: 'canonical session 5d5c9a2e is live',
    session_id: '5d5c9a2e-6027-4916-bd97-eebadc8905d2',
    message: { how: 'SendMessage to "demo-session"', facts: ['last prompt 3m ago'] },
    fresh: { data: { prose_frontier: '/docs/demo.md', prose_exists: false } },
  },
})
const LS = JSON.stringify([{ id: 'abc123def4567890', name: 'demo' }, { id: 'ffff0000eeee1111', name: null }])

const SID = '5d5c9a2e-6027-4916-bd97-eebadc8905d2'

test('a GitHub anchor links to its PR, issue or repo; other anchors have no link', () => {
  expect(anchorHref('gh:o/r#7', 'pr')).toBe('https://github.com/o/r/pull/7')
  expect(anchorHref('gh:o/r#7', 'issue')).toBe('https://github.com/o/r/issues/7')
  expect(anchorHref('gh:o/r#7', '')).toBe('https://github.com/o/r/issues/7')
  expect(anchorHref('gh:o/r.js', '')).toBe('https://github.com/o/r.js')
  expect(anchorHref('pr:o/r#7', '')).toBe('https://github.com/o/r/pull/7')
  expect(anchorHref('gh:?#7', 'pr')).toBeUndefined()
  expect(anchorHref('branch:main@/x', '')).toBeUndefined()
  expect(anchorHref('wt:/x/y', '')).toBeUndefined()
})

test('anchors list newest activity first, undated ones after in their own order', () => {
  const anchor = (ref: string, updated?: string) => ({ ref, status: 'open', liveness: updated ? { updated_at: updated } : {} })
  const f = frontierView(
    JSON.stringify({
      ...JSON.parse(FRONTIER),
      anchors: [
        anchor('gh:o/a#1', '2026-11-01T00:00:00Z'),
        anchor('wt:/x'),
        anchor('gh:o/a#2', '2026-11-03T00:00:00Z'),
        anchor('branch:b@/x'),
        { ref: 'gh:o/c#3', status: 'merged', liveness: { updated_at: 'not a time', merged_at: '2026-11-02T12:00:00Z' } },
        anchor('gh:o/b#9', '2026-11-02T00:00:00Z'),
      ],
    }),
  )
  expect(f.anchors.map(a => a.ref)).toEqual(['gh:o/a#2', 'gh:o/c#3', 'gh:o/b#9', 'gh:o/a#1', 'wt:/x', 'branch:b@/x'])
})

test('ls JSON gives names, an unnamed one by its short id, and who owns each', () => {
  expect(attachments(LS)).toEqual([
    { name: 'demo', owner: false },
    { name: 'ffff0000eeee', owner: false },
  ])
  // The CLI decides ownership; only a literal true counts.
  const owned = JSON.stringify([
    { id: 'a', name: 'mine', owned: true },
    { id: 'b', name: 'theirs', owned: false },
    { id: 'c', name: 'old-cli' },
  ])
  expect(attachments(owned).map(a => a.owner)).toEqual([true, false, false])
})

test('the badge option falls back to the status line', () => {
  expect(badgeMode('band')).toBe('band')
  expect(badgeMode('off')).toBe('off')
  expect(badgeMode(undefined)).toBe('status')
  expect(badgeMode('bogus')).toBe('status')
})

test('by default an attached session gets its badge but no pane until asked', async ($, on) => {
  const clock = mock.clock(on)
  const statuses: (string | undefined)[] = []
  let opened = 0
  on('session.id', () => ({ value: '5d5c9a2e-6027-4916-bd97-eebadc8905d2' }))
  on('process.run', (_, e) => {
    const stdout = e.argv.includes('ls') ? LS.replace(',{"id":"ffff0000eeee1111","name":null}', '') : FRONTIER
    return { value: { exitCode: 0, stdout, stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }
  })
  on('ui.status', (_, e) => {
    statuses.push(e.text)
    return { value: undefined }
  })
  on('ui.open', () => {
    opened += 1
    return { value: { isPlaced: true } }
  })
  on('ui.panes', () => ({ value: [] }))
  on('command.register', (_, e) => ({ value: { command: e.name } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.settle()
  expect(statuses).toContain('demo (helping)')
  expect(opened).toBe(0)
  // /workstream still opens it
  await $.command.run({ command: 'workstream', args: '', origin: { kind: 'composer' }, presentation: { isFullscreen: false, columns: 120 } })
  expect(opened).toBe(1)
  // the open starts a refresh; let it land before the test ends
  await clock.settle()
})

test('the badge says attached with a role, none, or unknown', () => {
  expect(
    badgeText(
      [
        { name: 'a', owner: true },
        { name: 'b', owner: false },
      ],
      null,
    ),
  ).toBe('a (owner), b (helping)')
  expect(badgeText([], null)).toBe('none')
  expect(badgeText(null, 'boom')).toBe('unknown (store unreadable)')
  expect(badgeText(null, null)).toBeUndefined()
  expect(badgeText([{ name: 'a', owner: true }], 'boom')).toBe('a (owner) (stale: store unreadable)')
})

test('a frontier flattens to what the pane draws', () => {
  const f = frontierView(FRONTIER)
  expect(f.id).toBe('abc123def4567890')
  expect(f.name).toBe('demo')
  expect(f.next).toEqual({
    action: 'message',
    session: '5d5c9a2e',
    why: 'canonical session 5d5c9a2e is live',
    how: 'SendMessage to "demo-session"',
    facts: ['last prompt 3m ago'],
  })
  expect(f.sessions).toEqual([{ id: '5d5c9a2e', role: 'canonical', live: true }])
  expect(f.prose).toEqual({ path: '/docs/demo.md', exists: false })
})

test('an older frontier without options.default falls back to the recommendation', () => {
  const d = JSON.parse(FRONTIER)
  delete d.options.default
  delete d.options.default_why
  const f = frontierView(JSON.stringify(d))
  expect(f.next?.action).toBe('fresh')
  expect(f.next?.session).toBe('')
  expect(f.next?.why).toBe('canonical session 5d5c9a2e is live')
})

test('each workstream keeps its color as others come and go, and shown ones never share', () => {
  const a = colorSlots(['aaaa', 'bbbb', 'cccc'], 6)
  expect(new Set(a.values()).size).toBe(3)
  expect(colorSlots(['x', 'x'], 6).size).toBe(1)
  const b = colorSlots(['bbbb'], 6)
  const c = colorSlots(['cccc', 'bbbb'], 6)
  expect(c.get('bbbb')).toBe(b.get('bbbb'))
  expect(colorSlots(['q', 'r', 's', 't', 'u', 'v', 'w'], 6).size).toBe(7)
})

test('the pane stamps the local time the frontier was read', () => {
  expect(asOfLabel('2026-11-11T00:54:06Z (16:54 -08:00)')).toBe('as of 16:54')
  expect(asOfLabel(null)).toBe('')
})

test('only commands that change attachment or captures trigger a refresh', () => {
  expect(touchesWorkstream('workstream attach demo')).toBe(true)
  expect(touchesWorkstream('cd x && workstream retire 5d5c')).toBe(true)
  expect(touchesWorkstream('~/bin/workstream frontier demo --record')).toBe(true)
  expect(touchesWorkstream('workstream frontier demo')).toBe(false)
  expect(touchesWorkstream('workstream ls --json')).toBe(false)
  expect(touchesWorkstream('rg workstream attach')).toBe(false)
})

const PANE = {
  plugin: 'workstream',
  component: 'Pane',
  requestId: 'workstream',
  props: {
    title: 'Workstream',
    isFocused: false,
    bodyColumns: 60,
    placement: 'dock',
    scroll: { offset: 0, bodyRows: 30 },
    view: {},
  },
} as const

test('with openPane on an attached session gets the badge and a pane with its frontier', { options: { openPane: true } }, async ($, on) => {
  const clock = mock.clock(on)
  const statuses: (string | undefined)[] = []
  let opened = 0
  on('session.id', () => ({ value: '5d5c9a2e-6027-4916-bd97-eebadc8905d2' }))
  on('process.run', (_, e) => {
    const stdout = e.argv.includes('ls') ? LS.replace(',{"id":"ffff0000eeee1111","name":null}', '') : FRONTIER
    return { value: { exitCode: 0, stdout, stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }
  })
  on('ui.status', (_, e) => {
    statuses.push(e.text)
    return { value: undefined }
  })
  on('ui.open', () => {
    opened += 1
    return { value: { isPlaced: true } }
  })
  on('ui.panes', () => ({ value: [{ id: 'workstream', title: 'Workstream', isShown: true, isFocused: false, isPlaced: true }] }))
  on('command.register', (_, e) => ({ value: { command: e.name } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  // The start hook refreshes without blocking the session; let it land.
  await clock.settle()
  expect(statuses).toContain('demo (helping)')
  expect(opened).toBe(1)

  for (const surface of ['terminal', 'desktop'] as const) {
    const ui = await $.ui.mount({ ...PANE, surface })
    expect(await ui.find({ type: 'Text', text: /A demo/ })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: /gh:o\/r#7/ })).toBeDefined()
    await ui.unmount()
  }

  // The agent's instructions stay folded behind `how` until pressed.
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  // `how` sits in a box of its own beside the next line's text, which alone
  // shrinks and wraps; the block under the header is indented past the caret.
  const tree = (await ui.drawn()) as Node
  const nextRow = rowOf(tree, 'how:abc123def4567890')!
  const [text, how] = kids(nextRow) as (Node & { props: { flexShrink?: number } })[]
  expect(text!.props.flexShrink).toBe(1)
  expect(holds(how!, 'how:abc123def4567890')).toBe(true)
  expect(how!.props.flexShrink).toBe(0)
  const body = (n: Node): Node | undefined => (kids(n).includes(nextRow) ? n : kids(n).map(body).find(Boolean))
  expect((body(tree) as { props: { paddingLeft?: number } }).props.paddingLeft).toBe(2)
  expect(await ui.find({ type: 'Text', text: /next: message 5d5c9a2e/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /SendMessage to/ })).toBeUndefined()
  await ui.press({ key: 'how:abc123def4567890' })
  expect(await ui.find({ type: 'Text', text: /SendMessage to/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /last prompt 3m ago/ })).toBeDefined()
  expect((await ui.find({ type: 'Link', text: 'gh:o/r#7' }))?.props.href).toBe('https://github.com/o/r/pull/7')
  await ui.press({ key: 'how:abc123def4567890' })
  expect(await ui.find({ type: 'Text', text: /SendMessage to/ })).toBeUndefined()

  // Loose ends start folded to a count; a press opens them.
  expect((await ui.find({ key: 'loose:abc123def4567890' }))?.text).toBe('▸ loose ends (1)')
  expect(await ui.find({ type: 'Text', text: /no recorded frontier/ })).toBeUndefined()
  await ui.press({ key: 'loose:abc123def4567890' })
  expect(await ui.find({ type: 'Text', text: /no recorded frontier/ })).toBeDefined()

  // The other sections start open; a header folds its rows down to a count and back.
  expect(await ui.find({ type: 'Text', text: /gh:o\/r#7/ })).toBeDefined()
  await ui.press({ key: 'anchors:abc123def4567890' })
  expect(await ui.find({ type: 'Text', text: /gh:o\/r#7/ })).toBeUndefined()
  expect((await ui.find({ key: 'anchors:abc123def4567890' }))?.text).toBe('▸ anchors (1)')
  expect(await ui.find({ type: 'Text', text: /no recorded frontier/ })).toBeDefined()
  await ui.press({ key: 'anchors:abc123def4567890' })
  expect(await ui.find({ type: 'Text', text: /gh:o\/r#7/ })).toBeDefined()

  // The workstream's header folds the whole block down to itself.
  expect((await ui.find({ key: 'ws:abc123def4567890' }))?.text).toMatch(/^▾ ◆ demo \[open\] ─+$/)
  await ui.press({ key: 'ws:abc123def4567890' })
  expect((await ui.find({ key: 'ws:abc123def4567890' }))?.text).toMatch(/^▸ ◆ demo \[open\] ─+$/)
  expect(await ui.find({ type: 'Text', text: /A demo/ })).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: /no recorded frontier/ })).toBeUndefined()
  await ui.press({ key: 'ws:abc123def4567890' })
  expect(await ui.find({ type: 'Text', text: /A demo/ })).toBeDefined()

  // [hide] folds the pane to its header and a line a workstream; [show] unfolds it.
  await ui.press({ key: 'size' })
  expect(await ui.find({ type: 'Text', text: /^◆ demo \[open\] next: message 5d5c9a2e/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /A demo/ })).toBeUndefined()
  expect(await ui.find({ key: 'ws:abc123def4567890' })).toBeUndefined()
  expect((await ui.find({ key: 'size' }))?.text).toBe('[show]')
  await ui.press({ key: 'size' })
  expect(await ui.find({ type: 'Text', text: /A demo/ })).toBeDefined()
  expect((await ui.find({ key: 'size' }))?.text).toBe('[hide]')
  await ui.unmount()
})

type Node = { type?: string; props?: { key?: string; flexDirection?: string }; children?: unknown[] }
const kids = (n: Node) => (n.children ?? []).filter((c): c is Node => !!c && typeof c === 'object')
const holds = (n: Node, key: string): boolean => n.props?.key === key || kids(n).some(c => holds(c, key))
// the innermost row Box with the button somewhere inside it
function rowOf(n: Node, key: string): Node | undefined {
  for (const c of kids(n)) {
    const inner = rowOf(c, key)
    if (inner) return inner
  }
  return n.type === 'Box' && n.props?.flexDirection === 'row' && holds(n, key) ? n : undefined
}

test('drawn inline the pane stands in for the badge; docked or closed the badge is back', { options: { openPane: true } }, async ($, on) => {
  const clock = mock.clock(on)
  const statuses: (string | undefined)[] = []
  on('session.id', () => ({ value: 'sid' }))
  on('process.run', (_, e) => ok(e.argv.includes('ls') ? JSON.stringify([{ id: 'a', name: 'demo', owned: true }]) : FRONTIER))
  on('ui.status', (_, e) => {
    statuses.push(e.text)
    return { value: undefined }
  })
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('ui.close', () => ({ value: undefined }))
  let isDrawn = true
  on('ui.panes', () => ({ value: [{ id: 'workstream', title: 'Workstream', isShown: isDrawn, isFocused: false, isPlaced: isDrawn }] }))
  on('command.register', (_, e) => ({ value: { command: e.name } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.settle()
  expect(statuses.at(-1)).toBe('demo (owner)')

  const inline = await $.ui.mount({ ...PANE, props: { ...PANE.props, placement: 'inline' }, surface: 'terminal' })
  await clock.settle()
  expect(statuses.at(-1)).toBeUndefined()
  // [hide] then refresh lead the header row, clear of the pane's close mark at the right.
  const row = rowOf((await inline.drawn()) as Node, 'size')
  expect(row).toBeDefined()
  expect(holds(kids(row!)[0]!, 'size')).toBe(true)
  expect(holds(kids(row!)[1]!, 'refresh')).toBe(true)
  // Left waiting undrawn (the terminal narrowed further) it names nothing, and
  // no close says so: the next badge refresh puts the badge back.
  isDrawn = false
  await clock.advance(60_000)
  await clock.settle()
  expect(statuses.at(-1)).toBe('demo (owner)')
  isDrawn = true
  await inline.unmount()

  const docked = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await clock.settle()
  expect(statuses.at(-1)).toBe('demo (owner)')
  await docked.unmount()

  await $.ui.mount({ ...PANE, props: { ...PANE.props, placement: 'inline' }, surface: 'terminal' })
  await clock.settle()
  expect(statuses.at(-1)).toBeUndefined()
  await $.command.run(slash('close'))
  await clock.settle()
  expect(statuses.at(-1)).toBe('demo (owner)')
})

const ok = (stdout: string) => ({
  value: { exitCode: 0, stdout, stderr: '', isStdoutTruncated: false, isStderrTruncated: false },
})
const frontierOf = (name: string) =>
  FRONTIER.replace('"name":"demo"', `"name":"${name}"`).replace('gh:o/r#7', `gh:o/r#${name}`)

test('refresh pressed during a badge-only refresh still reads the frontier', async ($, on) => {
  const clock = mock.clock(on)
  let lsCalls = 0
  let frontierCalls = 0
  on('session.id', () => ({ value: 'sid' }))
  on('process.run', async (_, e) => {
    if (e.argv.includes('ls')) {
      lsCalls += 1
      // The first lookup is slow and finds nothing, so start opens no pane.
      if (lsCalls === 1) {
        await clock.sleep(500)
        return ok('[]')
      }
      return ok(JSON.stringify([{ id: 'x', name: 'demo' }]))
    }
    frontierCalls += 1
    return ok(FRONTIER)
  })
  on('ui.status', () => ({ value: undefined }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('ui.panes', () => ({ value: [] }))
  on('command.register', (_, e) => ({ value: { command: e.name } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  // A press resolves once the work it started has; that work sleeps on the mocked clock.
  const pressed = ui.press({ key: 'refresh' })
  await clock.advance(1000)
  await pressed
  expect(frontierCalls).toBe(1)
  expect(await ui.find({ type: 'Text', text: /gh:o\/r#7/ })).toBeDefined()
  await ui.unmount()
})

test('one failed frontier keeps the last good list', { options: { openPane: true } }, async ($, on) => {
  const clock = mock.clock(on)
  let failB = false
  on('session.id', () => ({ value: 'sid' }))
  on('process.run', (_, e) => {
    if (e.argv.includes('ls'))
      return ok(JSON.stringify([{ id: 'a', name: 'alpha' }, { id: 'b', name: 'beta' }]))
    if (e.argv.includes('beta') && failB)
      return { value: { exitCode: 1, stdout: '', stderr: 'gh timed out', isStdoutTruncated: false, isStderrTruncated: false } }
    return ok(frontierOf(e.argv.includes('beta') ? 'beta' : 'alpha'))
  })
  on('ui.status', () => ({ value: undefined }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('ui.panes', () => ({ value: [] }))
  on('command.register', (_, e) => ({ value: { command: e.name } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.settle()
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /gh:o\/r#beta/ })).toBeDefined()

  failB = true
  await ui.press({ key: 'refresh' })
  await clock.settle()
  expect(await ui.find({ type: 'Text', text: /gh timed out/ })).toBeDefined()
  // The next badge-only refresh clears the error; both frontiers must still be there.
  await clock.advance(60_000)
  expect(await ui.find({ type: 'Text', text: /gh:o\/r#alpha/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /gh:o\/r#beta/ })).toBeDefined()
  await ui.unmount()
})

const BAND = {
  plugin: 'workstream',
  component: 'AbovePrompt',
  requestId: 'band',
  props: {
    hasSurvey: false,
    isCollapsed: false,
    isWorking: false,
    maxRows: 10,
    bodyColumns: 100,
    scroll: { offset: 0, bodyRows: 10 },
    view: {},
  },
} as const

function stubStart(on: On, ls: string, statuses: (string | undefined)[]) {
  on('session.id', () => ({ value: SID }))
  on('process.run', (_, e) => ok(e.argv.includes('ls') ? ls : FRONTIER))
  on('ui.status', (_, e) => {
    statuses.push(e.text)
    return { value: undefined }
  })
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('ui.panes', () => ({ value: [] }))
  on('command.register', (_, e) => ({ value: { command: e.name } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
}

test('badge "band" draws above the prompt and leaves the status line empty', { options: { badge: 'band' } }, async ($, on) => {
  const clock = mock.clock(on)
  const statuses: (string | undefined)[] = []
  stubStart(on, JSON.stringify([{ id: 'a', name: 'demo', owned: true }]), statuses)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.settle()
  expect(statuses.every(t => t === undefined)).toBe(true)
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: 'demo' })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: / · owner/ })).toBeDefined()
  await ui.unmount()
})

test('the band says nothing when attached to none', { options: { badge: 'band' } }, async ($, on) => {
  const clock = mock.clock(on)
  stubStart(on, '[]', [])
  on('ui.render', ($, e) => {
    const { Text } = $.ui.resolve(e)
    return <Text>engine band</Text>
  })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.settle()
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /ws/ })).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: 'engine band' })).toBeDefined()
  await ui.unmount()
})

test('the band steps aside while the pane is drawn inline listing the workstreams', { options: { badge: 'band', openPane: true } }, async ($, on) => {
  const clock = mock.clock(on)
  let isDrawn = true
  on('session.id', () => ({ value: SID }))
  on('process.run', (_, e) => ok(e.argv.includes('ls') ? JSON.stringify([{ id: 'a', name: 'demo', owned: true }]) : FRONTIER))
  on('ui.status', () => ({ value: undefined }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('ui.close', () => ({ value: undefined }))
  on('ui.panes', () => ({ value: [{ id: 'workstream', title: 'Workstream', isShown: isDrawn, isFocused: false, isPlaced: isDrawn }] }))
  on('command.register', (_, e) => ({ value: { command: e.name } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('ui.render', ($, e) => {
    const { Text } = $.ui.resolve(e)
    return <Text>engine band</Text>
  })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.settle()
  // One band, mounted throughout: it has to redraw itself as the pane moves.
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  const band = async () => (await ui.find({ type: 'Text', text: 'demo' })) !== undefined
  // docked, the band shows as before
  const docked = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await clock.settle()
  expect(await band()).toBe(true)
  await docked.unmount()
  // inline and listing, the pane says it already
  const inline = await $.ui.mount({ ...PANE, props: { ...PANE.props, placement: 'inline' }, surface: 'terminal' })
  await clock.settle()
  expect(await band()).toBe(false)
  // left waiting undrawn it names nothing, and no close says so: the next
  // badge refresh rewrites the view and the band comes back
  isDrawn = false
  await clock.advance(60_000)
  await clock.settle()
  expect(await band()).toBe(true)
  await inline.unmount()
  await ui.unmount()
})

test('the default leaves the band to others', async ($, on) => {
  const clock = mock.clock(on)
  const statuses: (string | undefined)[] = []
  stubStart(on, LS, statuses)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.settle()
  expect(statuses).toContain('demo (helping), ffff0000eeee (helping)')
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /◆ ws/ })).toBeUndefined()
  await ui.unmount()
})

const slash = (args: string) => ({
  command: 'workstream',
  args,
  origin: { kind: 'composer' as const },
  presentation: { isFullscreen: false, columns: 120 },
})

// `waiting` holds a pane open but undrawn, as on a terminal too narrow to seat it;
// `behind` holds one drawn but not shown, behind another pane
function stubPanes(on: On, opened: string[], closed: string[], waiting: Set<string>, behind = new Set<string>(), focus: (true | undefined)[] = []) {
  const up = new Set<string>()
  on('command.register', (_, e) => ({ value: { command: e.name } }))
  on('session.id', () => ({ value: SID }))
  on('process.run', (_, e) => ok(e.argv.includes('ls') ? '[]' : FRONTIER))
  on('ui.status', () => ({ value: undefined }))
  on('ui.open', (_, e) => (
    opened.push(e.id), focus.push(e.focus), up.add(e.id), { value: waiting.has(e.id) ? { isPlaced: false, reason: 'too narrow' } : { isPlaced: true } }
  ))
  on('ui.close', (_, e) => (closed.push(e.id), up.delete(e.id), { value: undefined }))
  on('ui.panes', () => ({
    value: [...up].map(id => ({ id, title: id, isShown: !behind.has(id), isFocused: false, isPlaced: !waiting.has(id) })),
  }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
}

test('bare /workstream opens the pane or brings it forward with focus, cancels one waiting undrawn, and close closes it', async ($, on) => {
  const clock = mock.clock(on)
  const opened: string[] = []
  const closed: string[] = []
  const waiting = new Set<string>()
  const behind = new Set<string>()
  const focus: (true | undefined)[] = []
  stubPanes(on, opened, closed, waiting, behind, focus)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.settle()
  expect(opened).toEqual([])

  expect((await $.command.run(slash(''))).text).toBe('Workstream pane opened. /workstream close closes it.')
  expect((await $.command.run(slash(''))).text).toBe('Workstream pane brought forward. /workstream close closes it.')
  behind.add('workstream')
  expect((await $.command.run(slash(''))).text).toBe('Workstream pane brought forward. /workstream close closes it.')
  expect(focus).toEqual([true, true, true])
  expect(closed).toEqual([])
  expect((await $.command.run(slash('close'))).text).toBe('Workstream pane closed. /workstream reopens it.')
  expect((await $.command.run(slash('close'))).text).toBe('The workstream pane is not open.')
  behind.clear()
  waiting.add('workstream')
  expect((await $.command.run(slash(''))).text).toBe('Workstream pane waiting: too narrow. /workstream cancels it.')
  expect((await $.command.run(slash(''))).text).toMatch(/^Workstream pane closed\./)
  expect(closed).toEqual(['workstream', 'workstream'])
  expect(opened).toEqual(['workstream', 'workstream', 'workstream', 'workstream'])
  // the refresh an open starts must land before the test's engine goes
  await clock.settle()
})

test('/workstream with arguments points at the skill and leaves the pane alone', async ($, on) => {
  const clock = mock.clock(on)
  const opened: string[] = []
  stubPanes(on, opened, [], new Set())
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.settle()
  expect((await $.command.run(slash('attach'))).text).toBe('Usage: /workstream [close | timeline [ARGS]]; /workstream-manage runs the skill.')
  expect(opened).toEqual([])
})

// Records each timeline argv; `ls --session` answers with `lsJson`.
function stubTimeline(on: On, lsJson: string, runs: string[][], fail = false) {
  on('command.register', (_, e) => ({ value: { command: e.name } }))
  on('session.id', () => ({ value: SID }))
  on('process.run', (_, e) => {
    const i = e.argv.indexOf('timeline')
    if (i < 0) return ok(e.argv.includes('ls') ? lsJson : FRONTIER)
    runs.push(e.argv.slice(i + 1))
    if (fail) return { value: { exitCode: 1, stdout: '', stderr: 'workstream: no workstreams to draw\n', isStdoutTruncated: false, isStderrTruncated: false } }
    if (e.argv.includes('--help')) return ok('usage: workstream timeline [-h] [ws ...]\n')
    const names = e.argv.slice(i + 1).filter(a => !a.startsWith('-') && a !== '7d' && a !== '30d')
    // A line ahead of the JSON, as a browser sharing stdout prints on Linux.
    return ok('browser noise\n' + JSON.stringify({ path: '/c/timeline.html', bytes: 1, workstreams: names.length ? names : ['x', 'y'], backup: null }) + '\n')
  })
  on('ui.status', () => ({ value: undefined }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('ui.panes', () => ({ value: [] }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
}

test("/workstream timeline draws the session's attached workstreams", async ($, on) => {
  const clock = mock.clock(on)
  const runs: string[][] = []
  stubTimeline(on, LS, runs)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.settle()
  expect((await $.command.run(slash('timeline'))).text).toBe('Timeline of 2 workstreams: /c/timeline.html')
  expect(runs).toEqual([['demo', 'ffff0000eeee', '--open', '--json']])
})

test('/workstream timeline in an unattached session draws what moved in the last 7d', async ($, on) => {
  const clock = mock.clock(on)
  const runs: string[][] = []
  stubTimeline(on, '[]', runs)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.settle()
  expect((await $.command.run(slash('Timeline'))).text).toBe(
    'Timeline of 2 workstreams touched in the last 7d: /c/timeline.html',
  )
  expect(runs).toEqual([['--since', '7d', '--open', '--json']])
})

test('/workstream timeline passes its arguments through as typed', async ($, on) => {
  const clock = mock.clock(on)
  const runs: string[][] = []
  stubTimeline(on, LS, runs)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.settle()
  expect((await $.command.run(slash('timeline  --since 30d --all'))).text).toBe('Timeline of 2 workstreams: /c/timeline.html')
  expect((await $.command.run(slash('timeline Other-WS'))).text).toBe('Timeline of 1 workstream: /c/timeline.html')
  expect(runs).toEqual([
    ['--since', '30d', '--all', '--open', '--json'],
    ['Other-WS', '--open', '--json'],
  ])
  expect((await $.command.run(slash('timeline --help'))).text).toBe('usage: workstream timeline [-h] [ws ...]')
  expect((await $.command.run(slash('timeline -o -'))).text).toMatch(/^Usage: \/workstream timeline/)
  expect((await $.command.run(slash('timeline --output=x.html'))).text).toMatch(/^Usage: \/workstream timeline/)
  expect(runs.length).toBe(3)
})

test('/workstream timeline reports a CLI failure as text', async ($, on) => {
  const clock = mock.clock(on)
  stubTimeline(on, '[]', [], true)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.settle()
  expect((await $.command.run(slash('timeline'))).text).toBe('workstream timeline failed: workstream: no workstreams to draw')
})

test('an idle session redraws the badge without running the CLI, until a prompt or the floor', async ($, on) => {
  const clock = mock.clock(on)
  let lsCalls = 0
  on('session.id', () => ({ value: 'sid' }))
  on('process.run', (_, e) => {
    if (e.argv.includes('ls')) lsCalls += 1
    return ok(JSON.stringify([]))
  })
  on('ui.status', () => ({ value: undefined }))
  on('ui.panes', () => ({ value: [] }))
  on('command.register', (_, e) => ({ value: { command: e.name } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('prompt.submit', (_, e) => e)
  on('tool.call', () => ({ result: {} }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.settle()
  expect(lsCalls).toBe(1)

  // Idle: ten badge ticks, no process started.
  await clock.advance(10 * 60_000)
  await clock.settle()
  expect(lsCalls).toBe(1)

  // A prompt makes the next tick go to the store.
  await $.prompt.submit({ text: 'hello', wait: false, origin: { kind: 'composer' } })
  await clock.advance(60_000)
  await clock.settle()
  expect(lsCalls).toBe(2)

  // Later in the same turn, a tool call the Bash matcher doesn't recognise
  // (an attach through a wrapper) still brings the next tick to the store.
  await $.tool.call({ tool: 'Bash', command: 'uv run workstream attach demo' })
  await clock.advance(60_000)
  await clock.settle()
  expect(lsCalls).toBe(3)

  // Idle again: the quarter-hour floor still refreshes.
  await clock.advance(15 * 60_000)
  await clock.settle()
  expect(lsCalls).toBe(4)
})
