// 專案有不少舊的 ESLint 錯誤，一次修不完。CI 先擋「新增的錯誤」：
// 每個檔案的錯誤數不能比 eslint-baseline.json 多，修掉舊錯誤後用 --update 把基準線降下來。
//   node scripts/check-eslint-baseline.mjs            檢查
//   node scripts/check-eslint-baseline.mjs --update   更新基準線
import { execFileSync } from 'node:child_process'
import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import path from 'node:path'

const BASELINE_PATH = 'eslint-baseline.json'
const eslintBin = path.join('node_modules', 'eslint', 'bin', 'eslint.js')

function currentErrors() {
  let output
  try {
    output = execFileSync(process.execPath, [eslintBin, '.', '-f', 'json'], { encoding: 'utf8', maxBuffer: 100 * 1024 * 1024 })
  } catch (error) {
    // ESLint 有錯誤時結束碼是 1，但結果還是印在 stdout；沒有結果才是 ESLint 本身壞了
    if (!error.stdout) throw error
    output = error.stdout
  }
  const results = {}
  for (const file of JSON.parse(output)) {
    if (file.errorCount > 0) {
      results[path.relative(process.cwd(), file.filePath).split(path.sep).join('/')] = {
        errorCount: file.errorCount,
        messages: file.messages.filter(message => message.severity === 2),
      }
    }
  }
  return results
}

const current = currentErrors()

if (process.argv.includes('--update')) {
  const counts = Object.fromEntries(
    Object.keys(current).sort().map(file => [file, current[file].errorCount]),
  )
  writeFileSync(BASELINE_PATH, `${JSON.stringify(counts, null, 2)}\n`)
  console.log(`已更新基準線：${Object.keys(counts).length} 個檔案`)
  process.exit(0)
}

const baseline = existsSync(BASELINE_PATH) ? JSON.parse(readFileSync(BASELINE_PATH, 'utf8')) : {}
const worse = Object.entries(current).filter(([file, result]) => result.errorCount > (baseline[file] ?? 0))

if (worse.length > 0) {
  console.error('這些檔案的 ESLint 錯誤比基準線多，請修掉新增的錯誤：\n')
  for (const [file, result] of worse) {
    console.error(`${file}：${result.errorCount} 個（基準線 ${baseline[file] ?? 0} 個）`)
    for (const message of result.messages) {
      console.error(`  第 ${message.line} 行  ${message.ruleId}  ${message.message}`)
    }
  }
  process.exit(1)
}

const total = Object.values(current).reduce((sum, result) => sum + result.errorCount, 0)
const allowed = Object.values(baseline).reduce((sum, count) => sum + count, 0)
console.log(`ESLint 沒有新增錯誤（目前 ${total} 個，基準線 ${allowed} 個）`)
if (total < allowed) {
  console.log('有修掉舊錯誤，可以跑 --update 把基準線降下來')
}
