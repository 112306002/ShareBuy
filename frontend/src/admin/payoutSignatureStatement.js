// 撥款電子簽核的簽署聲明文字，跟後端 api/payout_signature.py 的
// build_signature_statement 是同一套句型；實際存檔以後端產生的版本為準。

const formatMoney = (value) =>
  Number(value || 0).toLocaleString('zh-TW', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })

const SIGNER_ROLE_LABELS = {
  treasurer: '金流管理員',
  super_admin: '超級管理員',
}

const ACTION_LABELS = {
  completed: '確認已完成匯款',
  failed: '標記為匯款失敗',
  cancelled: '取消撥款',
}

export const buildStatement = ({ typeLabel, refId, payeeName, amount, action }) => {
  const name = localStorage.getItem('admin_name') || ''
  const email = localStorage.getItem('admin_email') || ''
  const role = localStorage.getItem('admin_role') || ''
  return (
    `本人 ${name}（${email}）以${SIGNER_ROLE_LABELS[role] || role}身分，` +
    `就${typeLabel} #${refId}（收款人：${payeeName || '—'}，金額：NT$ ${formatMoney(amount)}）` +
    `${ACTION_LABELS[action] || action}。` +
    '本人已核對上述撥款內容無誤，並同意以此電子簽章作為本次撥款之簽核依據。'
  )
}
