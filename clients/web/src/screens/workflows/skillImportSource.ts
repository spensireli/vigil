type ImportSource = { repo: string; selected?: string[]; pastedCommand: boolean }

const PASTE_HELP = 'Use `npx skills add <repo>` with optional --agent or --skill flags, or paste the repo by itself.'
const unquote = (word: string) => /^(['"]).*\1$/.test(word) ? word.slice(1, -1) : word

// Recognize a copied command as text. The importer sends only the repo to
// Vigil's existing Git preview endpoint; it never invokes npx or a shell.
export function parseSkillImportSource(value: string): ImportSource {
  const input = value.trim()
  if (!/^npx\s/.test(input)) return { repo: input, pastedCommand: false }

  const [runner, pkg, action, repo, ...args] = input.split(/\s+#/, 1)[0].trim().split(/\s+/).map(unquote)
  if (runner !== 'npx' || !/^skills(?:@[\w.-]+)?$/.test(pkg ?? '') || action !== 'add' || !repo || repo.startsWith('-')) {
    throw new Error(PASTE_HELP)
  }

  const names: string[] = []
  for (let i = 0; i < args.length;) {
    const [flag, inline] = args[i++].split('=', 2)
    const isSkill = flag === '--skill' || flag === '-s'
    if (!isSkill && flag !== '--agent' && flag !== '-a') throw new Error(PASTE_HELP)
    const values = inline !== undefined ? [inline] : []
    if (inline === undefined) {
      while (i < args.length && !args[i].startsWith('-')) values.push(args[i++])
    }
    if (!values.length || values.some((item) => !item)) throw new Error(PASTE_HELP)
    if (isSkill) names.push(...values.map(unquote))
  }
  if (names.some((name) => name !== '*' && !/^[\w.-]+$/.test(name))) {
    throw new Error('Use exact skill names (or *) in the pasted command. You can choose other skills after reading the repo.')
  }
  return { repo, selected: names.includes('*') || names.length === 0 ? undefined : names, pastedCommand: true }
}
