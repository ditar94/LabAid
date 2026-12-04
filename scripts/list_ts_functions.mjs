/**
 * Lists what each TypeScript file must document, for scripts/check_docs.py.
 *
 * Usage: node scripts/list_ts_functions.mjs <file>...
 * Prints JSON: one entry per file with whether it opens with a header comment,
 * and every module-level function, component and hook with its line range and
 * whether a /** *\/ block sits directly above it. It uses the TypeScript
 * compiler the frontend already installs, so the check adds no dependency.
 */
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const ts = createRequire(path.join(repoRoot, 'frontend', 'package.json'))('typescript')

/** Whether a comment holds at least a few words, so a bare marker doesn't count as an explanation. */
function hasWords(text) {
  return text.replace(/^\/\*\*?|\*\/$|^\s*\*|^\/\//gm, '').trim().split(/\s+/).filter(Boolean).length >= 3
}

/** The /** *\/ block directly above a node, if any. Plain // comments don't count: editors only show JSDoc on hover. */
function jsdocAbove(source, node) {
  const ranges = ts.getLeadingCommentRanges(source.text, node.getFullStart()) ?? []
  const last = ranges.at(-1)
  if (!last || last.kind !== ts.SyntaxKind.MultiLineCommentTrivia) return null
  const text = source.text.slice(last.pos, last.end)
  return text.startsWith('/**') ? text : null
}

/** A const initializer that is a function in its own right (not a call such as memo(...) or a value). */
function isFunctionValue(init) {
  return !!init && (ts.isArrowFunction(init) || ts.isFunctionExpression(init))
}

/** Line numbers (1-based) a node spans, counting from its first token rather than leading comments. */
function lineRange(source, node) {
  return [
    source.getLineAndCharacterOfPosition(node.getStart(source)).line + 1,
    source.getLineAndCharacterOfPosition(node.getEnd()).line + 1,
  ]
}

const result = process.argv.slice(2).map((file) => {
  const text = readFileSync(file, 'utf8')
  const source = ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true,
    file.endsWith('.tsx') ? ts.ScriptKind.TSX : ts.ScriptKind.TS)
  const header = (ts.getLeadingCommentRanges(text, 0) ?? [])[0]
  const functions = []
  for (const stmt of source.statements) {
    if (ts.isFunctionDeclaration(stmt) && stmt.name) {
      const doc = jsdocAbove(source, stmt)
      functions.push({ name: stmt.name.text, lines: lineRange(source, stmt), documented: !!doc && hasWords(doc) })
    } else if (ts.isVariableStatement(stmt)) {
      for (const decl of stmt.declarationList.declarations) {
        if (!ts.isIdentifier(decl.name) || !isFunctionValue(decl.initializer)) continue
        const doc = jsdocAbove(source, stmt)
        functions.push({ name: decl.name.text, lines: lineRange(source, stmt), documented: !!doc && hasWords(doc) })
      }
    }
  }
  return {
    file,
    header: !!header && hasWords(text.slice(header.pos, header.end)),
    hasCode: source.statements.length > 0,
    functions,
  }
})
process.stdout.write(JSON.stringify(result))
